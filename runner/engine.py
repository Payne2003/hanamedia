import logging
import contextlib
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from .flow import FlowImageSession, chrome_profile_arguments, default_chrome_profile
from .gemini_web import chrome_executable

_LOG = logging.getLogger(__name__)

from .flow import FLOW_URL  # noqa: E402  (flow.google.com)
FLOW_LOGIN = object()  # yêu cầu đặc biệt trong hàng đợi Flow: mở Chrome thường để đăng nhập
FLOW_CLOSE = object()  # đóng Chrome Flow do tool điều khiển (nhường hồ sơ Google chung)
from .health import HealthMonitor

from . import hardware  # noqa: E402

SERVER_STREAK = 3      # số lần Muse lỗi máy chủ liền nhau ở cùng tài khoản thì cho tài khoản nghỉ
SERVER_REST = 3 * 3600  # nghỉ 3 giờ rồi tự dùng lại
MAX_PARALLEL = hardware.HARD_CAP  # trần tuyệt đối; mỗi máy tự tính mức tối đa của mình (Engine.max_parallel)
from .muse import MuseBrowser, MuseFailure
from .video_tools import VideoError, needs_upscale, probe, size_for, stitch, target_size, upscale
from .video_tools import request_spec


NETWORK_ERRORS = ("ERR_INTERNET_DISCONNECTED", "ERR_NETWORK_CHANGED", "ERR_NAME_NOT_RESOLVED", "ERR_PROXY_CONNECTION_FAILED",
                  "ERR_CONNECTION_RESET", "ERR_CONNECTION_CLOSED", "ERR_CONNECTION_TIMED_OUT", "ERR_CONNECTION_REFUSED",
                  "ERR_ADDRESS_UNREACHABLE", "ERR_TIMED_OUT", "ERR_NETWORK_ACCESS_DENIED", "ERR_TUNNEL_CONNECTION_FAILED")


def network_error(error):
    """Lỗi do mất mạng / đổi mạng (không phải do Muse hay Chrome)."""
    text = f"{type(error).__name__} {error}"
    return any(code in text for code in NETWORK_ERRORS)


class Engine:
    # Số Chrome được mở cùng lúc, máy nhiều nhân thì nhiều hơn: 20 tài khoản mở dồn một lượt làm máy nghẽn, trang Muse quá giờ
    OPEN_AT_ONCE = max(3, min(6, (os.cpu_count() or 2) // 3))
    OPEN_HOLD = 45.0  # giây: đăng nhập lâu hơn (chờ mã OTP) thì nhường lượt mở cho tài khoản khác
    NETWORK_WAIT = 30  # giây chờ sau khi mất mạng rồi mới giao tác vụ tiếp

    def __init__(self, store, data):
        self.store, self.data = store, Path(data)
        store.on_rotate = self._on_rotate  # Chạy theo lượt: tài khoản vừa nhận proxy → đóng Chrome cũ để mở bằng proxy mới
        self.muse_proxy = store.setting("muse_proxy", "")
        self.muse_proxy_endpoint = self.muse_proxy
        self.muse_proxy_bridge = None
        self.muse_proxy_revision = store.setting("muse_proxy_revision", "")
        from .ai_api import KeyVault
        credentials = KeyVault(self.data).muse_proxy()
        if credentials and credentials.get("endpoint") == self.muse_proxy:
            from .proxy_bridge import ProxyBridge
            self.muse_proxy_bridge = ProxyBridge(self.muse_proxy, credentials["username"], credentials["password"])
            self.muse_proxy = self.muse_proxy_bridge.chrome_url
        self.flow_profile = default_chrome_profile(self.data)
        self.lock = threading.RLock()
        self.server_streak = {}  # tài khoản → số lần Muse lỗi máy chủ liền nhau
        self.place_lock = threading.Lock()  # đặt tên 1.mp4, 2.mp4… không trùng khi nhiều luồng xong cùng lúc
        self.changed = threading.Event()
        self.enabled = False
        self.closing = False
        self.hardware = hardware.capacity()  # RAM / CPU của máy này → số luồng khuyến nghị
        self.max_parallel = self.parallel_cap()
        self.gpu_name = None  # bộ mã hóa GPU dò ở nền (không chặn lúc mở app)
        threading.Thread(target=self.detect_gpu, daemon=True).start()
        self.auto_plan = False  # app thật bật (start_runner): chia prompt cho tài khoản cả khi bộ chạy chưa bật
        self.limit = 2
        self.headless = False
        self.automatic = True
        self.threads = set()
        self.review_stops = {}
        self.browsers = {}
        self.account_locks = {}
        self.account_proxy_bridges = {}  # account_id -> ((endpoint, username, password), ProxyBridge)
        self.account_pool_proxy = {}  # account_id -> profile_id hiện đang dùng khi proxy_mode == 'pool'
        self.account_pool_failed = {}  # account_id -> set(profile_id vừa lỗi khi chạy)
        from .power import KeepAwake
        self.awake = KeepAwake()  # máy không tự ngủ khi đang tạo video (chỉ gọi từ luồng supervise)
        self.quota_next = time.monotonic() + 120.0  # tự hỏi Muse hạn mức: chờ 2 phút sau khi mở app (đang kiểm tra phiên)
        self.network_pause = 0.0  # mất mạng (đổi VPN, rớt Wi-Fi): tạm không giao tác vụ mới tới thời điểm này  # mở Chrome / đăng nhập / mở tab của một tài khoản: mỗi lúc một luồng
        self.window_slots = {}  # Chrome đang mở -> ô của nó trên màn hình (chế độ cửa sổ nhỏ)
        self.open_gate = threading.BoundedSemaphore(self.OPEN_AT_ONCE)
        self.login_all_status = ""
        self.login_all_running = False
        self.flow_downloads = self.data / "flow-downloads"
        self.flow_downloads.mkdir(parents=True, exist_ok=True)
        self.flow_requests = queue.Queue()
        self.flow_launcher = subprocess.Popen
        self.flow_closed = threading.Event()
        self.gate = None  # SharedProfile khi bật "Tài khoản chung"
        self.license_ok = lambda: True  # AppServer thay bằng kiểm tra bản quyền
        self.reference_ok = lambda: True  # AppServer: chỉ tài khoản có chức năng Reference Studio mới tạo ảnh / QC
        self.google_key = lambda: ""  # AppServer: khóa Google API (Veo 3) để tạo ảnh tham chiếu bằng Google API
        self.muse_key = lambda: ""  # AppServer: khóa Muse API (Meta Model API) — chạy video / ảnh không cần Chrome
        self.muse_key_for = lambda choice: self.muse_key()  # AppServer: khóa của đúng nguồn API đã đặt việc (muse_api.CHOICES)
        self.api_pause = 0.0  # Muse API báo giới hạn tốc độ: tạm không gửi prompt mới tới lúc này
        self.api_note = ""  # lý do tạm dừng Muse API (hiện trên hàng đợi Studio)
        self.api_resume = None  # video API đặt từ lần mở trước, còn chờ tải (xem resume_api_jobs)
        self.ref_flow_pause = 0.0  # Flow cần đăng nhập / CAPTCHA / hết tín dụng: tạm không mở lại Chrome tới lúc này
        self.flow_busy = False
        self.flow_status = ("Sẵn sàng mở Flow · hồ sơ Chrome riêng của tool" if (self.flow_profile.parent / "Local State").exists()
                            else "Chưa đăng nhập Google Flow: vào Cài đặt → Google Flow → Đăng nhập")
        self.flow_thread = threading.Thread(target=self.flow_worker, daemon=True)
        self.flow_thread.start()
        # Hậu kỳ trên máy (nâng độ phân giải, tự ghép) — một luồng riêng, không chiếm luồng/tài khoản Muse.
        self.post_requests = queue.Queue()
        self.post_status = ""
        for job_id in self.store.post_pending():  # khởi động lại: làm tiếp phần nâng độ phân giải còn dở
            self.post_requests.put(job_id)
        if self.store.stitch_candidates():
            self.post_requests.put("")
        self.post_thread = threading.Thread(target=self.post_worker, daemon=True)
        self.post_thread.start()
        self.store.recover()
        self.health = HealthMonitor(self)
        self.supervisor = threading.Thread(target=self.supervise, daemon=True)
        self.supervisor.start()
        self.qc_wake = threading.Event()
        self.qc_thread = threading.Thread(target=self.qc_worker, daemon=True)
        self.qc_thread.start()
        self.review_wake = threading.Event()
        try:
            self.store.video_review.recover()
        except Exception:
            pass
        self.review_thread = threading.Thread(target=self.video_review_worker, daemon=True)
        self.review_thread.start()

    # ---- Proxy riêng cho từng tài khoản Muse -------------------------------------------------------------------------
    def _close_account_proxy_bridge(self, account_id):
        with self.lock:
            entry = self.account_proxy_bridges.pop(account_id, None)
        if entry:
            try:
                entry[1].close()
            except Exception:
                pass

    def _chrome_proxy_for(self, account_id, endpoint, username="", password=""):
        endpoint = str(endpoint or "").strip()
        if not endpoint:
            self._close_account_proxy_bridge(account_id)
            return ""
        if not username:
            self._close_account_proxy_bridge(account_id)
            return endpoint
        key = (endpoint, username, password)
        with self.lock:
            existing = self.account_proxy_bridges.get(account_id)
            if existing and existing[0] == key:
                return existing[1].chrome_url
        from .proxy_bridge import ProxyBridge
        bridge = ProxyBridge(endpoint, username, password)
        old = None
        with self.lock:
            if self.closing:
                try:
                    bridge.close()
                except Exception:
                    pass
                return ""
            prev = self.account_proxy_bridges.get(account_id)
            if prev and prev[0] == key:
                # Luồng khác đã vừa tạo cùng cầu nối
                try:
                    bridge.close()
                except Exception:
                    pass
                return prev[1].chrome_url
            old = prev[1] if prev else None
            self.account_proxy_bridges[account_id] = (key, bridge)
        if old:
            try:
                old.close()
            except Exception:
                pass
        return bridge.chrome_url

    def proxy_for_account(self, account_or_id):
        """Trả về chuỗi --proxy-server cho Chrome của tài khoản Muse này (hỗ trợ proxy riêng từng tài khoản)."""
        if isinstance(account_or_id, dict):
            account_id = account_or_id["id"]
            try:
                account = self.store.account(account_id)
            except ValueError:
                account = account_or_id
        else:
            account_id = str(account_or_id)
            account = self.store.account(account_id)
        mode = (account.get("proxy_mode") or "default").strip()
        if mode == "briefing":  # Chạy theo lượt: đang huấn luyện kịch bản bằng proxy của lượt
            mode = "profile" if (account.get("proxy_profile_id") or "").strip() else "default"
        if mode == "direct":
            self._close_account_proxy_bridge(account_id)
            return ""
        if mode == "profile":
            pid = (account.get("proxy_profile_id") or "").strip()
            if not pid:
                raise MuseFailure("Tài khoản chưa chọn proxy trong danh sách Proxy của tôi.")
            from .ai_api import KeyVault
            from .proxy_profiles import ProxyProfiles
            prof = ProxyProfiles(self.store, KeyVault(self.data)).resolve_profile(pid)
            if not prof:
                raise MuseFailure("Proxy đã gắn cho tài khoản này không còn tồn tại. Mở Chi tiết tài khoản để chọn lại.")
            if prof["revoked"] or prof["expired"]:
                raise MuseFailure(f"Proxy «{prof['name']}» của tài khoản này đã hết hạn hoặc bị thu hồi. Gia hạn hoặc chọn proxy khác.")
            return self._chrome_proxy_for(account_id, prof["endpoint"], prof["username"], prof["password"])
        if mode == "pool":
            from .ai_api import KeyVault
            from .proxy_profiles import ProxyProfiles
            profiles = ProxyProfiles(self.store, KeyVault(self.data))
            with self.lock:
                current_pid = self.account_pool_proxy.get(account_id)
                failed_pids = set(self.account_pool_failed.get(account_id) or ())
                other_active = {pid for aid, pid in self.account_pool_proxy.items() if aid != account_id and pid}
            prof = None
            if current_pid and current_pid not in failed_pids:
                cand = profiles.resolve_profile(current_pid)
                if cand and not cand["revoked"] and not cand["expired"]:
                    prof = cand
            if prof is None:
                prof = profiles.pick_pool_proxy(exclude_ids=failed_pids, prefer_unused_by=other_active)
                if prof is None and failed_pids:
                    # Đã thử hết vòng pool: xóa lịch sử lỗi cũ của tài khoản này và chọn lại proxy khả dụng nhất
                    with self.lock:
                        self.account_pool_failed.pop(account_id, None)
                    prof = profiles.pick_pool_proxy(prefer_unused_by=other_active)
            if prof is None:
                self._close_account_proxy_bridge(account_id)
                with self.lock:
                    self.account_pool_proxy.pop(account_id, None)
                raise MuseFailure("Proxy Pool chưa có proxy khả dụng. Mở Tài khoản → Proxy hàng loạt để nhập thêm proxy.")
            with self.lock:
                self.account_pool_proxy[account_id] = prof["id"]
            return self._chrome_proxy_for(account_id, prof["endpoint"], prof["username"], prof["password"])
        if mode == "custom":
            endpoint = (account.get("proxy_endpoint") or "").strip()
            if not endpoint:
                self._close_account_proxy_bridge(account_id)
                return ""
            from .ai_api import KeyVault
            cred = KeyVault(self.data).account_proxy(account_id)
            username = cred.get("username", "") if cred.get("endpoint") == endpoint else ""
            password = cred.get("password", "") if cred.get("endpoint") == endpoint else ""
            return self._chrome_proxy_for(account_id, endpoint, username, password)
        # default: dùng proxy chung của Muse (nếu có) hoặc kết nối hệ thống
        self._close_account_proxy_bridge(account_id)
        return self.muse_proxy

    def rotate_account_proxy(self, account_id, reason=""):
        """Khi tài khoản ở chế độ 'pool' gặp lỗi mạng / proxy: đánh dấu proxy cũ lỗi, đóng riêng Chrome của tài khoản này
        để lần mở tiếp theo tự chuyển sang proxy sống kế tiếp trong Pool (không ảnh hưởng các tài khoản khác)."""
        try:
            acc = self.store.account(account_id)
        except ValueError:
            return False
        if (acc.get("proxy_mode") or "default").strip() != "pool":
            return False
        with self.lock:
            old_pid = self.account_pool_proxy.pop(account_id, None)
            if old_pid:
                self.account_pool_failed.setdefault(account_id, set()).add(old_pid)
        if old_pid:
            try:
                from .ai_api import KeyVault
                from .proxy_profiles import ProxyProfiles
                ProxyProfiles(self.store, KeyVault(self.data)).mark_runtime_failure(old_pid, reason)
            except Exception:
                pass
        self.reset_account_browser(account_id, clear_pool_history=False)
        return bool(old_pid)

    def _on_rotate(self, account_ids):
        for account_id in account_ids:
            threading.Thread(target=self.reset_account_browser, args=(account_id,), daemon=True).start()
        if hasattr(self, "changed"):
            self.changed.set()

    def reset_account_browser(self, account_id, clear_pool_history=True):
        """Đóng Chrome đang giữ và cầu nối proxy cũ của tài khoản (khi đổi proxy) để lần mở sau dùng ngay proxy mới."""
        with self.lock:
            browser = self.browsers.pop(account_id, None)
            self.account_pool_proxy.pop(account_id, None)
            if clear_pool_history:
                self.account_pool_failed.pop(account_id, None)
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        self._close_account_proxy_bridge(account_id)

    # ---- Agent kiểm duyệt video --------------------------------------------------------------------------------------
    def video_review_worker(self):
        """Lần lượt kiểm duyệt video vừa tải (Agent có thị giác). Không đạt → tự đưa prompt về hàng chờ (theo cài đặt)."""
        while not self.closing:
            review = None
            try:
                review = self.store.video_review.claim()
                if review:
                    self.store.video_review.run_one(review)  # không đạt: prompt về hàng chờ, bộ điều phối tự nhận
                    self.changed.set()
            except Exception:
                pass
            if not review:
                self.review_wake.wait(3)
                self.review_wake.clear()

    # ---- Agent QC ảnh tham chiếu (Reference Studio) ------------------------------------------------------------------
    def qc_worker(self):
        """Lần lượt QC ảnh Master / ảnh cảnh mới (gọi API AI người dùng chọn). Lỗi được ghi vào báo cáo QC, không gọi lại."""
        while not self.closing:
            job = None
            try:
                job = self.store.references.qc.claim() if self.reference_ok() else None
                if job:
                    self.store.references.qc.run_one(job)
                    self.changed.set()
            except Exception:
                pass
            if not job:
                self.qc_wake.wait(3)
                self.qc_wake.clear()

    # ---- hậu kỳ --------------------------------------------------------------------------------------------------
    def post_worker(self):
        """Nâng độ phân giải video vừa tải (thay file gốc) rồi ghép các lượt đã xong hết cảnh. Sau khi khởi động lại,
        tự làm tiếp phần còn dở."""
        while not self.closing:
            try:
                item = self.post_requests.get(timeout=2)
            except queue.Empty:
                continue
            if item is None:
                return
            try:
                if item.startswith("stitch:"):
                    self.stitch_batch(item[7:], manual=True)
                else:
                    if item:
                        self.post_job(item)
                    for batch in self.store.stitch_candidates():
                        self.stitch_batch(batch)
            except Exception:
                self.post_status = "Hậu kỳ gặp lỗi không mong muốn. Video tải về vẫn còn nguyên."
            finally:
                self.changed.set()

    def post_job(self, job_id):
        """Video tải về nhỏ hơn độ phân giải đã chọn thì phóng lên và THAY file gốc (chỉ giữ một bản đúng chất lượng đã
        chọn, cùng tên "Prompt N.mp4")."""
        job = self.store.job_post_info(job_id)
        if not job or job["status"] != "done" or not job["resolution"] or not job["output"]:
            return
        source = Path(job["output"])
        try:
            self.store.set_post(job_id, "running")
            info = probe(source)
            size = size_for(job["aspect"], job["resolution"], info)
            if not needs_upscale(info, size):
                self.store.set_post(job_id, f"ok:{info['width']}x{info['height']}")
                return
            self.post_status = f"Đang nâng {source.name} lên {job['resolution']}"
            temporary = upscale(source, source.with_name(f"{source.stem} ({job['resolution']}).mp4"), size,
                                video_args=self.video_args())
            os.replace(temporary, source)  # một file duy nhất: bản đúng chất lượng đã chọn
            self.store.set_post(job_id, f"upscaled:{size[0]}x{size[1]}", str(source))
        except (VideoError, OSError) as error:
            self.store.set_post(job_id, "error:" + (str(error) if isinstance(error, VideoError)
                                                    else "Không đọc/ghi được file video."))
        finally:
            self.post_status = ""

    def stitch_batch(self, batch, manual=False):
        """Ghép các cảnh đã xong của một lượt theo thứ tự cảnh (ưu tiên bản đã nâng độ phân giải)."""
        all_scenes = self.store.batch_scenes(batch)
        target_scenes = [s for s in all_scenes if s.get("status") == "done"] if manual else all_scenes
        if len(target_scenes) < 2:
            self.store.set_stitch(batch, "error", error="Cần ít nhất 2 cảnh đã xong (còn file trên máy) để ghép.")
            return
        sources, missing = [], []
        for idx, scene in enumerate(target_scenes):
            raw_ord = scene.get("ordinal")
            ordinal = (int(raw_ord) + 1) if raw_ord is not None else (idx + 1)
            chosen = None
            if scene.get("status") == "done":
                for cand in (scene.get("upscaled_output"), scene.get("output")):
                    if cand and Path(cand).is_file():
                        chosen = Path(cand)
                        break
            if chosen is None:
                missing.append(ordinal)
            else:
                sources.append(chosen)
        if missing:
            listed = ", ".join(str(n) for n in missing[:10])
            suffix = "…" if len(missing) > 10 else ""
            self.store.set_stitch(
                batch,
                "error",
                error=f"Thiếu {len(missing)} cảnh chưa xong hoặc mất file trên máy (cảnh {listed}{suffix}). Không ghép thiếu cảnh.",
            )
            return
        first = target_scenes[0]
        size = target_size(first["aspect"], first["resolution"]) if first["resolution"] else None
        parent = sources[0].parent  # thư mục dự án / thư mục lưu; video cũ nằm trong huy-<id> thì ghép ra thư mục cha
        root = parent.parent if parent.name.startswith("huy-") else parent
        project = str(first.get("folder") or "").strip()
        stem = (f"{project} - Video ghép ({len(sources)} cảnh)" if project and root.name == project
                else f"Video ghép {time.strftime('%Y-%m-%d %H%M')} ({len(sources)} cảnh)")
        destination = root / f"{stem}.mp4"
        if destination.exists():
            batch_tag = re.sub(r"[^A-Za-z0-9_-]", "", str(batch or ""))[:6] or "2"
            candidate = root / f"{stem} [{batch_tag}].mp4"
            counter = 2
            while candidate.exists():
                candidate = root / f"{stem} [{batch_tag}-{counter}].mp4"
                counter += 1
            destination = candidate
        try:
            self.store.set_stitch(batch, "running")
            self.post_status = f"Đang ghép {len(sources)} cảnh thành một video"
            output = stitch(sources, destination, size, video_args=self.video_args())
            self.store.set_stitch(batch, "done", str(output))
        except (VideoError, OSError) as error:
            self.store.set_stitch(batch, "error", error=str(error) if isinstance(error, VideoError)
                                  else "Không đọc/ghi được file video.")
        finally:
            self.post_status = ""

    def stitch_now(self, batch):
        if not any(s["status"] == "done" for s in self.store.batch_scenes(batch)):
            raise ValueError("Lượt này chưa có cảnh nào xong.")
        self.post_requests.put("stitch:" + batch)

    def launch(self, function, *args):
        def wrapped():
            try:
                function(*args)
            finally:
                with self.lock:
                    self.threads.discard(threading.current_thread())
                self.changed.set()
        thread = threading.Thread(target=wrapped, daemon=True)
        with self.lock:
            self.threads.add(thread)
        thread.start()

    def parallel_cap(self):
        """Số tài khoản (Chrome) chạy cùng lúc: người dùng tự chọn trong Cài đặt, không chọn thì theo RAM / CPU."""
        value = self.store.setting("max_accounts", 0)
        if type(value) is int and 1 <= value <= hardware.USER_CAP:
            return value
        return self.hardware["max_threads"]

    def set_max_accounts(self, value):
        """0 = theo khuyến nghị của máy. Bộ chạy đang bật thì áp dụng ngay (thêm / bớt tài khoản chạy cùng lúc)."""
        if type(value) is not int or not 0 <= value <= hardware.USER_CAP:
            raise ValueError(f"Chọn từ 1 đến {hardware.USER_CAP} tài khoản (hoặc 0 = theo máy).")
        self.store.save_setting("max_accounts", value)
        with self.lock:
            self.max_parallel = self.parallel_cap()
            if self.enabled:
                self.limit = self.max_parallel
            else:
                self.limit = min(self.limit, self.max_parallel)
            self.changed.set()
        return self.max_parallel

    def start(self, limit, headless, automatic=True):
        if type(limit) is not int or not 1 <= limit <= self.max_parallel or type(headless) is not bool or type(automatic) is not bool:
            raise ValueError(f"Máy này chạy tối đa {self.max_parallel} luồng (tài khoản cùng lúc).")
        destination = self.store.setting("output_folder")
        if not destination or not Path(destination).is_dir():
            raise ValueError("Chọn thư mục lưu trước khi chạy.")
        with self.lock:
            if self.closing:
                raise ValueError("Bộ chạy đang tắt.")
            self.limit, self.headless, self.enabled = limit, headless if automatic else False, True
            self.automatic = automatic
            self.changed.set()

    def pause(self):
        with self.lock:
            self.enabled = False

    def create_flow_image(self, prompt):
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20000:
            raise ValueError("Nhập một prompt ảnh từ 1 đến 20.000 ký tự.")
        with self.lock:
            if self.closing:
                raise ValueError("Bộ chạy đang tắt.")
            if self.flow_busy:
                raise ValueError("Flow đang chuẩn bị prompt khác. Đợi một chút rồi thử lại.")
            self.flow_busy = True
            self.flow_status = "Đang mở Flow và điền prompt ảnh"
            self.flow_requests.put(prompt.strip())

    def queue_flow(self, work):
        with self.lock:
            if self.closing or self.flow_busy:
                raise ValueError("Flow đang bận hoặc bộ chạy đang tắt.")
            self.flow_busy = True
            self.flow_status = "Đang chuẩn bị Chrome cho Veo"
            self.flow_requests.put(work)

    def release_flow(self):
        """Đóng Chrome Flow nếu đang rảnh (gọi từ hồ sơ Google chung)."""
        with self.lock:
            if self.flow_busy:
                return False
            self.flow_closed.clear()
            self.flow_requests.put(FLOW_CLOSE)
        self.flow_closed.wait(15)
        return True

    def open_flow_login(self, flow_url=FLOW_URL):
        with self.lock:
            if self.closing:
                raise ValueError("Bộ chạy đang tắt.")
            if self.flow_busy:
                raise ValueError("Flow đang bận. Đợi một chút rồi thử lại.")
            self.flow_busy = True
            self.flow_status = "Đang mở Chrome thường để đăng nhập Google Flow"
            self.flow_requests.put((FLOW_LOGIN, flow_url))

    def flow_worker(self):
        browser = None
        while not self.closing:
            try:
                prompt = self.flow_requests.get(timeout=0.5)
            except queue.Empty:
                continue
            if prompt is None:
                break
            if prompt is FLOW_CLOSE:
                if browser:
                    browser.close()
                    browser = None
                self.flow_closed.set()
                continue
            if isinstance(prompt, tuple) and prompt[0] is FLOW_LOGIN:
                # Đăng nhập: đóng Chrome do tool điều khiển (cùng hồ sơ) rồi mở Chrome thường để Google cho đăng nhập.
                if browser:
                    browser.close()
                    browser = None
                try:
                    self.flow_launcher([chrome_executable(), *chrome_profile_arguments(self.flow_profile),
                                        "--no-first-run", prompt[1]])
                    self.flow_status = (f"Đã mở Chrome thường với hồ sơ {self.flow_profile.name}. Đăng nhập Google, thấy trang Flow "
                                        "thì đóng hẳn cửa sổ đó.")
                except Exception as error:
                    self.flow_status = f"Không mở được Chrome: {error}"
                finally:
                    with self.lock:
                        self.flow_busy = False
                continue
            try:
                if callable(prompt):
                    if browser:
                        browser.close()
                        browser = None
                    try:
                        if self.gate:
                            self.gate.take("Flow")
                    except Exception as error:
                        self.flow_status = str(error)
                        prompt(cancel=True)
                    else:
                        prompt()
                    continue
                if browser is not None and self.gate and self.gate.enabled and self.gate.holder != "Flow":
                    browser.close()  # phần khác đã dùng hồ sơ chung: Chrome Flow cũ đã bị đóng
                    browser = None
                if browser is None:
                    if self.gate:
                        self.gate.take("Flow")
                    browser = FlowImageSession(self.flow_profile, self.flow_downloads)
                self.flow_status = "Flow đang mở; đăng nhập nếu được yêu cầu"
                browser.prompt(prompt)
                self.flow_status = "Prompt đã điền trong Flow. Chọn Hình ảnh, tạo rồi tải ảnh xuống."
            except Exception as error:
                self.flow_status = str(error)
            finally:
                with self.lock:
                    self.flow_busy = False
        if browser:
            browser.close()

    def detect_gpu(self):
        try:
            self.gpu_name = hardware.gpu_encoder()
        except Exception:
            self.gpu_name = None

    def video_args(self):
        """Mã hóa bằng GPU khi máy có và người dùng không tắt; không thì CPU."""
        if self.gpu_name and self.store.setting("gpu_encode", True) is not False:
            return hardware.ENCODERS[self.gpu_name][1]
        return None

    def supervise(self):
        planned = 0.0
        while not self.closing:
            with self.lock:
                working = bool(self.threads) or self.enabled
            if working and not self.threads:
                try:
                    working = self.store.has_waiting()  # bộ chạy bật và còn prompt chờ (vd đang chờ mạng): vẫn giữ máy thức
                except Exception:
                    pass
            self.awake.set(working)
            try:
                # Nhận việc (truy vấn CSDL, lập kế hoạch ảnh) NGOÀI khóa của bộ chạy: giao diện hỏi trạng thái (snapshot) cần
                # khóa này mỗi giây; giữ khóa lúc lập kế hoạch nhiều dự án làm cả app bị giật. Chỉ luồng này nhận việc.
                pair = None
                if self.license_ok() and time.monotonic() >= self.network_pause:
                    # Ảnh tham chiếu (Reference Studio) trước video: prompt video của dự án đó còn chờ ảnh. Chỉ tạo ảnh
                    # khi người dùng đã bấm "Tự động tạo & gán" (lượt chạy của dự án), không phụ thuộc nút Chạy video.
                    if self.reference_ok():
                        pair = self.claim_reference_work()
                    if not pair:
                        if time.monotonic() >= self.quota_next:
                            self.quota_next = time.monotonic() + 60.0
                            try:
                                if self.store.setting("auto_quota", False) is True:
                                    from . import muse_quota
                                    muse_quota.enqueue_due(self.store)  # chỉ tự hỏi Muse hạn mức khi người dùng bật rõ
                            except Exception:
                                pass
                        training = self.store.training.claim()  # Huấn luyện Muse: tin nhắn chữ, khi tài khoản rảnh
                        if training:
                            with self.lock:
                                self.launch(self.work_training, *training, self.headless)
                            pair = training
                    self.resume_api_jobs()  # video API đã trả tiền: tải tiếp dù đã tắt bộ chạy hay đổi về chạy bằng tài khoản
                if not pair:
                    while not self.closing:
                        with self.lock:
                            enabled, limit = self.enabled, self.limit
                        if not (enabled and self.license_ok() and time.monotonic() >= self.network_pause):
                            break
                        if self.api_mode():
                            # Muse API: không cần tài khoản / Chrome; số video gửi cùng lúc theo cài đặt Muse API
                            if time.monotonic() < self.api_pause:
                                break
                            claimed = self.store.claim_api(self.api_threads())
                            if not claimed:
                                break
                            pair = claimed
                            with self.lock:
                                self.launch(self.work_api, claimed, self.store.setting("output_folder"))
                            continue
                        if self.api_chosen():
                            break  # chọn API mà chưa có khóa: đứng chờ khóa (Studio báo lý do), không tự chuyển sang tài khoản Muse
                        claimed = self.store.claim(limit)
                        if not claimed:
                            break
                        pair = claimed
                        with self.lock:
                            self.launch(self.work, *claimed, self.headless, self.store.setting("output_folder"), self.automatic)
            except Exception as error:
                # Một lỗi tạm thời (CSDL bận, đọc giấy phép lỗi...) từng làm chết hẳn luồng điều phối: app vẫn báo
                # "đang chạy" nhưng không bao giờ mở Chrome nữa. Ghi log rồi thử lại sau 2 giây.
                self.log_dispatch_error(error)
                self.changed.wait(2)
                self.changed.clear()
                continue
            if not pair and not self.enabled and self.auto_plan and time.monotonic() - planned > 3:
                # Bộ chạy chưa bật (vừa mở lại app): tự mở lại nick đã hết thời gian giới hạn ngày & chia prompt chờ.
                planned = time.monotonic()
                try:
                    self.store.release_limits()
                    self.store.plan_waiting()
                except Exception:
                    pass  # CSDL bận: lần sau chia lại
            if not pair:
                self.changed.wait(1)
                self.changed.clear()

    @staticmethod
    def alive(browser):
        """Chrome/ChromeDriver còn sống không (người dùng có thể đã tự đóng cửa sổ). Cửa sổ đang điều khiển đã đóng
        nhưng còn tab khác thì chuyển sang tab đó; không còn tab nào thì coi như Chrome đã chết."""
        try:
            handles = browser.driver.window_handles
        except Exception:
            return False
        if not handles:
            return False
        try:
            browser.driver.current_window_handle
            return True
        except AttributeError:
            return True  # driver giả lập trong kiểm thử
        except Exception:
            try:
                browser.driver.switch_to.window(handles[-1])
                return True
            except Exception:
                return False

    def account_lock(self, account_id):
        with self.lock:
            return self.account_locks.setdefault(account_id, threading.Lock())

    def session(self, job, account, headless, target):
        """Phiên Muse cho tác vụ. Một tài khoản chỉ có một Chrome; tài khoản chạy nhiều luồng thì mỗi tác vụ một TAB riêng
        trong Chrome đó (TabRouter). Trên Playwright mỗi luồng có Page độc lập nên mở chat song song ngoài account_lock."""
        lock = self.account_lock(account["id"])
        with lock:
            root = self.root_session(job, account, headless, target)
            router = getattr(root, "router", None)
            if router is None:
                return root
            try:
                handle, fresh = router.acquire()
            except Exception:
                return root
            import copy
            tab = copy.copy(root)  # tab riêng: phase/url/thư mục tải của tác vụ này, dùng chung Chrome và router
            tab.phase = lambda value, job_id=job["id"]: self.store.phase(job_id, value)
            tab.url_seen = MuseBrowser.url_seen
            tab.root = root
            tab.owns_tab = True
            # Tab khác của tài khoản đang chạy: luồng này dùng Đoạn chat phụ riêng, không chờ video của Đoạn chat chính.
            mode = account.get("chat_mode") or "auto"
            tab.side_chat = mode == "side" or (mode == "auto" and router.active() > 1)  # main: luôn Đoạn chat chính
            just_logged_in = bool(getattr(root, "just_logged_in", False))
            root.just_logged_in = False
            is_pw = getattr(getattr(root, "driver", None), "engine_id", "") == "playwright"
            if not is_pw:
                try:
                    if fresh or not tab.session_ready():
                        self.store.phase(job["id"], "Mở tab Muse mới cho luồng này")
                        try:
                            tab.new_chat()
                        except Exception:
                            pass
                        if not tab.session_ready():
                            tab.login(account)
                    elif hasattr(tab, "new_chat") and (tab.side_chat or not just_logged_in):
                        self.store.phase(job["id"], "Mở cuộc trò chuyện Muse mới")
                        tab.new_chat()
                        if not tab.session_ready():
                            tab.login(account)
                except Exception:
                    self.release_tab(tab)
                    raise
                return tab

        # Playwright: mỗi luồng gắn thẳng với Page riêng nên mở Đoạn chat mới / Đoạn chat phụ song song, không chặn nhau.
        try:
            if fresh or not tab.session_ready():
                self.store.phase(job["id"], "Mở tab Muse mới cho luồng này")
                try:
                    tab.new_chat()
                except Exception:
                    pass
                if not tab.session_ready():
                    with lock:
                        tab.login(account)
            elif hasattr(tab, "new_chat") and (tab.side_chat or not just_logged_in):
                self.store.phase(job["id"], "Mở cuộc trò chuyện Muse mới")
                tab.new_chat()
                if not tab.session_ready():
                    with lock:
                        tab.login(account)
            return tab
        except Exception:
            self.release_tab(tab)
            raise

    def release_tab(self, browser):
        """Tác vụ xong: trả tab cho tác vụ sau (Chrome vẫn mở)."""
        if browser is not None and hasattr(browser, "clear_download_directory"):
            try:
                browser.clear_download_directory()
            except Exception:
                pass
        if browser is not None and getattr(browser, "owns_tab", False):
            browser.owns_tab = False
            try:
                browser.router.release()
            except Exception:
                pass

    def drop_browser(self, account_id, browser):
        """Phiên hỏng: đóng Chrome của tài khoản — trừ khi tab khác của tài khoản vẫn đang chạy (chỉ trả tab)."""
        root = getattr(browser, "root", browser)
        router = getattr(root, "router", None)
        if router is not None and getattr(browser, "owns_tab", False) and router.active() > 1:
            self.release_tab(browser)
            return
        self.release_tab(browser)
        with self.lock:
            if self.browsers.get(account_id) is root:
                self.browsers.pop(account_id)
        root.close()

    @staticmethod
    def attach_router(browser):
        """Gắn TabRouter (nhiều tab trong một Chrome). Hỗ trợ PlaywrightChromeDriver mặc định và Selenium dự phòng."""
        try:
            from .playwright_driver import PlaywrightChromeDriver, PlaywrightTabRouter
            if isinstance(browser.driver, PlaywrightChromeDriver):
                browser.router = PlaywrightTabRouter(browser.driver)
                return True
            from .tabs import TabRouter
            from selenium.webdriver.remote.webdriver import WebDriver
            if isinstance(browser.driver, WebDriver):
                browser.router = TabRouter(browser.driver)
                return True
        except Exception:
            pass
        browser.router = None
        return False

    SMALL_FROM = 5  # từ số tài khoản này trở lên thì tự dùng cửa sổ Chrome nhỏ (người dùng chưa tự chọn)

    def small_windows(self):
        chosen = self.store.setting("small_chrome", None)
        return chosen if isinstance(chosen, bool) else self.max_parallel >= self.SMALL_FROM

    def arrange_window(self, browser):
        """Cửa sổ nhỏ: cho Chrome vừa mở vào ô trống đầu tiên trên màn hình."""
        if getattr(browser, "headless", False) or not hasattr(browser, "place_window") or not self.small_windows():
            return
        with self.lock:
            self.window_slots = {b: s for b, s in self.window_slots.items() if not getattr(b, "closed", False)}
            used = set(self.window_slots.values())
            slot = next(i for i in range(len(used) + 1) if i not in used)
            self.window_slots[browser] = slot
        browser.place_window(slot, max(self.max_parallel, slot + 1))

    @contextlib.contextmanager
    def opening(self, phase):
        """Xếp hàng mở Chrome mới. Chỉ giữ lượt lúc mở và vào Muse; chạy video thì vẫn song song hết."""
        if not self.open_gate.acquire(blocking=False):
            phase("Chờ tới lượt mở Chrome")
            while not self.open_gate.acquire(timeout=1):
                if self.closing:
                    raise MuseFailure("Bộ chạy đang tắt.", unsent=True)
        once = threading.Lock()

        def leave():
            if once.acquire(blocking=False):
                self.open_gate.release()
        timer = threading.Timer(self.OPEN_HOLD, leave)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            leave()

    def private_target(self, job, browser, target):
        """Trình điều khiển dự phòng (Selenium) nhận video bằng cách nhìn file mới trong thư mục: nhiều tài khoản tải chung
        một thư mục thì nhặt nhầm của nhau, nên mỗi tác vụ tải vào thư mục tạm riêng. Playwright biết file của từng tab."""
        check = getattr(browser, "_is_playwright_driver", None)
        if check and not check():
            return self.download_dir(job)
        return target

    def root_session(self, job, account, headless, target):
        """Chrome của tài khoản (dùng lại nếu còn sống, không thì mở mới và đăng nhập)."""
        phase = lambda value, job_id=job["id"]: self.store.phase(job_id, value)
        with self.lock:
            browser = self.browsers.get(account["id"])
        if browser is not None and getattr(browser, "router", None) is not None and browser.router.active():
            try:
                if browser.driver.window_handles:
                    return browser  # tab khác đang chạy và Chrome còn sống: không chen vào kiểm tra phiên
            except Exception:
                pass  # người dùng đã đóng cả Chrome: mở Chrome mới bên dưới
        if browser is not None and not self.alive(browser):
            with self.lock:
                if self.browsers.get(account["id"]) is browser:
                    self.browsers.pop(account["id"])
            browser.close()
            browser = None
        if browser is not None and getattr(browser, "headless", False) and not headless:
            # Chrome ẩn còn lại từ lần "Chạy ẩn" / kiểm tra trước: người dùng chọn chạy có cửa sổ thì phải mở Chrome hiện.
            with self.lock:
                if self.browsers.get(account["id"]) is browser:
                    self.browsers.pop(account["id"])
            browser.close()
            browser = None
        if browser is not None and getattr(browser, "router", None) is None:
            self.attach_router(browser)  # Chrome mở từ nút Đăng nhập / Kiểm tra: gắn bộ chia tab trước khi chạy
        if browser is None:
            chrome_proxy = self.proxy_for_account(account)
            proxy = {"proxy": chrome_proxy} if chrome_proxy else {}
            if not headless and hasattr(MuseBrowser, "SMALL_WINDOW") and self.small_windows():
                proxy["small"] = True
            with self.opening(phase):
                browser = MuseBrowser(self.data / "profiles" / account["id"], target, headless, phase, **proxy)
                router_acquired = False
                try:
                    if self.attach_router(browser):
                        browser.router.acquire()  # tab đầu tiên: đăng nhập trên tab này
                        router_acquired = True
                    browser.phase = phase
                    self.arrange_window(browser)
                    browser.login(account)
                    browser.just_logged_in = True
                except Exception:
                    if router_acquired and getattr(browser, "router", None) is not None:
                        try:
                            browser.router.release()
                        except Exception:
                            pass
                        router_acquired = False
                    try:
                        browser.close()
                    except Exception:
                        pass
                    raise
                finally:
                    if router_acquired and getattr(browser, "router", None) is not None:
                        try:
                            browser.router.release()  # session() gắn lại tab này cho tác vụ
                        except Exception:
                            pass
            with self.lock:
                if self.closing:
                    should_close = True
                else:
                    self.browsers[account["id"]] = browser
                    should_close = False
            if should_close:
                browser.close()
                raise MuseFailure("Bộ chạy đang tắt.")
            return browser
        if getattr(browser, "router", None) is not None:
            return browser  # nhiều tab: session() tự kiểm tra phiên trên tab của tác vụ
        browser.phase = phase
        self.store.phase(job["id"], "Kiểm tra phiên Muse")
        try:
            ready = browser.session_ready()
        except Exception:
            ready = False
        try:
            if not ready:
                browser.login(account)  # mở lại muse.ai; nếu phiên hết hạn thì đi qua bước OTP như lần đầu
            elif hasattr(browser, "new_chat"):
                self.store.phase(job["id"], "Mở cuộc trò chuyện Muse mới")
                browser.new_chat()  # mỗi prompt một cuộc trò chuyện riêng (đăng nhập ở trên cũng đã mở trang mới)
                if not browser.session_ready():
                    browser.login(account)
        except Exception:
            with self.lock:
                if self.browsers.get(account["id"]) is browser:
                    self.browsers.pop(account["id"])
            try:
                browser.close()
            except Exception:
                pass
            raise
        return browser

    # ---- Muse API (Meta Model API): video Muse Video 2 không cần Chrome / tài khoản Muse -------------------------------
    def api_chosen(self):
        return self.store.setting("muse_method", "browser") == "api"

    def api_mode(self):
        return self.api_chosen() and bool(self.muse_key())

    def api_threads(self):
        value = self.store.setting("muse_api_threads", 2)
        return value if isinstance(value, int) and 1 <= value <= 8 else 2

    def resume_api_jobs(self):
        """Video API đã đặt trước khi tắt app: chỉ hỏi tiếp và tải về, không đặt lại. Danh sách lấy một lần lúc mở app; việc
        nào chưa có khóa của đúng nguồn đã đặt thì chờ tới khi có khóa (lúc vừa mở app khóa chưa kịp nạp)."""
        if self.api_resume is None:
            self.api_resume = self.store.api_resumable()
        for job in [j for j in self.api_resume if self.muse_key_for(str(j.get("api_source") or ""))]:
            self.api_resume.remove(job)
            with self.lock:
                self.launch(self.work_api, job, self.store.setting("output_folder"), self.store.api_video_id(job))

    API_FETCH_HINT = " Bấm «Lấy video đã tạo» để tải lại, không mất thêm lượt."

    @staticmethod
    def quota_wait(error):
        """Hết tiền / hết lượt (402): nghỉ 10 phút, nạp thêm rồi lưu khóa là chạy ngay. Quá tốc độ (429): nghỉ 90 giây."""
        return 600 if getattr(error, "status", 0) == 402 else 90

    def work_api(self, job, folder=None, video_id=""):
        from . import muse_api
        from .muse import compose_request
        store, fetching = self.store, bool(video_id)
        choice = str(job.get("api_source") or "") if fetching else muse_api.choice_of(store)
        source = muse_api.Pinned(store, choice)
        api, name = muse_api.client_from(source), muse_api.provider_name(source)
        try:
            key = self.muse_key_for(choice)
            if not key:
                raise muse_api.MuseAPIError(f"Chưa có khóa {name}. Lưu khóa ở Cài đặt › Video & ảnh bằng API.", "auth",
                                            unsent=not fetching)
            if not video_id:
                legend = self.reference_legend(job) if job.get("images") else ""
                prompt = compose_request(job["prompt"], refs=legend)
                store.phase(job["id"], f"{name}: gửi prompt" + (f" kèm {len(job['images'])} ảnh" if job.get("images") else ""))
                store.submitting(job["id"])  # ghi TRƯỚC khi gửi: lỗi mạng giữa chừng cũng không tự gửi lại
                try:
                    created = api.create_video(key, prompt, job.get("images") or [], job.get("duration") or 10,
                                                    job.get("aspect") or "16:9")
                except muse_api.MuseAPIError as error:
                    if error.unsent:
                        with store.connect() as db:
                            db.execute("UPDATE jobs SET submitted=0 WHERE id=? AND status='running'", (job["id"],))
                    raise
                video_id = str(created["id"])
                store.api_started(job["id"], video_id, choice)
            def progress(value, status):
                store.phase(job["id"], f"{api.name} đang tạo video (~{value}%)" if status == "in_progress"
                            else f"{api.name}: đang xếp hàng tạo video")
            api.wait_video(key, video_id, progress=progress, stop=lambda: self.closing)
            store.phase(job["id"], f"{name}: tải video")
            target = self.download_dir(job, folder)
            file = api.download_video(key, video_id, Path(target) / f"muse-api-{job['id'][:8]}.mp4")
            self.complete(job, target, file, folder)
        except muse_api.MuseAPIError as error:
            if self.closing and not error.unsent:
                return  # tắt app khi đang chờ: lần mở sau tự chạy tiếp (api_resumable)
            if error.unsent and error.kind in ("quota", "server", "network"):
                self.api_pause = time.monotonic() + (self.quota_wait(error) if error.kind == "quota" else 30)
                self.api_note = str(error)[:300]
                store.api_requeue(job["id"], str(error)[:160])
                return
            if error.kind == "auth" and choice == muse_api.choice_of(store):
                self.api_pause = time.monotonic() + 300
                self.api_note = str(error)[:300]
            sent = not error.unsent
            again = self.API_FETCH_HINT if video_id and error.kind != "rejected" else ""
            store.finish(job["id"], error=str(error) + (f" Việc đã gửi {api.name}, không tự gửi lại." if sent else "") + again)
        except Exception as error:
            technical = self.log_error(job, {"id": "muse-api", "label": name}, error)
            store.finish(job["id"], error=f"Lỗi khi chạy {name} ({technical}). Chi tiết trong data/logs/runner.log."
                         + (self.API_FETCH_HINT if video_id else ""))
        finally:
            self.changed.set()

    def reference_legend(self, job):
        try:
            return self.store.references.legend_for(job)
        except Exception:
            return ""

    def work(self, job, account, headless, folder, automatic):
        browser = file = None
        try:
            target = self.download_dir(job, folder)
            browser = self.session(job, account, headless, target)
            target = self.private_target(job, browser, target)
            browser.set_download_directory(target)
            browser.url_seen = lambda url, job_id=job["id"]: self.store.set_source(job_id, url)
            self.store.phase(job["id"], "Chuẩn bị gửi prompt", browser.driver.current_url)
            spec = request_spec(job.get("aspect"), job.get("duration"), job.get("resolution"))
            # Prompt chọn thông số: gửi kèm, và chờ lâu hơn cho 4K (Muse làm 4K / prompt dài thường mất 20–40 phút).
            extra = {"spec": spec, "timeout": 2700 if job.get("resolution") == "4K" else 1800} if spec else {}
            def mark_submitting():
                self.store.submitting(job["id"])
                self.changed.set()  # đánh thức điều phối mở ngay tab song song kế tiếp (nếu tài khoản đặt >1 tab)

            # Gọi tên ảnh đính kèm @Image1… (khung mở đầu / sheet nhân vật) theo hướng dẫn Muse Video 2: video bám sát ảnh hơn
            legend = self.reference_legend(job) if job.get("images") else ""
            if legend and isinstance(browser, MuseBrowser):
                extra["refs"] = legend
            try:
                file = browser.generate(job["prompt"], job["id"], mark_submitting,
                                        automatic=automatic, images=job["images"], **extra)
            except MuseFailure as error:
                if not error.pending or not automatic or not hasattr(browser, "fetch_existing"):
                    raise
                file = self.chase_video(job, browser, error)  # tải được rồi mới nhận prompt tiếp theo
            self.complete(job, target, file, folder)
        except Exception as error:
            known = isinstance(error, MuseFailure)
            technical = self.log_failure(job, account, error) if known else self.log_error(job, account, error)
            message = str(error) if known else (
                f"Bộ chạy gặp lỗi Chrome/trang Muse ({technical}). Chi tiết trong data/logs/runner.log; không tự gửi lại.")
            kind = getattr(error, "kind", "") if known else ""
            if kind == "quota":
                # Hết hạn mức: tạm dừng tài khoản tới ngày đặt lại, chia prompt của nó cho tài khoản khác; Muse không tạo
                # video nên chuyển ngay sang tài khoản khác còn chạy được (chờ nếu đang bận), không còn thì mới đánh lỗi.
                said = re.sub(r"\s+", " ", str(getattr(browser, "muse_said", "") or "")).strip()
                if said:  # giữ nguyên văn câu Muse báo, để biết hết lượt thật hay tool hiểu nhầm
                    self.log_failure(job, account, MuseFailure(f"Muse viết: {said[-300:]}"))
                self.store.mark_limited(account["id"], getattr(error, "until", 0), str(error))
                if self.store.failover_to_other_account(job["id"], account["id"], "tài khoản trước hết hạn mức",
                                                        account_state="limited", refund=True):
                    self.changed.set()
                    return
                self.store.finish(job["id"], error=message, account_state="limited")
                return
            if known and getattr(error, "unsent", False) and self.store.requeue_unsent(job["id"], str(error), "ready",
                                                                                      count=False):
                return
            if kind == "server":
                # Muse lỗi máy chủ liên tục ở cùng tài khoản (thường là hạn mức ẩn / tài khoản bị giới hạn tạm thời):
                # sau SERVER_STREAK lần liền nhau thì cho tài khoản nghỉ SERVER_REST giây, chia prompt cho tài khoản khác.
                streak = self.server_streak[account["id"]] = self.server_streak.get(account["id"], 0) + 1
                limited = False
                if streak >= SERVER_STREAK:
                    self.server_streak[account["id"]] = 0
                    limited = True
                    self.store.mark_limited(account["id"], time.time() + SERVER_REST,
                                            f"Muse lỗi máy chủ {streak} lần liền ở tài khoản này (thường do giới hạn tạm thời "
                                            f"của tài khoản). Tạm nghỉ {SERVER_REST // 3600} giờ, prompt chuyển sang tài khoản khác.")
                if self.store.failover_to_other_account(
                        job["id"], account["id"], "Muse lỗi máy chủ, không tạo video",
                        account_state="limited" if limited else "ready", refund=True):
                    self.changed.set()
                    return
                if not limited and self.store.requeue_failed(job["id"], "Muse báo lỗi máy chủ, không tạo video"):
                    self.changed.set()
                    return
            if known and getattr(error, "pending", False) and automatic:
                if self.store.failover_to_other_account(
                        job["id"], account["id"], "Muse quá lâu không trả video; chuyển tài khoản khác",
                        account_state="ready", refund=False):
                    self.changed.set()
                    return
                if self.store.requeue_failed(
                        job["id"], "Muse quá lâu không trả video; gửi lại (có thể bằng tài khoản khác)", refund=False, limit=1):
                    self.changed.set()
                    return  # vẫn giữ địa chỉ cuộc trò chuyện cũ trong nhật ký; lần chạy mới mở cuộc trò chuyện mới
            if known and getattr(error, "region", False):
                # Muse không tạo video cho tài khoản này ở khu vực của nó: chuyển prompt (và mọi prompt đang chờ) sang
                # tài khoản khác; không giao prompt cho tài khoản này nữa.
                if self.store.reassign_blocked(job["id"], account["id"]):
                    self.changed.set()
                    return
                self.store.set_video_blocked(account["id"])
            dead = not known and any(t in f"{type(error).__name__} {error}" for t in (
                "NoSuchWindow", "InvalidSessionId", "invalid session id", "not connected to DevTools",
                "target window already closed", "web view not found", "chrome not reachable"))
            alive = bool(browser) and not dead and self.alive(browser)
            session_ready = False
            if alive:
                try:
                    session_ready = browser.session_ready()
                except Exception:
                    session_ready = False
            if alive:
                try:
                    self.store.set_source(job["id"], browser.driver.current_url)  # để "Lấy video" sau này
                except Exception:
                    pass
            if browser and not session_ready:
                self.drop_browser(account["id"], browser)
                browser = None
            account_state = error.state if known else "ready"
            if alive and not session_ready:
                account_state = "attention"  # Chrome còn mở nhưng Muse đã đăng xuất: cần người dùng đăng nhập lại
            # Mất mạng TRƯỚC khi gửi: nếu tài khoản dùng Proxy Pool thì tự xoay sang proxy sống khác;
            # không tính là một lần thử (không đốt hết lượt tự chạy lại).
            if not known and network_error(error):
                if self.rotate_account_proxy(account["id"], str(error)[:160]):
                    if self.store.requeue_unsent(job["id"], "Proxy lỗi mạng · đã tự xoay sang proxy khác trong Pool",
                                                 "ready", count=False):
                        return
                self.network_pause = time.monotonic() + self.NETWORK_WAIT
                if self.store.requeue_unsent(job["id"], "Mất kết nối mạng; tự chạy lại khi có mạng (prompt chưa gửi)",
                                             account_state, count=False):
                    return
            # Chrome bị đóng / treo: lần sau mở Chrome mới, KHÔNG dừng tài khoản.
            if not known and self.store.requeue_unsent(job["id"], f"lỗi Chrome trước khi gửi ({technical})", account_state):
                return
            # Chrome tắt ngang SAU khi đã gửi: mở Chrome mới, vào lại đúng cuộc trò chuyện, tải video (không gửi lại).
            if not known and automatic and not alive and self.recover_after_crash(job, account, headless, target, folder):
                return
            # Nếu còn tài khoản Muse khác chạy được (kể cả đang bận — tác vụ sẽ xếp hàng chờ tài khoản đó):
            # KHÔNG đánh lỗi mà đổi sang tài khoản đó; chỉ đánh lỗi khi đã hết mọi tài khoản chạy được.
            refund_cost = (known and not getattr(error, "pending", False)) or not bool(
                self.store.job_state(job["id"]).get("submitted"))
            if self.store.failover_to_other_account(
                    job["id"], account["id"], message, account_state=account_state, refund=refund_cost):
                self.changed.set()
                return
            self.store.finish(job["id"], error=message, account_state=account_state)
            if account_state == "ready" and self.store.failing_streak(account["id"]):
                # 3 tác vụ liền lỗi trên cùng tài khoản: tạm dừng tài khoản, chia prompt đang chờ của nó cho tài khoản khác.
                self.store.set_account(account["id"], "attention",
                                       "3 tác vụ liền bị lỗi trên tài khoản này. Đã tạm dừng và chia prompt cho tài khoản khác; "
                                       "bấm Kiểm tra / Đăng nhập để dùng lại.")
                self.store.plan_waiting()
        finally:
            self.release_tab(browser)
            self.changed.set()

    # ---- ảnh tham chiếu qua Muse (Reference Studio) -------------------------------------------------------------
    def reference_limit(self):
        value = self.store.setting("reference_threads", 1)
        return value if isinstance(value, int) and 1 <= value <= self.max_parallel else 1

    def claim_reference_work(self):
        """Nhận và chạy một việc tạo ảnh tham chiếu theo công cụ đang chọn ở Reference Studio: Muse (tài khoản Muse rảnh)
        hoặc Veo 3 — Google API (luồng riêng) hay Google Flow trong Chrome (luồng Flow, chạy lần lượt trong một cửa sổ)."""
        refs = self.store.references
        engine = refs.engine()
        if engine == "muse" and self.api_mode():
            if time.monotonic() < self.api_pause:
                return None
            claimed = refs.claim(self.reference_limit(), "muse-api")
            if claimed:
                with self.lock:
                    self.launch(self.work_reference_muse_api, claimed[0])
            return claimed
        if engine == "muse" and self.api_chosen():
            return None  # chọn API mà chưa có khóa: chờ khóa, không tự dùng tài khoản Muse
        if engine == "muse":
            reference = self.store.claim_reference(self.reference_limit())
            if reference:
                with self.lock:
                    self.launch(self.work_reference, *reference, self.headless)
            return reference
        if self.store.setting("veo_method", "chrome") == "api":
            claimed = refs.claim(self.reference_limit(), "veo")
            if claimed:
                with self.lock:
                    self.launch(self.work_reference_api, claimed[0])
            return claimed
        if self.flow_busy or self.closing or time.monotonic() < self.ref_flow_pause or not refs.has_waiting():
            return None
        try:
            self.queue_flow(self.reference_flow_run)
        except ValueError:
            return None
        return None

    def work_reference_api(self, task):
        """Một ảnh tham chiếu bằng Google API (Nano Banana), gửi kèm ảnh Master. Không rõ kết quả thì không tự gửi lại."""
        from . import reference_veo
        refs = self.store.references
        try:
            key = self.google_key()
            if not key:
                raise reference_veo.Rejected("Chưa có Google API key. Lưu khóa ở Cài đặt › Veo 3 & Google Flow.")
            refs.phase(task["id"], "Gửi Google API", 20)
            refs.submitting(task["id"], "Veo 3 (Google API)")
            data = reference_veo.generate_api(key, task["prompt"], task.get("input_files") or [], task.get("aspect") or "16:9",
                                              self.store.setting("reference_veo_model", "nano-banana"))
            refs.complete(task["id"], data, f"{task['kind']}-{task['id'][:8]}.png")
            self.qc_wake.set()
        except reference_veo.Unknown as error:
            refs.fail(task["id"], str(error), uncertain=True)
        except Exception as error:  # Google trả lời rõ là không tạo / ảnh hỏng: lỗi, bấm Tạo lại được
            refs.fail(task["id"], str(error)[:500] or "Google API lỗi.")
        finally:
            self.changed.set()

    def work_reference_muse_api(self, task):
        """Một ảnh tham chiếu (Master / ảnh cảnh) bằng Muse Image 2 qua API, gửi kèm ảnh Master. Không tự gửi lại."""
        from . import muse_api
        refs = self.store.references
        api = muse_api.client_from(self.store)
        try:
            key = self.muse_key()
            if not key:
                raise muse_api.MuseAPIError(f"Chưa có khóa {muse_api.provider_name(self.store)}. Lưu khóa ở Cài đặt › Video & ảnh bằng API.", "auth", unsent=True)
            refs.phase(task["id"], f"Gửi {api.name} (Muse Image)", 20)
            refs.submitting(task["id"], muse_api.provider_name(self.store))
            data = api.generate_image(key, task["prompt"], task.get("input_files") or [], task.get("aspect") or "16:9")
            refs.complete(task["id"], data, f"{task['kind']}-{task['id'][:8]}.png")
            self.qc_wake.set()
        except muse_api.MuseAPIError as error:
            if error.unsent and error.kind == "server":
                self.api_pause = time.monotonic() + 30
                self.api_note = str(error)[:300]
            elif error.kind in ("quota", "auth"):
                self.api_pause = time.monotonic() + (self.quota_wait(error) if error.kind == "quota" else 300)
                self.api_note = str(error)[:300]
            if error.unsent:  # Meta báo rõ chưa nhận việc: không tính là đã gửi
                refs.unsubmit(task["id"])
            refs.fail(task["id"], str(error)[:500], unsent=error.unsent and error.kind in ("quota", "server", "network"),
                      uncertain=not error.unsent and error.kind in ("network", "server"))
        except Exception as error:
            refs.fail(task["id"], str(error)[:500] or f"{muse_api.provider_name(self.store)} lỗi.")
        finally:
            self.changed.set()

    def reference_flow_run(self, cancel=False):
        """Chạy trên luồng Flow: tạo lần lượt các ảnh tham chiếu đang chờ bằng Google Flow (một cửa sổ Chrome)."""
        if cancel:
            return
        from .reference_veo import Blocked, FlowImages
        refs = self.store.references
        self.flow_status = "Veo 3 (Google Flow) đang tạo ảnh tham chiếu"

        def claim():
            if self.closing or refs.engine() != "veo" or not self.reference_ok() or not self.license_ok():
                return None
            return refs.claim(1, "veo")
        runner = FlowImages(refs, claim, lambda folder: FlowImageSession(self.flow_profile, folder, FLOW_URL),
                            status=lambda text: setattr(self, "flow_status", text),
                            stop=lambda: self.closing or refs.stopped(),
                            wake=self.qc_wake.set)
        try:
            runner.run()
            self.flow_status = "Veo 3 (Google Flow): đã xong các ảnh đang chờ"
        except Blocked as error:
            self.ref_flow_pause = time.monotonic() + 300
            self.flow_status = f"{error} (tạm dừng tạo ảnh bằng Flow 5 phút)"
        except Exception as error:
            self.ref_flow_pause = time.monotonic() + 60
            self.flow_status = f"Lỗi Google Flow khi tạo ảnh: {error}"[:400]
        finally:
            self.changed.set()

    def reference_session(self, task, account, headless):
        target = self.data / "reference-downloads" / task["id"]
        target.mkdir(parents=True, exist_ok=True)
        browser = self.session({"id": task["id"]}, account, headless, target)
        browser.phase = lambda value, task_id=task["id"]: self.store.references.phase(task_id, value)
        browser.set_download_directory(target)
        browser.url_seen = lambda url, task_id=task["id"]: self.store.references.phase(task_id, "Muse đang tạo ảnh", url=url)
        return browser, target

    def work_reference(self, task, account, headless, fetch=False):
        """Tạo (hoặc lấy lại, fetch=True) một ảnh Master / ảnh cảnh bằng tài khoản Muse đã nhận. Đã gửi lên Muse mà lỗi thì
        KHÔNG tự gửi lại: tác vụ thành lỗi / chưa rõ để người dùng kiểm tra."""
        from . import muse_image  # noqa: F401  (gắn generate_image / fetch_existing_image vào MuseBrowser)
        refs = self.store.references
        browser = target = None
        try:
            browser, target = self.reference_session(task, account, headless)
            if fetch:
                data, _ = browser.fetch_existing_image(task["source_url"], task["prompt"], task.get("aspect") or "16:9")
            else:
                data, _ = browser.generate_image(task["prompt"], lambda: refs.submitting(task["id"]),
                                                 images=task.get("input_files") or [], aspect=task.get("aspect") or "16:9")
            refs.complete(task["id"], data, f"{task['kind']}-{task['id'][:8]}.png")
            self.qc_wake.set()
            refs.release_account(account["id"])
        except Exception as error:
            known = isinstance(error, MuseFailure)
            if known:
                self.log_failure({"id": task["id"]}, account, error)
                message = str(error)
            else:
                message = (f"Lỗi Chrome/trang Muse khi tạo ảnh ({self.log_error({'id': task['id']}, account, error)}). "
                           "Chi tiết trong data/logs/runner.log; không tự gửi lại.")
            unsent = known and getattr(error, "unsent", False)
            uncertain = fetch or not known or getattr(error, "pending", False)
            refs.fail(task["id"], message, unsent=unsent, uncertain=uncertain)
            state = error.state if known else "ready"
            alive = bool(browser) and self.alive(browser)
            ready = False
            if alive:
                try:
                    ready = browser.session_ready()
                except Exception:
                    ready = False
            if browser and not ready:
                self.drop_browser(account["id"], browser)
                browser = None
                if alive:
                    state = "attention"
            if known and getattr(error, "kind", "") == "quota":
                self.store.mark_limited(account["id"], getattr(error, "until", 0), message)
            else:
                refs.release_account(account["id"], state, message[:300] if state != "ready" else "")
        finally:
            self.release_tab(browser)
            if target is not None:
                import shutil
                shutil.rmtree(target, ignore_errors=True)
            self.changed.set()

    def work_training(self, run, account, headless):
        """Gửi tin nhắn huấn luyện cho một tài khoản Muse và lưu câu trả lời. Đã gửi mà lỗi → chưa rõ, không gửi lại."""
        from . import muse_training  # noqa: F401  (gắn send_training vào MuseBrowser)
        training = self.store.training
        browser = target = None
        try:
            target = self.data / "training-downloads" / run["id"]
            target.mkdir(parents=True, exist_ok=True)
            browser = self.session({"id": run["id"]}, account, headless, target)
            browser.phase = lambda value: None
            browser.url_seen = lambda url, run_id=run["id"]: training.url(run_id, url)
            reply = browser.send_training(run["text"], lambda: training.submitting(run["id"]))
            training.complete(run["id"], reply)
            from . import muse_quota
            if muse_quota.is_quota_run(run.get("text")):
                muse_quota.record(self.store, account["id"], reply)
            training.release_account(account["id"])
        except Exception as error:
            known = isinstance(error, MuseFailure)
            message = str(error) if known else (f"Lỗi Chrome/trang Muse khi huấn luyện ({self.log_error({'id': run['id']}, account, error)}).")
            training.fail(run["id"], message)
            state = error.state if known else "ready"
            alive = bool(browser) and self.alive(browser)
            ready = False
            if alive:
                try:
                    ready = browser.session_ready()
                except Exception:
                    ready = False
            if browser and not ready:
                self.drop_browser(account["id"], browser)
                browser = None
                if alive:
                    state = "attention"
            training.release_account(account["id"], state, message[:300] if state != "ready" else "")
        finally:
            self.release_tab(browser)
            if target is not None:
                import shutil
                shutil.rmtree(target, ignore_errors=True)
            self.changed.set()

    def fetch_reference(self, task_id):
        """Nút "Lấy ảnh" của tác vụ chưa rõ kết quả: mở lại cuộc trò chuyện Muse và lấy ảnh đã tạo (không gửi gì mới)."""
        claimed = self.store.references.claim_fetch(task_id)
        self.launch(self.work_reference, *claimed, self.headless, True)

    def download_dir(self, job, folder=None):
        """Chrome tải video THẲNG vào thư mục lưu người dùng đã chọn (không tạo thư mục con). Chưa chọn thư mục lưu thì
        dùng thư mục tạm trong dữ liệu app."""
        if folder:
            try:
                Path(folder).mkdir(parents=True, exist_ok=True)
                return Path(folder)
            except OSError:
                pass  # thư mục lưu không ghi được (ổ rút ra…): tải tạm vào dữ liệu app
        target = self.data / "downloads" / job["id"]
        target.mkdir(parents=True, exist_ok=True)
        return target

    def place(self, job, target, file, folder=None):
        """Video tải xong: chuyển vào <thư mục lưu>/<Tên dự án>/ và đặt tên "Cảnh 01.mp4", "Cảnh 02.mp4"… theo thứ tự
        prompt (tác vụ cũ không có tên dự án thì giữ kiểu cũ 1.mp4 ngay trong thư mục lưu). Không ghi đè (tên đã có thì
        thêm " (2)", " (3)"…) và KHÔNG BAO GIỜ xóa video: đổi tên/chuyển không được thì giữ nguyên file."""
        file = Path(file)
        root = Path(folder) if folder and Path(folder).is_dir() else file.parent  # thư mục lưu đã được tạo khi tải
        number = job["ordinal"] + 1
        project = str(job.get("folder") or "").strip()
        stem = f"Cảnh {number:02d}" if project else str(number)
        if project:
            try:
                (root / project).mkdir(parents=True, exist_ok=True)
                root = root / project
            except OSError:
                pass  # không tạo được thư mục con (tên lạ / ổ chỉ đọc): lưu thẳng vào thư mục lưu
        with self.place_lock:
            final, copy = root / f"{stem}.mp4", 2
            while final.exists() and final != file:
                final, copy = root / f"{stem} ({copy}).mp4", copy + 1
            if file != final:
                try:
                    shutil.move(str(file), str(final))  # khác ổ đĩa (C: → D:) vẫn chuyển được
                except OSError:
                    final = file  # giữ video ở chỗ cũ, không báo lỗi tác vụ
            if Path(final) != file:
                self.drop_duplicate_downloads(file, Path(final))
        temp = Path(target)
        if temp != root and temp.resolve().is_relative_to((self.data / "downloads").resolve()) \
                and not Path(final).resolve().is_relative_to(temp.resolve()):
            shutil.rmtree(temp, ignore_errors=True)  # chỉ xóa thư mục tạm khi video đã nằm ngoài nó
        return final

    @staticmethod
    def drop_duplicate_downloads(original, final):
        """Muse / Chrome đôi khi tải CÙNG một video 2–3 lần («Tên.mp4», «Tên (1).mp4», «Tên (2).mp4») vào thư mục lưu.
        Video đã chuyển vào thư mục dự án thì xóa các bản thừa GIỐNG HỆT từng byte còn sót lại cạnh chỗ tải.
        File khác nội dung (dù trùng tên) hoặc đang tải dở thì giữ nguyên."""
        import filecmp
        original, final = Path(original), Path(final)
        base = re.sub(r" \(\d+\)$", "", original.stem)
        pattern = re.compile(re.escape(base) + r"( \(\d+\))?", re.IGNORECASE)
        removed = []
        try:
            size = final.stat().st_size
            siblings = list(original.parent.iterdir())
        except OSError:
            return removed
        for path in siblings:
            try:
                if (path.suffix.lower() != ".mp4" or not pattern.fullmatch(path.stem) or path == final
                        or not path.is_file() or path.stat().st_size != size
                        or path.with_name(path.name + ".crdownload").exists()
                        or not filecmp.cmp(path, final, shallow=False)):
                    continue
                path.unlink()
                removed.append(path)
            except OSError:
                continue  # file đang bị khóa (Windows) / không đọc được: để nguyên
        return removed

    def complete(self, job, target, file, folder=None):
        self.server_streak.pop(job.get("account_id"), None)  # tạo được video: xoá chuỗi lỗi máy chủ của tài khoản
        final = self.place(job, target, file, folder)
        self.store.finish(job["id"], output=str(final))
        try:
            if self.store.video_review.enqueue(job["id"]):
                self.review_wake.set()
        except Exception:
            pass  # kiểm duyệt lỗi không được làm hỏng kết quả tác vụ
        if job.get("resolution") or self.store.batch_stitch(job["batch"]):
            self.post_requests.put(job["id"])  # nâng độ phân giải / ghép video chạy riêng, không giữ tài khoản Muse

    def recover_after_crash(self, job, account, headless, target, folder=None):
        """Prompt đã gửi, Chrome chết giữa chừng: mở Chrome mới và tự tải video về. True nếu đã xong tác vụ."""
        state = self.store.job_state(job["id"])
        url = str(state.get("source_url") or "")
        # Địa chỉ https://muse.ai/ là cuộc trò chuyện chính của tài khoản (Muse thường để mọi prompt ở đó): vẫn tìm lại được
        # theo prompt. Bỏ qua nó thì mỗi lần Chrome bị đóng là gửi lại cảnh bằng tài khoản khác, mất thêm một lượt.
        if state.get("status") != "running" or not state.get("submitted") or not url.startswith("https://") or self.closing:
            return False
        browser = None
        try:
            self.store.phase(job["id"], "Chrome bị đóng sau khi gửi; mở lại cuộc trò chuyện để lấy video (không gửi lại)")
            browser = self.session(job, account, headless, target)
            target = self.private_target(job, browser, target)
            browser.set_download_directory(target)
            if not hasattr(browser, "fetch_existing"):
                return False
            browser.strict_match = True  # chat chính chứa nhiều prompt giống đoạn đầu: không chắc thì không lấy
            try:
                file = self.chase_video(job, browser, MuseFailure("Chrome bị đóng sau khi gửi.", pending=True), url=url,
                                        first_now=True)
            finally:
                browser.strict_match = False
            self.complete(job, target, file, folder)
            return True
        except Exception as again:
            self.log_failure(job, account, MuseFailure(f"Không lấy lại được video sau khi Chrome bị đóng: {again}"))
            return False
        finally:
            self.release_tab(browser)

    CHASE_ATTEMPTS = 18  # tự tải lại mỗi 10s cho tới khi xong mới dừng
    chase_wait = 10

    def chase_video(self, job, browser, error, url=None, first_now=False):
        """Prompt ĐÃ GỬI mà chưa tải được video (Muse chậm, khung video bị vẽ lại, nút tải chưa hiện): giữ tài khoản,
        tự mở lại đúng cuộc trò chuyện và kiểm tra lại mỗi 10s cho tới khi tải được. KHÔNG gửi lại prompt.
        Chỉ khi vẫn không được mới báo lỗi (khi đó còn nút ⇩ Lấy video)."""
        url = url or browser.driver.current_url
        self.store.set_source(job["id"], url)
        last = error
        for attempt in range(1, self.CHASE_ATTEMPTS + 1):
            if self.closing:
                break
            self.store.phase(job["id"], f"Chưa tải xong video; tự kiểm tra & tải lại sau {int(self.chase_wait)}s "
                                        f"(lần {attempt}/{self.CHASE_ATTEMPTS}, không gửi lại prompt)")
            if not (first_now and attempt == 1):
                time.sleep(self.chase_wait)
            try:
                return browser.fetch_existing(job["id"], url, prompt=job.get("prompt"))
            except MuseFailure as again:
                if not again.pending:
                    raise
                last = again
        raise last

    def fetch(self, job_id):
        """Nút ⇩ Lấy video: mở lại cuộc trò chuyện Muse của tác vụ đã gửi và tải video Muse làm xong muộn."""
        with self.lock:
            if self.closing:
                raise ValueError("Bộ chạy đang tắt.")
            job = self.store.begin_api_fetch(job_id)
            if job:  # video đặt qua API: hỏi lại đúng nhà cung cấp, không cần Chrome / tài khoản Muse
                self.launch(self.work_api, job, self.store.setting("output_folder"), self.store.api_video_id(job))
                return
            job, account = self.store.begin_fetch(job_id, max(self.limit, 1))
            self.launch(self.fetch_work, job, account, self.headless, self.store.setting("output_folder"))

    def fetch_work(self, job, account, headless, folder):
        browser = None
        try:
            target = self.download_dir(job, folder)
            browser = self.session(job, account, headless, target)
            target = self.private_target(job, browser, target)
            browser.set_download_directory(target)
            browser.strict_match = True
            try:
                file = browser.fetch_existing(job["id"], job["source_url"], prompt=job.get("prompt"))
            finally:
                browser.strict_match = False
            final = self.place(job, target, file, folder)
            self.store.finish(job["id"], output=str(final))
            try:
                if self.store.video_review.enqueue(job["id"]):  # như complete(): video lấy muộn cũng được kiểm duyệt
                    self.review_wake.set()
            except Exception:
                pass  # kiểm duyệt lỗi không được làm hỏng kết quả tác vụ
            if job.get("resolution") or self.store.batch_stitch(job["batch"]):
                self.post_requests.put(job["id"])
        except Exception as error:
            message = str(error) if isinstance(error, MuseFailure) else (
                f"Không lấy được video ({self.log_error(job, account, error)}). Bấm ⇩ Lấy video lần nữa.")
            if browser and not self.alive(browser):
                self.drop_browser(account["id"], browser)
                browser = None
            self.store.finish(job["id"], error=message, account_state="ready")
        finally:
            self.release_tab(browser)

    def log_failure(self, job, account, error):
        """Lỗi đã có thông báo (MuseFailure): ghi một dòng vào runner.log (giai đoạn + lời nhắn; không prompt/OTP)."""
        try:
            folder = self.data / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            phase = ""
            try:
                row = [j for j in self.store.snapshot()["jobs"] if j["id"] == job["id"]]
                phase = f" · bước: {row[0]['phase']} ({row[0]['progress']}%)" if row else ""
            except Exception:
                pass
            with (folder / "runner.log").open("a", encoding="utf-8") as handle:
                handle.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] tác vụ {job['id']} · tài khoản "
                             f"{account.get('label') or account['id']}{phase} · {str(error)[:400]}\n")
        except OSError:
            pass
        return ""

    def log_dispatch_error(self, error):
        """Lỗi của vòng điều phối (không thuộc tác vụ nào): ghi tên lỗi + stack vào runner.log, không ghi dữ liệu riêng tư."""
        import traceback
        first = (str(error).strip().splitlines() or [""])[0][:160]
        try:
            folder = self.data / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            stack = "".join(traceback.format_exception(type(error), error, error.__traceback__, limit=12))
            with (folder / "runner.log").open("a", encoding="utf-8") as handle:
                handle.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] điều phối · {type(error).__name__}: {first} "
                             f"(sẽ thử lại)\n{stack}")
        except OSError:
            pass

    def log_error(self, job, account, error):
        """Ghi lỗi kỹ thuật (không ghi prompt, cookie hay OTP) vào data/logs/runner.log; trả về tên lỗi ngắn gọn."""
        import traceback
        name = type(error).__name__
        first = (str(error).strip().splitlines() or [""])[0][:160]
        try:
            folder = self.data / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "runner.log"
            if path.exists() and path.stat().st_size > 2_000_000:
                path.replace(folder / "runner.old.log")
            stack = "".join(traceback.format_exception(type(error), error, error.__traceback__, limit=12))
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] tác vụ {job['id']} · tài khoản "
                             f"{account.get('label') or account['id']} · {name}: {first}\n{stack}")
        except OSError:
            pass
        return f"{name}: {first}" if first else name

    def login(self, account_id, review=False, keep=True, slots=None):
        with self.lock:
            if self.closing:
                raise ValueError("Bộ chạy đang tắt.")
            if len(self.threads) >= (slots or self.limit):
                raise ValueError("Đã đủ số phiên Chrome đồng thời. Đợi một tài khoản rảnh.")
            # Giữ chỗ tài khoản TRƯỚC khi đụng vào Chrome: không bao giờ đóng hay dùng chung Chrome của tác vụ đang chạy.
            existing = self.browsers.get(account_id)
            if review and existing and not getattr(existing, "headless", False) and self.alive(existing):
                if hasattr(existing, "clear_download_directory"):
                    try:
                        existing.clear_download_directory()
                    except Exception:
                        pass
                self.store.reserve_login(account_id, "reviewing", "Đang mở phiên Muse hiện tại để kiểm tra.")
                stop = threading.Event()
                self.review_stops[account_id] = stop
                self.launch(self.review_worker, account_id, existing, stop)
                return
            self.store.reserve_login(account_id)
            browser = self.browsers.pop(account_id, None)
            stop = threading.Event() if review else None
            if stop:
                self.review_stops[account_id] = stop
            self.launch(self.login_worker, self.store.account(account_id), stop, browser, keep)

    def login_all(self, parallel):
        """Đăng nhập lần lượt mọi tài khoản đang bật mà chưa sẵn sàng, tối đa `parallel` Chrome cùng lúc.
        Đăng nhập xong thì đóng Chrome (phiên lưu trong hồ sơ riêng) để không mở hàng trăm cửa sổ."""
        if type(parallel) is not int or not 1 <= parallel <= self.max_parallel:
            raise ValueError(f"Máy này mở tối đa {self.max_parallel} Chrome đăng nhập cùng lúc.")
        with self.lock:
            if self.closing:
                raise ValueError("Bộ chạy đang tắt.")
            if self.login_all_running:
                raise ValueError("Đang đăng nhập hàng loạt. Đợi xong lượt này.")
            pending = [a["id"] for a in self.store.snapshot()["accounts"] if a["enabled"] and a["state"] in ("new", "attention")]
            if not pending:
                raise ValueError("Không có tài khoản nào cần đăng nhập.")
            self.login_all_running = True
            self.login_all_status = f"Đăng nhập hàng loạt: 0/{len(pending)}"
        threading.Thread(target=self.login_all_worker, args=(pending, parallel), daemon=True).start()
        return len(pending)

    def login_all_worker(self, pending, parallel):
        done = 0
        try:
            for account_id in pending:
                while not self.closing:
                    with self.lock:
                        logins = sum(1 for a in self.store.snapshot()["accounts"] if a["state"] == "authenticating")
                        if logins < parallel and len(self.threads) < max(self.limit, parallel):
                            break
                    self.changed.wait(1)
                if self.closing:
                    break
                try:
                    self.login(account_id, keep=False, slots=max(self.limit, parallel))
                except ValueError:
                    pass  # tài khoản vừa bận/bị xóa: bỏ qua
                done += 1
                self.login_all_status = f"Đăng nhập hàng loạt: {done}/{len(pending)}"
            while not self.closing and any(a["state"] == "authenticating" for a in self.store.snapshot()["accounts"]):
                self.changed.wait(1)
            self.login_all_status = f"Đã chạy đăng nhập {done}/{len(pending)} tài khoản. Xem trạng thái từng tài khoản bên dưới."
        finally:
            with self.lock:
                self.login_all_running = False

    def remove_account(self, account_id):
        """Xóa tài khoản: đóng phiên Chrome đang giữ, xóa khỏi danh sách và xóa hồ sơ Chrome (phiên đăng nhập) trên máy."""
        with self.lock:
            if account_id in self.review_stops:
                raise ValueError("Tài khoản đang mở phiên. Bấm Đóng phiên rồi xóa.")
            email = self.store.delete_account(account_id)
            browser = self.browsers.pop(account_id, None)
        if browser:
            browser.close()
        self._close_account_proxy_bridge(account_id)
        try:
            from .ai_api import KeyVault
            KeyVault(self.data).save_account_proxy(account_id, None)
        except Exception as error:
            _LOG.warning("Không xóa được proxy của tài khoản %s khỏi KeyVault: %s", account_id, error)
        profile = self.data / "profiles" / account_id
        if profile.resolve().parent == (self.data / "profiles").resolve():  # chỉ xóa đúng thư mục hồ sơ của tài khoản
            shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(self.data / "login-downloads" / account_id, ignore_errors=True)
        self.changed.set()
        return email

    def review_worker(self, account_id, browser, stop):
        while not stop.wait(1) and not self.closing:
            try:
                if not browser.driver.window_handles:
                    break
            except Exception:
                break
        with self.lock:
            self.review_stops.pop(account_id, None)
            if self.browsers.get(account_id) is not browser:
                return
            try:
                available = browser.session_ready()
            except Exception:
                available = False
            if available:
                self.store.set_account(account_id, "ready", "Đã đóng chế độ kiểm tra; phiên đăng nhập vẫn được giữ.")
                return
            self.browsers.pop(account_id, None)
        browser.close()
        self.store.set_account(account_id, "attention", "Phiên Muse đã đóng hoặc cần đăng nhập lại.")

    def close_review(self, account_id):
        with self.lock:
            stop = self.review_stops.get(account_id)
            if stop:
                stop.set()

    def login_worker(self, account, stop=None, old=None, keep_open=True):
        if old:
            old.close()  # Chrome cũ (nếu có) đã được tách khỏi danh sách khi giữ chỗ; đóng để mở lại có cửa sổ
        browser = None
        keep = False
        state, detail = "attention", "Không khởi động được phiên Chrome."
        try:
            chrome_proxy = self.proxy_for_account(account)
            proxy = {"proxy": chrome_proxy} if chrome_proxy else {}
            browser = MuseBrowser(self.data / "profiles" / account["id"], self.data / "login-downloads" / account["id"], False,
                                  lambda p: self.store.set_account(account["id"], "authenticating", p), **proxy)
            browser.login(account)
            state, detail = "ready", "Đã xác minh phiên đăng nhập; giữ Chrome mở cho tác vụ tiếp theo"
            if stop:
                self.store.set_account(account["id"], "reviewing", "Đang mở phiên để kiểm tra. Bấm Đóng phiên khi xong.")
                while not stop.wait(1) and not self.closing:
                    if not self.alive(browser):
                        break
            # Đăng nhập xong thì GIỮ Chrome này cho tài khoản (không đóng rồi mở lại ở tác vụ đầu tiên).
            try:
                keep = not self.closing and self.alive(browser) and browser.session_ready()
                if not keep_open and keep and not stop:
                    keep, detail = False, "Đã đăng nhập; phiên được lưu trong hồ sơ Chrome của tài khoản"
            except Exception:
                keep = False
            if not keep and stop:
                state, detail = "attention", "Phiên Muse đã đóng hoặc cần đăng nhập lại."
        except Exception as error:
            detail = str(error) if isinstance(error, MuseFailure) else "Không đăng nhập được. Kiểm tra Chrome và hộp thư rồi thử lại."
        finally:
            with self.lock:
                self.review_stops.pop(account["id"], None)
                if keep:
                    self.browsers[account["id"]] = browser
            if browser and not keep:
                browser.close()
            self.store.set_account(account["id"], state, detail)
            self.changed.set()

    def snapshot(self):
        from .smart_download import get_smart_download_engine
        dl_telemetry = get_smart_download_engine().telemetry.snapshot()
        with self.lock:
            return {"enabled": self.enabled, "parallel": self.limit, "max_parallel": self.max_parallel,
                    "recommended_parallel": self.hardware["max_threads"], "user_parallel_cap": hardware.USER_CAP,
                    "max_accounts": self.store.setting("max_accounts", 0) or 0,
                    "small_windows": self.small_windows(),
                    "keep_awake": self.awake.on,
                    "hardware": {**self.hardware, "gpu": hardware.ENCODERS[self.gpu_name][0] if self.gpu_name else None,
                                 "gpu_enabled": self.store.setting("gpu_encode", True) is not False}, "headless": self.headless, "automatic": self.automatic,
                    "output_folder": self.store.setting("output_folder", ""), "flow_status": self.flow_status,
                    "flow_profile": str(self.flow_profile), "flow_busy": self.flow_busy,
                    "flow_profile_used": (self.flow_profile.parent / "Local State").exists(),
                    "login_all": self.login_all_status, "login_all_running": self.login_all_running,
                    "post_status": self.post_status,
                    "health": self.health.status(),
                    "download_engine": dl_telemetry}

    def shutdown(self):
        with self.lock:
            self.closing, self.enabled = True, False
            self.changed.set()
            threads = list(self.threads)
        if getattr(self, "qc_wake", None):
            self.qc_wake.set()
        if getattr(self, "review_wake", None):
            self.review_wake.set()
        qc_thread = getattr(self, "qc_thread", None)
        if qc_thread and qc_thread is not threading.current_thread():
            qc_thread.join(5)
        review_thread = getattr(self, "review_thread", None)
        if review_thread and review_thread is not threading.current_thread():
            review_thread.join(5)  # luồng kiểm duyệt video đang giữ kết nối CSDL (Windows không xóa được file đang mở)
        # Đợi vòng điều phối dừng hẳn (nó có thể đang chia prompt trong CSDL) trước khi đóng / xóa dữ liệu.
        supervisor = getattr(self, "supervisor", None)
        if supervisor and supervisor is not threading.current_thread():
            supervisor.join(5)
        return threads

    def close_browsers(self):
        self.post_requests.put(None)
        self.health.shutdown()
        self.flow_requests.put(None)
        if self.flow_thread.is_alive():
            self.flow_thread.join(timeout=10)
        with self.lock:
            browsers = list(self.browsers.values())
            self.browsers.clear()
            acc_bridges = [entry[1] for entry in self.account_proxy_bridges.values()]
            self.account_proxy_bridges.clear()
        for browser in browsers:
            try:
                browser.close()
            except Exception:
                pass
        for bridge in acc_bridges:
            try:
                bridge.close()
            except Exception:
                pass
        try:
            self.awake.set(False)
        except Exception:
            pass
        if self.muse_proxy_bridge:
            try:
                self.muse_proxy_bridge.close()
            except Exception:
                pass
            self.muse_proxy_bridge = None
