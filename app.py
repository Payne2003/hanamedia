"""Local HTTP UI. Bind only 127.0.0.1; no public automation API."""
import argparse
import hmac
import json
import logging
import os

_LOG = logging.getLogger(__name__)
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

from runner import authz, content
from runner.gemini_web import GeminiWebRunner
from runner import gemini_api, openai_api
from runner.support_chat import SupportChat
from runner.chatgpt_web import chatgpt_login_url, chatgpt_runner
from runner.engine import FLOW_URL
from runner.flow import default_chrome_profile
from runner.gemini_web import chrome_executable, login_url
from runner.profiles import SharedProfile
from runner.engine import Engine
from runner.characters import NeedsConfirm
from runner.media import MediaError, MediaInUse
from runner import license as licensing
from runner.store import DEFAULT_BUDGET, Store


def camera_count(custom=None):
    from runner import camera_library
    return len(camera_library.LIBRARY) + (len(camera_library.custom_angles(custom)) if custom else 0)
from runner.instance import InstanceLock
from runner.paths import data_root, frozen, resource_root
from runner.version import APP_VERSION

def reveal_file(file):
    """Mở thư mục chứa file và chọn sẵn file đó (Explorer / Finder). False nếu máy không hỗ trợ."""
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(file)])
        return True
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(file)])
        return True
    return False


def downloads_folder():
    """Thư mục Downloads của người dùng (Windows/macOS/Linux)."""
    home = Path.home()
    for name in ("Downloads", "Tải xuống"):
        if (home / name).is_dir():
            return home / name
    return home


def open_folder(folder):
    """Mở thư mục trong Explorer (Windows) hoặc Finder (macOS). False nếu máy không hỗ trợ."""
    if os.name == "nt":
        os.startfile(folder)
        return True
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
        return True
    return False


ROOT = resource_root()  # tài nguyên đóng gói cùng app (hanaqt/assets…)
DATA = data_root()      # mã nguồn: data/ cạnh app.py; bản cài đặt: %LOCALAPPDATA%\HanaMedia\data


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows: SO_REUSEADDR cho phép HAI chương trình cùng bind một cổng (chương trình nào trả lời yêu cầu thì tùy lúc) → giao
    # diện lấy khóa phiên từ tool khác rồi gửi cho tool này và bị từ chối. Windows không cần SO_REUSEADDR để mở lại cổng
    # vừa đóng, nên tắt đi và đòi độc quyền cổng: cổng bận thì bind lỗi và start_runner thử cổng kế tiếp.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            import socket
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    # Khóa API (Gemini, ChatGPT): lưu mã hóa trong kho khóa của máy, không trả về giao diện.
    # Import tĩnh (không dùng importlib) để PyInstaller đóng gói đủ hai module vào bản cài.
    API_ENGINES = {"gemini": (gemini_api, "gemini_api", "gemini_mode", "thinking"),
                   "chatgpt": (openai_api, "chatgpt_api", "chatgpt_mode", "reasoning")}

    def api_public(self, engine):
        module, prefix, mode_key, _ = self.API_ENGINES[engine]
        try:
            key, source = self.key_vault.credential(engine)
        except Exception:
            key, source = "", "missing"
        return {"configured": bool(key), "source": source if key else "missing",
                "model": self.store.setting(prefix + "_model") or module.DEFAULT_MODEL,
                # Gemini chưa chọn mức tư duy: mặc định Trung bình (mức Cao sinh rất nhiều token suy nghĩ khi phân tích video).
                "thinking": self.store.setting(prefix + "_thinking", "medium" if engine == "gemini" else "") or "",
                "rpm": self.api_rpm(engine),
                # Gemini chỉ dùng API key (đã bỏ chế độ điều khiển Gemini trên Chrome): có khóa là dùng API.
                "mode": "api" if key and (engine == "gemini" or self.store.setting(mode_key, "api") == "api") else "web",
                "key_page": module.KEY_PAGE,
                # ChatGPT: viết/kiểm duyệt prompt bằng OpenAI (trả phí) hay bằng khóa Gemini (miễn phí)
                "provider": (self.store.setting("chatgpt_provider") or "openai") if engine == "chatgpt" else "gemini"}

    # Mặc định yêu cầu/phút: khóa Gemini miễn phí chỉ cho vài yêu cầu mỗi phút (Pro ít nhất); OpenAI cao hơn nhiều.
    DEFAULT_RPM = {"gemini": 5, "chatgpt": 30}

    def api_rpm(self, engine):
        try:
            saved = self.store.setting(self.API_ENGINES[engine][1] + "_rpm")
            value = self.DEFAULT_RPM[engine] if saved in (None, "") else int(saved)
        except ValueError:
            value = self.DEFAULT_RPM[engine]
        return max(0, min(1000, value))

    def api_session(self, engine):
        """Phiên API cho yêu cầu kế tiếp, hoặc None nếu đang dùng trang web trên Chrome."""
        info = self.api_public(engine)
        if engine == "chatgpt":
            # Không dùng OpenAI API: viết prompt bằng khóa Gemini (miễn phí) hoặc ChatGPT Plus trên Chrome (None).
            return self.gemini_writer() if info["provider"] == "gemini" else None
        key, _ = self.key_vault.credential(engine)
        if not key:
            raise ValueError("Chưa có API key Gemini. Vào Cài đặt → Gemini, bấm “Lấy API key”, dán khóa rồi bấm Lưu.")
        return gemini_api.GeminiAPISession(key, info["model"], info["thinking"], rpm=info["rpm"])

    def narration_auto_settings(self):
        saved = self.store.setting("narration_auto") or {}
        return saved if isinstance(saved, dict) else {}

    @staticmethod
    def refresh_skills(home, stop_event=None):
        """Bản app mới: đưa kỹ năng viết prompt mới nhất vào mọi workflow trên máy khách (không cần bấm đồng bộ).
        home đọc sẵn ở luồng chính: luồng nền không mở cơ sở dữ liệu cài đặt (Windows khóa file khi đóng app / test)."""
        from runner.workflows import Workflows
        try:
            Workflows(lambda: home).refresh_all(stop_event=stop_event)
        except Exception as exc:  # noqa: BLE001 — không để lỗi đồng bộ kỹ năng làm hỏng lúc mở app
            _LOG.warning("Không đồng bộ được kỹ năng workflow nền: %s", exc)

    def review_loop(self):
        """Agent Phân tích xin xem kỹ cảnh khó (review_request.json trong input/<ten>_pack/): trích ảnh liên tiếp từ video gốc
        và ghi review_status.json ngay (vài giây một lần), người dùng không phải cắt ảnh hay sao chép kết quả."""
        from runner import scene_review
        failures = 0
        while not self._stop.wait(3):
            try:
                scene_review.scan(self.workflows.home)
                failures = 0
            except Exception as exc:
                failures += 1
                _LOG.warning("Lỗi quét cảnh khó (%d): %s", failures, exc)
                if failures == 3:
                    self.notify("background_error", area="review_loop", detail=str(exc)[:180])
                continue  # không để luồng nền chết

    def narration_auto_loop(self):
        """Thoại phim tự động: bài thoại mới → AI Voice đọc ngay → đọc xong → ghép vào video (chạy nền, 15 giây một lần)."""
        from runner import narration
        failures = 0
        while not self._stop.wait(15):
            try:
                auto = self.narration_auto_settings()
                if not auto.get("enabled") or not auto.get("profile"):
                    failures = 0
                    continue
                context = self.license.issuer_context()
                if not ((context and context["mode"] == "root") or self.license.allows("narration")):
                    continue
                settings = dict(auto.get("settings") or {}, profile=auto["profile"])
                narration.auto_step(self.workflows.home, self.voice, settings, float(auto.get("since") or 0))
                failures = 0
            except Exception as exc:
                failures += 1
                _LOG.warning("Lỗi thoại phim tự động (%d): %s", failures, exc)
                if failures == 3:
                    self.notify("background_error", area="narration_auto", detail=str(exc)[:180])
                continue  # không để luồng nền chết

    def flow_profile(self):
        """Hồ sơ Chrome đang dùng cho Google Flow: tài khoản Google chung (nếu bật) hoặc hồ sơ google-flow riêng."""
        from runner.flow import default_chrome_profile
        profile = getattr(self.engine, "flow_profile", None)
        if profile:
            return Path(profile)
        return self.shared.dir / "Default" if self.shared.enabled else default_chrome_profile(self.data_dir)

    def reference_auto(self):
        """Tự tạo ảnh nhân vật cho kịch bản mới (mặc định BẬT; người dùng tắt ở trang Tạo hình ảnh)."""
        if self.store.setting("reference_auto", True) is False:
            return False
        context = self.license.issuer_context()
        return bool(context and context["mode"] == "root") or self.license.allows("reference_studio")

    def output_scan_loop(self):
        """Kịch bản (prompt) mới xuất hiện trong output/: tự nạp dự án, báo cần tạo ảnh nhân vật nào, tự tạo + duyệt + gán."""
        while not self._stop.wait(20):
            try:
                if self.reference_auto():
                    self.scan_output_projects()
            except Exception as exc:
                _LOG.warning("Lỗi quét output cho ảnh nhân vật: %s", exc)

    def scan_output_projects(self, limit=40, force=False):
        """Nạp mọi kết quả trong output/ của thư mục chung vào trang Tạo hình ảnh (một dự án mỗi kết quả, theo folder_key),
        kể cả kết quả chưa bấm gửi sang Tạo video. Kết quả MỚI (ghi sau khi bật tự động) thì tự bắt đầu tạo ảnh Master còn
        thiếu (đặt tên theo nhân vật), tự duyệt và gán vào prompt; báo lên giao diện cần tạo ảnh nào. Kết quả cũ chỉ nạp, không
        tạo ảnh (không tự tốn lượt). Kết quả lỗi / chưa duyệt kịch bản thì bỏ qua. Trả về số dự án mới."""
        from runner import claude_bridge as bridge
        from runner.references import master_filename
        if not hasattr(self, "output_lock"):
            self.output_lock = threading.Lock()
        with self.output_lock:
            now = time.monotonic()
            if not force and now - getattr(self, "output_scan_at", -999.0) < 15:
                return 0  # trang tự làm mới liên tục: quét output tối đa 15 giây một lần
            self.output_scan_at = now
            store = self.store
            since = store.setting("reference_auto_since", 0)
            if not isinstance(since, (int, float)) or since <= 0:
                since = time.time()  # lần đầu: chỉ kịch bản ghi SAU lúc này mới tự tạo ảnh
                store.save_setting("reference_auto_since", since)
            folder = Path(store.setting("claude_folder") or bridge.default_folder())
            try:
                items = bridge.results(folder, store.setting("claude_imported") or {})
            except OSError:
                return 0
            with store.connect() as db:
                have = {r[0] for r in db.execute("SELECT folder_key FROM projects WHERE folder_key!=''")}
            dismissed = store.setting("reference_dismissed", {})
            have |= set(dismissed) if isinstance(dismissed, dict) else set()  # dự án người dùng đã xóa
            known = store.setting("claude_char_projects", {})
            auto = self.reference_auto()
            added = 0
            for item in items[:limit]:
                key, file = item.get("folder_key"), item.get("path")
                if not key or key in have or item.get("error") or not item.get("scenes") or not bridge.inside(folder, file):
                    continue
                try:
                    data = self.skills.review.import_data(file, self.skills.review_required())
                    record = store.references.sync_workflow(data["name"], data, key, Path(file).parent)
                    store.characters.import_reference_images(
                        bridge.reference_files(file, data["characters"], folder), record["project_id"])
                except Exception as error:  # một kết quả hỏng không được làm hỏng cả trang
                    _LOG.info("Bỏ qua kết quả %s: %s", file, error)
                    continue
                known[key] = {"project_id": record["project_id"], "scene_ids": record["scene_ids"],
                              "characters": record["characters"], "file": file}
                have.add(key)
                added += 1
                try:
                    fresh = Path(file).stat().st_mtime >= since
                except OSError:
                    fresh = False
                if auto and fresh:
                    self.auto_reference(record["project_id"], data.get("name") or key, master_filename)
            if added:
                store.save_setting("claude_char_projects", dict(list(known.items())[-40:]))
            return added

    def auto_reference(self, project_id, name, master_filename):
        """Kịch bản mới: tạo ảnh Master còn thiếu (chế độ chỉ gán nhân vật), tự duyệt và tự gán vào prompt; báo giao diện."""
        store = self.store
        with store.connect() as db:
            missing = [master_filename(r["code"], r["name"], "x.png") for r in db.execute(
                "SELECT code,name FROM characters WHERE project_id=? AND approved_asset_id IS NULL ORDER BY rowid",
                (project_id,))]
        options = store.setting("reference_options", {})
        options = dict(options) if isinstance(options, dict) else {}
        options["auto_approve"] = True  # tự động hoàn toàn: ảnh tạo xong là duyệt và gán vào prompt
        try:
            store.references.start(project_id, options)
        except ValueError:
            store.references.start(project_id, {"auto_approve": True})
        try:
            self.engine.changed.set()
        except AttributeError:
            pass
        self.notify("reference_project", name=str(name)[:120], project_id=project_id, missing=missing[:30],
                    total=len(missing))

    def notify(self, kind, **data):
        import uuid
        self.notices = (self.notices + [dict(data, id=uuid.uuid4().hex[:10], kind=kind, at=time.time(), seen=False)])[-20:]

    def prepare_video(self, video, auto=False, slug="wildlife", keep=None, progress=None, target_name=None):
        """Chép video vào input/ của thư mục HanaMedia (dọn dự án cũ), kèm điểm cắt + gói ảnh tool đo."""
        from runner import claude_bridge as bridge
        store = self.store
        folder = Path(store.setting("claude_folder") or bridge.default_folder())
        cuts, duration, precomputed = None, None, None
        status_cb = progress if callable(progress) else (lambda _text: None)
        if store.setting("claude_cuts", True) is not False:
            from runner import reverse_engineer
            try:
                status_cb("Đang phân tích điểm cắt FFmpeg…")
                shots, duration, scores, times = reverse_engineer.quick_shots_with_metrics(Path(video))
                cuts = [float(s["start"]) for s in shots or [] if float(s["start"]) > 0]
                if scores is not None and times is not None:
                    precomputed = (scores, times)
            except Exception:
                cuts = None  # không đo được: để Claude / Codex tự dò điểm cắt
        # Gói đo sẵn (tờ ảnh, shots, motion): Codex trên máy khách không cần Python / opencv.
        try:
            from runner.mcp_server import write_workspace_mcp_config
            write_workspace_mcp_config(folder, self.data_dir)
        except Exception:
            pass
        status_cb("Đang chép video & tạo gói khung hình…")
        sent = bridge.send(
            folder,
            video,
            cuts,
            duration,
            pack=store.setting("claude_pack", True) is not False,
            status=status_cb,
            keep=keep,
            precomputed=precomputed,
            name=target_name,
        )
        pack = sent.get("pack") or {}
        # báo người dùng: đã cắt cảnh xong → vào Claude / Codex phân tích (tự động thì cửa sổ đang được mở)
        self.notify("cut_done", name=sent["name"], video=Path(video).name, cuts=sent.get("cuts"),
                    scenes=pack.get("scenes"), sheets=pack.get("sheets"), auto=bool(auto))
        return sent

    def auto_outline(self, slug, project, engine):
        """Chạy tự động xong một video → nhờ Claude / Codex tách sườn theo hồi (thay bước NotebookLM làm tay).
        Bản nháp vào AI Skill Center › Sườn kịch bản để duyệt rồi dùng cho «Kịch bản theo sườn»."""
        if self.store.setting("auto_outline", True) is False or slug == "thoai-phim" or not engine:
            return ""
        from runner import claude_bridge as bridge
        folder = Path(self.store.setting("claude_folder") or bridge.default_folder())
        source = bridge.outline_source(folder, project)
        if not source:
            return ""
        self.skills.outlines.extract(engine, "auto", input_file=str(source))
        return "Đang tự tách sườn theo hồi — xem ở AI Skill Center › Sườn kịch bản."

    def get_prepare_status(self):
        with self.prepare_lock:
            return dict(self.prepare_state)

    def start_prepare_background(self, videos, slug="wildlife", multi=False):
        from runner import claude_bridge as bridge
        videos = [str(v) for v in (videos or []) if str(v).strip()]
        if not videos:
            raise ValueError("Chưa chọn file video nào.")
        for v in videos:
            p = Path(v)
            if not p.is_file():
                raise ValueError(f"Không thấy file video: {p.name}")
            if p.suffix.lower() not in bridge.VIDEO_TYPES:
                raise ValueError("Workflow nhận video " + ", ".join(bridge.VIDEO_TYPES) + ".")
        planned_names = bridge.plan_input_names(videos) if multi else [bridge.short_name(Path(v).name) for v in videos]
        with self.prepare_lock:
            if self.prepare_state.get("active"):
                raise ValueError(f"Đang cắt cảnh video \"{self.prepare_state.get('video')}\". Đợi xong lượt này rồi gửi tiếp.")
            seq = int(self.prepare_state.get("seq") or 0) + 1
            first_name = Path(videos[0]).name
            self.prepare_state = {
                "active": True,
                "seq": seq,
                "name": planned_names[0],
                "video": first_name,
                "phase": "Đang chuẩn bị…",
                "done": 0,
                "total": len(videos),
                "multi": bool(multi),
                "items": [],
                "failed": [],
                "error": "",
                "sent": None,
            }

        def _worker():
            keep = set(planned_names) if multi else None
            sent_items, failed_items = [], []
            last_sent = None
            err_msg = ""
            try:
                if multi:
                    self.workflows.folder("universal")
                for idx, vid in enumerate(videos):
                    vname = Path(vid).name
                    target_name = planned_names[idx]
                    with self.prepare_lock:
                        self.prepare_state["video"] = vname
                        self.prepare_state["name"] = target_name
                        self.prepare_state["done"] = idx

                    def _on_phase(msg, cur_vid=vname):
                        with self.prepare_lock:
                            self.prepare_state["phase"] = str(msg or "")[:140]
                            self.prepare_state["video"] = cur_vid

                    try:
                        res = self.prepare_video(vid, slug=slug, keep=keep, progress=_on_phase, target_name=target_name)
                        sent_items.append(res["name"])
                        last_sent = res
                    except (ValueError, OSError) as exc:
                        failed_items.append(f"{vname}: {exc}")
                        if not multi:
                            err_msg = str(exc)
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)
            finally:
                with self.prepare_lock:
                    self.prepare_state.update({
                        "active": False,
                        "done": len(videos),
                        "phase": "Hoàn tất" if not err_msg else "Lỗi",
                        "items": sent_items,
                        "failed": failed_items,
                        "error": err_msg or (failed_items[0] if (failed_items and not sent_items) else ""),
                        "sent": last_sent,
                    })

        threading.Thread(target=_worker, name="prepare-video-worker", daemon=True).start()
        return self.get_prepare_status()

    def plugin_public(self):
        plugin = content.PLUGIN
        if not plugin:
            return None
        return {k: plugin.get(k) for k in ("name", "description", "skills", "files", "chars", "truncated", "folder")}

    def pick_directory(self, frozen_flag, script_args):
        """Mở hộp chọn thư mục của hệ điều hành (tiến trình riêng). Trả về đường dẫn hoặc "" nếu bấm Hủy."""
        if not self.folder_lock.acquire(blocking=False):
            raise ValueError("Cửa sổ chọn thư mục đang mở.")
        try:
            if frozen():
                answer = DATA / ".folder-choice.txt"
                answer.unlink(missing_ok=True)
                result = subprocess.run([sys.executable, frozen_flag, str(answer)], timeout=300)
                folder = answer.read_text(encoding="utf-8").strip() if answer.is_file() else ""
                answer.unlink(missing_ok=True)
            else:
                result = subprocess.run([sys.executable, str(ROOT / "folder_picker.py"), *script_args],
                                        capture_output=True, timeout=300, encoding="utf-8")
                folder = (result.stdout or "").strip()
            if result.returncode:
                raise ValueError("Không mở được hộp chọn thư mục. Chạy tool trên máy có giao diện màn hình.")
            return folder
        finally:
            self.folder_lock.release()

    def gemini_writer(self):
        """Phiên Gemini API dùng cho bước viết/kiểm duyệt prompt (model, cấp độ tư duy, giới hạn/phút của thẻ Gemini)."""
        info = self.api_public("gemini")
        key, _ = self.key_vault.credential("gemini")
        if not key:
            raise ValueError("Chọn viết prompt bằng Gemini nhưng chưa có API key Gemini. Nhập khóa ở Cài đặt → Gemini Pro.")
        return gemini_api.GeminiAPISession(key, info["model"], info["thinking"], rpm=info["rpm"])

    def __init__(self, port, store, engine):
        super().__init__(("127.0.0.1", port), Handler)
        self.store, self.engine = store, engine
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.secret = secrets.token_urlsafe(32)
        self.folder_lock = threading.Lock()
        self.prepare_lock = threading.Lock()
        self.prepare_state = {"active": False, "seq": 0, "name": "", "video": "", "phase": "", "done": 0,
                              "total": 0, "multi": False, "items": [], "failed": [], "error": "", "sent": None}
        self._stop = threading.Event()
        if store.setting("gemini_api_key"):  # Chế độ Gemini API đã bỏ: không giữ khóa API cũ trên máy.
            store.save_setting("gemini_api_key", "")
        self.data_dir = Path(store.path).parent
        try:  # plugin viết prompt đã nạp lần trước (bản sao lưu trong thư mục dữ liệu)
            saved = self.data_dir / "prompt-plugin.json"
            content.set_plugin(json.loads(saved.read_text(encoding="utf-8")) if saved.is_file() else None)
        except (OSError, ValueError):
            content.set_plugin(None)
        self.license = licensing.LicenseManager(store, self.data_dir)
        try:  # hết hạn trong lúc đang chạy: bộ chạy ngừng nhận tác vụ mới (tác vụ đang chạy vẫn làm xong)
            engine.license_ok = lambda: self.license.allows("create_jobs")
            # Tạo ảnh (Reference Studio) là chức năng riêng: chỉ máy Super Admin / tài khoản được tick mới chạy nền.
            engine.reference_ok = lambda: self.license.allows("reference_studio")
        except AttributeError:
            pass
        from runner.updater import Updater
        self.updater = Updater(self.data_dir, busy=self.jobs_running, exit_app=self.exit_for_update)
        threading.Thread(target=self.license_watch, name="license-check", daemon=True).start()
        self.gemini_web = GeminiWebRunner(self.data_dir / "profiles" / "gemini-web")
        # Gemini API: khóa lưu mã hóa trong kho khóa của máy (không lưu dạng chữ thường, không trả về giao diện).
        from runner.ai_api import KeyVault
        self.key_vault = KeyVault(self.data_dir)
        try:  # Reference Studio tạo ảnh bằng Veo 3 qua Google API: dùng chung khóa Google của Veo 3
            engine.google_key = lambda: self.key_vault.credential("gemini")[0]
        except AttributeError:
            pass
        from runner import muse_api
        try:  # Muse API (Meta Model API): video Muse Video 2 + ảnh Muse Image 2 không cần Chrome / tài khoản Muse
            engine.muse_key = lambda: muse_api.credential_for(store, self.key_vault)[0]
        except AttributeError:
            pass
        from runner.proxy_profiles import ProxyProfiles
        self.proxy_profiles = ProxyProfiles(store, self.key_vault)  # Cấu hình Network Proxy cục bộ (mật khẩu trong KeyVault)
        self.gemini_web.api_session = lambda: self.api_session("gemini")
        # Chatbot hỗ trợ khách: FAQ trước, rồi AI Gateway/env (giới hạn lượt/ngày), hết lượt → Zalo.
        self.support = SupportChat(store, allowed=lambda: self.license.allows("create_jobs"))
        from runner import claude_bridge as _bridge
        from runner.workflows import Workflows
        self.workflows = Workflows(lambda: store.setting("claude_folder") or _bridge.default_folder())
        from runner.skillcenter.center import SkillCenter
        self.skills = SkillCenter(self.workflows, (store.setting, store.save_setting))  # AI Skill Center
        from runner.autorun import AutoRunner
        # Gửi video là tự chạy workflow bằng Claude Code / Codex trên máy này (máy chủ lẫn máy khách)
        self.notices = []  # thông báo "đã cắt cảnh xong" cho giao diện (mới nhất cuối danh sách)
        self.autorun = AutoRunner(self.workflows, lambda video: self.prepare_video(video, auto=True),
                                  lambda: store.setting("claude_engine") or "auto",
                                  show_window=lambda: False,
                                  chat=lambda: True,  # đã bỏ chế độ chạy ngầm: luôn mở cửa sổ trò chuyện Claude / Codex
                                  done=lambda slug, name: _bridge.project_done(
                                      store.setting("claude_folder") or _bridge.default_folder(), name, slug),
                                  after=self.auto_outline)
        from runner.voice import VoiceStudio
        self.voice = VoiceStudio(self.data_dir)  # AI Voice (F5-TTS trên máy) — chỉ máy Super Admin dùng
        from runner.ai_providers import ProviderAdapterRegistry
        self.ai_providers = ProviderAdapterRegistry(self.data_dir, key_vault=self.key_vault)
        from runner.db_schema import migrate_remove_legacy_features
        migrate_remove_legacy_features(self.data_dir, store, self.key_vault)
        from runner.image_assistant import ImagePromptAssistant
        from runner.automation import BatchGenerationOrchestrator
        self.image_assistant = ImagePromptAssistant(ai_providers=self.ai_providers)
        self.automation = BatchGenerationOrchestrator(store, self.data_dir)
        threading.Thread(target=self.narration_auto_loop, name="narration-auto", daemon=True).start()
        threading.Thread(target=self.output_scan_loop, name="reference-output", daemon=True).start()
        threading.Thread(target=self.review_loop, name="scene-review", daemon=True).start()
        self._skill_refresh_thread = threading.Thread(
            target=self.refresh_skills, args=(self.workflows.home, self._stop), name="skill-refresh", daemon=True
        )
        self._skill_refresh_thread.start()
        self.chatgpt_web = chatgpt_runner(self.data_dir / "profiles" / "chatgpt-web")
        self.chatgpt_web.api_session = lambda: self.api_session("chatgpt")
        # Tài khoản chung: Gemini, ChatGPT, Flow dùng một hồ sơ Chrome (đăng nhập Google một lần).
        self.shared = SharedProfile(self.data_dir)
        self.gemini_web.gate = self.chatgpt_web.gate = self.shared
        self.shared.register("Gemini", self.gemini_web.release_session)
        self.shared.register("ChatGPT", self.chatgpt_web.release_session)
        if hasattr(engine, "release_flow"):
            engine.gate = self.shared
            self.shared.register("Flow", engine.release_flow)
        if store.setting("shared_google_profile") is True:
            self.apply_shared(True)
        from runner.production_sounds import SoundLibrary  # thư viện nhạc nền cho AI Voice
        self.sounds = SoundLibrary(store, Path(store.path).parent / "production" / "sounds")
        from runner.veo_batch import VeoBatch
        self.veo = VeoBatch(store, engine, self.license, self.data_dir, self.key_vault)
        from runner.batch_image_engine import BatchImageEngine
        from runner.muse_video_network import MuseVideoNetworkRunner
        self.batch_images = BatchImageEngine(store, engine, self.data_dir)
        self.muse_video_network = MuseVideoNetworkRunner(store, engine, self.data_dir)
        from runner.mcp_server import HanaMediaMCPTools
        from runner.semantic_memory import SemanticMemoryStore
        self._event_cond = threading.Condition()
        self._event_seq = 0
        self._last_event = {"topic": "init", "seq": 0}
        self.memory = SemanticMemoryStore(store)
        self.mcp_tools = HanaMediaMCPTools(store, self.workflows.home)

    def publish_event(self, topic="state", detail=None):
        cond = getattr(self, "_event_cond", None)
        if cond is None:
            return
        with cond:
            self._event_seq = getattr(self, "_event_seq", 0) + 1
            self._last_event = {"topic": str(topic or "state"), "seq": self._event_seq, "detail": detail or {}}
            cond.notify_all()

    def server_close(self):
        stop = getattr(self, "_stop", None)
        if stop is not None:
            stop.set()
        cond = getattr(self, "_event_cond", None)
        if cond is not None:
            with cond:
                cond.notify_all()
        t = getattr(self, "_skill_refresh_thread", None)
        if t is not None and t.is_alive():
            t.join(timeout=3.0)
        super().server_close()

    def license_watch(self):
        """Máy khách: tải danh sách thu hồi khi mở app rồi mỗi giờ (lỗi mạng thì thử lại sau 10 phút).
        Cùng luồng: kiểm tra bản cập nhật app khi mở app rồi mỗi 6 giờ (chỉ kiểm tra, không tự cài)."""
        if self._stop.wait(3):
            return
        self.updater.clean_old()  # bộ cài của lần cập nhật trước (đã cài xong)
        last_beat = 0
        while not self._stop.is_set():
            try:
                if self.license.needs_check():
                    self.license.check_revocations()
            except Exception as exc:  # không để luồng kiểm tra chết vì lỗi lạ (ví dụ CSDL đang bận)
                _LOG.warning("Kiểm tra thu hồi giấy phép thất bại: %s", exc)
            try:  # nhịp tim (đã mã hóa) cho bảng theo dõi máy khách online của Super Admin
                from runner import beacon
                if time.time() - last_beat >= beacon.INTERVAL:
                    target, payload = self.license.beacon_target()
                    if target:
                        last_beat = time.time()
                        totals = self.store.snapshot().get("totals", {})
                        status = self.license.status()
                        beacon.send(licensing.http_request, target,
                                    beacon.heartbeat(payload, licensing.machine_code(), APP_VERSION, totals, status["state"]))
            except Exception as exc:
                _LOG.warning("Gửi nhịp tim thất bại: %s", exc)
            try:
                if self.updater.status()["supported"] and self.updater.due():
                    self.updater.check()
            except Exception as exc:
                _LOG.warning("Kiểm tra cập nhật nền thất bại: %s", exc)
            self._stop.wait(60)

    def log_report(self, lines=300):
        """Nhật ký lỗi để người dùng sao chép gửi hỗ trợ: phiên bản, cấu hình máy, phần cuối runner.log và update.log.
        Các file này không chứa prompt, cookie, mật khẩu hay OTP."""
        folder = self.data_dir / "logs"

        def tail(name, count):
            try:
                text = (folder / name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                return "(chưa có)"
            # bỏ phần backtrace địa chỉ bộ nhớ dài, vô ích khi đọc lỗi
            kept = [line for line in text.splitlines() if not line.strip().startswith("(No symbol)")]
            return "\n".join(kept[-count:]).strip() or "(trống)"
        hw = getattr(self.engine, "hardware", {}) or {}
        head = (f"Reelix {APP_VERSION} · Hệ điều hành: {'Windows' if os.name == 'nt' else 'macOS' if sys.platform == 'darwin' else sys.platform} · RAM {hw.get('ram_gb')} GB · "
                f"CPU {hw.get('cores')} nhân · tối đa {getattr(self.engine, 'max_parallel', '?')} luồng")
        text = (f"{head}\n\n===== runner.log (lỗi tác vụ) =====\n{tail('runner.log', lines)}"
                f"\n\n===== update.log (cập nhật) =====\n{tail('update.log', 40)}")
        return {"text": text, "folder": str(folder)}

    def jobs_running(self):
        if hasattr(self, "veo") and self.veo.running:
            return True
        for attr in ("batch_images", "muse_video_network"):
            svc = getattr(self, attr, None)
            if svc is not None:
                try:
                    if (svc.snapshot() or {}).get("running"):
                        return True
                except Exception:
                    pass
        voice = getattr(self, "voice", None)
        if voice is not None and (getattr(voice, "active", None) or getattr(voice, "current", None)):
            return True
        with self.store.connect() as db:
            return db.execute("SELECT COUNT(*) FROM jobs WHERE status='running'").fetchone()[0] > 0

    def exit_for_update(self):
        """Bộ cài đã chạy: đóng Chrome & worker của tool rồi tắt app để bộ cài chép đè (bộ cài tự mở lại app)."""
        self._stop.set()
        watchdog = threading.Timer(2.5, os._exit, args=(0,))
        watchdog.daemon = True
        watchdog.start()
        for close in (self.engine.close_browsers, self.gemini_web.close, self.chatgpt_web.close,
                      getattr(getattr(self, "batch_images", None), "shutdown", None),
                      getattr(getattr(self, "muse_video_network", None), "shutdown", None),
                      getattr(getattr(self, "veo", None), "pause", None),
                      getattr(getattr(self, "voice", None), "stop_worker", None)):
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
        os._exit(0)

    def apply_shared(self, enabled):
        """Bật/tắt tài khoản chung. Chỉ đổi khi không phần nào đang chạy; đóng mọi Chrome tự động đang rảnh."""
        busy = [name for name, runner in (("Gemini", self.gemini_web), ("ChatGPT", self.chatgpt_web))
                if runner.snapshot().get("busy")]
        if getattr(self.engine, "flow_busy", False):
            busy.append("Flow")
        busy += [name for name in self.shared.release_all() if name not in busy]
        if busy:
            raise ValueError(", ".join(busy) + " đang chạy. Đợi chạy xong rồi đổi chế độ tài khoản.")
        self.shared.enabled = bool(enabled)
        profiles = self.data_dir / "profiles"
        self.gemini_web.profile = self.shared.dir if enabled else profiles / "gemini-web"
        self.chatgpt_web.profile = self.shared.dir if enabled else profiles / "chatgpt-web"
        if hasattr(self.engine, "flow_profile"):
            self.engine.flow_profile = self.shared.dir / "Default" if enabled else default_chrome_profile(self.data_dir)
        self.store.save_setting("shared_google_profile", bool(enabled))

    def open_shared_login(self, email="", launcher=subprocess.Popen, flow_url=FLOW_URL):
        """Một cửa sổ Chrome THƯỜNG với hồ sơ chung: đăng nhập Google, rồi các tab Gemini, ChatGPT, Flow."""
        if not self.shared.enabled:
            raise ValueError("Bật “Dùng một tài khoản cho tất cả” trước.")
        if self.shared.login_open():
            raise ValueError("Cửa sổ đăng nhập đang mở. Đăng nhập xong thì đóng hẳn cửa sổ đó.")
        busy = self.shared.release_all()
        if busy:
            raise ValueError(", ".join(busy) + " đang chạy. Đợi chạy xong rồi đăng nhập.")
        self.shared.dir.mkdir(parents=True, exist_ok=True)
        self.shared.login_process = launcher([chrome_executable(), f"--user-data-dir={self.shared.dir}",
                                              "--profile-directory=Default", "--no-first-run", "--new-window",
                                              login_url(email), chatgpt_login_url(), flow_url])

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # Do not put prompt/account/OTP contents into access logs.

    def headers_out(self, code, kind, size=None, cache_control="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if size is not None:
            self.send_header("Content-Length", str(size))

    def reply(self, payload, code=200):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.headers_out(code, "application/json; charset=utf-8", len(body))
        self.end_headers()
        self.wfile.write(body)
        if code < 400 and getattr(self, "command", "") in ("POST", "PATCH", "DELETE"):
            pub = getattr(getattr(self, "server", None), "publish_event", None)
            if callable(pub):
                req_path = urlsplit(getattr(self, "path", "") or "").path
                if not req_path.startswith("/api/memory/search"):
                    topic = req_path.split("/")[2] if len(req_path.split("/")) > 2 else "state"
                    pub(topic or "state", {"path": req_path})

    def send_poster(self, source):
        from runner.video_tools import poster
        image = poster(source, self.server.data_dir / "cache" / "posters") if source else None
        if not image:
            return self.reply({"error": "Chưa có ảnh bìa cho video này."}, 404)
        return self.send_file(image, "image/jpeg", "inline", image.name, "private, max-age=3600")

    def send_file(self, file, content_type, disposition="inline", filename=None, cache_control="private, max-age=60"):
        """Gửi file (hỗ trợ Range cho video, xử lý đúng file rỗng 0 byte). filename được làm sạch và mã hóa RFC 5987."""
        size = file.stat().st_size
        range_header = self.headers.get("Range")
        if size == 0:
            if range_header:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.headers_out(200, content_type, 0, cache_control)
            self.send_header("Accept-Ranges", "bytes")
            if filename:
                safe = re.sub(r'[\x00-\x1f\x7f"\\/;]', "", filename).strip() or "media"
                ascii_name = safe.encode("ascii", "ignore").decode() or "media"
                self.send_header("Content-Disposition", f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(safe)}")
            self.end_headers()
            return
        start, end, code = 0, size - 1, 200
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
            if not match or not any(match.groups()):
                return self.reply({"error": "Range không hợp lệ."}, 416)
            first, last = match.groups()
            if first:
                start = int(first)
                end = min(int(last), size - 1) if last else size - 1
            else:
                suffix_len = int(last)
                if suffix_len == 0:
                    return self.reply({"error": "Range vượt quá file."}, 416)
                start = max(0, size - suffix_len)
            if start >= size or start > end:
                return self.reply({"error": "Range vượt quá file."}, 416)
            code = 206
        self.headers_out(code, content_type, max(0, end - start + 1), cache_control)
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if filename:
            safe = re.sub(r'[\x00-\x1f\x7f"\\/;]', "", filename).strip() or "media"
            ascii_name = safe.encode("ascii", "ignore").decode() or "media"
            self.send_header("Content-Disposition", f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(safe)}")
        self.end_headers()
        try:
            with file.open("rb") as handle:
                handle.seek(start)
                remaining = end - start + 1
                while remaining > 0 and (chunk := handle.read(min(1024 * 256, remaining))):
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def media_get(self, path):
        """GET /api/media, /api/media/item/<id>[/thumbnail|/file|/download]. Trả về True nếu đã xử lý."""
        media = self.server.store.media
        if path == "/api/media":
            query = parse_qs(urlsplit(self.path).query)
            pick = lambda name: (query.get(name) or [""])[0]
            try:
                media.sync_generated()
            except Exception:
                pass
            self.reply(media.list(pick("type") or None, pick("category") or None, pick("q"), pick("source") or None))
            return True
        match = re.fullmatch(r"/api/media/item/([a-f0-9]{32})(?:/(thumbnail|file|download))?", path)
        if not match:
            return False
        media_id, part = match.groups()
        try:
            if not part:
                self.reply(media.item(media_id))
                return True
            file, content_type, row = media.file(media_id)
        except MediaError as error:
            self.reply({"error": str(error)}, 404)
            return True
        if part == "thumbnail" and row["media_type"] != "image":
            self.send_poster(file)  # video trong thư viện: ảnh bìa từ khung hình
            return True
        name = row["display_name"]
        extension = Path(row["relative_path"]).suffix
        if extension and not name.lower().endswith(extension.lower()):
            name += extension
        self.send_file(file, content_type, "attachment" if part == "download" else "inline", name,
                       "private, max-age=3600" if part == "thumbnail" else "private, max-age=60")
        return True

    def media_mutate(self, method, path):
        """PATCH/DELETE /api/media/item/<id>, POST /api/media/{upload,delete-batch,restore,open-folder}."""
        media = self.server.store.media
        try:
            if method == "POST" and path == "/api/media/upload":
                limits = media.limits()
                size = int(self.headers.get("Content-Length", "0"))
                if size <= 0:
                    raise MediaError("File trống.")
                if size > limits["max_file_mb"] * 1024 * 1024:
                    raise MediaError(f"Ảnh vượt quá {limits['max_file_mb']} MB.")
                chosen = self.headers.get("X-Media-Category") or ""
                category = chosen or "reference"
                item, duplicate = media.add_image(self.rfile.read(size), unquote(self.headers.get("X-Image-Name", "Ảnh")),
                                                  category=category)
                if duplicate and chosen and item.get("category") != chosen:
                    # ảnh đã có sẵn (trùng nội dung) nhưng người dùng đang tải vào nhóm khác → chuyển sang nhóm đó
                    item = media.update(item["id"], {"category": chosen})
                return self.reply({"ok": True, "duplicate": duplicate, "item": item,
                                   "token": item["id"], "type": item["mime_type"], "name": item["display_name"]})
            if self.headers.get_content_type() != "application/json":
                raise MediaError("Yêu cầu phải là JSON.")
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 1_000_000:
                raise MediaError("Dữ liệu quá lớn.")
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise MediaError("Dữ liệu không hợp lệ.")
            match = re.fullmatch(r"/api/media/item/([a-f0-9]{32})", path)
            if method == "PATCH" and match:
                return self.reply({"ok": True, "item": media.update(match.group(1), body)})
            if method == "DELETE" and match:
                return self.reply({"ok": True, **media.delete([match.group(1)], body.get("confirmed") is True)})
            if method == "POST" and path == "/api/media/delete-batch":
                return self.reply({"ok": True, **media.delete(body.get("ids"), body.get("confirmed") is True)})
            if method == "POST" and path == "/api/media/restore":
                return self.reply({"ok": True, **media.restore(body.get("ids"))})
            if method == "POST" and path == "/api/media/open-folder":
                media.root.mkdir(parents=True, exist_ok=True)
                if not open_folder(media.root):
                    raise MediaError(f"Thư mục thư viện: {media.root}")
                return self.reply({"ok": True})
            return self.reply({"error": "Không tìm thấy thao tác."}, 404)
        except MediaInUse as error:
            return self.reply({"error": str(error), "needs_confirm": True, "dependencies": error.dependencies}, 409)
        except MediaError as error:
            return self.reply({"error": str(error)}, 400)
        except (ValueError, TypeError):
            return self.reply({"error": "Dữ liệu không hợp lệ."}, 400)
        except OSError:
            return self.reply({"error": "Không ghi được file vào thư mục dữ liệu. Kiểm tra dung lượng ổ đĩa và quyền ghi."}, 500)

    def required_permission(self, method, path):
        return authz.required_permission(method, path)

    def license_blocked(self, method, path):
        """Trả về True (và đã trả lời 403) nếu phân quyền / bản quyền tập trung từ chối thao tác này (HIGH-05)."""
        try:
            authz.authorize(self.server.license, method, path, is_owner=self.is_owner())
        except PermissionError as error:
            self.reply({"error": str(error), "license": True}, 403)
            return True
        return False

    def license_action(self, path):
        """POST /api/license/*: kích hoạt key (máy khách) và sổ bản quyền (máy Super Admin)."""
        manager = self.server.license
        size = int(self.headers.get("Content-Length", "0"))
        if self.headers.get_content_type() != "application/json" or not 0 <= size <= 100_000:
            return self.reply({"error": "Yêu cầu phải là JSON."}, 400)
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise licensing.LicenseError("Dữ liệu không hợp lệ.")
            if path == "/api/license/activate":
                return self.reply({"ok": True, "status": manager.activate(body.get("key"))})
            if path == "/api/license/deactivate":
                manager.deactivate()
                return self.reply({"ok": True})
            if path == "/api/license/init-signing":
                if body.get("confirm") is not True:
                    raise licensing.LicenseError("Cần xác nhận.")
                return self.reply({"ok": True, "public_key": manager.init_signing_key()})
            if path == "/api/license/accounts":
                account, token = manager.save_account(body)
                return self.reply({"ok": True, "account": account, "key": token, "short": manager.share_code(account["id"], token)})
            if path == "/api/license/renew":
                account, token = manager.renew(str(body.get("id")), body.get("plan"), body.get("amount"))
                return self.reply({"ok": True, "account": account, "key": token, "short": manager.share_code(account["id"], token)})
            if path == "/api/license/lock":
                account, revocation = manager.set_locked(str(body.get("id")), body.get("locked") is True)
                return self.reply({"ok": True, "account": account, "revocation": revocation})
            if path == "/api/license/delete":
                if body.get("confirm") is not True:
                    raise licensing.LicenseError("Cần xác nhận.")
                return self.reply({"ok": True, "revocation": manager.delete_account(str(body.get("id")))})
            if path == "/api/license/rotate":
                account, token, short = manager.rotate_update_token(str(body.get("id")), body.get("rotate_short", True) is not False)
                return self.reply({"ok": True, "account": account, "key": token, "short": short})
            if path == "/api/license/publisher":
                return self.reply({"ok": True, "revocation": manager.set_publisher_token(body.get("token"))})
            if path == "/api/license/publish":
                return self.reply({"ok": True, "revocation": manager.publish()})
            if path == "/api/license/clients":
                return self.reply({"ok": True, **manager.clients()})
            if path == "/api/license/beacon":
                relay = str(body.get("relay") or "").strip() or None
                skill_role = body.get("skill_role") or None
                if body.get("background"):  # app Qt: chạy nền, xem tiến độ ở /api/license/beacon-status
                    return self.reply({"ok": True, "job": manager.start_beacon(relay, skill_role)})
                return self.reply({"ok": True, **manager.enable_beacon(relay, skill_role)})
            if path == "/api/license/beacon-status":
                manager.require_root()
                return self.reply({"ok": True, "job": manager.beacon_job()})
            if path == "/api/license/check":
                result = manager.check_revocations()
                return self.reply({"ok": True, "check": result, "status": manager.status()})
            return self.reply({"error": "Không tìm thấy thao tác."}, 404)
        except (licensing.LicenseError, ValueError, TypeError) as error:
            return self.reply({"error": str(error) if isinstance(error, licensing.LicenseError) else "Dữ liệu không hợp lệ."}, 400)

    def do_PATCH(self):
        if not self.allowed(True):
            return self.reply({"error": self.invalid_message()}, 403)
        if self.license_blocked("PATCH", urlsplit(self.path).path):
            return
        self.media_mutate("PATCH", urlsplit(self.path).path)

    def do_DELETE(self):
        if not self.allowed(True):
            return self.reply({"error": self.invalid_message()}, 403)
        if self.license_blocked("DELETE", urlsplit(self.path).path):
            return
        self.media_mutate("DELETE", urlsplit(self.path).path)

    def invalid_message(self):
        """Yêu cầu bị từ chối vì sai địa chỉ / sai khóa phiên (tool vừa khởi động lại, hoặc đang mở nhầm cổng của tool khác)."""
        return (f"Yêu cầu không hợp lệ. Mở tool tại địa chỉ {self.server.origin} "
                "(đóng các cửa sổ Reelix cũ, tải lại trang hoặc mở lại app).")

    def allowed(self, mutate=False):
        if self.headers.get("Host") != urlsplit(self.server.origin).netloc:
            return False
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            return False
        if mutate:
            if self.headers.get("Origin") != self.server.origin:
                return False
            if not hmac.compare_digest(self.headers.get("X-Runner-Key", ""), self.server.secret):
                return False
        return True

    def do_GET(self):
        if not self.allowed():
            return self.reply({"error": "Yêu cầu phải đến từ giao diện cục bộ."}, 403)
        path = urlsplit(self.path).path
        if path == "/api/muse-api":
            return self.reply(self.muse_api_status())
        if path == "/api/veo":
            status = self.server.veo.status()
            key, source = self.server.key_vault.credential("gemini")
            status["api_configured"] = bool(key)
            status["api_source"] = source if key else "missing"
            status["method"] = self.server.store.setting("veo_method", "chrome")
            return self.reply(status)
        veo_file = re.fullmatch(r"/api/veo/file/([a-f0-9]{32})", path)
        if veo_file:
            file = self.server.veo.output / (veo_file[1] + ".mp4")
            if not file.is_file():
                return self.reply({"error": "Chưa có video."}, 404)
            download = parse_qs(urlsplit(self.path).query).get("download") == ["1"]
            return self.send_file(file, "video/mp4", "attachment" if download else "inline", file.name)
        voice_file = re.fullmatch(r"/api/voice/(file|ref|export)/([a-f0-9]{12})", path)
        if voice_file:
            if not self.can("ai_voice"):
                return self.reply({"error": "Tài khoản này chưa được cấp quyền AI Voice."}, 403)
            from runner.voice import VoiceError
            try:
                if voice_file.group(1) == "export":
                    file = self.server.voice.export_group(voice_file.group(2))
                    return self.send_file(file, "application/zip", "attachment", file.name, cache_control="no-store")
                if voice_file.group(1) == "file":
                    file = self.server.voice.output_file(voice_file.group(2))
                else:
                    self.server.voice.profile(voice_file.group(2))
                    file = self.server.voice.profiles_dir / voice_file.group(2) / "ref.wav"
            except VoiceError as error:
                return self.reply({"error": str(error)}, 404)
            kind = "audio/mpeg" if file.suffix == ".mp3" else "audio/wav"
            download = parse_qs(urlsplit(self.path).query).get("download") == ["1"]
            return self.send_file(file, kind, "attachment" if download else "inline", file.name, cache_control="no-store")
        if path == "/api/state":
            data = self.server.store.snapshot()
            data["engine"] = self.server.engine.snapshot()
            data["muse_network"] = self.server.muse_video_network.snapshot()
            bi_snap = self.server.batch_images.snapshot()
            bi_stats = bi_snap.get("stats") or {}
            bi_compact = {
                "running": bool(bi_snap.get("running")),
                "active_wave": list(bi_snap.get("active_wave") or []),
                "stats": bi_stats,
                "counts": bi_stats,
                "last_error": str(bi_snap.get("last_error") or ""),
                "phase": str(bi_snap.get("phase") or ""),
                "queue_per_worker": bool(self.server.store.batch_images.settings().get("queue_per_worker")),
                "tabs": int(self.server.store.batch_images.settings().get("tabs") or 1), "provider": str(self.server.store.batch_images.settings().get("provider") or "flow"),
            }
            data["batch_images_summary"] = bi_compact
            data["batch_images"] = bi_compact
            data["startup_limit_check"] = self.server.store.setting("startup_limit_check", True) is not False
            data.update(self.muse_api_hint(data))
            data["ref_notices"] = [n for n in self.server.notices if n["kind"] == "reference_project" and not n["seen"]][-5:]
            data["muse_proxy"] = self.server.store.setting("muse_proxy", "")
            data["muse_proxy_active"] = getattr(self.server.engine, "muse_proxy_endpoint", "")
            data["muse_proxy_auth"] = bool(self.server.key_vault.muse_proxy())
            data["muse_proxy_pending"] = (self.server.store.setting("muse_proxy_revision", "") != getattr(self.server.engine, "muse_proxy_revision", "") or data["muse_proxy"] != data["muse_proxy_active"])
            from runner.proxy_profiles import mask as _mask_proxy_user
            _profiles = {p["id"]: p for p in (self.server.proxy_profiles.public().get("items") or [])}
            _acc_creds = self.server.key_vault.account_proxies()
            _shared_ep = data["muse_proxy"]
            for _acc in data.get("accounts") or []:
                _mode = (_acc.get("proxy_mode") or "default").strip()
                _pid = (_acc.get("proxy_profile_id") or "").strip()
                _ep = (_acc.get("proxy_endpoint") or "").strip()
                if _mode == "direct":
                    _acc.update(proxy_label="Trực tiếp", proxy_name="", proxy_auth=False, proxy_username="")
                elif _mode == "standby":
                    _acc.update(proxy_label="Chờ lượt", proxy_name="", proxy_auth=False, proxy_username="")
                elif _mode == "briefing":
                    _bp = _profiles.get(_pid) if _pid else None
                    _acc.update(proxy_label="Đang huấn luyện kịch bản" + (f" · {_bp['name']}" if _bp else ""),
                                proxy_name=(_bp or {}).get("name", ""), proxy_auth=bool((_bp or {}).get("auth")),
                                proxy_username=(_bp or {}).get("username") or "")
                elif _mode == "pool":
                    _pool_map = getattr(self.server.engine, "account_pool_proxy", None) or {}
                    _active_pid = _pool_map.get(_acc["id"]) or ""
                    _ap = _profiles.get(_active_pid) if _active_pid else None
                    if _ap:
                        _acc.update(proxy_label=f"Tự xoay · {_ap['name']}", proxy_name=_ap["name"],
                                    proxy_endpoint=_ap["endpoint"], proxy_auth=bool(_ap.get("auth")),
                                    proxy_username=_ap.get("username") or "")
                    else:
                        _acc.update(proxy_label="Tự xoay (Proxy Pool)", proxy_name="", proxy_auth=False, proxy_username="")
                elif _mode == "profile":
                    _p = _profiles.get(_pid)
                    if _p:
                        _suffix = " (hết hạn)" if _p.get("status") == "expired" else ""
                        _acc.update(proxy_label=f"{_p['name']}{_suffix}", proxy_name=_p["name"],
                                    proxy_endpoint=_p["endpoint"], proxy_auth=bool(_p.get("auth")),
                                    proxy_username=_p.get("username") or "")
                    else:
                        _acc.update(proxy_label="Proxy đã bị xóa", proxy_name="", proxy_auth=False, proxy_username="")
                elif _mode == "custom" and _ep:
                    _cred = _acc_creds.get(_acc["id"]) or {}
                    _user = _cred.get("username", "") if _cred.get("endpoint") == _ep else ""
                    _masked = _mask_proxy_user(_user)
                    _host = _ep.split("://", 1)[-1]
                    _acc.update(proxy_label=f"{_host}" + (f" ({_masked})" if _masked else ""),
                                proxy_name="", proxy_auth=bool(_user), proxy_username=_masked)
                else:
                    _acc.update(proxy_mode="default",
                                proxy_label=("Mặc định · " + _shared_ep.split("://", 1)[-1]) if _shared_ep else "Mặc định",
                                proxy_name="", proxy_auth=bool(data["muse_proxy_auth"] and _shared_ep), proxy_username="")
            data["key"] = self.server.secret
            data["app_version"] = APP_VERSION
            status = self.server.license.status()
            data["license"] = {k: status.get(k) for k in ("state", "message", "allowed", "enforced", "role", "name",
                                                           "expires", "days_left", "issuer", "issuer_mode",
                                                           "online_check", "checked_at", "check_error", "updated_at", "update_note",
                                                           "machine", "request_code")}
            update = self.server.updater.status()
            data["update"] = {k: update.get(k) for k in ("supported", "available", "latest", "phase", "progress", "error")}
            from runner.release_notes import whats_new_payload
            from runner.niche_guides import niche_guide_payload
            data["whats_new"] = whats_new_payload(self.server.store, APP_VERSION)
            data["niche_guide"] = niche_guide_payload(self.server.store)
            data["theme"] = self.server.store.setting("theme", "dark")
            data["video_review"] = self.server.store.video_review.settings()
            data["support"] = self.server.store.support_bar()
            data["community"] = self.server.store.community()
            shared = self.server.shared
            data["shared_account"] = {"enabled": shared.enabled, "profile": str(shared.dir), "login_open": shared.login_open(),
                                      "profile_used": (shared.dir / "Local State").exists()}
            data["content"] = {"version": content.VERSION,
                               "support": self.server.support.status(),
                               "api": self.server.api_public("gemini"),
                               "plugin": self.server.plugin_public(),
                               "chatgpt_api": self.server.api_public("chatgpt"),
                               "web": dict(self.server.gemini_web.snapshot(),
                                           email=self.server.store.setting("gemini_web_email") or "",
                                           model=self.server.store.setting("gemini_web_model") or ""),
                               "chatgpt": dict(self.server.chatgpt_web.snapshot(),
                                               model=self.server.store.setting("chatgpt_web_model", "Thinking")),
                               "review": {"rules": self.server.store.setting("review_rules") or content.DEFAULT_REVIEW_RULES,
                                          "lock": self.server.store.setting("review_lock") or content.DEFAULT_LOCK,
                                          "camera_custom": self.server.store.setting("camera_custom") or "",
                                          "camera_count": camera_count(self.server.store.setting("camera_custom") or "")}}
            return self.reply(data)
        job_match = re.fullmatch(r"/api/job/([a-f0-9]{32})", path)
        if job_match:
            try:
                job = self.server.store.job_detail(job_match.group(1))
                project = (parse_qs(urlsplit(self.path).query).get("project") or [None])[0]
                job["characters"] = self.server.store.characters.job_characters(job["id"], project)
                return self.reply(job)
            except ValueError as error:
                return self.reply({"error": str(error)}, 404)
        if path == "/api/logs":
            return self.reply(self.server.log_report())
        if path == "/api/license":
            manager = self.server.license
            data = {"status": manager.status(), "roles": licensing.ROLE_NAMES, "permissions": licensing.PERMISSION_NAMES,
                    "skill_roles": list(licensing.SKILL_ROLE_PERMISSIONS),
                    "defaults": licensing.ROLE_DEFAULTS, "plans": licensing.PLAN_NAMES, "prices": licensing.PLAN_PRICES}
            if manager.issuer_context():
                data["dashboard"] = manager.dashboard()
            return self.reply(data)
        if path in ("/api/proxies", "/api/proxy/profiles"):
            engine = self.server.engine
            return self.reply(self.server.proxy_profiles.public(getattr(engine, "muse_proxy_endpoint", ""),
                                                                getattr(engine, "muse_proxy_revision", "")))
        if path == "/api/library":
            return self.reply({"images": self.server.store.library_images()})
        if path.startswith("/api/media") and self.media_get(path):
            return
        if path == "/api/muse-training":
            return self.reply(self.server.store.training.overview())
        if path == "/api/settings/language":
            st = self.server.store
            return self.reply({
                "ui_language": st.setting("ui_language") or "vi_VN",
                "lang_chat": st.setting("lang_chat") or "vi",
                "lang_script": st.setting("lang_script") or "vi",
                "lang_voice": st.setting("lang_voice") or "vi",
                "lang_image_prompt": st.setting("lang_image_prompt") or "en",
                "lang_video_prompt": st.setting("lang_video_prompt") or "en",
            })
        if path == "/api/style-remake/defaults":
            from runner import claude_bridge
            hana_folder = str(self.server.store.setting("claude_folder") or claude_bridge.default_folder())
            hana_out = str(Path(hana_folder) / "output")
            studio_out = str(self.server.store.setting("output_folder") or "")
            default_root = r"D:\Edit" if (sys.platform == "win32" and Path("D:/").exists()) else str(Path.home() / "HanaEdit")
            work_root = str(self.server.store.setting("style_remake_root") or default_root)
            return self.reply({
                "work_root": work_root,
                "hana_output": hana_out,
                "studio_output": studio_out,
            })
        if path == "/api/autopilot/status":
            from runner import agent_cli
            cli_st = agent_cli.status(check_login=False)
            accounts = self.server.store.snapshot().get("accounts") or []
            ready_n = sum(1 for a in accounts if a.get("state") == "ready" or (a.get("state") == "new" and a.get("health") == "LIVE"))
            proxies = self.server.proxy_profiles.public().get("items") or []
            return self.reply({
                "engines": cli_st.get("engines") or {},
                "ready_accounts": ready_n,
                "total_accounts": len(accounts),
                "proxy_count": len(proxies),
            })
        if path == "/api/home/overview":
            return self.reply(self.home_overview())
        if path == "/api/history":
            qs = parse_qs(urlsplit(self.path).query)
            kind = str((qs.get("kind") or ["all"])[0])
            q = str((qs.get("q") or [""])[0])
            return self.reply(self.unified_history(kind=kind, query=q))
        if path == "/api/image-studio/capabilities":
            from runner.image_assistant import CAMERA_ANGLES, COMPOSITIONS, LENS_STYLES, LIGHTING_STYLES, PROMPT_MODES, provider_capabilities
            return self.reply({
                "providers": provider_capabilities(self.server.store, self.server.key_vault),
                "prompt_modes": list(PROMPT_MODES),
                "camera_angles": list(CAMERA_ANGLES),
                "lighting_styles": list(LIGHTING_STYLES),
                "compositions": list(COMPOSITIONS),
                "lens_styles": list(LENS_STYLES),
            })
        if path == "/api/automation/status":
            auto = self.server.automation
            return self.reply({
                "health": auto.provider_health_matrix(),
                "queue": auto.queue_summary(),
                "diagnostics": auto.diagnostics.summary(limit=30),
            })
        if path == "/api/automation/models":
            qs = parse_qs(urlsplit(self.path).query)
            prov = str((qs.get("provider") or ["muse"])[0])
            return self.reply(self.server.automation.model_discovery.discover(prov))
        if path == "/api/automation/jobs":
            qs = parse_qs(urlsplit(self.path).query)
            st = str((qs.get("state") or [""])[0])
            kind = str((qs.get("kind") or [""])[0])
            prov = str((qs.get("provider") or [""])[0])
            limit = int((qs.get("limit") or ["100"])[0] or 100)
            return self.reply({"jobs": self.server.automation.list_jobs(state=st, kind=kind, provider=prov, limit=limit)})
        auto_job_m = re.fullmatch(r"/api/automation/job/(aj_[a-f0-9]{8,24})", path)
        if auto_job_m:
            jid = auto_job_m.group(1)
            job = self.server.automation.get_job(jid)
            if not job:
                return self.reply({"error": f"Không tìm thấy job: {jid}"}, 404)
            return self.reply({"job": job, "events": self.server.automation.state_machine.events(jid)})
        if path == "/api/automation/selectors":
            qs = parse_qs(urlsplit(self.path).query)
            prov = str((qs.get("provider") or [""])[0])
            return self.reply({"selectors": self.server.automation.selectors.health_report(prov)})
        if path == "/api/automation/diagnostics":
            return self.reply(self.server.automation.diagnostics.summary(limit=80))
        if path == "/api/mcp/tools":
            return self.reply({"tools": self.server.mcp_tools.tool_definitions()})
        if path == "/api/memory/search":
            qs = parse_qs(urlsplit(self.path).query)
            q = str((qs.get("q") or [""])[0])
            scope = str((qs.get("scope") or [""])[0])
            limit = int((qs.get("limit") or ["8"])[0] or 8)
            return self.reply({"results": self.server.memory.search(q, scope=scope, limit=limit), "stats": self.server.memory.stats()})
        if path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            cond = getattr(self.server, "_event_cond", None)
            last_seq = getattr(self.server, "_event_seq", 0)
            try:
                self.wfile.write(f"event: connected\ndata: {json.dumps({'seq': last_seq})}\n\n".encode("utf-8"))
                self.wfile.flush()
                while not self.server._stop.is_set():
                    if cond is None:
                        break
                    with cond:
                        if getattr(self.server, "_event_seq", 0) == last_seq:
                            cond.wait(timeout=15.0)
                        cur_seq = getattr(self.server, "_event_seq", 0)
                        payload = dict(getattr(self.server, "_last_event", {"topic": "state", "seq": cur_seq}))
                    if self.server._stop.is_set():
                        break
                    if cur_seq != last_seq:
                        last_seq = cur_seq
                        ev_topic = payload.get("topic") or "state"
                        self.wfile.write(f"event: {ev_topic}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8"))
                    else:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            return
        if path.startswith("/api/references/") and not self.can("reference_studio"):
            return self.reply({"error": self.REFERENCE_DENIED}, 403)
        if path == "/api/references/projects":
            store = self.server.store
            if "scan=1" in (urlsplit(self.path).query or ""):
                self.server.output_scan_at = -999.0  # bấm «Làm mới»: quét output ngay
            self.import_output_projects()  # kết quả trong output/ chưa có dự án ảnh: tự nạp (không tạo ảnh, không tốn lượt)
            with store.connect() as db:
                accounts = [dict(r) for r in db.execute(
                    "SELECT id,email,enabled,state,video_blocked FROM accounts ORDER BY rowid")]
                chosen = store.references.chosen_accounts(db)
            return self.reply({"projects": store.characters.projects(), "auto": store.setting("reference_auto", True) is not False,
                               "accounts": accounts, "chosen_accounts": chosen,
                               "options": store.setting("reference_options", {}), "threads": store.setting("reference_threads", 1),
                               "queue": store.references.queue(), **self.reference_engine_info()})
        reference_match = re.fullmatch(r"/api/references/project/([a-f0-9]{32})", path)
        if reference_match:
            try:
                return self.reply(self.server.store.references.overview(reference_match.group(1)))
            except ValueError as error:
                return self.reply({"error": str(error)}, 404)
        library_image = re.fullmatch(r"/api/library/image/([a-f0-9]{32})", path)
        if library_image:
            image = self.server.store.image_file(library_image.group(1))
            if not image:
                return self.reply({"error": "Không tìm thấy ảnh trong thư viện."}, 404)
            file, content_type = image
            body = file.read_bytes()
            self.headers_out(200, content_type, len(body), "private, max-age=60")
            self.end_headers()
            self.wfile.write(body)
            return
        poster_match = re.fullmatch(r"/api/(video|veo/file)/([a-f0-9]{32})/poster", path)
        if poster_match:
            # Ảnh bìa (khung hình thật) cho thẻ video ở Studio thay cho hình minh họa
            kind, item_id = poster_match.groups()
            if kind == "video":
                with self.server.store.connect() as db:
                    job = db.execute("SELECT output FROM jobs WHERE id=? AND status='done'", (item_id,)).fetchone()
                source = Path(job["output"]) if job and job["output"] else None
            else:
                source = self.server.veo.output / (item_id + ".mp4")
            return self.send_poster(source)
        if path in ("/api/batch-images/state", "/api/batch-images"):
            try:
                store = self.server.store
                snap = self.server.batch_images.snapshot()
                return self.reply({
                    "ok": True,
                    **(snap if isinstance(snap, dict) else {}),
                    "settings": self._batch_image_settings_view(store.batch_images.settings()),
                    "jobs": store.batch_images.list_jobs(),
                    "stats": store.batch_images.stats(),
                    "accounts": store.snapshot()["accounts"],
                })
            except (ValueError, OSError, RuntimeError) as error:
                return self.reply({"error": str(error)}, 400)
        batch_image_file = re.fullmatch(r"/api/batch-images/file/([a-f0-9]{8,64})", path)
        if batch_image_file:
            return self.batch_image_file_get(batch_image_file.group(1))
        if re.fullmatch(r"/api/(video|media)/[a-f0-9]{32}", path):
            job_id = path.rsplit("/", 1)[1]
            with self.server.store.connect() as db:
                job = db.execute("SELECT output FROM jobs WHERE id=? AND status='done'", (job_id,)).fetchone()
            if not job or not job["output"] or not Path(job["output"]).is_file():
                return self.reply({"error": "File video không còn trong thư mục đã lưu."}, 404)
            disposition = "attachment" if path.startswith("/api/video/") else "inline"
            return self.send_file(Path(job["output"]), "video/mp4", disposition, f"{job_id[:12]}.mp4", cache_control="no-store")
        return self.reply({"error": "Không tìm thấy."}, 404)

    def pick_videos(self):
        """Hộp chọn NHIỀU video một lần. Trả về danh sách đường dẫn (rỗng nếu bấm Hủy)."""
        return [line.strip() for line in self.pick_video(multi=True).splitlines() if line.strip()][:100]

    def pick_video(self, multi=False):
        """Hộp chọn video gốc của Windows (tiến trình riêng vì Tk cần luồng chính). Trả về đường dẫn hoặc ''."""
        if not self.server.folder_lock.acquire(blocking=False):
            raise ValueError("Hộp chọn file đang mở.")
        try:
            if frozen():
                answer = DATA / ".video-choice.txt"
                answer.unlink(missing_ok=True)
                result = subprocess.run([sys.executable, "--pick-video", str(answer)] + (["--multi"] if multi else []), timeout=300)
                chosen = answer.read_text(encoding="utf-8").strip() if answer.is_file() else ""
                answer.unlink(missing_ok=True)
            else:
                result = subprocess.run([sys.executable, str(ROOT / "folder_picker.py"), "--video"] + (["--multi"] if multi else []),
                                        capture_output=True, timeout=300, encoding="utf-8")
                chosen = (result.stdout or "").strip()
            if result.returncode:
                raise ValueError("Không mở được hộp chọn file. Chạy tool trên Windows có giao diện màn hình.")
            return chosen
        finally:
            self.server.folder_lock.release()

    def is_owner(self):
        """Chỉ máy Super Admin (giữ khóa ký gốc) mới dùng nhiều workflow / sửa kỹ năng."""
        context = self.server.license.issuer_context()
        return bool(context) and context["mode"] == "root"

    def training_action(self, action, body):
        """Huấn luyện Muse: start (gửi một tin nhắn cho mọi / các tài khoản đã chọn), retry (lượt lỗi chưa gửi), cancel."""
        training = self.server.store.training
        try:
            if action == "start":
                ids = body.get("account_ids")
                result = training.start(body.get("text"), ids if ids is not None else None)
            elif action == "retry":
                training.retry(str(body.get("run_id") or ""))
                result = {"ok": True}
            elif action == "cancel":
                result = {"cancelled": training.cancel()}
            else:
                return self.reply({"error": "Không có thao tác này."}, 404)
        except ValueError as error:
            return self.reply({"error": str(error)}, 400)
        self.server.engine.changed.set()
        return self.reply({**result, **training.overview()})

    REFERENCE_DENIED = "Tài khoản chưa được cấp chức năng Reference Studio (tạo ảnh). Liên hệ Super Admin để được bật."

    def can(self, feature):
        """Chức năng riêng (AI Voice, Thoại phim): máy Super Admin, hoặc tài khoản được tick quyền đó trong bản quyền."""
        return self.is_owner() or self.server.license.allows(feature)

    def dismiss_output_projects(self, project_ids):
        store = self.server.store
        dismissed = store.setting("reference_dismissed", {})
        dismissed = dismissed if isinstance(dismissed, dict) else {}
        with store.connect() as db:
            for pid in project_ids:
                row = db.execute("SELECT folder_key FROM projects WHERE id=?", (pid,)).fetchone()
                if row and row["folder_key"]:
                    dismissed[row["folder_key"]] = int(time.time())
        store.save_setting("reference_dismissed", dict(sorted(dismissed.items(), key=lambda kv: kv[1])[-500:]))

    def muse_api_hint(self, data):
        """Hàng đợi Studio: đang chạy bằng Muse API thì không báo lỗi tài khoản Muse; báo đúng lý do API chưa gửi."""
        from runner import muse_api
        store, engine = self.server.store, self.server.engine
        method = "api" if store.setting("muse_method", "browser") == "api" else "browser"
        name = muse_api.provider_name(store)
        has_key = bool(muse_api.credential_for(store, self.server.key_vault)[0])
        waiting = int((data.get("totals") or {}).get("waiting") or 0)
        if method != "api":
            hint = data.get("assign_hint") or ""
            if hint and has_key:
                hint += " Hoặc dùng Muse API (đã có khóa): Cài đặt › Muse API → chọn «Chạy bằng Muse API»."
            return {"muse_method": method, "assign_hint": hint, "api_provider_name": name, **self._api_choices(store)}

        if not has_key:
            hint = f"Đang chọn chạy bằng {name} nhưng chưa có khóa. Vào Cài đặt › Video & ảnh bằng API dán khóa."
        else:
            note = str(getattr(engine, "api_note", "") or "")
            paused = time.monotonic() < float(getattr(engine, "api_pause", 0) or 0)
            snap = data.get("engine") or {}
            if paused and note:
                hint = f"{name} tạm dừng gửi: {note}"
            elif waiting and not snap.get("enabled"):
                hint = f"Đang chạy bằng {name} (không dùng tài khoản Muse). Bấm «Chạy» để bắt đầu gửi prompt."
            else:
                hint = ""
        return {"muse_method": "api", "assign_hint": hint, "api_provider_name": name,
                "api_threads": store.setting("muse_api_threads", 2), **self._api_choices(store)}

    def _api_choices(self, store):
        from runner import muse_api
        return {"api_choice": muse_api.choice_of(store),
                "api_choices": [{"id": i, "label": label} for i, label in muse_api.CHOICES]}

    def muse_api_status(self):
        from runner import grok_api, kvapi, muse_api, sangtao_api
        store = self.server.store
        key, source = muse_api.credential_for(store, self.server.key_vault)
        threads = store.setting("muse_api_threads", 2)
        return {"configured": bool(key), "source": source if key else "missing",
                "method": "api" if store.setting("muse_method", "browser") == "api" else "browser",
                "threads": threads if isinstance(threads, int) and 1 <= threads <= 8 else 2,
                "video_model": muse_api.VIDEO_MODEL, "image_model": muse_api.IMAGE_MODEL,
                "provider": muse_api.provider_for(store.setting("muse_api_provider", "kvapi")),
                "provider_name": muse_api.provider_name(store),
                "choice": muse_api.choice_of(store),
                "sangtao_video_model": store.setting("sangtao_video_model", "grok-imagine-video-1.5"),
                "providers": [{"id": p, "name": muse_api.PROVIDER_NAMES[p]} for p in muse_api.PROVIDERS],
                "model": kvapi.model_for(store.setting("muse_api_model", "muse-2")), "models": list(kvapi.MODELS),
                "base": kvapi.clean_base(store.setting("muse_api_base", "")), "default_base": kvapi.BASE_URL,
                "grok_model": grok_api.model_for(store.setting("grok_api_model", "")),
                "grok_models": [{"id": m, "price": grok_api.PRICES[m]} for m in grok_api.VIDEO_MODELS],
                "grok_resolution": grok_api.resolution_for(store.setting("grok_api_resolution", "720p")),
                "grok_resolutions": list(grok_api.RESOLUTIONS), "grok_image_price": grok_api.IMAGE_PRICE,
                "sangtao_resolution": sangtao_api.resolution_for(store.setting("sangtao_resolution", "720p")),
                "sangtao_use_pass": bool(store.setting("sangtao_use_pass", False)),
                "sangtao_image_model": sangtao_api.image_model_for(store.setting("sangtao_image_model", "")),
                "sangtao_image_models": list(sangtao_api.IMAGE_MODELS),
                "checked": store.setting("muse_api_checked", {})}

    def muse_api_settings(self, body):
        """Lưu / xóa / kiểm tra khóa Muse API, chọn cách chạy (trình duyệt hay API) và số video gửi cùng lúc.
        Khóa chỉ ghi vào KeyVault (mã hóa), không bao giờ trả lại giao diện."""
        from runner import muse_api
        store, vault = self.server.store, self.server.key_vault
        from runner import grok_api, kvapi, sangtao_api
        key = body.get("key", "")
        if not isinstance(key, str) or (key and not muse_api.key_ok(key.strip())):
            raise ValueError("Khóa API không hợp lệ (dán đúng khóa nhà cung cấp đưa, không có khoảng trắng).")
        choice = body.get("choice")
        if choice is not None and not muse_api.apply_choice(store, str(choice)):
            raise ValueError("Nguồn API không hợp lệ.")
        provider = body.get("provider")
        if provider is not None:
            if provider not in muse_api.PROVIDERS:
                raise ValueError("Chọn nhà cung cấp KVAPI, Grok API, SangTaoAI hoặc Meta Model API.")
            if provider != muse_api.provider_for(store.setting("muse_api_provider", "kvapi")):
                store.save_setting("muse_api_checked", {})
            store.save_setting("muse_api_provider", provider)
        model = body.get("model")
        if model is not None:
            if model not in kvapi.MODELS:
                raise ValueError("Model KVAPI là muse-1 hoặc muse-2.")
            store.save_setting("muse_api_model", model)
        grok_model = body.get("grok_model")
        if grok_model is not None:
            if grok_model not in grok_api.VIDEO_MODELS:
                raise ValueError("Mô hình Grok không hợp lệ.")
            store.save_setting("grok_api_model", grok_model)
        grok_resolution = body.get("grok_resolution")
        if grok_resolution is not None:
            if grok_resolution not in grok_api.RESOLUTIONS:
                raise ValueError("Độ phân giải Grok là 480p, 720p hoặc 1080p.")
            store.save_setting("grok_api_resolution", grok_resolution)
        if body.get("sangtao_resolution") is not None:
            if body["sangtao_resolution"] not in sangtao_api.RESOLUTIONS:
                raise ValueError("Độ phân giải SangTaoAI là 480p, 720p hoặc 1080p.")
            store.save_setting("sangtao_resolution", body["sangtao_resolution"])
        if body.get("sangtao_image_model") is not None:
            if body["sangtao_image_model"] not in sangtao_api.IMAGE_MODELS:
                raise ValueError("Model ảnh SangTaoAI không hợp lệ.")
            store.save_setting("sangtao_image_model", body["sangtao_image_model"])
        if body.get("sangtao_use_pass") is not None:
            store.save_setting("sangtao_use_pass", bool(body["sangtao_use_pass"]))
        base = body.get("base")
        if base is not None:
            base = str(base).strip().rstrip("/")
            if base and not kvapi.base_ok(base):
                raise ValueError("Địa chỉ API phải dạng https://tên-miền (không có đường dẫn).")
            store.save_setting("muse_api_base", base if base != kvapi.BASE_URL else "")
        key = key.strip()
        if body.get("remove") is True:
            vault.save_private_record(muse_api.record_for(store.setting("muse_api_provider", "kvapi")), None)
            store.save_setting("muse_api_checked", {})
            if store.setting("muse_method", "browser") == "api":
                store.save_setting("muse_method", "browser")  # hết khóa thì quay về chạy bằng tài khoản Muse
        elif key:
            vault.save_private_record(muse_api.record_for(store.setting("muse_api_provider", "kvapi")),
                                      {"key": key, "saved": int(time.time())})
            store.save_setting("muse_api_checked", {})
        method = body.get("method")
        if method is not None:
            if method not in ("browser", "api"):
                raise ValueError("Chọn chạy bằng tài khoản Muse hoặc chạy bằng API.")
            if method == "api" and not muse_api.credential_for(store, vault)[0]:
                raise ValueError(f"Lưu khóa {muse_api.provider_name(store)} trước khi chọn chạy bằng API.")
            store.save_setting("muse_method", method)
        threads = body.get("threads")
        if threads is not None:
            if type(threads) is not int or not 1 <= threads <= 8:
                raise ValueError("Số video gửi cùng lúc từ 1 đến 8.")
            store.save_setting("muse_api_threads", threads)
        if body.get("test") is True:
            current = muse_api.credential_for(store, vault)[0]
            if not current:
                raise ValueError(f"Chưa có khóa {muse_api.provider_name(store)} để kiểm tra.")
            try:
                result = muse_api.client_from(store).check_key(current)
            except muse_api.MuseAPIError as error:
                store.save_setting("muse_api_checked", {"ok": False, "at": int(time.time()), "error": str(error)[:300]})
                raise ValueError(str(error)) from None
            store.save_setting("muse_api_checked", {"ok": True, "at": int(time.time()), "video": result["video"],
                                                    "image": result["image"], "balance": result.get("balance") or {}})
        self.server.engine.changed.set()
        return self.muse_api_status()

    def import_output_projects(self, limit=40):
        return self.server.scan_output_projects(limit)

    def can_workflow(self, slug):
        return (slug in ("wildlife", "kich-ban") or self.is_owner() or (slug == "thoai-phim" and self.can("narration"))
                or (slug == "universal" and self.can("universal")))

    def features(self):
        owner = self.is_owner()
        return {"owner": owner, "ai_voice": owner or self.server.license.allows("ai_voice"),
                "narration": owner or self.server.license.allows("narration"),
                "universal": owner or self.server.license.allows("universal"),
                "reference_studio": owner or self.server.license.allows("reference_studio")}

    def skill_role(self):
        """Vai trò AI Skill Center của máy này (suy từ bản quyền; máy Super Admin = super_admin)."""
        from runner.skillcenter.security import role_for
        try:
            status = self.server.license.status()
        except Exception:
            status = {}
        return role_for(self.is_owner(), status)

    def skill_grants(self):
        """Thao tác Skill Center Super Admin cấp riêng cho tài khoản của máy này trong key (vd. cài / đăng nhập engine)."""
        from runner.skillcenter.security import grants_for
        try:
            status = self.server.license.status()
        except Exception:
            status = {}
        return grants_for(self.is_owner(), status)

    def skill_action(self, path, body):
        """POST /api/skills/<thao tác>: AI Skill Center. Quyền kiểm ở SkillCenter.handle (phía backend)."""
        action = path[len("/api/skills/"):]
        from runner.skillcenter.center import NEEDS
        if (not self.is_owner() and self.server.license.enforced()
                and NEEDS.get(action) not in (None, "view")):
            st = self.server.license.status()
            if st.get("state") not in ("active", "expiring", "owner", "not_enforced"):
                return self.reply({"error": st.get("message") or "Cần bản quyền đang hiệu lực để thực hiện thao tác này.", "license": True}, 403)
        try:
            return self.reply(self.server.skills.handle(action, body, self.skill_role(), self.skill_grants()))
        except PermissionError as error:
            return self.reply({"error": str(error)}, 403)
        except LookupError as error:
            return self.reply({"error": str(error)}, 404)
        except (ValueError, OSError) as error:
            from runner.skillcenter.security import redact
            return self.reply({"error": redact(str(error))[:800]}, 400)

    def home_overview(self):
        """GET /api/home/overview: Tổng quan thời gian thực cho Trang chủ Content Studio."""
        st = self.server.store
        images = len(st.library_images() or [])
        with st.connect() as db:
            scripts = db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            scenes = db.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]
            videos_done = db.execute("SELECT COUNT(*) FROM jobs WHERE status='done'").fetchone()[0]
            videos_active = db.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running','waiting')").fetchone()[0]
            accounts_on = db.execute("SELECT COUNT(*) FROM accounts WHERE enabled=1").fetchone()[0]
            recent_scripts = [
                {
                    "project_id": r["id"],
                    "name": r["name"],
                    "preset_id": "workflow",
                    "status": "ready",
                    "updated": r["updated"],
                }
                for r in db.execute(
                    "SELECT id, name, updated FROM projects ORDER BY updated DESC LIMIT 5"
                ).fetchall()
            ]
            recent_jobs = [
                {**dict(r), "engine": "video"} for r in db.execute(
                    "SELECT id, prompt, status, phase, output, updated FROM jobs ORDER BY updated DESC LIMIT 6"
                ).fetchall()
            ]
        return {
            "stats": {
                "scripts": int(scripts),
                "scenes": int(scenes),
                "images": int(images),
                "videos_done": int(videos_done),
                "videos_active": int(videos_active),
                "accounts": int(accounts_on),
            },
            "recent_scripts": recent_scripts,
            "recent_jobs": recent_jobs,
        }

    def unified_history(self, kind="all", query=""):
        """GET /api/history: Lịch sử tổng hợp Kịch bản, Hình ảnh và Video AI."""
        st = self.server.store
        q = (query or "").strip().lower()
        items = []
        if kind in ("all", "images"):
            for img in (st.library_images() or [])[:150]:
                p = str(img.get("path") or "")
                title = str(img.get("name") or (Path(p).name if p else img.get("token", "")))
                entry = {
                    "kind": "image",
                    "id": str(img.get("token") or img.get("id") or ""),
                    "title": title,
                    "subtitle": "Image Library",
                    "status": "done",
                    "prompt": title,
                    "path": p,
                    "updated": float(img.get("created") or img.get("mtime") or 0),
                }
                if not q or q in entry["title"].lower() or q in entry["path"].lower():
                    items.append(entry)
        with st.connect() as db:
            if kind in ("all", "scripts"):
                for r in db.execute("SELECT id, name, updated FROM projects ORDER BY updated DESC LIMIT 100"):
                    entry = {
                        "kind": "script",
                        "id": r["id"],
                        "title": r["name"],
                        "subtitle": "Workflow CLI",
                        "status": "ready",
                        "prompt": r["name"],
                        "path": "",
                        "updated": float(r["updated"] or 0),
                    }
                    if not q or q in entry["title"].lower() or q in entry["subtitle"].lower():
                        items.append(entry)
            if kind in ("all", "videos"):
                for r in db.execute("SELECT id, prompt, status, phase, output, updated FROM jobs ORDER BY updated DESC LIMIT 150"):
                    entry = {
                        "kind": "video",
                        "id": str(r["id"]),
                        "title": (r["prompt"] or "")[:90],
                        "subtitle": str(r["phase"] or "AI Video"),
                        "status": r["status"],
                        "prompt": r["prompt"] or "",
                        "path": r["output"] or "",
                        "updated": float(r["updated"] or 0),
                    }
                    if not q or q in entry["title"].lower() or q in entry["subtitle"].lower() or q in entry["status"].lower():
                        items.append(entry)
        items.sort(key=lambda x: x["updated"], reverse=True)
        return {"items": items[:200], "total": len(items)}

    def image_studio_action(self, action, body):
        """POST /api/image-studio/<action>: Image Generation Studio Prompt Assistant & Queue bridge."""
        body = body if isinstance(body, dict) else {}
        try:
            if action == "optimize-prompt":
                return self.reply(self.server.image_assistant.optimize(
                    str(body.get("prompt") or ""),
                    mode=str(body.get("mode") or "enhance_details"),
                    model=str(body.get("model") or "muse"),
                    aspect_ratio=str(body.get("aspect_ratio") or "16:9"),
                    camera=str(body.get("camera") or ""),
                    lighting=str(body.get("lighting") or ""),
                    composition=str(body.get("composition") or ""),
                    lens=str(body.get("lens") or ""),
                    target_language=str(body.get("language") or "en"),
                    character_context=str(body.get("character_context") or ""),
                ))
            if action == "generate":
                from runner.schemas import ImageGeneratePayload, parse_payload

                norm_body = dict(body)
                if not norm_body.get("aspect_ratio") and norm_body.get("ratio"):
                    norm_body["aspect_ratio"] = norm_body["ratio"]
                parsed = parse_payload(ImageGeneratePayload, norm_body)
                prompt = parsed.prompt
                ratio = parsed.aspect_ratio
                raw_prov = (parsed.provider or parsed.engine or "google_flow").strip().lower()
                if raw_prov in ("api", "google_veo_api", "google_api", "gemini"):
                    prov_id = "google_veo_api"
                    auto_engine = "official_api"
                elif raw_prov in ("veo", "flow", "google_flow"):
                    prov_id = "google_flow"
                    auto_engine = "auto"
                else:
                    prov_id = "muse"
                    auto_engine = "auto"
                refs = list(parsed.references)
                ref_token = parsed.reference_token
                if ref_token and not refs:
                    info = self.server.store.image_file(ref_token)
                    refs = [str(info[0])] if info else [ref_token]
                res = self.server.automation.enqueue_job(
                    prompt=prompt,
                    kind="image",
                    provider=prov_id,
                    model=parsed.model,
                    engine=auto_engine,
                    references=refs,
                    settings={"aspect_ratio": ratio},
                )
                if not res.get("ok"):
                    return self.reply({"ok": False, "error": res.get("error") or "Không đưa được tác vụ tạo ảnh vào hàng đợi."}, 400)
                self.server.publish_event("automation", {"action": "enqueue_image", "job_id": res.get("job_id")})
                return self.reply(dict(res, provider=prov_id, aspect_ratio=ratio))
            if action == "send-to-video":
                from runner.schemas import SendToVideoPayload, parse_payload

                norm_body = dict(body)
                if not norm_body.get("aspect_ratio") and norm_body.get("ratio"):
                    norm_body["aspect_ratio"] = norm_body["ratio"]
                parsed = parse_payload(SendToVideoPayload, norm_body)
                prompt = parsed.prompt
                ref_token = parsed.reference_token
                ratio = parsed.aspect_ratio
                eng = parsed.engine
                import uuid as _uuid
                batch_id = "img-" + _uuid.uuid4().hex[:20]
                if eng == "veo":
                    veo_aspect = "9:16" if ratio == "9:16" else "16:9"
                    veo_provider = "api" if str(parsed.provider or "").strip().lower() == "api" else "chrome"
                    raw_veo_model = parsed.model
                    veo_model = raw_veo_model if raw_veo_model in ("Veo 3.1 - Fast", "Veo 3.1 - Quality", "Veo 3.1 - Lite") else "Veo 3.1 - Fast"
                    veo_res = self.server.veo.enqueue(
                        prompt,
                        veo_model,
                        veo_aspect,
                        veo_provider,
                        prompts=[prompt],
                        expected_count=1,
                        batch=batch_id,
                    )
                    self.server.publish_event("veo", {"action": "enqueue", "batch": batch_id})
                    return self.reply({"ok": True, "engine": "veo", "batch": batch_id, "aspect_ratio": veo_aspect, **veo_res})
                dur = parsed.duration
                added = self.server.store.enqueue(
                    [prompt],
                    1,
                    batch_id,
                    images=[[ref_token]] if ref_token else [[]],
                    mode="image" if ref_token else "text",
                    options={"aspect": ratio, "duration": dur},
                )
                self.server.publish_event("jobs", {"action": "enqueue", "batch": batch_id})
                return self.reply({"ok": True, "engine": "muse", "aspect_ratio": ratio, "jobs": added})
            return self.reply({"error": f"Không có thao tác image-studio: {action}"}, 404)
        except (ValueError, OSError, RuntimeError) as error:
            return self.reply({"error": str(error)[:800]}, 400)

    @staticmethod
    def _batch_image_settings_view(settings):
        """Bổ sung bí danh output_folder ↔ save_dir để UI Qt và API dùng nhất quán."""
        data = dict(settings) if isinstance(settings, dict) else {}
        if data.get("save_dir") and not data.get("output_folder"):
            data["output_folder"] = data["save_dir"]
        elif data.get("output_folder") and not data.get("save_dir"):
            data["save_dir"] = data["output_folder"]
        return data

    def batch_image_file_get(self, job_id):
        """GET /api/batch-images/file/<job_id>: trả file ảnh hợp lệ trong thư mục output/Anh."""
        bi_store = self.server.store.batch_images
        job = bi_store.get_job(job_id) if hasattr(bi_store, "get_job") else next(
            (item for item in bi_store.list_jobs() if item.get("id") == job_id), None
        )
        if not job:
            return self.reply({"error": "Không tìm thấy tác vụ ảnh."}, 404)
        raw_path = str(job.get("file_path") or "").strip()
        if not raw_path:
            return self.reply({"error": "Ảnh chưa được tải về máy."}, 404)
        try:
            file = Path(raw_path).resolve(strict=True)
        except OSError:
            return self.reply({"error": "File ảnh không còn trong thư mục đã lưu."}, 404)
        if not file.is_file():
            return self.reply({"error": "File ảnh không còn trong thư mục đã lưu."}, 404)
        settings = bi_store.settings() if hasattr(bi_store, "settings") else {}
        candidate_bases = (
            job.get("save_dir"),
            (settings or {}).get("save_dir"),
            self.server.store.setting("output_folder"),
            self.server.data_dir / "output",
        )
        allowed_roots = []
        for raw_base in candidate_bases:
            base_str = str(raw_base or "").strip()
            if not base_str:
                continue
            base_path = Path(base_str)
            anh_path = base_path if base_path.name.lower() == "anh" else (base_path / "Anh")
            try:
                allowed_roots.append(anh_path.resolve())
            except OSError:
                continue
        if not any(file.is_relative_to(root) for root in allowed_roots):
            return self.reply({"error": "Đường dẫn ảnh không nằm trong thư mục Anh hợp lệ."}, 403)
        content_types = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }
        content_type = content_types.get(file.suffix.lower())
        if not content_type:
            return self.reply({"error": "Định dạng file ảnh không được hỗ trợ."}, 415)
        download = parse_qs(urlsplit(self.path).query).get("download") == ["1"]
        return self.send_file(
            file,
            content_type,
            "attachment" if download else "inline",
            file.name,
            cache_control="private, max-age=60",
        )

    def batch_images_action(self, action, body):
        """POST /api/batch-images/<action>: quản lý hàng đợi & bộ chạy Tạo ảnh hàng loạt."""
        store = self.server.store
        batch_images = self.server.batch_images
        body = body if isinstance(body, dict) else {}
        try:
            if action == "settings":
                payload = dict(body)
                if "save_dir" not in payload and "output_folder" in payload:
                    payload["save_dir"] = payload["output_folder"]
                saved = store.batch_images.save_settings(payload)
                return self.reply({"ok": True, "settings": self._batch_image_settings_view(saved)})
            if action == "enqueue":
                account_id = str(body.get("account_id") or "")
                save_dir = body.get("save_dir") if body.get("save_dir") is not None else body.get("output_folder")
                ref_images = body.get("ref_images")
                if ref_images is None:
                    ref_images = body.get("ref_tokens") if body.get("ref_tokens") is not None else body.get("reference_images")
                jobs = store.batch_images.enqueue(
                    body.get("prompts") or [],
                    account_id=account_id,
                    agent_count=body.get("agent_count"),
                    aspect=body.get("aspect"),
                    save_dir=save_dir,
                    ref_images=ref_images,
                )
                if body.get("start_now") is True:
                    batch_images.start(
                        account_id=account_id,
                        agent_count=body.get("agent_count"),
                    )
                return self.reply({"ok": True, "added": len(jobs), "jobs": jobs})
            if action == "start":
                res = batch_images.start(
                    account_id=str(body.get("account_id") or ""),
                    agent_count=body.get("agent_count"),
                )
                return self.reply({"ok": True, **(res if isinstance(res, dict) else {})})
            if action == "stop":
                res = batch_images.stop()
                return self.reply({"ok": True, **(res if isinstance(res, dict) else {})})
            if action == "retry-failed":
                res = store.batch_images.retry_failed()
                for jid in res.get("redownload_ids") or []:
                    batch_images.redownload_one(jid)
                if (res.get("requeued_prompts") or 0) > 0 and body.get("start_now", True):
                    batch_images.start()
                return self.reply({"ok": True, **res})
            if action == "redownload":
                res = batch_images.redownload_one(str(body.get("id") or ""))
                return self.reply({"ok": True, **(res if isinstance(res, dict) else {})})
            if action == "regenerate":
                job = store.batch_images.regenerate_job(
                    str(body.get("id") or ""),
                    confirmed=bool(body.get("confirmed")),
                )
                if body.get("start_now", True):
                    batch_images.start()
                return self.reply({"ok": True, "job": job})
            if action == "delete":
                deleted = store.batch_images.delete_jobs(body.get("ids") or [])
                return self.reply({"ok": True, "deleted": deleted})
            if action == "open-folder":
                folder = str(batch_images.open_image_folder())
                opened = open_folder(folder)
                return self.reply({"ok": True, "path": folder, "opened": opened})
            if action == "pick-folder":
                chosen = self.server.pick_directory("--pick-folder", [])
                if not chosen:
                    return self.reply({
                        "ok": True,
                        "path": "",
                        "settings": self._batch_image_settings_view(store.batch_images.settings()),
                    })
                target = Path(chosen).resolve(strict=True)
                if not target.is_dir():
                    raise ValueError("Thư mục không hợp lệ.")
                probe = target / (".huy-check-" + secrets.token_hex(8))
                try:
                    probe.write_text("", encoding="utf-8")
                except OSError:
                    raise ValueError("Không có quyền ghi vào thư mục đã chọn.") from None
                finally:
                    probe.unlink(missing_ok=True)
                chosen_str = str(target)
                saved = store.batch_images.save_settings({"save_dir": chosen_str})
                return self.reply({
                    "ok": True,
                    "path": chosen_str,
                    "settings": self._batch_image_settings_view(saved),
                })
            return self.reply({"error": "Không tìm thấy thao tác tạo ảnh hàng loạt."}, 404)
        except NeedsConfirm as error:
            return self.reply({"error": str(error), "needs_confirm": True}, 409)
        except PermissionError as error:
            return self.reply({"error": str(error)}, 403)
        except subprocess.TimeoutExpired:
            return self.reply({"error": "Hết thời gian chọn thư mục. Bấm Chọn thư mục để thử lại."}, 400)
        except (ValueError, KeyError, TypeError, FileNotFoundError, RuntimeError, OSError) as error:
            msg = str(error) if not isinstance(error, (KeyError, TypeError)) else "Thiếu trường hoặc sai kiểu dữ liệu."
            return self.reply({"error": msg}, 400)

    def automation_action(self, action, body):
        """POST /api/automation/<action>: Hybrid Automation Engine V2.0 API."""
        body = body if isinstance(body, dict) else {}
        auto = self.server.automation
        try:
            if action == "enqueue":
                res = auto.enqueue_job(
                    prompt=str(body.get("prompt") or ""),
                    kind=str(body.get("kind") or "video"),
                    provider=str(body.get("provider") or "muse"),
                    model=str(body.get("model") or ""),
                    engine=str(body.get("engine") or "auto"),
                    account_id=str(body.get("account_id") or "default"),
                    references=body.get("references") if isinstance(body.get("references"), list) else [],
                    settings=body.get("settings") if isinstance(body.get("settings"), dict) else {},
                    priority=int(body.get("priority") or 50),
                    project_id=str(body.get("project_id") or ""),
                    scene_id=str(body.get("scene_id") or ""),
                    output_dir=str(body.get("output_dir") or ""),
                    regenerate=bool(body.get("regenerate", False)),
                )
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "enqueue-batch":
                items = body.get("items") if isinstance(body.get("items"), list) else []
                res = auto.enqueue_batch(
                    items,
                    kind=str(body.get("kind") or "video"),
                    provider=str(body.get("provider") or "muse"),
                    model=str(body.get("model") or ""),
                    engine=str(body.get("engine") or "auto"),
                )
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "import-file":
                res = auto.import_batch_file(
                    str(body.get("file_path") or ""),
                    kind=str(body.get("kind") or "video"),
                    provider=str(body.get("provider") or "muse"),
                    model=str(body.get("model") or ""),
                    engine=str(body.get("engine") or "auto"),
                )
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "enqueue-scenes":
                res = auto.enqueue_script_scenes(
                    str(body.get("project_id") or ""),
                    scene_ids=body.get("scene_ids") if isinstance(body.get("scene_ids"), list) else None,
                    kind=str(body.get("kind") or "video"),
                    provider=str(body.get("provider") or "muse"),
                    model=str(body.get("model") or ""),
                    engine=str(body.get("engine") or "auto"),
                    settings=body.get("settings") if isinstance(body.get("settings"), dict) else None,
                )
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "start":
                auto.start_workers(headless=bool(body.get("headless", False)))
                return self.reply({"ok": True, "queue": auto.queue_summary()})
            if action == "pause-queue":
                auto.pause_queue()
                return self.reply({"ok": True, "queue": auto.queue_summary()})
            if action == "resume-queue":
                auto.resume_queue()
                return self.reply({"ok": True, "queue": auto.queue_summary()})
            if action == "pause-job":
                return self.reply(auto.pause_job(str(body.get("job_id") or "")))
            if action == "resume-job":
                return self.reply(auto.resume_job(str(body.get("job_id") or "")))
            if action == "cancel-job":
                return self.reply(auto.cancel_job(str(body.get("job_id") or "")))
            if action == "retry-job":
                res = auto.retry_job(str(body.get("job_id") or ""))
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "retry-download":
                res = auto.retry_job_download(str(body.get("job_id") or ""))
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "resolve-unknown":
                res = auto.resolve_submission_unknown(
                    str(body.get("job_id") or ""),
                    str(body.get("decision") or ""),
                )
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "regenerate":
                res = auto.regenerate_job(str(body.get("job_id") or ""))
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "export-diagnostics":
                out_path = str(body.get("output_path") or "").strip() or None
                return self.reply(auto.diagnostics.export_redacted_report(out_path))
            if action == "selector-override":
                return self.reply(auto.selectors.set_manual_override(
                    str(body.get("provider") or ""),
                    str(body.get("element") or ""),
                    body.get("locator") if isinstance(body.get("locator"), dict) else None,
                ))
            if action == "install-extension":
                res = auto.install_extension(
                    str(body.get("extension_id") or ""),
                    skip_os_registration=bool(body.get("skip_os_registration", False)),
                )
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "open-extension-folder":
                res = auto.open_extension_dir(
                    launch_file_manager=bool(body.get("launch_file_manager", True)),
                    skip_os_registration=bool(body.get("skip_os_registration", False)),
                )
                return self.reply(res, 200 if res.get("ok") else 400)
            if action == "extension-info":
                return self.reply(auto.extension_info())
            return self.reply({"error": f"Không có thao tác automation: {action}"}, 404)
        except KeyError as error:
            return self.reply({"error": str(error)}, 404)
        except (ValueError, OSError, RuntimeError) as error:
            return self.reply({"error": str(error)[:800]}, 400)

    def outline_run(self, body):
        """Workflow «Kịch bản theo sườn»: viết kịch bản mới bám sườn đã chọn trong thư viện (không cần gửi video).
        Chạy xong tự kiểm theo sườn và mở bản chờ Duyệt kịch bản."""
        from runner.skillcenter.outlines import OutlineError
        from runner.story_skills import SLUG
        from runner.workflows import WorkflowError
        outlines = self.server.skills.outlines
        try:
            project, task = outlines.plan(str(body.get("outline") or ""), self.skill_role(), str(body.get("topic") or ""),
                                          str(body.get("characters") or ""), body.get("duration"),
                                          str(body.get("language") or "en"), str(body.get("note") or ""),
                                          str(body.get("engine") or ""))
        except OutlineError as error:
            raise WorkflowError(str(error)) from None

        def after(_code):
            outlines.collect(project)
        status = self.server.workflows.run(SLUG, body.get("engine"), "run", task=task, after=after,
                                           label=f"Kịch bản «{project}» theo sườn")
        return {"status": status, "project": project}

    def workflow_action(self, path, body):
        from runner.workflows import WorkflowError
        flows = self.server.workflows
        slug = str(body.get("slug") or "")
        if path == "/api/workflows/outline-run" and not slug:
            slug = "kich-ban"
        limited = not self.is_owner()
        if limited:
            # máy khách: chạy / theo dõi / gửi yêu cầu thay đổi cho workflow được phép (Động vật hoang dã, Kịch bản theo sườn
            # mọi máy khách đều có; Thoại phim, Universal theo quyền Super Admin tick), không tạo / sửa / xóa workflow
            allowed = {"/api/workflows/list", "/api/workflows/status", "/api/workflows/run", "/api/workflows/stop",
                       "/api/workflows/prompt", "/api/workflows/request", "/api/workflows/clear-requests",
                       "/api/workflows/sync", "/api/workflows/open", "/api/workflows/outlines", "/api/workflows/outline-run"}
            ok_slugs = ["wildlife", "kich-ban"] + [x for x, feature in (("thoai-phim", "narration"), ("universal", "universal"))
                                                   if self.can(feature)]
            if path not in allowed or (path not in ("/api/workflows/list", "/api/workflows/outlines") and slug not in ok_slugs):
                return self.reply({"error": "Tài khoản này không có quyền dùng phần này."}, 403)
        try:
            if path == "/api/workflows/list":
                items = flows.list()
                if limited:
                    items = [w for w in items if w["slug"] in ok_slugs]
                return self.reply({"workflows": items, "engines": flows.engines(), "limited": limited})
            if path == "/api/workflows/save":
                return self.reply({"workflow": flows.save(body)})
            if path == "/api/workflows/delete":
                flows.delete(slug)
                return self.reply({"ok": True})
            if path == "/api/workflows/import":
                source = str(body.get("path") or "").strip() or self.server.pick_directory("--pick-plugin", ["--plugin"])
                if not source:
                    return self.reply({"workflow": flows.load(slug), "imported": []})
                names = flows.import_skills(slug, source)
                return self.reply({"workflow": flows.load(slug), "imported": names, "sync": flows.sync(slug)})
            if path == "/api/workflows/remove-skill":
                flows.remove_skill(slug, body.get("name"))
                return self.reply({"workflow": flows.load(slug)})
            if path == "/api/workflows/request":
                return self.reply({"requests": flows.add_request(slug, body.get("text"), body.get("target"))})
            if path == "/api/workflows/report-error":
                # Người dùng báo lỗi một video: lưu thành yêu cầu «LỖI VIDEO» rồi cho AI sửa kỹ năng + ghi bài học chung.
                slug = slug or "universal"
                context = ""
                if body.get("job_id"):
                    job = self.server.store.job_detail(str(body["job_id"]))
                    info = self.server.store.characters.job_characters(job["id"])
                    names = ", ".join(f"{c['code']} ({'có ảnh Master' if c['master_token'] else 'THIẾU ảnh Master'})"
                                      for c in info["selected"]) or "không có"
                    context = (f"Cảnh {job['ordinal'] + 1} · dự án «{job.get('folder') or ''}» · trạng thái {job['status']} · "
                               f"nhân vật: {names} · prompt đã dùng: {job['prompt'][:1400]}"
                               + (f" · lỗi của tool: {job['error'][:200]}" if job.get("error") else ""))
                requests = flows.report_error(slug, body.get("text"), context)
                result = {"requests": requests, "applied": False}
                if body.get("apply") is not False:
                    from runner import agent_cli
                    engine_name = agent_cli.pick(self.server.store.setting("claude_engine") or "auto")
                    if engine_name and not flows.running(slug):
                        result["status"] = flows.run(slug, engine_name, "apply")
                        result["applied"] = True
                return self.reply(result)
            if path == "/api/workflows/clear-requests":
                flows.clear_requests(slug)
                return self.reply({"requests": []})
            if path == "/api/workflows/outlines":
                # sườn trong thư viện (AI Skill Center › Sườn kịch bản) để chọn khi chạy «Kịch bản theo sườn»
                return self.reply({"outlines": self.server.skills.outlines.list()})
            if path == "/api/workflows/outline-run":
                return self.reply(self.outline_run(body))
            if path == "/api/workflows/run":
                from runner.story_skills import SLUG as OUTLINE_SLUG
                if slug == OUTLINE_SLUG and (body.get("mode") or "run") == "run":
                    raise WorkflowError("Kịch bản theo sườn không dùng video: chọn sườn trong thư viện, nhập chủ đề rồi bấm "
                                        "«Viết kịch bản theo sườn».")
                return self.reply({"status": flows.run(slug, body.get("engine"), body.get("mode") or "run")})
            if path == "/api/workflows/stop":
                return self.reply({"status": flows.stop(slug)})
            if path == "/api/workflows/status":
                return self.reply({"status": flows.status(slug), "workflow": flows.load(slug)})
            if path == "/api/workflows/prompt":
                return self.reply({"prompt": flows.prompt(slug, body.get("mode") or "run")})
            if path == "/api/workflows/sync":
                return self.reply({"sync": flows.sync(slug)})
            if path == "/api/workflows/open":
                target = flows.folder(slug)
                target.mkdir(parents=True, exist_ok=True)
                if not open_folder(target):
                    raise WorkflowError("Không mở được thư mục: " + str(target))
                return self.reply({"ok": True})
        except (WorkflowError, OSError) as error:
            return self.reply({"error": str(error)[:300]}, 400)
        return self.reply({"error": "Không tìm thấy."}, 404)

    def narration_action(self, path, body):
        """Thoại phim (máy Super Admin hoặc tài khoản được tick quyền): gói thể loại, bài thoại → AI Voice → ghép video."""
        from runner import narration
        from runner.narration_skills import SLUG
        from runner.voice import VoiceError
        from runner.workflows import WorkflowError
        from runner.video_tools import VideoError
        if not self.can("narration"):
            return self.reply({"error": "Tài khoản này chưa được cấp quyền Thoại phim."}, 403)
        flows, voice = self.server.workflows, self.server.voice
        home = flows.home

        def status():
            flows.ensure_default()
            return {"genres": narration.genres(home), "brief": flows.brief(SLUG), "languages": narration.LANGUAGES,
                    "results": narration.results(home, voice.jobs()), "auto": self.server.narration_auto_settings(),
                    "voice_installed": voice.installed(),
                    "profiles": [{"id": p["id"], "name": p["name"]} for p in voice.profiles()]}
        try:
            if path == "/api/narration/status":
                return self.reply(status())
            if path == "/api/narration/auto":
                enabled = body.get("enabled") is not False
                profile = str(body.get("profile") or "")
                if enabled:
                    if not profile:
                        raise narration.NarrationError("Chọn giọng đọc trước khi bật tự động.")
                    voice.profile(profile)
                cur = self.server.narration_auto_settings()
                settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
                record = {"enabled": enabled, "profile": profile or cur.get("profile", ""),
                          "settings": {k: settings.get(k) for k in ("speed", "nfe", "gap", "format") if settings.get(k) is not None},
                          "since": cur.get("since") if cur.get("enabled") and enabled else (time.time() if enabled else 0)}
                self.server.store.save_setting("narration_auto", record)
                return self.reply(status())
            if path == "/api/narration/brief":
                genre = str(body.get("genre") or "")
                if genre:
                    narration.genre_folder(home, genre)
                language = str(body.get("language") or "vi")
                flows.save_brief(SLUG, {"genre": genre, "language": language if language in narration.LANGUAGES else "vi",
                                        "note": body.get("note") or ""})
                return self.reply(status())
            if path == "/api/narration/genre":
                slug = narration.add_genre(home, body.get("name"))
                return self.reply(dict(status(), created=slug))
            if path == "/api/narration/sample":
                name = narration.add_sample(home, str(body.get("genre") or ""), body.get("text"), body.get("title"))
                return self.reply(dict(status(), saved=name))
            if path == "/api/narration/open-genre":
                if not open_folder(narration.genre_folder(home, str(body.get("genre") or ""))):
                    raise narration.NarrationError("Không mở được thư mục thể loại.")
                return self.reply({"ok": True})
            file = str(body.get("path") or "")
            if path in ("/api/narration/to-voice", "/api/narration/mux", "/api/narration/reveal"):
                if not narration.inside(home, file):
                    raise narration.NarrationError("File thoại không nằm trong thư mục output của HanaMedia.")
            if path == "/api/narration/to-voice":
                made = narration.to_voice(voice, file, str(body.get("profile") or ""), body.get("settings") or {})
                return self.reply(dict(status(), made=made))
            if path == "/api/narration/mux":
                done = narration.mux(home, voice, file, keep_original=body.get("keep_original") is not False)
                reveal_file(done["output"])
                return self.reply(dict(status(), muxed=done))
            if path == "/api/narration/reveal":
                reveal_file(file)
                return self.reply({"ok": True})
        except (narration.NarrationError, VoiceError, WorkflowError, VideoError, OSError) as error:
            return self.reply({"error": str(error)[:400]}, 400)
        return self.reply({"error": "Không tìm thấy."}, 404)

    def voice_action(self, path, body):
        from runner.voice import VoiceError

        def sounds_list():
            sounds = getattr(self.server, "sounds", None)
            return [{"id": x["id"], "name": x["name"], "tags": x["tags"]} for x in sounds.list()] if sounds else []

        def audio_extra(data):
            """Nhạc nền (từ thư viện âm thanh của tool) + chuẩn hoá −16 LUFS cho tác vụ AI Voice."""
            extra = {"normalize": data.get("normalize") is not False}
            music_id = str(data.get("music_id") or "")
            if music_id:
                try:
                    extra["music"] = str(self.server.sounds.path(music_id))
                except (ValueError, OSError, AttributeError):
                    raise VoiceError("Không tìm thấy nhạc nền trong thư viện âm thanh.") from None
                extra["music_volume"] = max(0.0, min(1.0, float(data.get("music_volume") if data.get("music_volume") is not None else .12)))
            else:
                extra["music"] = ""
            return extra

        if not self.can("ai_voice"):
            return self.reply({"error": "Tài khoản này chưa được cấp quyền AI Voice."}, 403)
        voice = self.server.voice
        try:
            if path == "/api/voice/status":
                all_jobs = voice.jobs()
                open_groups = []
                for j in all_jobs:
                    g = j.get("group")
                    if g and g not in open_groups:
                        open_groups.append(g)
                    if len(open_groups) >= 20:
                        break
                kept = []
                standalone_count = 0
                open_set = set(open_groups)
                for j in all_jobs:
                    if j.get("group") in open_set:
                        kept.append(voice.public(j))
                    elif not j.get("group") and standalone_count < 100:
                        kept.append(voice.public(j))
                        standalone_count += 1
                return self.reply({"status": voice.status(), "profiles": voice.profiles(), "jobs": kept})
            if path == "/api/voice/install":
                return self.reply({"status": voice.install()})
            if path == "/api/voice/config":
                return self.reply({"config": voice.save_config(body)})
            if path == "/api/voice/warm":
                return self.reply({"started": voice.warm()})
            if path == "/api/voice/restart":
                voice.stop_worker()
                return self.reply({"ok": True})
            if path == "/api/voice/delete-profile":
                voice.delete_profile(str(body.get("id")))
                return self.reply({"ok": True})
            if path == "/api/voice/create":
                if body.get("split") == "line":
                    return self.reply({"ok": True, **voice.create_batch(
                        str(body.get("profile")), body.get("text"), body.get("title"), body.get("format"),
                        body.get("speed") or 1.0, body.get("gap"), body.get("nfe"),
                        str(body.get("group") or "") or None, body.get("start") is not False,
                        extra=audio_extra(body),
                    )})
                return self.reply({"job": voice.create_job(str(body.get("profile")), body.get("text"), body.get("title"),
                                                          body.get("format"), body.get("speed") or 1.0, body.get("split"),
                                                          body.get("gap"), body.get("nfe"), extra=audio_extra(body))})
            if path == "/api/voice/batch":
                return self.reply(voice.create_batch(str(body.get("profile")), body.get("text"), body.get("title"), body.get("format"),
                                                     body.get("speed") or 1.0, body.get("gap"), body.get("nfe"),
                                                     str(body.get("group") or "") or None, body.get("start") is True,
                                                     extra=audio_extra(body)))
            if path == "/api/voice/start-group":
                settings = body.get("settings") or {}
                settings = dict(settings, **audio_extra(settings)) if isinstance(settings, dict) else {}
                return self.reply({"started": voice.start_group(str(body.get("group")), settings)})
            if path == "/api/voice/presets":
                return self.reply({"presets": voice.presets(), "sounds": sounds_list()})
            if path == "/api/voice/save-preset":
                return self.reply({"presets": voice.save_preset(body)})
            if path == "/api/voice/delete-preset":
                return self.reply({"presets": voice.delete_preset(str(body.get("id") or ""))})
            if path == "/api/voice/edit":
                return self.reply({"job": voice.edit(str(body.get("id")), body.get("text"), body.get("name"))})
            if path == "/api/voice/normalize":
                from runner.voice import MAX_TEXT, normalize_vi
                raw_text = str(body.get("text") or "")
                if len(raw_text) > MAX_TEXT:
                    raise VoiceError(f"Văn bản dài quá {MAX_TEXT:,} ký tự ({len(raw_text):,}). Hãy chia nhỏ trước khi chuẩn hóa.".replace(",", "."))
                return self.reply({"text": normalize_vi(raw_text)})
            if path == "/api/voice/retry":
                return self.reply({"job": voice.retry(str(body.get("id")), bool(body.get("again")))})
            if path == "/api/voice/cancel":
                return self.reply({"job": voice.cancel(str(body.get("id")))})
            if path == "/api/voice/delete":
                voice.delete_job(str(body.get("id")))
                return self.reply({"ok": True})
            if path == "/api/voice/delete-group":
                return self.reply({"ok": True, "deleted": voice.delete_group(str(body.get("group") or ""))})
            if path == "/api/voice/delete-old":
                projects, voices = voice.delete_old(int(body.get("days") or 0) if body.get("days") is not None else 7)
                return self.reply({"ok": True, "projects": projects, "voices": voices})
            if path == "/api/voice/save":
                # Lưu dự án ra thư mục Downloads/HanaMedia Voice/<dự-án>/ (gồm 001_<slug>.mp3 + voice_manifest.json).
                if body.get("group"):
                    target = voice.save_group(str(body.get("group")), downloads_folder() / "HanaMedia Voice")
                    open_folder(target)
                    return self.reply({"ok": True, "path": str(target)})
                source = voice.output_file(str(body.get("id")))
                target_dir = downloads_folder() / "HanaMedia Voice"
                target_dir.mkdir(parents=True, exist_ok=True)
                target, n = target_dir / source.name, 2
                while target.exists():
                    target, n = target_dir / f"{source.stem} ({n}){source.suffix}", n + 1
                shutil.copy2(source, target)
                reveal_file(target)
                return self.reply({"ok": True, "path": str(target)})
            if path == "/api/voice/open":
                target = voice.jobs_dir / str(body.get("id")) if body.get("id") else voice.root
                if not re.fullmatch(r"[a-f0-9]{12}", str(body.get("id") or "a" * 12)) or not target.exists():
                    raise VoiceError("Không tìm thấy thư mục.")
                if not open_folder(target):
                    raise VoiceError("Không mở được thư mục: " + str(target))
                return self.reply({"ok": True})
        except (VoiceError, OSError, TypeError) as error:
            return self.reply({"error": str(error)[:400]}, 400)
        return self.reply({"error": "Không tìm thấy."}, 404)

    def reference_engine_info(self):
        from runner.reference_veo import IMAGE_MODELS
        store = self.server.store
        try:
            has_key = bool(self.server.key_vault.credential("gemini")[0])
        except Exception:
            has_key = False
        return {"engine": store.references.engine(), "veo_method": store.setting("veo_method", "chrome"),
                "veo_model": store.setting("reference_veo_model", "nano-banana"), "google_key": has_key,
                "image_models": [{"id": k, "name": v[0]} for k, v in IMAGE_MODELS.items()],
                "flow_status": getattr(self.server.engine, "flow_status", ""),
                "stopped": store.references.stopped()}

    def reference_action(self, action, body):
        """Reference Studio: tạo / duyệt ảnh Master và ảnh cảnh qua Muse, Auto Mapper. Tác vụ tốn lượt Muse cần xác nhận."""
        store, engine = self.server.store, self.server.engine
        refs = store.references
        project = str(body.get("project_id") or "")
        try:
            if action == "start":
                result = refs.start(project, body.get("options"))
            elif action == "queue-start":
                # chọn nhiều dự án: chạy lần lượt từng dự án theo thứ tự đã chọn
                result = {"queue": refs.start_queue(body.get("project_ids"), body.get("options"))}
            elif action == "stop-all":
                result = refs.stop_all()
            elif action == "resume-all":
                result = refs.resume_all()
            elif action == "queue-cancel":
                result = {"cancelled": refs.cancel_queue(), "queue": refs.queue()}
            elif action in ("pause", "resume"):
                refs.set_state(project, "paused" if action == "pause" else "running")
                result = {}
            elif action == "enabled":
                refs.set_enabled(project, body.get("enabled") is True)
                result = {}
            elif action == "mode":
                result = {"mode": refs.set_mode(project, str(body.get("mode") or ""))}
            elif action == "estimate":
                result = refs.estimate(project)
            elif action == "qc-settings":
                from runner.reference_qc import save_settings
                result = {"qc_settings": save_settings(store, body.get("settings"))}
            elif action == "qc":
                result = {"qc_id": refs.qc.request(str(body.get("kind") or ""), str(body.get("target_id") or ""),
                                                   str(body.get("token") or ""))}
            elif action == "accounts":
                result = {"accounts": refs.set_accounts(body.get("ids"))}
            elif action == "engine":
                # Công cụ tạo ảnh: Muse hoặc Veo 3 (Google Flow / Google API theo Cài đặt › Veo 3)
                from runner.reference_veo import IMAGE_MODELS
                refs.set_engine(body.get("engine"))
                if body.get("model") is not None:
                    if body["model"] not in IMAGE_MODELS:
                        raise ValueError("Mô hình ảnh không hợp lệ.")
                    store.save_setting("reference_veo_model", body["model"])
                engine.changed.set()
                result = self.reference_engine_info()
            elif action == "auto":
                # "Tự động tạo & gán" cho kịch bản nhập sau này: kiểm tra tùy chọn trước khi lưu.
                options = body.get("options") if isinstance(body.get("options"), dict) else {}
                options = {k: options[k] for k in ("max_tasks", "aspect", "auto_approve") if k in options}
                refs.check_options(options)
                store.save_setting("reference_auto", body.get("enabled") is True)
                store.save_setting("reference_options", options)
                result = {"auto": body.get("enabled") is True, "options": options}
            elif action == "map-apply":
                result = refs.map_apply(project or None)
            elif action == "generate":
                refs.generate_one(str(body.get("kind") or ""), str(body.get("target_id") or ""), body.get("confirm") is True,
                                  str(body.get("fix") or ""))
                result = {}
            elif action == "retry":
                refs.retry(str(body.get("task_id") or ""), body.get("confirm") is True)
                result = {}
            elif action == "cancel":
                refs.cancel(str(body.get("task_id") or ""))
                result = {}
            elif action == "fetch":
                engine.fetch_reference(str(body.get("task_id") or ""))
                result = {}
            elif action == "scene-image":
                origin = body.get("origin") if body.get("origin") in ("upload", "library") else "library"
                result = {"ref_id": refs.add_scene_ref(str(body.get("scene_id") or ""), str(body.get("token") or ""), origin,
                                                       approve=body.get("approve") is True)}
            elif action == "scene-approve":
                refs.approve_scene_ref(str(body.get("ref_id") or ""))
                result = {}
            elif action == "scene-prompt":
                refs.set_scene_ref_prompt(str(body.get("scene_id") or ""), body.get("prompt") or "")
                result = {}
            elif action == "master-approve":
                store.characters.approve_asset(str(body.get("asset_id") or ""))
                refs.map_apply()
                result = {}
            elif action == "delete-project":
                self.dismiss_output_projects([project])  # đã xóa thì không tự nạp lại từ output/
                store.characters.delete_project(project)
                result = {"deleted": project, "projects": store.characters.projects()}
            elif action == "clear-projects":
                with store.connect() as db:
                    self.dismiss_output_projects([r[0] for r in db.execute("SELECT id FROM projects")])
                refs.stop_all()
                summary = store.characters.delete_all_projects()
                result = {**summary, "projects": store.characters.projects()}
            else:
                return self.reply({"error": "Không tìm thấy thao tác."}, 404)
        except NeedsConfirm as question:
            return self.reply({"ok": False, "confirm": str(question)})
        engine.changed.set()
        return self.reply({"ok": True, **(result or {})})

    def claude_bridge(self, path, body):  # noqa: C901
        """Workflow Claude (hanamedia-wildlife-workflow): gửi video vào input/, đọc kết quả trong output/ của thư mục chung."""
        from runner import claude_bridge as bridge
        store = self.server.store
        folder = Path(store.setting("claude_folder") or bridge.default_folder())
        imported = store.setting("claude_imported") or {}

        def scan_references():
            """Nhân vật còn thiếu ảnh Master: xem workflow đã tạo thêm ảnh trong anh-tham-chieu/ chưa (gọi mỗi lần giao diện
            hỏi trạng thái, chỉ chạy khi còn nhân vật thiếu ảnh và không quá 1 lần / 4 giây)."""
            now = time.monotonic()
            if now - getattr(self.server, "reference_scan", 0) < 4:
                return
            self.server.reference_scan = now
            if not any(not c["master_token"] for c in store.character_needs()[0]):
                return
            known = store.setting("claude_char_projects", {})
            for record in list(known.values())[-10:]:
                file = record.get("file")
                if not file or not Path(file).is_file() or not bridge.inside(folder, file):
                    continue
                try:
                    data = bridge.parse(file)
                    result = store.characters.import_reference_images(
                        bridge.reference_files(file, data["characters"], folder), record.get("project_id"))
                except (OSError, ValueError):
                    continue
                if result["imported"]:
                    self.server.engine.changed.set()

        def status():
            if folder.is_dir():
                try:
                    scan_references()
                except Exception:
                    pass  # quét ảnh lỗi không được làm hỏng trạng thái
            exists = folder.is_dir()
            return {"folder": str(folder), "exists": exists, "auto": store.setting("claude_auto", True) is not False,
                    "cuts": store.setting("claude_cuts", True) is not False,
                    "pack": store.setting("claude_pack", True) is not False,
                    "pending": bridge.pending(folder) if exists else [],
                    "autorun": False,  # đã bỏ chế độ tự chạy: người dùng tự mở từng đoạn chat và chạy từng dự án
                    "engine": store.setting("claude_engine") or "auto", "window": store.setting("claude_window", True) is not False, "chat": store.setting("claude_chat", True) is not False, "engines": self.server.workflows.engines(),
                    "queue": self.server.autorun.status(),
                    "prepare": self.server.get_prepare_status(),
                    "notices": [n for n in self.server.notices if not n["seen"]][-3:],
                    "review_required": self.server.skills.review_required(),
                    "results": bridge.results(folder, imported) if exists else []}

        if path == "/api/claude/status":
            return self.reply(status())
        if path == "/api/claude/board":
            slug = str(body.get("workflow") or "wildlife")
            if slug != "wildlife" and self.can_workflow(slug):
                try:
                    return self.reply({"folder": str(folder), "agents": bridge.AGENTS, "board": self.server.workflows.board(slug)})
                except ValueError:
                    pass
            counts = {}
            for job in store.snapshot()["jobs"]:
                counts.setdefault(job.get("batch"), {}).setdefault(job.get("status"), 0)
                counts[job["batch"]][job["status"]] += 1
            return self.reply({"folder": str(folder), "agents": bridge.AGENTS,
                               "board": bridge.progress(folder, imported, counts) if folder.is_dir() else []})
        if path == "/api/claude/settings":
            if "auto" in body:
                store.save_setting("claude_auto", body.get("auto") is not False)
            if "cuts" in body:
                store.save_setting("claude_cuts", body.get("cuts") is not False)
            if "pack" in body:
                store.save_setting("claude_pack", body.get("pack") is not False)
            if "autorun" in body:
                store.save_setting("claude_autorun", body.get("autorun") is not False)
            if "chat" in body:
                store.save_setting("claude_chat", body.get("chat") is not False)
            if "window" in body:
                store.save_setting("claude_window", body.get("window") is not False)
            if body.get("engine") in ("auto", "claude", "codex", "gemini"):
                store.save_setting("claude_engine", body["engine"])
            return self.reply(status())
        if path == "/api/claude/folder":
            action = body.get("action")
            if action == "open":
                bridge.ensure(folder)
                if not open_folder(folder):
                    raise ValueError("Máy này không mở được thư mục tự động. Đường dẫn: " + str(folder))
                return self.reply(status())
            if action == "pick":
                chosen = self.server.pick_directory("--pick-folder", [])
                if not chosen:
                    return self.reply(status())
            elif action == "reset":
                chosen = str(bridge.default_folder())
            elif action == "path":
                chosen = str(body.get("path") or "").strip().strip('"')
            else:
                raise ValueError("Thao tác không hợp lệ.")
            if not chosen:
                raise ValueError("Chọn thư mục HanaMedia.")
            root = Path(chosen).expanduser()
            if root.name.lower() in ("input", "output") and root.parent.name:
                root = root.parent  # lỡ chọn input/ hoặc output/ thì dùng thư mục cha
            bridge.ensure(root)
            store.save_setting("claude_folder", str(root))
            folder = root
            return self.reply(status())
        if path == "/api/claude/send" and body.get("workflow") == "universal" and body.get("multi") and self.can_workflow("universal"):
            # Gửi hàng loạt: chọn nhiều video → chép hết vào input/ (kèm điểm cắt + tờ ảnh). Người dùng tự mở từng đoạn chat
            # Claude / Codex / Gemini CLI và chạy từng dự án theo tên (nút "Chép lệnh" của từng dự án).
            videos = [str(v) for v in (body.get("paths") or [])][:100] or self.pick_videos()
            if not videos:
                return self.reply(dict(status(), sent=None))
            if body.get("background"):
                prep = self.server.start_prepare_background(videos, slug="universal", multi=True)
                return self.reply(dict(status(), accepted=True, prepare=prep))
            self.server.workflows.folder("universal")
            planned_names = bridge.plan_input_names(videos)
            keep = set(planned_names)
            sent, failed = [], []
            for idx, video in enumerate(videos):
                try:
                    sent.append(self.server.prepare_video(video, slug="universal", keep=keep, target_name=planned_names[idx]))
                except (ValueError, OSError) as error:
                    failed.append(f"{Path(video).name}: {error}")
            return self.reply(dict(status(), sent=None, sent_many={"items": [x["name"] for x in sent], "failed": failed}))
        if path == "/api/claude/send":
            video = str(body.get("path") or "").strip() or self.pick_video()
            if not video:
                return self.reply(dict(status(), sent=None))
            slug = str(body.get("workflow") or "wildlife")
            if not self.can_workflow(slug):
                slug = "wildlife"  # workflow riêng: máy Super Admin, hoặc tài khoản có quyền Thoại phim / Universal
            if body.get("background"):
                prep = self.server.start_prepare_background([video], slug=slug, multi=False)
                return self.reply(dict(status(), accepted=True, prepare=prep))
            sent = self.server.prepare_video(video, slug=slug)  # trước status(): để thông báo "cắt xong" có ngay
            return self.reply(dict(status(), sent=sent))
        if path == "/api/claude/notice-seen":
            for notice in self.server.notices:
                if notice["id"] == body.get("id") or body.get("all"):
                    notice["seen"] = True
            return self.reply({"ok": True})
        if path == "/api/claude/open-chat":
            from runner import agent_cli
            slug = str(body.get("workflow") or "wildlife")
            if not self.can_workflow(slug):
                slug = "wildlife"
            engine = agent_cli.pick(store.setting("claude_engine") or "auto")
            if not engine:
                raise ValueError("Máy chưa có Claude Code, Codex hay Gemini CLI. Bấm Kiểm tra máy để cài và đăng nhập.")
            self.server.workflows.open_chat(slug, engine)
            return self.reply({"ok": True, "engine": engine})
        if path == "/api/claude/machine":
            from runner import agent_cli
            return self.reply(dict(agent_cli.status(), folder=str(folder)))
        if path == "/api/claude/install":
            from runner import agent_cli
            return self.reply(dict(agent_cli.install(str(body.get("what") or ""), str(body.get("lang") or "vi")), ok=True))
        if path == "/api/claude/install-status":
            from runner import agent_cli
            return self.reply({"ok": True, "job": agent_cli.install_status(str(body.get("id") or ""))})
        if path == "/api/claude/login":
            from runner import agent_cli
            agent_cli.login(str(body.get("engine") or ""))
            return self.reply({"ok": True})
        if path == "/api/claude/unqueue":
            self.server.autorun.remove(int(body.get("index") or 0))
            return self.reply(status())
        if path == "/api/claude/read":
            file = str(body.get("path") or "")
            if not bridge.inside(folder, file):
                raise ValueError("File kết quả không nằm trong thư mục output của HanaMedia.")
            data = self.server.skills.review.import_data(file, self.server.skills.review_required())  # bản đã duyệt
            scene_images = []
            for scene in data["scenes"]:
                tokens = []
                for kind, ref in bridge.resolve_scene_images(file, scene.get("images"), folder):
                    if kind == "token":
                        if store.image_file(ref) and ref not in tokens:
                            tokens.append(ref)
                    else:
                        try:
                            item, _dup = store.media.add_image(ref.read_bytes(), ref.name, source="imported", strict=False)
                            tok = item["id"]
                            if tok not in tokens:
                                tokens.append(tok)
                        except (OSError, ValueError):
                            continue
                scene_images.append(tokens)
            effective = self.server.skills.review.approved_file(file) or Path(file)
            default_aspect = str(body.get("aspect") or data.get("aspect") or "").strip()
            default_duration = body.get("duration") or 0
            return self.reply({"name": data["name"], "batch": bridge.batch_id(effective), "signature": bridge.signature(effective),
                               "folder_key": bridge.folder_key(file),
                               "aspect": data.get("aspect") or default_aspect,
                               "has_characters": bool(data["characters"]),
                               "prompts": [bridge.studio_prompt(s, default_aspect=default_aspect, default_duration=default_duration)
                                           for s in data["scenes"]],
                               "images": scene_images,
                               "scenes": [s["scene"] for s in data["scenes"]]})
        if path == "/api/claude/characters":
            # Kết quả có danh sách nhân vật (workflow Universal): tạo nhân vật + cảnh trong Character Master và trả Scene ID
            # để prompt vào hàng đợi gắn đúng cảnh → tool biết cảnh nào cần ảnh tham chiếu nào.
            file = str(body.get("path") or "")
            if not bridge.inside(folder, file):
                raise ValueError("File kết quả không nằm trong thư mục output của HanaMedia.")
            data = self.server.skills.review.import_data(file, self.server.skills.review_required())
            known = store.setting("claude_char_projects", {})
            key = bridge.folder_key(file)
            # Một dự án cho mỗi kết quả (kể cả không có nhân vật): cảnh khớp theo mã cảnh khi nhập lại bản đã sửa, giữ ảnh cảnh
            # / Master đã duyệt của cảnh không đổi (Reference Studio).
            legacy = (known.get(key) or {}).get("project_id")
            if legacy and re.fullmatch(r"[a-f0-9]{32}", str(legacy)):
                with store.connect() as db:  # dự án tạo bởi bản trước (chưa có folder_key): nhập tiếp vào chính dự án đó
                    db.execute("UPDATE projects SET folder_key=? WHERE id=? AND folder_key=''", (key, legacy))
            record = store.references.sync_workflow(data["name"], data, key, Path(file).parent)
            if store.setting("reference_auto", True) is not False and self.can("reference_studio"):
                # Người dùng bật "Tự tạo ảnh tham chiếu khi nhập kịch bản": bắt đầu lượt tạo Master + ảnh cảnh (chỉ ảnh)
                options = store.setting("reference_options", {})
                try:
                    store.references.start(record["project_id"], options if isinstance(options, dict) else {})
                except ValueError:
                    store.references.start(record["project_id"])  # tùy chọn lưu cũ không hợp lệ: dùng mặc định
                self.server.engine.changed.set()
            known[key] = {"project_id": record["project_id"], "scene_ids": record["scene_ids"], "characters": record["characters"]}
            known[key]["file"] = file
            store.save_setting("claude_char_projects", dict(list(known.items())[-40:]))
            # Workflow (Claude / Codex) đã tạo ảnh tham chiếu thì lấy luôn: duyệt làm Master + gắn vào các cảnh
            images = store.characters.import_reference_images(
                bridge.reference_files(file, data["characters"], folder), known[key]["project_id"])
            return self.reply({"scene_ids": known[key]["scene_ids"], "characters": known[key]["characters"],
                               "project_id": known[key]["project_id"], "images": images})
        if path == "/api/claude/mark":
            keys = [str(body.get("signature") or ""), str(body.get("folder_key") or "")]
            if not re.fullmatch(r"[a-f0-9]{20}", keys[0]) or not re.fullmatch(r"(d[a-f0-9]{19})?", keys[1]):
                raise ValueError("Mã kết quả không hợp lệ.")
            for item in filter(None, keys):
                imported[item] = int(time.time())
            store.save_setting("claude_imported", dict(sorted(imported.items(), key=lambda kv: kv[1])[-300:]))
            return self.reply({"ok": True})
        return self.reply({"error": "Không tìm thấy."}, 404)

    def do_POST(self):
        if not self.allowed(True):
            return self.reply({"error": self.invalid_message()}, 403)
        try:
            path = urlsplit(self.path).path
            store, engine = self.server.store, self.server.engine
            if self.license_blocked("POST", path):
                return
            if path.startswith("/api/license/"):
                return self.license_action(path)
            if path in ("/api/update/check", "/api/update/install"):
                self.rfile.read(min(int(self.headers.get("Content-Length", "0") or 0), 10_000))
            if path == "/api/update/check":
                return self.reply({"ok": True, "update": self.server.updater.check()})
            if path == "/api/update/install":
                try:
                    return self.reply({"ok": True, "update": self.server.updater.start_install()})
                except ValueError as error:
                    return self.reply({"error": str(error)}, 400)
            if path.startswith("/api/media/"):
                return self.media_mutate("POST", path)
            if path == "/api/voice/upload":
                if not self.can("ai_voice"):
                    return self.reply({"error": "Tài khoản này chưa được cấp quyền AI Voice."}, 403)
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 60 * 1024 * 1024:
                    raise ValueError("File giọng mẫu trống hoặc lớn hơn 60 MB.")
                from runner.voice import VoiceError
                try:
                    profile = self.server.voice.add_profile(self.rfile.read(size), unquote(self.headers.get("X-Voice-File", "")),
                                                            unquote(self.headers.get("X-Voice-Name", "")),
                                                            unquote(self.headers.get("X-Voice-Text", "")),
                                                            self.headers.get("X-Voice-Consent") == "1",
                                                            clean=self.headers.get("X-Voice-Clean") != "0")
                except VoiceError as error:
                    return self.reply({"error": str(error)}, 400)
                return self.reply({"ok": True, "profile": profile})
            if path == "/api/image-upload":
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 10_000_000:
                    raise ValueError("Ảnh phải có dung lượng tối đa 10 MB.")
                return self.reply(store.add_image(self.rfile.read(size)))
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Yêu cầu phải là JSON.")
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 5_000_000:
                raise ValueError("Dữ liệu quá lớn hoặc trống.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Dữ liệu không hợp lệ.")
            if path == "/api/accounts":
                if "emails" in body:
                    return self.reply({"ok": True, **store.add_accounts(body["emails"], body.get("budget", DEFAULT_BUDGET))})
                store.add_account(body["email"], body.get("mailbox", ""), body.get("budget", DEFAULT_BUDGET))
            elif path == "/api/accounts/delete":
                if not re.fullmatch(r"[a-f0-9]{32}", str(body.get("id", ""))):
                    raise ValueError("Tài khoản không hợp lệ.")
                return self.reply({"ok": True, "email": engine.remove_account(body["id"])})
            elif path == "/api/accounts/unblock":
                store.set_video_blocked(str(body["id"]), False)
            elif path == "/api/accounts/rotation":
                pids = [str(p) for p in body.get("proxies") or [] if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", str(p))]
                brief = body.get("brief") if "brief" in body else None
                res = store.setup_rotation(bool(body.get("on")), int(body.get("slots") or 5), pids,
                                           None if brief is None else str(brief))
                return self.reply({"ok": True, **res, "rotation": store.rotation_summary()})
            elif path == "/api/accounts/rotation/brief":
                return self.reply({"ok": True, "text": store.rotation_brief_text(),
                                   "draft": store.rotation_brief_draft() if body.get("draft") else ""})
            elif path in ("/api/accounts/rotation/promote", "/api/accounts/rotation/demote"):
                aid = str(body.get("id", ""))
                if not re.fullmatch(r"[a-f0-9]{32}", aid):
                    raise ValueError("Tài khoản không hợp lệ.")
                if path.endswith("promote"):
                    src = str(body.get("from_id") or "")
                    res = store.rotation_promote(aid, src if re.fullmatch(r"[a-f0-9]{32}", src) else None)
                else:
                    res = store.rotation_demote(aid)
                return self.reply({"ok": True, **res, "rotation": store.rotation_summary()})
            elif path == "/api/accounts/check":
                if not re.fullmatch(r"[a-f0-9]{32}", str(body.get("id", ""))):
                    raise ValueError("Tài khoản không hợp lệ.")
                return self.reply({"ok": True, **engine.health.request([body["id"]])})
            elif path == "/api/accounts/check-all":
                if "parallel" in body:
                    engine.health.set_parallel(body["parallel"])
                return self.reply({"ok": True, **engine.health.check_all()})
            elif path == "/api/accounts/check-limits":
                if "parallel" in body:
                    engine.health.set_parallel(body["parallel"])
                return self.reply({"ok": True, **engine.health.check_daily_limits_on_startup(force=True)})
            elif path == "/api/accounts/clear-limits":
                ids = body.get("ids") or None
                if ids is not None and (
                    not isinstance(ids, list)
                    or any(not re.fullmatch(r"[a-f0-9]{32}", str(i)) for i in ids)
                ):
                    raise ValueError("Tài khoản không hợp lệ.")
                released = store.clear_limited([str(i) for i in ids] if ids else None)
                engine.changed.set()
                return self.reply({"ok": True, "released": released})
            elif path == "/api/accounts/ask-quota":
                from runner import muse_quota
                ids = body.get("ids")
                if ids is None:
                    ids = [a["id"] for a in store.snapshot().get("accounts") or [] if a.get("enabled")]
                if not isinstance(ids, list) or any(not re.fullmatch(r"[a-f0-9]{32}", str(i)) for i in ids):
                    raise ValueError("Tài khoản không hợp lệ.")
                return self.reply({"ok": True, "queued": muse_quota.ask(store, [str(i) for i in ids])})
            elif path == "/api/accounts/update":
                with engine.lock:
                    account_id = body["id"]
                    proxy_mode = body.get("proxy_mode")
                    proxy_profile_id = None
                    proxy_endpoint = None
                    new_secret = None
                    update_secret = False
                    if proxy_mode is not None:
                        proxy_mode = str(proxy_mode).strip() or "default"
                        current_acc = store.account(account_id)
                        if proxy_mode in ("default", "direct", "pool"):
                            proxy_profile_id, proxy_endpoint = "", ""
                            update_secret, new_secret = True, None
                        elif proxy_mode == "profile":
                            pid = str(body.get("proxy_profile_id") or "").strip()
                            prof = self.server.proxy_profiles.resolve_profile(pid)
                            if not prof:
                                raise ValueError("Chọn một proxy hợp lệ trong danh sách Proxy của tôi.")
                            if prof["revoked"] or prof["expired"]:
                                raise ValueError("Proxy đã hết hạn hoặc bị thu hồi. Gia hạn hoặc chọn proxy khác.")
                            proxy_profile_id, proxy_endpoint = pid, ""
                            update_secret, new_secret = True, None
                        elif proxy_mode == "custom":
                            from runner.proxy_profiles import parse_proxy
                            raw_proxy = str(body.get("proxy_raw") or "").strip()
                            if raw_proxy:
                                endpoint, username, password = parse_proxy(raw_proxy)
                                proxy_profile_id, proxy_endpoint = "", endpoint
                                update_secret = True
                                new_secret = ({"endpoint": endpoint, "username": username, "password": password}
                                              if username else None)
                            elif current_acc.get("proxy_mode") == "custom" and current_acc.get("proxy_endpoint"):
                                proxy_profile_id = ""
                                proxy_endpoint = current_acc["proxy_endpoint"]
                            else:
                                raise ValueError("Nhập proxy riêng dạng IP:port:user:pass hoặc http://host:port.")
                        else:
                            raise ValueError("Chế độ proxy của tài khoản không hợp lệ.")
                    changed = store.configure_account(
                        account_id, body["enabled"], body["budget"], body.get("threads"), body.get("chat_mode"),
                        proxy_mode=proxy_mode, proxy_profile_id=proxy_profile_id, proxy_endpoint=proxy_endpoint)
                    if update_secret:
                        self.server.key_vault.save_account_proxy(account_id, new_secret)
                if proxy_mode is not None and (changed or update_secret) and hasattr(engine, "reset_account_browser"):
                    engine.reset_account_browser(account_id)
            elif path == "/api/login":
                engine.login(body["id"])
            elif path == "/api/jobs":
                count = len(body["prompts"]) if isinstance(body.get("prompts"), list) else 0
                try:
                    reserved = self.server.license.reserve_jobs(count)
                except PermissionError as error:
                    return self.reply({"error": str(error), "license": True}, 403)
                try:
                    inserted = store.enqueue(body["prompts"], body["cost"], body["batch"],
                                             body.get("images"), body.get("mode", "text"), body.get("sources"),
                                             body.get("scene_ids"), body.get("options"), body.get("append"), body.get("more") is True)
                except Exception:
                    self.server.license.refund_jobs(reserved, count)
                    raise
                if inserted == 0:  # gửi lại cùng mã yêu cầu: không tính quota lần nữa
                    self.server.license.refund_jobs(reserved, count)
                engine.changed.set()
            elif path == "/api/jobs/update":
                account = body.get("account_id") or None
                if account is not None and not re.fullmatch(r"[a-f0-9]{32}", str(account)):
                    raise ValueError("Tài khoản không hợp lệ.")
                job = store.update_job(body["id"], body["prompt"], body.get("details"), body.get("images"),
                                       body.get("mode", "text"), account, body.get("video"))
                engine.changed.set()
                return self.reply({"ok": True, "job": job})
            elif path == "/api/jobs/apply-settings":
                result = store.apply_waiting(body.get("options"), body.get("previous"), body.get("images_only") is True)
                engine.changed.set()
                return self.reply({"ok": True, **result})
            elif path == "/api/jobs/rerun":
                store.rerun(body["id"], bool(body.get("confirmed")))
                engine.changed.set()
            elif path == "/api/jobs/delete":
                store.delete_jobs(body["ids"])
                engine.changed.set()
            elif path == "/api/jobs/network-run":
                try:
                    res = self.server.muse_video_network.start_batch(
                        agent_count=body.get("agent_count"),
                        job_ids=body.get("job_ids"),
                        duration=body.get("duration"),
                        aspect=body.get("aspect"),
                        headless=bool(body.get("headless", False)),
                        automatic=body.get("automatic", True) is not False,
                    )
                except (RuntimeError, FileNotFoundError, OSError) as error:
                    return self.reply({"error": str(error)}, 400)
                return self.reply({"ok": True, **(res if isinstance(res, dict) else {})})
            elif path == "/api/jobs/network-stop":
                try:
                    res = self.server.muse_video_network.stop()
                except (RuntimeError, OSError) as error:
                    return self.reply({"error": str(error)}, 400)
                return self.reply({"ok": True, **(res if isinstance(res, dict) else {})})
            elif path == "/api/jobs/redownload":
                try:
                    res = self.server.muse_video_network.redownload_job(str(body.get("id") or ""))
                except (RuntimeError, FileNotFoundError, OSError) as error:
                    return self.reply({"error": str(error)}, 400)
                return self.reply({"ok": True, **(res if isinstance(res, dict) else {})})
            elif path == "/api/jobs/open-video-folder":
                try:
                    folder = str(self.server.muse_video_network.open_video_folder())
                    opened = open_folder(folder)
                except (RuntimeError, FileNotFoundError, OSError) as error:
                    return self.reply({"error": str(error)}, 400)
                return self.reply({"ok": True, "path": folder, "opened": opened})
            elif path == "/api/logs/open-folder":
                folder = self.server.data_dir / "logs"
                folder.mkdir(parents=True, exist_ok=True)
                if not open_folder(folder):
                    raise ValueError(f"Thư mục nhật ký: {folder}")
            elif path == "/api/settings/theme":
                if body.get("theme") not in ("dark", "light", "system"):
                    raise ValueError("Giao diện không hợp lệ.")
                store.save_setting("theme", body["theme"])
            elif path == "/api/settings/language":
                valid_ui = ("vi_VN", "en_US")
                valid_content = ("vi", "en", "ja", "ko", "zh", "fr", "es")
                if "ui_language" in body:
                    ui_lang = str(body["ui_language"] or "vi_VN")
                    if ui_lang not in valid_ui:
                        raise ValueError("Ngôn ngữ giao diện không hợp lệ.")
                    store.save_setting("ui_language", ui_lang)
                for key in ("lang_chat", "lang_script", "lang_voice", "lang_image_prompt", "lang_video_prompt"):
                    if key in body:
                        val = str(body[key] or "vi")
                        if val not in valid_content:
                            raise ValueError(f"Ngôn ngữ không hợp lệ cho {key}.")
                        store.save_setting(key, val)
                return self.reply({
                    "ok": True,
                    "ui_language": store.setting("ui_language") or "vi_VN",
                    "lang_chat": store.setting("lang_chat") or "vi",
                    "lang_script": store.setting("lang_script") or "vi",
                    "lang_voice": store.setting("lang_voice") or "vi",
                    "lang_image_prompt": store.setting("lang_image_prompt") or "en",
                    "lang_video_prompt": store.setting("lang_video_prompt") or "en",
                })
            elif path == "/api/settings/muse-proxy":
                from runner.proxy_profiles import ProxyError, apply_shared, parse_proxy
                raw = body.get("proxy", "")
                if not isinstance(raw, str):
                    raise ValueError("Địa chỉ proxy không hợp lệ.")
                raw = raw.strip()
                if not raw:
                    apply_shared(store, self.server.key_vault, "", "", "")
                else:
                    try:
                        proxy, username, password = parse_proxy(raw)
                    except ProxyError as error:
                        raise ValueError(str(error)) from None
                    if not username:
                        old_record = self.server.key_vault.muse_proxy() or {}
                        if old_record.get("endpoint") == proxy:
                            username = old_record.get("username", "")
                            password = old_record.get("password", "")
                    apply_shared(store, self.server.key_vault, proxy, username, password)
            elif path == "/api/settings/muse-network":
                saved = store.save_network_settings(body)
                return self.reply({"ok": True, "settings": saved})
            elif path.startswith("/api/proxies/"):
                from runner.proxy_profiles import ProxyError
                profiles, action = self.server.proxy_profiles, path[len("/api/proxies/"):]
                try:
                    if action == "save":
                        return self.reply({"ok": True, "id": profiles.save(body)})
                    if action == "bulk-import":
                        res = profiles.import_bulk(body.get("text", ""), prefix=body.get("prefix", "Proxy"))
                        return self.reply({"ok": True, **res})
                    if action == "check-all":
                        return self.reply({"ok": True, **profiles.check_all()})
                    if action == "delete-failed":
                        return self.reply({"ok": True, **profiles.delete_failed()})
                    if action == "delete-all":
                        return self.reply({"ok": True, **profiles.delete_all()})
                    if action == "assign-accounts":
                        mode = str(body.get("mode") or "profile").strip()
                        only_default = bool(body.get("only_default"))
                        account_ids = body.get("account_ids")
                        req_pids = body.get("profile_ids")
                        if mode == "profile":
                            pub_items = profiles.public().get("items") or []
                            if req_pids:
                                wanted = {str(p) for p in req_pids}
                                pub_items = [i for i in pub_items if i["id"] in wanted]
                            valid_items = [
                                i for i in pub_items
                                if i.get("status") != "expired"
                                and (i.get("check") or {}).get("state") != "failed"
                            ]
                            # Ưu tiên proxy đã kiểm tra OK (độ trễ thấp) rồi tới chưa kiểm tra
                            valid_items.sort(key=lambda i: (
                                0 if (i.get("check") or {}).get("state") == "ok" else 1,
                                float((i.get("check") or {}).get("ms") or 99999),
                            ))
                            pids = [i["id"] for i in valid_items]
                        else:
                            pids = []
                        with engine.lock:
                            res = store.assign_proxies_bulk(mode, profile_ids=pids, account_ids=account_ids,
                                                            only_default=only_default)
                            for aid in res["updated_ids"]:
                                self.server.key_vault.save_account_proxy(aid, None)
                        if hasattr(engine, "reset_account_browser"):
                            for aid in res["updated_ids"]:
                                engine.reset_account_browser(aid)
                        return self.reply({"ok": True, **res})
                    if action == "delete":
                        profiles.delete(str(body.get("id") or ""))
                        return self.reply({"ok": True})
                    elif action == "check":
                        return self.reply({"ok": True, **profiles.check(str(body.get("id") or ""))})
                    elif action == "apply":
                        busy = bool(getattr(self.server.engine, "threads", None))
                        return self.reply({"ok": True, **profiles.apply(str(body.get("id") or ""), busy)})
                    elif action == "system":
                        return self.reply({"ok": True, **profiles.use_system()})
                    else:
                        return self.reply({"error": "Không có thao tác này."}, 404)
                except ProxyError as error:
                    return self.reply({"error": str(error)}, 400)
            elif path == "/api/settings/max-accounts":
                try:
                    value = int(body.get("value") or 0)
                    applied = self.server.engine.set_max_accounts(value)
                except (TypeError, ValueError) as error:
                    return self.reply({"error": str(error) or "Số tài khoản không hợp lệ."}, 400)
                return self.reply({"ok": True, "max_parallel": applied})
            elif path == "/api/settings/gpu":
                store.save_setting("gpu_encode", body.get("enabled") is True)
            elif path == "/api/settings/startup-limit-check":
                store.save_setting("startup_limit_check", body.get("enabled") is True)
            elif path == "/api/whats-new/dismiss":
                from runner.release_notes import mark_whats_new_seen
                rid = mark_whats_new_seen(store, str(body.get("id") or ""))
                return self.reply({"ok": True, "id": rid})
            elif path == "/api/settings/niche-guide":
                from runner.niche_guides import save_niche_guide_pref
                show_arg = body.get("show_on_startup") if "show_on_startup" in body else None
                last_arg = str(body.get("last_niche") or "") if "last_niche" in body else None
                info = save_niche_guide_pref(store, show_on_startup=show_arg, last_niche=last_arg)
                return self.reply({"ok": True, **info})
            elif path.startswith("/api/style-remake/"):
                from runner import style_remake
                action = path[len("/api/style-remake/"):]
                try:
                    if action == "setup":
                        work_root = str(body.get("work_root") or "").strip()
                        if not work_root:
                            work_root = r"D:\Edit" if (sys.platform == "win32" and Path("D:/").exists()) else str(Path.home() / "HanaEdit")
                        store.save_setting("style_remake_root", work_root)
                        res = style_remake.setup_hana_job(
                            sample=str(body.get("sample") or ""),
                            hana_dir=str(body.get("hana_dir") or ""),
                            clips_dir=str(body.get("clips_dir") or "") or None,
                            voice_dir=str(body.get("voice_dir") or "") or None,
                            music_dir=str(body.get("music_dir") or "") or None,
                            work_root=work_root,
                            style_dna=str(body.get("style_dna") or "") or None,
                            overlay_label=str(body.get("overlay_label") or ""),
                            overlay_cta=str(body.get("overlay_cta") or ""),
                        )
                        return self.reply({"ok": True, **res})
                    if action == "preview":
                        res = style_remake.generate_previews(
                            str(body.get("job_path") or ""),
                            work_root=str(body.get("work_root") or "") or None,
                            style_dna=str(body.get("style_dna") or "") or None,
                        )
                        return self.reply({"ok": True, **res})
                    if action == "approve":
                        marker = style_remake.approve_preview(
                            str(body.get("job_path") or ""),
                            work_root=str(body.get("work_root") or "") or None,
                        )
                        return self.reply({"ok": True, "approved": True, "marker": str(marker)})
                    if action == "render":
                        jp = str(body.get("job_path") or "")
                        wr = str(body.get("work_root") or "") or None
                        if body.get("approve") is True:
                            style_remake.approve_preview(jp, work_root=wr)
                        res = style_remake.assemble_final(
                            jp,
                            work_root=wr,
                            style_dna=str(body.get("style_dna") or "") or None,
                            output_name=str(body.get("output_name") or ""),
                        )
                        return self.reply({"ok": True, **res})
                    if action == "launch-claude":
                        res = style_remake.launch_claude_code_remake(
                            str(body.get("work_root") or ""),
                            str(body.get("project") or ""),
                        )
                        return self.reply({"ok": True, **res})
                    return self.reply({"error": "Không có thao tác style-remake này."}, 404)
                except (FileNotFoundError, PermissionError, ValueError, RuntimeError) as error:
                    return self.reply({"error": str(error)}, 400)
            elif path == "/api/autopilot/run":
                from runner import autopilot, claude_bridge
                ws_root = str(store.setting("claude_folder") or claude_bridge.default_folder())
                try:
                    res = autopilot.prepare_and_launch_autopilot(
                        data_dir=self.server.data_dir,
                        workspace_root=ws_root,
                        video_url=str(body.get("video_url") or ""),
                        local_video=str(body.get("local_video") or ""),
                        niche=str(body.get("niche") or "dong-vat"),
                        aspect=str(body.get("aspect") or "auto"),
                        idea=str(body.get("idea") or ""),
                        engine=str(body.get("engine") or "auto"),
                        auto_run_studio=body.get("auto_run_studio", True) is not False,
                        auto_voice=bool(body.get("auto_voice")),
                        auto_style_remake=bool(body.get("auto_style_remake")),
                        pause_for_review=bool(body.get("pause_for_review")),
                        launch_cli=body.get("launch_cli", True) is not False,
                    )
                    return self.reply({"ok": True, **res})
                except (FileNotFoundError, PermissionError, ValueError, RuntimeError) as error:
                    return self.reply({"error": str(error)}, 400)
            elif path == "/api/start":
                engine.start(body["parallel"], body["headless"], body.get("automatic", True))
            elif path == "/api/pause":
                engine.pause()
            elif path == "/api/retry":
                store.retry(body["id"])
            elif path == "/api/jobs/fetch":
                engine.fetch(str(body["id"]))
                engine.changed.set()
            elif path == "/api/folder":
                if not self.server.folder_lock.acquire(blocking=False):
                    raise ValueError("Cửa sổ chọn thư mục đang mở.")
                try:
                    # A separate native process avoids Tk's main-thread requirement.
                    if frozen():
                        answer = DATA / ".folder-choice.txt"
                        answer.unlink(missing_ok=True)
                        result = subprocess.run([sys.executable, "--pick-folder", str(answer)], timeout=180)
                        folder = answer.read_text(encoding="utf-8").strip() if answer.is_file() else ""
                        answer.unlink(missing_ok=True)
                    else:
                        result = subprocess.run([sys.executable, str(ROOT / "folder_picker.py")],
                                                capture_output=True, timeout=180, encoding="utf-8")
                        folder = (result.stdout or "").strip()
                    if result.returncode:
                        raise ValueError("Không mở được hộp chọn thư mục. Chạy tool trên Windows có giao diện màn hình.")
                    if folder:
                        target = Path(folder).resolve(strict=True)
                        if not target.is_dir():
                            raise ValueError("Thư mục không hợp lệ.")
                        probe = target / (".huy-check-" + secrets.token_hex(8))
                        try:
                            probe.write_text("", encoding="utf-8")
                        finally:
                            probe.unlink(missing_ok=True)
                        store.save_setting("output_folder", str(target))
                finally:
                    self.server.folder_lock.release()
            elif path == "/api/veo/enqueue":
                return self.reply(
                    self.server.veo.enqueue(
                        body.get("text"),
                        body.get("model"),
                        body.get("aspect"),
                        body.get("provider", "chrome"),
                        prompts=body.get("prompts"),
                        expected_count=body.get("expected_count"),
                        batch=body.get("batch"),
                    )
                )
            elif path == "/api/veo/start":
                from runner.veo_batch import flow_home_url
                provider = body.get("provider", "chrome")
                flow_url = flow_home_url(body.get("flow_url")) if provider == "chrome" else FLOW_URL
                self.server.veo.start(flow_url, provider)
            elif path == "/api/muse-api":
                return self.reply(self.muse_api_settings(body))
            elif path == "/api/veo/settings":
                method = body.get("method")
                if method not in ("chrome", "api"):
                    raise ValueError("Chọn Chrome hoặc API key.")
                key = body.get("key", "")
                if not isinstance(key, str) or (key and not re.fullmatch(r"[A-Za-z0-9._-]{20,300}", key)):
                    raise ValueError("API key không hợp lệ.")
                if key:
                    self.server.key_vault.save("gemini", key=key)
                if body.get("remove") is True:
                    self.server.key_vault.save("gemini", remove=True)
                store.save_setting("veo_method", method)
                return self.reply({"ok": True})
            elif path == "/api/veo/login":
                from runner.veo_batch import flow_home_url
                flow_url = flow_home_url(body.get("flow_url"))
                if self.server.shared.enabled:
                    self.server.open_shared_login(store.setting("gemini_web_email") or "", flow_url=flow_url)
                else:
                    engine.open_flow_login(flow_url)
            elif path == "/api/veo/pause":
                self.server.veo.pause()
            elif path == "/api/veo/retry":
                self.server.veo.retry(body.get("id"))
            elif path == "/api/veo/delete":
                self.server.veo.delete(body.get("id"))
            elif path == "/api/features":
                return self.reply(self.features())
            elif path.startswith("/api/claude/"):
                return self.claude_bridge(path, body)
            elif path.startswith("/api/workflows/"):
                return self.workflow_action(path, body)
            elif path.startswith("/api/skills/"):
                return self.skill_action(path, body)
            elif path.startswith("/api/voice/"):
                return self.voice_action(path, body)
            elif path.startswith("/api/narration/"):
                return self.narration_action(path, body)
            elif path == "/api/video-review/settings":
                from runner.video_review import save_settings
                return self.reply({"ok": True, "settings": save_settings(store, body.get("settings"))})
            elif path == "/api/content/chatgpt-settings":
                store.save_setting("chatgpt_web_model", str(body.get("model") if body.get("model") is not None else "Thinking").strip()[:40])
            elif path == "/api/content/web-login" and self.server.shared.enabled:
                self.server.open_shared_login(store.setting("gemini_web_email") or "")
            elif path == "/api/content/web-login":
                if body.get("engine") == "chatgpt":
                    self.server.chatgpt_web.open_login()
                else:
                    self.server.gemini_web.open_login(store.setting("gemini_web_email") or "")
            elif path == "/api/support/chat":
                history = body.get("history") if isinstance(body.get("history"), list) else []
                return self.reply(self.server.support.ask(body.get("message"), history))
            elif path == "/api/support/zalo":
                webbrowser.open(self.server.support.status()["zalo_link"])  # địa chỉ Zalo cố định của chủ tool
                return self.reply({"ok": True})
            elif re.fullmatch(r"/api/(gemini|chatgpt)-api/(settings|key-page|models|test)", path):
                engine, action = re.fullmatch(r"/api/(gemini|chatgpt)-api/(\w+(?:-\w+)?)", path).groups()
                module, prefix, mode_key, _ = self.server.API_ENGINES[engine]
                vault = self.server.key_vault
                if action == "key-page":
                    webbrowser.open(module.KEY_PAGE)  # trang lấy khóa cố định của Google AI Studio / OpenAI
                    return self.reply({"ok": True})
                if action == "models":
                    key, _ = vault.credential(engine)
                    return self.reply({"models": module.list_models(key)})
                if action == "test":
                    key, _ = vault.credential(engine)
                    info = self.server.api_public(engine)
                    return self.reply(module.test_key(key, info["model"], info["thinking"]))
                if body.get("remove"):
                    vault.save(engine, remove=True)
                key = str(body.get("key") or "").strip()
                if key:
                    if not re.fullmatch(r"[A-Za-z0-9._-]{20,300}", key):
                        raise ValueError("API key không hợp lệ (dán đúng chuỗi khóa, không có khoảng trắng).")
                    vault.save(engine, key=key)
                    store.save_setting(mode_key, "api")  # vừa nhập khóa: dùng API ngay
                if "model" in body:
                    model = str(body.get("model") or "").strip().removeprefix("models/")
                    if model and not module.MODEL_NAME.fullmatch(model):
                        raise ValueError("Tên model không hợp lệ.")
                    store.save_setting(prefix + "_model", model)
                if "thinking" in body:
                    level = str(body.get("thinking") or "")
                    store.save_setting(prefix + "_thinking", level if level in ("low", "medium", "high") else "")
                if body.get("mode") in ("api", "web"):
                    store.save_setting(mode_key, body["mode"])
                if engine == "chatgpt" and body.get("provider") in ("openai", "gemini"):
                    store.save_setting("chatgpt_provider", body["provider"])
                if "rpm" in body:
                    rpm = body.get("rpm")
                    if type(rpm) is not int or not 0 <= rpm <= 1000:
                        raise ValueError("Số yêu cầu mỗi phút từ 0 đến 1000 (0 = không giới hạn).")
                    store.save_setting(prefix + "_rpm", str(rpm))
                return self.reply(self.server.api_public(engine))
            elif path.startswith("/api/muse-training/"):
                return self.training_action(path[len("/api/muse-training/"):], body)
            elif path.startswith("/api/references/"):
                if not self.can("reference_studio"):
                    return self.reply({"error": self.REFERENCE_DENIED}, 403)
                return self.reference_action(path[len("/api/references/"):], body)
            elif path.startswith("/api/batch-images/"):
                return self.batch_images_action(path[len("/api/batch-images/"):], body)
            elif path.startswith("/api/image-studio/"):
                return self.image_studio_action(path[len("/api/image-studio/"):], body)
            elif path.startswith("/api/automation/"):
                return self.automation_action(path[len("/api/automation/"):], body)
            elif path == "/api/memory/sync":
                return self.reply({"ok": True, **self.server.memory.sync_from_store(), "stats": self.server.memory.stats()})
            elif path == "/api/memory/upsert":
                from runner.schemas import MemoryUpsertPayload, parse_payload

                p = parse_payload(MemoryUpsertPayload, body)
                saved = self.server.memory.upsert(p.scope, p.key, p.title, p.content, tags=p.tags)
                return self.reply({"ok": True, **saved})
            elif path == "/api/memory/search":
                from runner.schemas import MemorySearchPayload, parse_payload

                p = parse_payload(MemorySearchPayload, body)
                return self.reply({"results": self.server.memory.search(p.query, scope=p.scope, limit=p.limit), "stats": self.server.memory.stats()})
            elif path == "/api/mcp/call":
                res = self.server.mcp_tools.call_tool(str(body.get("name") or ""), body.get("arguments") or {})
                return self.reply({"ok": True, "result": res})
            elif path == "/api/open-folder":
                folder = store.setting("output_folder")
                if not folder or not Path(folder).is_dir():
                    raise ValueError("Chưa có thư mục lưu.")
                if not open_folder(folder):
                    raise ValueError(f"Thư mục lưu: {folder}")
            else:
                return self.reply({"error": "Không tìm thấy thao tác."}, 404)
            self.reply({"ok": True})
        except (ValueError, KeyError, TypeError) as error:
            self.reply({"error": str(error) if isinstance(error, ValueError) else "Thiếu trường hoặc sai kiểu dữ liệu."}, 400)
        except subprocess.TimeoutExpired:
            self.reply({"error": "Hết thời gian chọn thư mục. Bấm Chọn thư mục để thử lại."}, 400)
        except Exception:
            self.reply({"error": "Không thực hiện được. Kiểm tra quyền ghi và trạng thái bộ chạy."}, 500)


PORT_TRIES = 20  # số cổng liên tiếp thử khi cổng mặc định bận


def start_runner(port=8765):
    """Mở dữ liệu, bộ chạy và máy chủ giao diện. Trả về (server, engine, instance) hoặc nêu RuntimeError có lời nhắn."""
    from runner.paths import load_dotenv

    load_dotenv()
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        instance = InstanceLock(DATA / "runner.lock")
    except OSError:
        raise RuntimeError("Reelix đã mở ở cửa sổ khác. Không mở hai bộ chạy với cùng thư mục dữ liệu.") from None
    try:
        store = Store(DATA / "studio.sqlite3")
        try:  # TRƯỚC khi bộ chạy khởi động: mở lại app không tự tạo ảnh tham chiếu tiếp (bấm Tiếp tục khi muốn)
            store.references.stop_after_launch()
        except Exception:
            pass
        engine = Engine(store, DATA)
        engine.auto_plan = True  # mở lại app: tự chia prompt đang chờ cho các tài khoản ngay
        try:  # mở app: KHÔNG tự kiểm tra hạn mức nền gây khóa LIMIT; chỉ mở khóa tài khoản hết hạn nghỉ & mở khóa 1 lần các nick từng bị khóa nhầm
            store.release_limits()
            store.clear_all_limits_once("muse_network_clear_limits_v1")
        except Exception:
            pass
        server = None
        # Cổng 8765 bận (tool khác đang dùng): thử các cổng kế tiếp 8766… để địa chỉ vẫn cố định giữa các lần mở
        # (cài đặt lưu trong trình duyệt gắn với địa chỉ); hết thì mới dùng cổng trống bất kỳ.
        for candidate in (list(range(port, port + PORT_TRIES)) if port else []) + [0]:
            try:
                server = AppServer(candidate, store, engine)
                break
            except OSError:
                if not candidate:
                    raise
        try:
            from runner.autopilot import write_runtime_bridge
            write_runtime_bridge(DATA, server.origin, server.secret)
        except Exception:
            pass
        try:
            server.batch_images.resume_missing_downloads(background=True)
        except Exception:
            _LOG.exception("Không thể tiếp tục tải ảnh còn thiếu khi khởi động.")
        try:
            server.muse_video_network.resume_missing_downloads(background=True)
        except Exception:
            _LOG.exception("Không thể tiếp tục tải video còn thiếu khi khởi động.")
    except Exception:
        instance.close()
        raise
    return server, engine, instance


def stop_runner(server, engine, instance, wait=None):
    """Dừng nhận tác vụ mới, đợi tác vụ đang chạy (tối đa `wait` giây; None = đợi hết), đóng mọi Chrome."""
    import time
    try:
        from runner.autopilot import clear_runtime_bridge
        clear_runtime_bridge(getattr(server, "data_dir", DATA))
    except Exception:
        pass
    stop_event = getattr(server, "_stop", None)
    if stop_event is not None:
        stop_event.set()
    threads = engine.shutdown()
    deadline = None if wait is None else time.monotonic() + wait
    try:
        for thread in threads:
            thread.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
    except KeyboardInterrupt:
        pass
    finally:
        for svc_name, method in (
            ("batch_images", "shutdown"),
            ("muse_video_network", "shutdown"),
            ("automation", "shutdown"),
            ("veo", "stop"),
            ("autorun", "stop"),
            ("voice", "stop"),
        ):
            svc = getattr(server, svc_name, None)
            fn = getattr(svc, method, None) if svc is not None else None
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass
        engine.close_browsers()
        for attr in ("gemini_web", "chatgpt_web"):
            runner_obj = getattr(server, attr, None)
            if runner_obj is not None:
                try:
                    runner_obj.close()
                except Exception:
                    pass
        try:
            server.server_close()
        finally:
            instance.close()


def main():
    if "--native-messaging-host" in sys.argv or any(
        str(arg).lower().startswith("chrome-extension://") for arg in sys.argv[1:]
    ):
        from runner.automation.extension_host import run_stdio_native_host
        from runner.paths import data_root
        return run_stdio_native_host(data_root())
    for flag in ("--pick-folder", "--pick-video", "--pick-plugin"):  # bản cài đặt: HanaMedia.exe --pick-… mở hộp chọn
        if flag in sys.argv:
            import folder_picker
            index = sys.argv.index(flag)
            return folder_picker.main(sys.argv[index + 1] if len(sys.argv) > index + 1 else None, video=flag == "--pick-video",
                                      plugin=flag == "--pick-plugin", multi="--multi" in sys.argv)
    parser = argparse.ArgumentParser(description="HanaMedia / Reelix Studio")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--server-only", "--no-open", dest="server_only", action="store_true",
                        help="Chỉ chạy máy chủ backend nội bộ (không mở giao diện Desktop PySide6).")
    args = parser.parse_args()
    if not args.server_only:
        import desktop
        return desktop.main(port=args.port)
    try:
        server, engine, instance = start_runner(args.port)
    except RuntimeError as error:
        print(error)
        return 1
    except OSError:
        print("Không mở được bộ chạy. Có thể tool đã mở; kiểm tra cổng cục bộ hoặc đóng cửa sổ cũ.")
        return 1
    print(f"HanaMedia {APP_VERSION} backend: " + server.origin)
    print("Dữ liệu: " + str(DATA))
    print("Chế độ backend nội bộ (--server-only). Ctrl+C: dừng nhận thêm và đợi tác vụ đang chạy.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Đang đợi tác vụ hiện tại kết thúc. Ctrl+C lần nữa: thoát ngay; phải kiểm tra các tác vụ đã gửi.")
    finally:
        stop_runner(server, engine, instance)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
