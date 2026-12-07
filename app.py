"""Local HTTP UI. Bind only 127.0.0.1; no public automation API."""
import argparse
import hmac
import json
import mimetypes
import os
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
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from runner import content
from runner.gemini_web import GeminiWebRunner
from runner import gemini_api, openai_api
from runner.support_chat import SupportChat
from runner.chatgpt_web import chatgpt_login_url, chatgpt_runner
from runner.engine import FLOW_URL
from runner.flow import default_chrome_profile
from runner.gemini_web import chrome_executable, login_url
from runner.profiles import SharedProfile
from runner.engine import Engine
from runner.claude_web import claude_runner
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


ROOT = resource_root()  # web/ (trong bản cài đặt: bên trong gói app)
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

    @property
    def shorts(self):
        """Short Veo hàng loạt (runner/hana_short): kịch bản + duyệt bằng Claude/Codex, tạo cảnh bằng Veo trên Flow."""
        if self._shorts is None:
            from runner import claude_bridge as bridge
            from runner.hana_short.service import ShortStudio
            store = self.store
            self._shorts = ShortStudio(store, self.data_dir, lambda: store.setting("claude_folder") or bridge.default_folder(),
                                       sounds=getattr(self.agents, "sounds", None),
                                       open_session=lambda downloads: self.open_short_flow(downloads),
                                       flow_status=lambda: getattr(self.engine, "flow_status", ""))
        return self._shorts

    def open_short_flow(self, downloads):
        """Chrome Flow cho Short: nhường hồ sơ (đóng Chrome Flow tạo ảnh của tool nếu đang rảnh) rồi mở bằng Selenium."""
        from runner.flow import FlowImageSession
        if getattr(self.engine, "flow_busy", False):
            raise RuntimeError("Chức năng tạo ảnh Flow của tool đang chạy - đợi xong rồi bấm Chạy lại.")
        release = getattr(self.engine, "release_flow", None)
        if release:
            release()
        return FlowImageSession(self.flow_profile(), downloads)

    def narration_auto_settings(self):
        saved = self.store.setting("narration_auto") or {}
        return saved if isinstance(saved, dict) else {}

    def review_loop(self):
        """Agent Phân tích xin xem kỹ cảnh khó (review_request.json trong input/<ten>_pack/): trích ảnh liên tiếp từ video gốc
        và ghi review_status.json ngay (vài giây một lần), người dùng không phải cắt ảnh hay sao chép kết quả."""
        from runner import scene_review
        while True:
            time.sleep(3)
            try:
                scene_review.scan(self.workflows.home)
            except Exception:
                continue  # không để luồng nền chết

    def narration_auto_loop(self):
        """Thoại phim tự động: bài thoại mới → AI Voice đọc ngay → đọc xong → ghép vào video (chạy nền, 15 giây một lần)."""
        from runner import narration
        while True:
            time.sleep(15)
            try:
                auto = self.narration_auto_settings()
                if not auto.get("enabled") or not auto.get("profile"):
                    continue
                context = self.license.issuer_context()
                if not ((context and context["mode"] == "root") or self.license.allows("narration")):
                    continue
                settings = dict(auto.get("settings") or {}, profile=auto["profile"])
                narration.auto_step(self.workflows.home, self.voice, settings, float(auto.get("since") or 0))
            except Exception:
                continue  # không để luồng nền chết

    def flow_profile(self):
        """Hồ sơ Chrome đang dùng cho Google Flow: tài khoản Google chung (nếu bật) hoặc hồ sơ google-flow riêng."""
        from runner.flow import default_chrome_profile
        profile = getattr(self.engine, "flow_profile", None)
        if profile:
            return Path(profile)
        return self.shared.dir / "Default" if self.shared.enabled else default_chrome_profile(self.data_dir)

    def notify(self, kind, **data):
        import uuid
        self.notices = (self.notices + [dict(data, id=uuid.uuid4().hex[:10], kind=kind, at=time.time(), seen=False)])[-20:]

    def prepare_video(self, video, auto=False, slug="wildlife", keep=None):
        """Chép video vào input/ của thư mục HanaMedia (dọn dự án cũ), kèm điểm cắt + gói ảnh tool đo."""
        from runner import claude_bridge as bridge
        store = self.store
        folder = Path(store.setting("claude_folder") or bridge.default_folder())
        cuts, duration = None, None
        if store.setting("claude_cuts", True) is not False:
            from runner import reverse_engineer
            try:
                shots, duration = reverse_engineer.quick_shots(Path(video))
                cuts = [float(s["start"]) for s in shots or [] if float(s["start"]) > 0]
            except Exception:
                cuts = None  # không đo được: để Claude / Codex tự dò điểm cắt
        # Gói đo sẵn (tờ ảnh, shots, motion): Codex trên máy khách không cần Python / opencv.
        sent = bridge.send(folder, video, cuts, duration, pack=store.setting("claude_pack", True) is not False, keep=keep)
        pack = sent.get("pack") or {}
        # báo người dùng: đã cắt cảnh xong → vào Claude / Codex phân tích (tự động thì cửa sổ đang được mở)
        self.notify("cut_done", name=sent["name"], video=Path(video).name, cuts=sent.get("cuts"),
                    scenes=pack.get("scenes"), sheets=pack.get("sheets"), auto=bool(auto))
        return sent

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
        self.character_jobs = {}  # mã việc phân tích nhân vật -> (dự án, Scene ID theo thứ tự đã gửi)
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
        from runner.proxy_profiles import ProxyProfiles
        self.proxy_profiles = ProxyProfiles(store, self.key_vault)  # Proxy Store › Proxy của tôi (mật khẩu trong KeyVault)
        from runner.proxy_store_client import ProxyStoreClient
        self.proxy_store = ProxyStoreClient(store, self.key_vault, self.proxy_profiles,
                                            lambda: store.setting("license_token") or None)
        self.gemini_web.api_session = lambda: self.api_session("gemini")
        # Chatbot hỗ trợ khách: FAQ trước, rồi Gemini (khóa của chủ tool, giới hạn lượt/ngày), hết lượt → Zalo.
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
                                      store.setting("claude_folder") or _bridge.default_folder(), name, slug))
        from runner.voice import VoiceStudio
        self.voice = VoiceStudio(self.data_dir)  # AI Voice (F5-TTS trên máy) — chỉ máy Super Admin dùng
        self._shorts = None  # Short Veo hàng loạt: tạo khi dùng lần đầu (xem property shorts)
        threading.Thread(target=self.narration_auto_loop, daemon=True).start()
        threading.Thread(target=self.review_loop, daemon=True).start()
        self.chatgpt_web = chatgpt_runner(self.data_dir / "profiles" / "chatgpt-web")
        self.chatgpt_web.api_session = lambda: self.api_session("chatgpt")
        self.claude_web = claude_runner(self.data_dir / "profiles" / "claude-web")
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
        from runner.production_agents import ProductionAgents
        from runner.video_download import VideoDownloader
        self.agents = ProductionAgents(self)
        self.downloader = VideoDownloader(self.data_dir / "production" / "sources")
        from runner.veo_batch import VeoBatch
        self.veo = VeoBatch(store, engine, self.license, self.data_dir, self.key_vault)

    def server_close(self):
        if hasattr(self, "agents"):
            self.agents.close()
        super().server_close()

    def license_watch(self):
        """Máy khách: tải danh sách thu hồi khi mở app rồi mỗi giờ (lỗi mạng thì thử lại sau 10 phút).
        Cùng luồng: kiểm tra bản cập nhật app khi mở app rồi mỗi 6 giờ (chỉ kiểm tra, không tự cài)."""
        stop = threading.Event()
        stop.wait(3)
        self.updater.clean_old()  # bộ cài của lần cập nhật trước (đã cài xong)
        last_beat = 0
        while True:
            try:
                if self.license.needs_check():
                    self.license.check_revocations()
            except Exception:  # không để luồng kiểm tra chết vì lỗi lạ (ví dụ CSDL đang bận)
                pass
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
            except Exception:
                pass
            try:
                if self.updater.status()["supported"] and self.updater.due():
                    self.updater.check()
            except Exception:
                pass
            stop.wait(60)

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
        with self.store.connect() as db:
            return (db.execute("SELECT COUNT(*) FROM jobs WHERE status='running'").fetchone()[0] > 0 or
                    hasattr(self, "agents") and db.execute("SELECT COUNT(*) FROM production_runs WHERE status='running'").fetchone()[0] > 0)

    def exit_for_update(self):
        """Bộ cài đã chạy: đóng Chrome của tool rồi tắt app để bộ cài chép đè (bộ cài tự mở lại app)."""
        for close in (self.agents.close, self.engine.close_browsers, self.gemini_web.close, self.chatgpt_web.close, self.claude_web.close):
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

    def send_poster(self, source):
        from runner.video_tools import poster
        image = poster(source, self.server.data_dir / "cache" / "posters") if source else None
        if not image:
            return self.reply({"error": "Chưa có ảnh bìa cho video này."}, 404)
        return self.send_file(image, "image/jpeg", "inline", image.name, "private, max-age=3600")

    def send_file(self, file, content_type, disposition="inline", filename=None, cache_control="private, max-age=60"):
        """Gửi file (hỗ trợ Range cho video). filename được làm sạch và mã hóa RFC 5987 (chống chèn header)."""
        size = file.stat().st_size
        start, end, code = 0, size - 1, 200
        range_header = self.headers.get("Range")
        if range_header and size:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
            if not match or not any(match.groups()):
                return self.reply({"error": "Range không hợp lệ."}, 416)
            first, last = match.groups()
            if first:
                start = int(first)
                end = min(int(last), size - 1) if last else size - 1
            else:
                start = max(0, size - int(last))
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
        """PATCH/DELETE /api/media/item/<id>, POST /api/media/{upload,delete-batch,open-folder}."""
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

    # Bản quyền: chạy video / tải media cần quyền tương ứng còn hạn. Xem dữ liệu, cài đặt, kích hoạt luôn được phép.
    JOB_PATHS = {"/api/jobs", "/api/jobs/reprompt", "/api/start", "/api/jobs/update", "/api/jobs/apply-settings", "/api/jobs/rerun", "/api/retry", "/api/jobs/fetch", "/api/batch/stitch",
                 "/api/jobs/characters", "/api/jobs/attach-characters", "/api/login", "/api/accounts/login-all",
                 "/api/review", "/api/accounts/check", "/api/accounts/check-all",
                 "/api/production/agent/run", "/api/production/agent/approve", "/api/production/agent/api-test",
                 "/api/production/agent/auto", "/api/production/agent/approve-batch", "/api/production/queue-muse",
                 "/api/veo/enqueue", "/api/veo/start", "/api/veo/retry"}
    MEDIA_PATHS = {"/api/production/sounds/upload", "/api/media/upload", "/api/media/delete-batch", "/api/library/image-upload", "/api/image-upload",
                   "/api/library/delete", "/api/library/import-flow"}

    def required_permission(self, method, path):
        if method in ("PATCH", "DELETE") and path.startswith("/api/media/item/"):
            return "upload_media"
        if path in self.MEDIA_PATHS:
            return "upload_media"
        if method == "POST" and path.startswith("/api/muse-training/"):
            return "create_jobs"  # gửi tin nhắn huấn luyện lên Muse bằng tài khoản của máy này
        if method == "POST" and path.startswith("/api/references/"):
            return "create_jobs"  # tạo ảnh qua Muse (tốn lượt), duyệt / gán ảnh vào prompt
        if path in self.JOB_PATHS or path.startswith("/api/content/") and path not in (
                "/api/content/web-settings", "/api/content/web-stop"):
            return "create_jobs"
        return None

    def license_blocked(self, method, path):
        """Trả về True (và đã trả lời 403) nếu bản quyền không cho thao tác này."""
        permission = self.required_permission(method, path)
        if not permission:
            return False
        try:
            self.server.license.check(permission)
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
            data["muse_proxy"] = self.server.store.setting("muse_proxy", "")
            data["muse_proxy_active"] = getattr(self.server.engine, "muse_proxy_endpoint", "")
            data["muse_proxy_auth"] = bool(self.server.key_vault.muse_proxy())
            data["muse_proxy_pending"] = (self.server.store.setting("muse_proxy_revision", "") != getattr(self.server.engine, "muse_proxy_revision", "") or data["muse_proxy"] != data["muse_proxy_active"])
            data["key"] = self.server.secret
            data["app_version"] = APP_VERSION
            status = self.server.license.status()
            data["license"] = {k: status.get(k) for k in ("state", "message", "allowed", "enforced", "role", "name",
                                                           "expires", "days_left", "issuer", "issuer_mode",
                                                           "online_check", "checked_at", "check_error", "updated_at", "update_note",
                                                           "machine", "request_code")}
            update = self.server.updater.status()
            data["update"] = {k: update.get(k) for k in ("supported", "available", "latest", "phase", "progress", "error")}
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
        stitched = re.fullmatch(r"/api/batch/([a-zA-Z0-9-]{16,80})/video", path)
        if stitched:
            with self.server.store.connect() as db:
                row = db.execute("SELECT stitch_output FROM batch_options WHERE batch=? AND stitch_status='done'",
                                 (stitched.group(1),)).fetchone()
            file = Path(row["stitch_output"]) if row and row["stitch_output"] else None
            if not file or not file.is_file() or file.suffix.lower() != ".mp4":
                return self.reply({"error": "Video ghép không còn trên máy."}, 404)
            download = "download" in parse_qs(urlsplit(self.path).query)
            return self.send_file(file, "video/mp4", "attachment" if download else "inline", file.name)
        if path == "/api/logs":
            return self.reply(self.server.log_report())
        if path == "/api/update":
            return self.reply(self.server.updater.status())
        if path == "/api/license":
            manager = self.server.license
            data = {"status": manager.status(), "roles": licensing.ROLE_NAMES, "permissions": licensing.PERMISSION_NAMES,
                    "skill_roles": list(licensing.SKILL_ROLE_PERMISSIONS),
                    "defaults": licensing.ROLE_DEFAULTS, "plans": licensing.PLAN_NAMES, "prices": licensing.PLAN_PRICES}
            if manager.issuer_context():
                data["dashboard"] = manager.dashboard()
            return self.reply(data)
        if path == "/api/proxies":
            engine = self.server.engine
            return self.reply(self.server.proxy_profiles.public(getattr(engine, "muse_proxy_endpoint", ""),
                                                                getattr(engine, "muse_proxy_revision", "")))
        if path == "/api/proxy-store" or path.startswith("/api/proxy-store/"):
            return self.proxy_store_get(path[len("/api/proxy-store"):].strip("/"))
        if path == "/api/library":
            return self.reply({"images": self.server.store.library_images()})
        if path.startswith("/api/media") and self.media_get(path):
            return
        if path == "/api/production":
            return self.reply({"projects": self.server.store.production.list_projects()})
        if path == "/api/production/download":
            return self.reply(self.server.downloader.status())
        production_match = re.fullmatch(r"/api/production/([a-f0-9]{32})", path)
        if production_match:
            try:
                return self.reply({**self.server.store.production.snapshot(production_match.group(1)),
                                   "agent_state": self.server.agents.public(production_match.group(1)),
                                   "execution_mode": "department_agents_with_manual_review"})
            except ValueError as error:
                return self.reply({"error": str(error)}, 404)
        if path == "/api/projects":
            return self.reply({"projects": self.server.store.characters.projects()})
        if path == "/api/muse-training":
            return self.reply(self.server.store.training.overview())
        if path == "/api/video-review":
            review = self.server.store.video_review
            return self.reply({"settings": review.settings(), "reports": review.latest()})
        if path.startswith("/api/references/") and not self.can("reference_studio"):
            return self.reply({"error": self.REFERENCE_DENIED}, 403)
        if path == "/api/references/projects":
            store = self.server.store
            with store.connect() as db:
                accounts = [dict(r) for r in db.execute(
                    "SELECT id,email,enabled,state,video_blocked FROM accounts ORDER BY rowid")]
                chosen = store.references.chosen_accounts(db)
            return self.reply({"projects": store.characters.projects(), "auto": store.setting("reference_auto", False) is True,
                               "accounts": accounts, "chosen_accounts": chosen,
                               "options": store.setting("reference_options", {}), "threads": store.setting("reference_threads", 1),
                               "queue": store.references.queue(), **self.reference_engine_info()})
        reference_match = re.fullmatch(r"/api/references/project/([a-f0-9]{32})", path)
        if reference_match:
            try:
                return self.reply(self.server.store.references.overview(reference_match.group(1)))
            except ValueError as error:
                return self.reply({"error": str(error)}, 404)
        project_match = re.fullmatch(r"/api/project/([a-f0-9]{32})", path)
        if project_match:
            try:
                return self.reply(self.server.store.characters.project(project_match.group(1)))
            except ValueError as error:
                return self.reply({"error": str(error)}, 404)
        production_file = re.fullmatch(r"/api/production/run/([a-f0-9]{32})/(film|manifest|plan\.csv|plan\.json|report\.xlsx|"
                                       r"frame/(?:[a-z0-9]{1,32}/)?[a-z0-9-]{1,40})", path)
        if production_file:
            run_id, part = production_file.groups()
            with self.server.store.connect() as db:
                run = db.execute("SELECT project_id FROM production_runs WHERE id=?", (run_id,)).fetchone()
            if not run:
                return self.reply({"error": "Không tìm thấy lần chạy."}, 404)
            folder = self.server.agents.root / run["project_id"] / run_id
            files = {"film": ("film.mp4", "video/mp4"), "manifest": ("manifest.json", "application/json"),
                     "plan.csv": ("edit_plan.csv", "text/csv; charset=utf-8"), "plan.json": ("edit_plan.json", "application/json"),
                     "report.xlsx": ("reverse_engineering.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
            relative, kind = files.get(part) or ("evidence/" + part.split("/", 1)[1] + ".jpg", "image/jpeg")
            file = (folder / relative).resolve()
            if not file.is_relative_to(folder.resolve()) or not file.is_file():
                return self.reply({"error": "Chưa có tệp đầu ra."}, 404)
            return self.send_file(file, kind, "inline" if kind in ("video/mp4", "image/jpeg") else "attachment", file.name)
        production_sound = re.fullmatch(r"/api/production/sound/([a-f0-9]{32})", path)
        if production_sound:
            try:
                file = self.server.agents.sounds.path(production_sound.group(1))
            except ValueError as error:
                return self.reply({"error": str(error)}, 404)
            kinds = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg", ".flac": "audio/flac"}
            return self.send_file(file, kinds.get(file.suffix.lower(), "application/octet-stream"), "inline", file.name)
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
        image_match = re.fullmatch(r"/api/image/([a-f0-9]{32})/(\d{1,2})", path)
        if image_match:
            image = self.server.store.job_image(image_match.group(1), int(image_match.group(2)))
            if not image:
                return self.reply({"error": "Không tìm thấy ảnh của tác vụ."}, 404)
            file, content_type = image
            body = file.read_bytes()
            self.headers_out(200, content_type, len(body), "private, max-age=30")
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
        if re.fullmatch(r"/api/(video|media)/[a-f0-9]{32}", path):
            job_id = path.rsplit("/", 1)[1]
            with self.server.store.connect() as db:
                job = db.execute("SELECT output FROM jobs WHERE id=? AND status='done'", (job_id,)).fetchone()
            if not job or not job["output"] or not Path(job["output"]).is_file():
                return self.reply({"error": "File video không còn trong thư mục đã lưu."}, 404)
            file = Path(job["output"])
            size = file.stat().st_size
            start, end, code = 0, size - 1, 200
            range_header = self.headers.get("Range")
            if range_header:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
                if not match or not any(match.groups()):
                    return self.reply({"error": "Range không hợp lệ."}, 416)
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                else:
                    start = max(0, size - int(last))
                if start >= size or start > end:
                    return self.reply({"error": "Range vượt quá file."}, 416)
                code = 206
            self.headers_out(code, "video/mp4", end - start + 1)
            self.send_header("Accept-Ranges", "bytes")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            disposition = "attachment" if path.startswith("/api/video/") else "inline"
            self.send_header("Content-Disposition", f'{disposition}; filename="{job_id[:12]}.mp4"')
            self.end_headers()
            try:
                with file.open("rb") as f:
                    f.seek(start)
                    remaining = end - start + 1
                    while remaining and (chunk := f.read(min(1024 * 256, remaining))):
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return
        mapping = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/style.css": "style.css",
                   "/production.js": "production.js", "/production-agents.js": "production-agents.js",
                   "/skill-center.js": "skill-center.js", "/skill-center.css": "skill-center.css",
                   "/hq3d.js": "hq3d.js", "/three.module.min.js": "three.module.min.js",
                   "/logo.png": "logo.png", "/logo.svg": "logo.svg", "/favicon.ico": "favicon.ico"}
        addon = re.fullmatch(r"/addons/([A-Za-z]+\.js)", path)  # module hiệu ứng Three.js (web/addons/, thư mục phẳng)
        if addon and (ROOT / "web" / "addons" / addon.group(1)).is_file():
            mapping[path] = "addons/" + addon.group(1)
        if path not in mapping:
            return self.reply({"error": "Không tìm thấy."}, 404)
        file = ROOT / "web" / mapping[path]
        body = file.read_bytes()
        kind = {".ico": "image/x-icon", ".png": "image/png", ".svg": "image/svg+xml", ".js": "text/javascript"}.get(file.suffix)
        self.headers_out(200, kind or (mimetypes.guess_type(file.name)[0] or "text/plain") + "; charset=utf-8", len(body))
        self.end_headers()
        self.wfile.write(body)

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

    # ---- Proxy Store: cầu nối tới máy chủ bán hàng (giá / kho / đơn / quyền seller đều do máy chủ đó quyết định) ----
    ADMIN_GET = {"report": "report", "orders": "orders", "stock": "stock", "audit": "audit"}

    def proxy_store_get(self, action):
        from runner.proxy_store_client import StoreClientError
        client = self.server.proxy_store
        query = parse_qs(urlsplit(self.path).query)
        try:
            if action == "":
                return self.reply(client.public())
            if action == "catalog":
                return self.reply(client.catalog())
            if action == "orders":
                return self.reply({"orders": client.orders()})
            if action == "entitlements":
                return self.reply({"entitlements": client.entitlements()})
            if action.startswith("admin/") and action[6:] in self.ADMIN_GET:
                params = {k: v[0] for k, v in query.items() if k in ("status", "q", "sku") and v and v[0]}
                suffix = ("?" + urlencode(params)) if params else ""
                return self.reply(client.admin("GET", self.ADMIN_GET[action[6:]] + suffix))
            return self.reply({"error": "Không có API này."}, 404)
        except StoreClientError as error:
            return self.reply({"error": str(error), **error.extra}, error.status)

    def proxy_store_post(self, action, body):
        from runner.proxy_store_client import StoreClientError
        client = self.server.proxy_store
        oid = str(body.get("id") or "")
        try:
            if action == "config":
                return self.reply({"ok": True, **client.configure(body.get("url"))})
            if action == "login":
                return self.reply({"ok": True, **client.login()})
            if action == "order":
                total = body.get("expected_total_vnd")
                return self.reply({"ok": True, "order": client.create_order(
                    body.get("items"), total if type(total) is int else None, str(body.get("idempotency_key") or "") or None,
                    str(body.get("renew_of") or "") or None)})
            if action == "pay":
                return self.reply({"ok": True, "order": client.pay(oid)})
            if action == "cancel":
                return self.reply({"ok": True, "order": client.cancel(oid)})
            if action == "order-status":
                return self.reply({"ok": True, "order": client.order(oid)})
            if action == "sync":
                return self.reply({"ok": True, **client.sync()})
            if action == "seller-login":
                return self.reply({"ok": True, **client.seller_login(body.get("admin_token"))})
            if action == "seller-logout":
                return self.reply({"ok": True, **client.seller_logout()})
            admin_post = {"admin/product": "products", "admin/import": "stock/import", "admin/stock-status": "stock/status"}
            if action in admin_post:
                return self.reply({"ok": True, **client.admin("POST", admin_post[action], body)})
            if action in ("admin/retry", "admin/refund") and re.fullmatch(r"[A-Z0-9-]{4,40}", oid):
                return self.reply({"ok": True, **client.admin("POST", f"orders/{oid}/{action[6:]}",
                                                               {"reason": str(body.get("reason") or "")})})
            return self.reply({"error": "Không có thao tác này."}, 404)
        except StoreClientError as error:
            return self.reply({"error": str(error), **error.extra}, error.status)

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

    def can_workflow(self, slug):
        return (slug in ("wildlife", "kich-ban") or self.is_owner() or (slug == "thoai-phim" and self.can("narration"))
                or (slug == "universal" and self.can("universal")))

    def features(self):
        owner = self.is_owner()
        return {"owner": owner, "ai_voice": owner or self.server.license.allows("ai_voice"),
                "narration": owner or self.server.license.allows("narration"),
                "universal": owner or self.server.license.allows("universal"),
                "reference_studio": owner or self.server.license.allows("reference_studio"),
                "veo_short": False}  # Short Veo hàng loạt đã bỏ

    def short_action(self, path, body):
        """Short Veo hàng loạt: thư viện Nhân vật × Sản phẩm → lô → chạy nền (Claude/Codex + Veo trên Flow) → thành phẩm."""
        from runner.hana_short.jobs import JobError
        from runner.hana_short.media import MediaError
        return self.reply({"error": "Tính năng Short Veo hàng loạt đã bỏ."}, 404)
        shorts = self.server.shorts
        try:
            if path == "/api/short/status":
                return self.reply(shorts.status())
            if path == "/api/short/library":
                return self.reply(shorts.library())
            if path == "/api/short/create":
                made = shorts.create(body.get("name"), body.get("rows"))
                return self.reply(dict(shorts.status(), created=made))
            if path == "/api/short/csv":
                made = shorts.import_csv(body.get("name"), body.get("text"))
                return self.reply(dict(shorts.status(), created=made))
            if path == "/api/short/settings":
                shorts.save_settings(body)
                return self.reply(shorts.status())
            if path == "/api/short/start":
                return self.reply(shorts.start())
            if path == "/api/short/stop":
                return self.reply(shorts.stop())
            if path == "/api/short/unblock":
                shorts.unblock()
                return self.reply(shorts.status())
            if path == "/api/short/resolve":
                shorts.resolve(str(body.get("job") or ""), str(body.get("scene") or ""), str(body.get("action") or ""),
                               str(body.get("note") or "")[:300])
                return self.reply(shorts.status())
            if path == "/api/short/delete":
                shorts.delete(str(body.get("job") or ""))
                return self.reply(shorts.status())
            if path == "/api/short/open":
                target = shorts.file(str(body.get("job") or ""), str(body.get("kind") or "folder"))
                if not target:
                    raise JobError("Chưa có thành phẩm.")
                if body.get("kind") == "final":
                    reveal_file(target)
                elif not open_folder(Path(target)):
                    raise JobError("Không mở được thư mục: " + str(target))
                return self.reply({"ok": True})
        except (JobError, MediaError, ValueError, OSError) as error:
            return self.reply({"error": str(error)[:500]}, 400)
        return self.reply({"error": "Không tìm thấy."}, 404)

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
        try:
            return self.reply(self.server.skills.handle(action, body, self.skill_role(), self.skill_grants()))
        except PermissionError as error:
            return self.reply({"error": str(error)}, 403)
        except LookupError as error:
            return self.reply({"error": str(error)}, 404)
        except (ValueError, OSError) as error:
            from runner.skillcenter.security import redact
            return self.reply({"error": redact(str(error))[:800]}, 400)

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
                                          str(body.get("language") or "vi"), str(body.get("note") or ""),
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
            sounds = getattr(self.server.agents, "sounds", None)
            return [{"id": x["id"], "name": x["name"], "tags": x["tags"]} for x in sounds.list()] if sounds else []

        def audio_extra(data):
            """Nhạc nền (từ thư viện âm thanh của tool) + chuẩn hoá −16 LUFS cho tác vụ AI Voice."""
            extra = {"normalize": data.get("normalize") is not False}
            music_id = str(data.get("music_id") or "")
            if music_id:
                try:
                    extra["music"] = str(self.server.agents.sounds.path(music_id))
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
                return self.reply({"status": voice.status(), "profiles": voice.profiles(),
                                   "jobs": [voice.public(j) for j in voice.jobs()[:100]]})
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
                from runner.voice import normalize_vi
                return self.reply({"text": normalize_vi(str(body.get("text") or "")[:200_000])})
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
                # Lưu file vào Downloads/HanaMedia Voice rồi mở thư mục, chọn sẵn file (cửa sổ app không tải link được).
                if body.get("group"):
                    source = voice.export_group(str(body.get("group")))
                else:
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
            if body.get("engine") in ("auto", "claude", "codex"):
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
            # Claude / Codex và chạy từng dự án theo tên (nút "Chép lệnh" của từng dự án).
            videos = [str(v) for v in (body.get("paths") or [])][:100] or self.pick_videos()
            if not videos:
                return self.reply(dict(status(), sent=None))
            self.server.workflows.folder("universal")
            keep = {bridge.short_name(Path(v).name) for v in videos}
            sent, failed = [], []
            for video in videos:
                try:
                    sent.append(self.server.prepare_video(video, slug="universal", keep=keep))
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
                raise ValueError("Máy chưa có Claude Code hay Codex. Bấm Kiểm tra máy để cài và đăng nhập.")
            self.server.workflows.open_chat(slug, engine)
            return self.reply({"ok": True, "engine": engine})
        if path == "/api/claude/machine":
            from runner import agent_cli
            return self.reply(dict(agent_cli.status(), folder=str(folder)))
        if path == "/api/claude/install":
            from runner import agent_cli
            agent_cli.install(str(body.get("what") or ""))
            return self.reply({"ok": True})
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
            return self.reply({"name": data["name"], "batch": bridge.batch_id(file), "signature": bridge.signature(file),
                               "folder_key": bridge.folder_key(file),
                               "has_characters": bool(data["characters"]),
                               "prompts": [bridge.studio_prompt(s) for s in data["scenes"]],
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
            if store.setting("reference_auto", False) is True and self.can("reference_studio"):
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
            if path == "/api/update/open-page":
                self.rfile.read(min(int(self.headers.get("Content-Length", "0") or 0), 10_000))
                webbrowser.open(self.server.updater.release_page())  # địa chỉ cố định của kho phát hành  # địa chỉ cố định của kho phát hành
                return self.reply({"ok": True, "url": self.server.updater.release_page()})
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
            if path == "/api/production/sounds/upload":
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 80 * 1024 * 1024:
                    raise ValueError("File âm thanh trống hoặc lớn hơn 80 MB.")
                item, duplicate = self.server.agents.sounds.add(self.rfile.read(size), unquote(self.headers.get("X-Sound-Name", "")),
                                                                unquote(self.headers.get("X-Sound-Tags", "")))
                return self.reply({"ok": True, "duplicate": duplicate, "sound": item})
            if path == "/api/short/import-clip":
                if True:  # Short Veo hàng loạt đã bỏ
                    return self.reply({"error": "Tính năng Short Veo hàng loạt đã bỏ."}, 404)
                from runner.hana_short.jobs import JobError
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 500 * 1024 * 1024:
                    raise ValueError("File clip trống hoặc lớn hơn 500 MB.")
                try:
                    clip = self.server.shorts.import_clip(unquote(self.headers.get("X-Short-Job", "")),
                                                          unquote(self.headers.get("X-Short-Scene", "")),
                                                          self.rfile.read(size), unquote(self.headers.get("X-Short-File", "")))
                except JobError as error:
                    return self.reply({"error": str(error)}, 400)
                return self.reply({"ok": True, "clip": clip})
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
            if path in ("/api/image-upload", "/api/library/image-upload"):
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 10_000_000:
                    raise ValueError("Ảnh phải có dung lượng tối đa 10 MB.")
                image = store.add_image(self.rfile.read(size))
                if path == "/api/library/image-upload":
                    store.add_library_image(image["token"],
                                            unquote(self.headers.get("X-Image-Name", "Ảnh tham chiếu")))
                return self.reply(image)
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Yêu cầu phải là JSON.")
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 5_000_000:
                raise ValueError("Dữ liệu quá lớn hoặc trống.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Dữ liệu không hợp lệ.")
            if path == "/api/production/agent/api-save":
                return self.reply(self.server.agents.api.vault.save(body.get("provider"),key=body.get("key"),model=body.get("model"),
                    max_output_tokens=body.get("max_output_tokens"),remove=body.get("remove") is True))
            elif path == "/api/production/agent/gateway-info":
                return self.reply(self.server.agents.api.relay_info())
            elif path == "/api/production/agent/gateway-save":
                return self.reply(self.server.agents.api.vault.save_gateway(body.get("url",""),body.get("token"),body.get("remove") is True))
            elif path == "/api/production/agent/api-test":
                if body.get("transport")=="gateway":
                    if not self.server.agents.gateway_enabled:
                        raise ValueError("Máy chủ trung gian chưa mở. Dùng trình duyệt hoặc API riêng trên máy này.")
                    result=self.server.agents.api.relay(body.get("provider"), 'Return only JSON: {"ok":true}.')
                    return self.reply({"ok":True,"model":result.get("model"),"usage":result.get("usage",{})})
                return self.reply(self.server.agents.api.test(body.get("provider")))
            elif path == "/api/production/agent/login":
                provider = body.get("provider")
                if provider not in self.server.agents.runners():
                    raise ValueError("AI không được hỗ trợ.")
                if provider in ("gemini", "chatgpt") and self.server.shared.enabled:
                    raise ValueError("Đang dùng hồ sơ chung. Vào Cài đặt → Đăng nhập tài khoản chung.")
                self.server.agents.runners()[provider].open_login()
                return self.reply({"ok": True})
            elif path == "/api/production/agent/configure":
                return self.reply(self.server.agents.configure(body["project_id"], body.get("config")))
            elif path == "/api/production/agent/run":
                return self.reply(self.server.agents.start(body["task_id"]))
            elif path == "/api/production/agent/approve":
                return self.reply(self.server.agents.apply(body["run_id"], human=True,
                                                          audio_confirmed=body.get("audio_confirmed") is True))
            elif path == "/api/production/agent/rework":
                return self.reply(self.server.agents.rework(body["run_id"], body.get("target"), body.get("scene_id")))
            elif path == "/api/production/agent/approve-batch":
                return self.reply(self.server.agents.approve_batch(body["project_id"], body.get("stage")))
            elif path == "/api/production/agent/auto":
                return self.reply(self.server.agents.set_auto(body["project_id"], body.get("enabled")))
            elif path == "/api/production/agent/sync-all":
                return self.reply(self.server.agents.sync_all(body["project_id"]))
            elif path == "/api/production/queue-muse":
                def enqueue(prompts, batch, scene_ids, options):
                    reserved = self.server.license.reserve_jobs(len(prompts))
                    try:
                        store.enqueue(prompts, 1, batch, None, "text", None, scene_ids, options)
                    except Exception:
                        self.server.license.refund_jobs(reserved, len(prompts))
                        raise
                try:
                    result = self.server.agents.queue_muse(body["project_id"], enqueue)
                except PermissionError as error:
                    return self.reply({"error": str(error), "license": True}, 403)
                engine.changed.set()
                return self.reply(result)
            elif path == "/api/production/sounds/update":
                self.server.agents.sounds.update(body.get("id"), body.get("name"), body.get("tags"))
                return self.reply({"ok": True, "sounds": self.server.agents.sounds.list()})
            elif path == "/api/production/sounds/delete":
                self.server.agents.sounds.delete(body.get("id"))
                return self.reply({"ok": True, "sounds": self.server.agents.sounds.list()})
            elif path == "/api/production/download":
                return self.reply(self.server.downloader.start(body.get("url")))
            elif path == "/api/production/download-cancel":
                self.server.downloader.cancel()
                return self.reply({"ok": True})
            elif path == "/api/production/pick-video":
                return self.reply({"path": self.pick_video()})
            elif path == "/api/production/agent/reject":
                return self.reply(self.server.agents.reject(body["run_id"]))
            elif path == "/api/production/agent/stop":
                return self.reply(self.server.agents.cancel())
            elif path == "/api/production/agent/sync-muse":
                return self.reply(self.server.agents.sync_muse(body["task_id"], body.get("job_id")))
            elif path == "/api/production/create" and "scenes" not in body:
                return self.reply(store.production.create(body.get("name"), body.get("brief", ""), body.get("source_video", ""),
                                                          body.get("target_seconds", 510), body.get("source_url", ""),
                                                          body.get("clip_seconds", 10)))
            elif path == "/api/production/create":
                scenes = body.get("scenes")
                if not isinstance(scenes, list) or not 1 <= len(scenes) <= 200:
                    raise ValueError("Nhập từ 1 đến 200 mô tả cảnh.")
                if any(not isinstance(scene, dict) or not str(scene.get("action", "")).strip() for scene in scenes):
                    raise ValueError("Mỗi cảnh cần mô tả hành động.")
                project_id = store.characters.create_project(body.get("name"), body.get("brief"), body.get("source_url"))
                try:
                    store.characters.add_scenes(project_id, scenes)
                    result = store.production.enable(project_id)
                except Exception:
                    store.characters.delete_project(project_id)
                    raise
                return self.reply(result)
            elif path == "/api/production/enable":
                return self.reply(store.production.enable(body["project_id"]))
            elif path == "/api/production/control":
                return self.reply(store.production.control(body["project_id"], body.get("action")))
            elif path == "/api/production/task":
                return self.reply(store.production.transition(body["task_id"], body.get("action"),
                                                             body.get("output", ""), body.get("job_id")))
            elif path == "/api/accounts":
                if "emails" in body:
                    return self.reply({"ok": True, **store.add_accounts(body["emails"], body.get("budget", DEFAULT_BUDGET))})
                store.add_account(body["email"], body.get("mailbox", ""), body.get("budget", DEFAULT_BUDGET))
            elif path == "/api/accounts/login-all":
                return self.reply({"ok": True, "count": engine.login_all(body.get("parallel", 2))})
            elif path == "/api/accounts/delete":
                if not re.fullmatch(r"[a-f0-9]{32}", str(body.get("id", ""))):
                    raise ValueError("Tài khoản không hợp lệ.")
                return self.reply({"ok": True, "email": engine.remove_account(body["id"])})
            elif path == "/api/accounts/unblock":
                store.set_video_blocked(str(body["id"]), False)
            elif path == "/api/accounts/check":
                if not re.fullmatch(r"[a-f0-9]{32}", str(body.get("id", ""))):
                    raise ValueError("Tài khoản không hợp lệ.")
                return self.reply({"ok": True, **engine.health.request([body["id"]])})
            elif path == "/api/accounts/check-all":
                if "parallel" in body:
                    engine.health.set_parallel(body["parallel"])
                return self.reply({"ok": True, **engine.health.check_all()})
            elif path == "/api/accounts/update":
                with engine.lock:
                    store.configure_account(body["id"], body["enabled"], body["budget"], body.get("threads"), body.get("chat_mode"))
            elif path == "/api/login":
                engine.login(body["id"])
            elif path == "/api/review":
                engine.login(body["id"], review=True)
            elif path == "/api/review-close":
                engine.close_review(body["id"])
            elif path == "/api/jobs":
                count = len(body["prompts"]) if isinstance(body.get("prompts"), list) else 0
                before = len(store.snapshot()["jobs"])
                try:
                    reserved = self.server.license.reserve_jobs(count)
                except PermissionError as error:
                    return self.reply({"error": str(error), "license": True}, 403)
                try:
                    store.enqueue(body["prompts"], body["cost"], body["batch"],
                                  body.get("images"), body.get("mode", "text"), body.get("sources"),
                                  body.get("scene_ids"), body.get("options"), body.get("append"), body.get("more") is True)
                except Exception:
                    self.server.license.refund_jobs(reserved, count)
                    raise
                if len(store.snapshot()["jobs"]) == before:  # gửi lại cùng mã yêu cầu: không tính quota lần nữa
                    self.server.license.refund_jobs(reserved, count)
                engine.changed.set()
            elif path == "/api/jobs/reprompt":
                changed = store.reprompt(body.get("batch"), body.get("ordinal"), body.get("prompt"))
                engine.changed.set()
                return self.reply({"ok": True, "changed": changed})
            elif path == "/api/batch/stitch":
                if not re.fullmatch(r"[a-zA-Z0-9-]{16,80}", str(body.get("batch", ""))):
                    raise ValueError("Lượt chạy không hợp lệ.")
                engine.stitch_now(body["batch"])
            elif path == "/api/jobs/update":
                account = body.get("account_id") or None
                if account is not None and not re.fullmatch(r"[a-f0-9]{32}", str(account)):
                    raise ValueError("Tài khoản không hợp lệ.")
                job = store.update_job(body["id"], body["prompt"], body.get("details"), body.get("images"),
                                       body.get("mode", "text"), account, body.get("video"))
                engine.changed.set()
                return self.reply({"ok": True, "job": job})
            elif path == "/api/characters/master":
                # Gắn ảnh (từ Thư viện) làm ảnh Master đã duyệt của nhân vật, rồi gắn vào mọi prompt đang chờ dùng nhân vật này
                registry = store.characters
                asset = registry.add_asset(str(body.get("character_id") or ""), str(body.get("token") or ""), "library")
                registry.approve_asset(asset)
                attached = len(registry.attach_waiting(str(body.get("character_id") or "")))
                engine.changed.set()
                return self.reply({"ok": True, "attached": attached})
            elif path == "/api/characters/import-folder":
                # Chọn thư mục có ảnh tham chiếu (vd. thư mục nháp của workflow): khớp tên file với nhân vật đang thiếu ảnh
                chosen = str(body.get("path") or "").strip() or self.server.pick_directory("--pick-folder", [])
                if not chosen:
                    return self.reply({"imported": [], "unmatched": [], "attached": 0, "cancelled": True})
                from runner import claude_bridge as _bridge
                root = Path(chosen).expanduser()
                if not root.is_dir():
                    raise ValueError("Không thấy thư mục đã chọn.")
                files = []
                for sub in [root, root / "anh-tham-chieu", *sorted(p for p in root.iterdir() if p.is_dir())[:20]]:
                    try:
                        files += [(p, None) for p in sorted(sub.iterdir())
                                  if p.is_file() and p.suffix.lower() in _bridge.IMAGE_TYPES and p.stat().st_size <= 10_000_000]
                    except OSError:
                        continue
                files = list(dict.fromkeys(files))[:200]
                result = store.characters.import_reference_images(files)
                engine.changed.set()
                return self.reply(result)
            elif path == "/api/projects/sequential":
                store.save_setting("project_sequential", body.get("enabled") is not False)
                engine.changed.set()
                return self.reply({"ok": True})
            elif path == "/api/characters/guard":
                store.save_setting("character_guard", body.get("enabled") is not False)
                engine.changed.set()
                return self.reply({"ok": True})
            elif path == "/api/jobs/apply-settings":
                result = store.apply_waiting(body.get("options"), body.get("previous"), body.get("images_only") is True)
                engine.changed.set()
                return self.reply({"ok": True, **result})
            elif path in ("/api/jobs/characters", "/api/jobs/attach-characters"):
                registry = store.characters
                if path == "/api/jobs/characters":
                    registry.set_job_characters(body["id"], body.get("character_ids", []))
                else:
                    try:
                        registry.attach_job_characters(body["id"], body.get("confirm") is True)
                    except NeedsConfirm as question:
                        return self.reply({"ok": False, "confirm": str(question)})
                    engine.changed.set()
                job = store.job_detail(body["id"])
                job["characters"] = registry.job_characters(body["id"])
                return self.reply({"ok": True, "job": job})
            elif path == "/api/jobs/rerun":
                store.rerun(body["id"], bool(body.get("confirmed")))
                engine.changed.set()
            elif path == "/api/jobs/delete":
                store.delete_jobs(body["ids"])
                engine.changed.set()
            elif path == "/api/library/delete":
                store.delete_library_images(body["tokens"])
            elif path == "/api/library/import-flow":
                imported = store.import_flow_downloads(engine.flow_downloads)
                return self.reply({"ok": True, "imported": imported})
            elif path == "/api/settings/community":
                return self.reply({"ok": True, "community": store.save_community(body.get("groups"), body.get("videos"))})
            elif path == "/api/open-link":
                url = str(body.get("url") or "")
                if not store.community_link(url):
                    raise ValueError("Link không có trong trang Cộng đồng.")
                webbrowser.open(url)  # mở bằng trình duyệt mặc định của máy
            elif path == "/api/settings/support":
                return self.reply({"ok": True, "support": store.save_support_bar(body.get("message"), body.get("phone"),
                                                                                  body.get("qr"))})
            elif path == "/api/logs/open-folder":
                folder = self.server.data_dir / "logs"
                folder.mkdir(parents=True, exist_ok=True)
                if not open_folder(folder):
                    raise ValueError(f"Thư mục nhật ký: {folder}")
            elif path == "/api/settings/theme":
                if body.get("theme") not in ("dark", "light", "system"):
                    raise ValueError("Giao diện không hợp lệ.")
                store.save_setting("theme", body["theme"])
            elif path == "/api/settings/muse-proxy":
                from runner.muse import validate_proxy
                import uuid
                from urllib.parse import urlparse
                raw = body.get("proxy", "")
                if not isinstance(raw, str):
                    raise ValueError("Địa chỉ proxy không hợp lệ.")
                raw = raw.strip()
                record = None
                parts = raw.split(":")
                if len(parts) == 4 and "://" not in raw:
                    host, port, username, password = parts
                    proxy = validate_proxy("http://" + host + ":" + port)
                    if not username or not password or any(ord(c) < 33 or ord(c) > 126 for c in username + password):
                        raise ValueError("Tên đăng nhập hoặc mật khẩu proxy không hợp lệ.")
                    record = {"endpoint": proxy, "username": username, "password": password}
                else:
                    proxy = validate_proxy(raw)
                    old_record = self.server.key_vault.muse_proxy()
                    if old_record.get("endpoint") == proxy:
                        record = old_record
                if record and urlparse(proxy).scheme != "http":
                    raise ValueError("Proxy có tên đăng nhập cần dùng HTTP.")
                self.server.key_vault.save_muse_proxy(record)
                store.save_setting("muse_proxy", proxy)
                store.save_setting("muse_proxy_revision", uuid.uuid4().hex)
            elif path.startswith("/api/proxy-store/"):
                return self.proxy_store_post(path[len("/api/proxy-store/"):], body)
            elif path.startswith("/api/proxies/"):
                from runner.proxy_profiles import ProxyError
                profiles, action = self.server.proxy_profiles, path[len("/api/proxies/"):]
                try:
                    if action == "save":
                        return self.reply({"ok": True, "id": profiles.save(body)})
                    if action == "delete":
                        profiles.delete(str(body.get("id") or ""))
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
            elif path == "/api/settings/gpu":
                store.save_setting("gpu_encode", body.get("enabled") is True)
            elif path == "/api/settings/shared-account":
                self.server.apply_shared(body.get("enabled") is True)
            elif path == "/api/shared-login":
                self.server.open_shared_login(store.setting("gemini_web_email") or "")
            elif path == "/api/flow/login":
                if self.server.shared.enabled:
                    self.server.open_shared_login(store.setting("gemini_web_email") or "")
                else:
                    engine.open_flow_login()
            elif path == "/api/flow/create-image":
                engine.create_flow_image(body["prompt"])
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
            elif path == "/api/content/web-settings":
                email = str(body.get("email") or "").strip().lower()
                if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
                    raise ValueError("Email Google không hợp lệ.")
                store.save_setting("gemini_web_email", email[:254])
                store.save_setting("gemini_web_model", str(body.get("model") or "").strip()[:40])
            elif path == "/api/content/export-xlsx":
                folder = self.server.data_dir / "exports"
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / "kich-ban.xlsx"
                content.script_workbook(body.get("scenes"), body.get("windows") if isinstance(body.get("windows"), list) else None,
                                        str(body.get("script") or "")[:40000], target, body.get("subjects"))
                return self.send_file(target, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                      "attachment", "kich-ban.xlsx", cache_control="no-store")
            elif path == "/api/content/web-run":
                kind = "review" if body.get("kind") == "review" else "generate"
                from runner.gemini_web import VIDEO_LIMIT, VIDEO_TYPES
                video_file = str(body.get("video_file") or "").strip()
                if video_file:
                    source = Path(video_file)
                    if not source.is_file():
                        raise ValueError("Không thấy file video đã chọn (có thể đã bị xóa hoặc chuyển chỗ). Chọn lại file.")
                    if source.suffix.lower() not in VIDEO_TYPES:
                        raise ValueError("Gemini chỉ nhận file video " + ", ".join(VIDEO_TYPES) + ". Hãy dùng file .mp4.")
                    if source.stat().st_size > VIDEO_LIMIT:
                        raise ValueError("File video lớn hơn 2 GB, Gemini không nhận. Dùng bản nhẹ hơn (720p/1080p).")
                prompt = content.web_prompt(kind, body.get("brief", ""), body.get("video_url", ""),
                                            body.get("language", "vi"), body.get("scenes"), attached=bool(video_file))
                job = self.server.gemini_web.start(kind, prompt, store.setting("gemini_web_email") or "",
                                                   store.setting("gemini_web_model") or "",
                                                   {"video": str(Path(video_file).resolve()), "measure": body.get("measure") is not False,
                                                    "split": "fixed" if body.get("split") == "fixed" else "shot"}
                                                   if video_file else None)
                return self.reply({"ok": True, "id": job})
            elif path == "/api/content/review-prompts":
                prompts = [line.strip() for line in str(body.get("text") or "").replace("\r", "").split("\n") if line.strip()]
                if not prompts:
                    raise ValueError("Chưa có prompt để kiểm duyệt.")
                if len(prompts) > content.MAX_EN_LINES:
                    raise ValueError(f"Tối đa {content.MAX_EN_LINES} prompt mỗi lần kiểm duyệt.")
                rules = str(body.get("rules") or "").strip()[:6000] or content.DEFAULT_REVIEW_RULES
                lock = str(body.get("lock") or "").strip()[:2000] or content.DEFAULT_LOCK
                store.save_setting("review_rules", rules)
                store.save_setting("review_lock", lock)
                chatgpt = body.get("engine") == "chatgpt"
                runner = self.server.chatgpt_web if chatgpt else self.server.gemini_web
                job = runner.start("promptreview", "", "" if chatgpt else (store.setting("gemini_web_email") or ""),
                                   (store.setting("chatgpt_web_model", "Thinking") if chatgpt else store.setting("gemini_web_model") or ""),
                                   {"prompts": prompts, "rules": rules, "lock": lock,
                                    # chia cảnh theo góc quay: thời lượng riêng từng prompt; không thì một số cho tất cả
                                    "seconds": [int(d) if isinstance(d, int) and 1 <= d <= 60 else None
                                                for d in body["durations"][:len(prompts)]]
                                    if isinstance(body.get("durations"), list) and len(body["durations"]) == len(prompts)
                                    else int(body["seconds"]) if str(body.get("seconds") or "").isdigit()
                                    and 1 <= int(body["seconds"]) <= 60 else None})
                return self.reply({"ok": True, "id": job, "total": len(prompts), "engine": "chatgpt" if chatgpt else "gemini"})
            elif path == "/api/content/camera-custom":
                store.save_setting("camera_custom", str(body.get("text") or "")[:20000])
                return self.reply({"ok": True, "count": camera_count(store.setting("camera_custom") or "")})
            elif path == "/api/content/plugin":
                from runner import prompt_plugin
                saved = self.server.data_dir / "prompt-plugin.json"
                action = body.get("action")
                if action == "remove":
                    saved.unlink(missing_ok=True)
                    content.set_plugin(None)
                    return self.reply({"ok": True, "plugin": None})
                if action == "pick":
                    folder = self.server.pick_directory("--pick-plugin", ["--plugin"])
                    if not folder:
                        return self.reply({"ok": True, "plugin": self.server.plugin_public()})
                elif action == "path":  # dự phòng khi hộp chọn thư mục không mở được: người dùng dán đường dẫn
                    folder = str(body.get("path") or "").strip().strip('"')
                    if not folder:
                        raise ValueError("Dán đường dẫn thư mục plugin.")
                elif action == "reload":
                    folder = (content.PLUGIN or {}).get("folder") or ""
                    if not folder:
                        raise ValueError("Chưa nạp plugin.")
                else:
                    raise ValueError("Thao tác không hợp lệ.")
                plugin = prompt_plugin.load(folder)
                saved.write_text(json.dumps(plugin, ensure_ascii=False), encoding="utf-8")
                content.set_plugin(plugin)
                return self.reply({"ok": True, "plugin": self.server.plugin_public()})
            elif path == "/api/veo/enqueue":
                return self.reply(self.server.veo.enqueue(body.get("text"), body.get("model"), body.get("aspect"), body.get("provider", "chrome")))
            elif path == "/api/veo/start":
                from runner.veo_batch import flow_home_url
                provider = body.get("provider", "chrome")
                flow_url = flow_home_url(body.get("flow_url")) if provider == "chrome" else FLOW_URL
                self.server.veo.start(flow_url, provider)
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
            elif path.startswith("/api/short/"):
                return self.short_action(path, body)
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
            elif path == "/api/video-review/run":
                review_id = store.video_review.enqueue(str(body.get("job_id") or ""), force=True)
                self.server.engine.review_wake.set()
                return self.reply({"ok": True, "id": review_id})
            elif path == "/api/content/review-rules":
                store.save_setting("review_rules", str(body.get("rules") or "").strip()[:6000])
                store.save_setting("review_lock", str(body.get("lock") or "").strip()[:2000])
            elif path == "/api/content/chatgpt-settings":
                store.save_setting("chatgpt_web_model", str(body.get("model") if body.get("model") is not None else "Thinking").strip()[:40])
            elif path == "/api/content/english-run":
                lines = content.split_scene_lines(body.get("text", ""))
                chatgpt = body.get("engine") == "chatgpt"
                runner = self.server.chatgpt_web if chatgpt else self.server.gemini_web
                job = runner.start("english", "", "" if chatgpt else (store.setting("gemini_web_email") or ""),
                                   (store.setting("chatgpt_web_model", "Thinking") if chatgpt else store.setting("gemini_web_model") or ""), lines,
                                                   (str(body.get("style") or ""),
                                                    body.get("aspect") if body.get("aspect") in content.ASPECTS else "16:9",
                                                    # kiểu prompt: chi tiết theo mẫu (mặc định, gửi từng cảnh) hoặc gọn có nhãn
                                                    (body.get("structured") is not False) if body.get("format") == "labels"
                                                    else "detailed",
                                                    body.get("seconds") if body.get("seconds") in content.SECONDS_CHOICES
                                                    else content.DEFAULT_SECONDS,
                                                    body.get("angles") if body.get("angles") in content.ANGLE_CHOICES else 0,
                                                    body.get("library") is True,
                                                    str(store.setting("camera_custom") or "")[:20000],
                                                    content.clean_windows(body.get("windows"))))
                return self.reply({"ok": True, "id": job, "total": len(lines), "engine": "chatgpt" if chatgpt else "gemini"})
            elif path == "/api/projects/create":
                registry = store.characters
                scenes = body.get("scenes")
                if not isinstance(scenes, list) or not scenes:
                    raise ValueError("Chưa có danh sách cảnh để lưu thành dự án.")
                project_id = registry.create_project(body.get("name", ""), body.get("brief", ""),
                                                     body.get("video_url", ""), body.get("script", ""))
                try:
                    registry.add_scenes(project_id, scenes)
                except ValueError:
                    registry.delete_project(project_id)
                    raise
                return self.reply({"ok": True, "project": registry.project(project_id)})
            elif path == "/api/projects/delete":
                store.characters.delete_project(body["id"])
            elif path == "/api/characters/extract":
                project, scene_ids, scenes = store.characters.scene_inputs(body["project_id"])
                if not scenes:
                    raise ValueError("Dự án chưa có cảnh nào.")
                chatgpt = body.get("engine") == "chatgpt"
                runner = self.server.chatgpt_web if chatgpt else self.server.gemini_web
                job = runner.start("characters", project["script"], "" if chatgpt else (store.setting("gemini_web_email") or ""),
                                   (store.setting("chatgpt_web_model", "Thinking") if chatgpt else store.setting("gemini_web_model") or ""), scenes)
                # Ghi nhớ Scene ID theo đúng thứ tự gửi cho AI: C1 = cảnh đầu tiên lúc gửi, kể cả nếu sau đó sắp xếp lại.
                self.server.character_jobs[job] = (project["id"], scene_ids)
                return self.reply({"ok": True, "id": job, "engine": "chatgpt" if chatgpt else "gemini", "total": len(scenes)})
            elif path == "/api/characters/apply":
                runner = self.server.chatgpt_web if body.get("engine") == "chatgpt" else self.server.gemini_web
                job = runner.snapshot()
                pending = self.server.character_jobs.get(str(body.get("job_id", "")))
                if not pending or job.get("id") != body.get("job_id") or job.get("kind") != "characters":
                    raise ValueError("Không tìm thấy kết quả phân tích nhân vật này (có thể đã lưu rồi).")
                if job.get("busy"):
                    raise ValueError("AI vẫn đang phân tích nhân vật. Đợi xong rồi lưu.")
                if not job.get("result"):
                    raise ValueError(job.get("error") or "Không có kết quả phân tích nhân vật.")
                summary = store.characters.apply_extraction(pending[0], pending[1], job["result"])
                self.server.character_jobs.pop(body["job_id"], None)
                return self.reply({"ok": True, "summary": summary, "missing": job["result"].get("missing", []),
                                   "unknown": job["result"].get("unknown", []), "project": store.characters.project(pending[0])})
            elif path == "/api/characters/add":
                made = store.characters.add_character(body["project_id"], body.get("name", ""), body.get("description", ""),
                                                      body.get("image_prompt", ""))
                return self.reply({"ok": True, **made})
            elif path == "/api/characters/update":
                store.characters.update_character(body["id"], body.get("name"), body.get("description"), body.get("image_prompt"))
            elif path == "/api/characters/asset":
                # Ảnh nhân vật lấy từ thư viện / tải lên / tải từ Flow. approve=True: dùng luôn làm ảnh Master.
                origin = body.get("origin") if body.get("origin") in ("flow", "upload", "library") else "library"
                asset = store.characters.add_asset(body["character_id"], body["token"], origin)
                if body.get("approve") is True:
                    store.characters.approve_asset(asset)
                return self.reply({"ok": True, "asset_id": asset})
            elif path == "/api/characters/approve":
                store.characters.approve_asset(body["asset_id"])
            elif path == "/api/characters/lock":
                store.characters.set_locked(body["id"], body.get("locked") is True)
            elif path == "/api/characters/delete":
                store.characters.delete_character(body["id"])
            elif path == "/api/scenes/characters":
                store.characters.set_scene_characters(body["scene_id"], body.get("character_ids", []), source="manual")
            elif path == "/api/content/web-login" and self.server.shared.enabled:
                self.server.open_shared_login(store.setting("gemini_web_email") or "")
            elif path == "/api/content/web-login":
                if body.get("engine") == "chatgpt":
                    self.server.chatgpt_web.open_login()
                else:
                    self.server.gemini_web.open_login(store.setting("gemini_web_email") or "")
            elif path == "/api/content/web-take":
                (self.server.chatgpt_web if body.get("engine") == "chatgpt" else self.server.gemini_web).take_now()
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
            elif path == "/api/content/web-stop":
                (self.server.chatgpt_web if body.get("engine") == "chatgpt" else self.server.gemini_web).cancel()
            elif path.startswith("/api/muse-training/"):
                return self.training_action(path[len("/api/muse-training/"):], body)
            elif path.startswith("/api/references/"):
                if not self.can("reference_studio"):
                    return self.reply({"error": self.REFERENCE_DENIED}, 403)
                return self.reference_action(path[len("/api/references/"):], body)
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
    except Exception:
        instance.close()
        raise
    return server, engine, instance


def stop_runner(server, engine, instance, wait=None):
    """Dừng nhận tác vụ mới, đợi tác vụ đang chạy (tối đa `wait` giây; None = đợi hết), đóng mọi Chrome."""
    import time
    server.agents.close()
    threads = engine.shutdown()
    deadline = None if wait is None else time.monotonic() + wait
    try:
        for thread in threads:
            thread.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
    except KeyboardInterrupt:
        pass
    finally:
        engine.close_browsers()
        server.gemini_web.close()
        server.chatgpt_web.close()
        server.claude_web.close()
        server.server_close()
        instance.close()


def main():
    for flag in ("--pick-folder", "--pick-video", "--pick-plugin"):  # bản cài đặt: HanaMedia.exe --pick-… mở hộp chọn
        if flag in sys.argv:
            import folder_picker
            index = sys.argv.index(flag)
            return folder_picker.main(sys.argv[index + 1] if len(sys.argv) > index + 1 else None, video=flag == "--pick-video",
                                      plugin=flag == "--pick-plugin", multi="--multi" in sys.argv)
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()
    try:
        server, engine, instance = start_runner(args.port)
    except RuntimeError as error:
        print(error)
        return 1
    except OSError:
        print("Không mở được bộ chạy. Có thể tool đã mở; kiểm tra http://127.0.0.1:8765")
        return 1
    print(f"Reelix {APP_VERSION}: " + server.origin)
    print("Dữ liệu: " + str(DATA))
    print("Giữ cửa sổ này mở khi đang tạo video. Ctrl+C: dừng nhận thêm và đợi tác vụ đang chạy.")
    if not args.no_open:
        webbrowser.open(server.origin)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Đang đợi tác vụ hiện tại kết thúc. Ctrl+C lần nữa: thoát ngay; phải kiểm tra các tác vụ đã gửi.")
    finally:
        stop_runner(server, engine, instance)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
