"""ApiClient: lớp HTTP duy nhất giữa giao diện Qt và backend loopback."""
import json
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

STALE_KEY = "Mở tool tại địa chỉ"  # câu backend trả khi khóa phiên cũ (app.py invalid_message)


def offline_message(error):
    """Mất kết nối tới bộ chạy: nói bằng lời dễ hiểu và cách xử lý, không hiện lỗi kỹ thuật (urlopen / WinError)."""
    text = str(error).lower()
    if isinstance(error, TimeoutError) or "timed out" in text or "timeout" in text:
        return ("Bộ chạy HanaMedia trả lời quá lâu (có thể đang bận tải video hoặc mạng chậm). "
                "Đợi một lát rồi bấm lại; nếu vẫn vậy, đóng và mở lại ứng dụng.")
    return ("Không kết nối được bộ chạy HanaMedia (bộ chạy chưa mở xong hoặc vừa bị tắt). "
            "Đợi vài giây rồi bấm lại; nếu vẫn lỗi, đóng và mở lại ứng dụng.")


def status_message(status):
    """Lỗi máy chủ không kèm lời giải thích: nói rõ chuyện gì xảy ra và nên làm gì (thay cho «Lỗi 500»)."""
    if status == 404:
        return "Không tìm thấy mục này (có thể đã bị xóa). Bấm Tải lại rồi thử lại."
    if status in (401, 403):
        return "Phiên làm việc đã hết hạn. Bấm lại thao tác; nếu vẫn lỗi, đóng và mở lại ứng dụng."
    if status >= 500:
        return (f"Bộ chạy gặp lỗi khi làm việc này (mã {status}). Thử lại sau vài giây; "
                "nếu lặp lại, đóng và mở lại ứng dụng.")
    return f"Yêu cầu chưa thực hiện được (mã {status}). Kiểm tra lại thông tin đã nhập rồi thử lại."


class ApiError(Exception):
    def __init__(self, message, status=0, payload=None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


class ApiClient:
    """Gửi đúng header như web/app.js: Origin + X-Runner-Key cho POST/PATCH/DELETE.

    Khóa phiên chỉ nằm trong bộ nhớ (lấy từ GET /api/state), không ghi ra QSettings hay log.
    """

    def __init__(self, origin, timeout=60):
        self.origin = origin.rstrip("/")
        self.timeout = timeout
        self._key = ""
        self._lock = threading.Lock()
        # Không đi qua proxy hệ thống: backend chỉ nghe loopback.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def ready(self):
        """Đã nhận khóa phiên từ /api/state chưa (không trả ra giá trị khóa)."""
        return bool(self._key)

    @property
    def netloc(self):
        return urlsplit(self.origin).netloc

    def _send(self, method, path, body=None, raw=None, headers=None, timeout=None):
        data = None
        hdrs = {"Accept": "application/json"}
        if method != "GET":
            with self._lock:
                key = self._key
            hdrs["Origin"] = self.origin
            hdrs["X-Runner-Key"] = key
            if raw is not None:
                data = raw
                hdrs["Content-Type"] = "application/octet-stream"
            else:
                data = json.dumps(body if body is not None else {}).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        request = urllib.request.Request(self.origin + path, data=data, method=method, headers=hdrs)
        req_timeout = self.timeout if timeout is None else timeout
        try:
            with self._opener.open(request, timeout=req_timeout) as response:
                payload = response.read()
                kind = response.headers.get_content_type()
                return 200, (json.loads(payload or b"{}") if kind == "application/json" else payload)
        except urllib.error.HTTPError as error:
            try:
                payload = error.read()
            except OSError:  # máy chủ đóng kết nối giữa chừng: vẫn báo theo mã lỗi
                payload = b""
            try:
                parsed = json.loads(payload or b"{}")
            except ValueError:
                parsed = {"error": payload.decode("utf-8", "replace")[:300]}
            return error.code, parsed
        except (urllib.error.URLError, OSError) as error:
            raise ApiError(offline_message(error)) from error

    def get(self, path, timeout=None):
        status, data = self._send("GET", path, timeout=timeout)
        if status != 200:
            raise ApiError((data or {}).get("error") or status_message(status), status, data)
        return data

    def get_bytes(self, path, timeout=None):
        status, data = self._send("GET", path, timeout=timeout)
        if status != 200:
            raise ApiError(((data or {}).get("error") if isinstance(data, dict) else "") or status_message(status), status)
        return data if isinstance(data, bytes) else json.dumps(data).encode()

    def state(self):
        data = self.get("/api/state")
        with self._lock:
            self._key = data.get("key", "")
        return data

    def call(self, method, path, body=None, raw=None, headers=None, retry=True, timeout=None):
        status, data = self._send(method, path, body, raw, headers, timeout=timeout)
        if status == 403 and retry and STALE_KEY in str((data or {}).get("error", "")):
            # Khóa phiên cũ: yêu cầu chưa được thực hiện nên lấy khóa mới và gửi lại đúng một lần (như web/app.js).
            self.state()
            return self.call(method, path, body, raw, headers, retry=False, timeout=timeout)
        if status != 200:
            raise ApiError((data or {}).get("error") or status_message(status), status, data)
        return data

    def post(self, path, body=None, **kw):
        return self.call("POST", path, body, **kw)


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self):
        try:
            result = self.fn()
        except Exception as error:  # báo lỗi lên giao diện, không nuốt
            try:
                self.signals.failed.emit(str(error))
            except RuntimeError:
                pass
            return
        try:
            self.signals.done.emit(result)
        except RuntimeError:  # widget nhận đã bị hủy
            pass


_live = set()


def run_async(fn, on_done=None, on_error=None, pool=None):
    """Chạy fn() ở luồng nền, gọi lại on_done/on_error trên luồng giao diện. pool: hàng luồng riêng (vd tải ảnh) để không
    chiếm luồng của các lệnh API khác."""
    task = _Task(fn)
    _live.add(task.signals)
    if on_done:
        task.signals.done.connect(on_done)
    if on_error:
        task.signals.failed.connect(on_error)
    task.signals.done.connect(lambda *_: _live.discard(task.signals))
    task.signals.failed.connect(lambda *_: _live.discard(task.signals))
    (pool or QThreadPool.globalInstance()).start(task)
    return task


class EventStreamClient(QObject):
    """Thuê bao luồng SSE `/api/events` ở luồng nền để cập nhật Qt tức thì thay cho polling dày."""

    eventReceived = Signal(str, dict)
    connectedChanged = Signal(bool)

    def __init__(self, api: ApiClient, parent=None):
        super().__init__(parent)
        self.api = api
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="qt-sse-events", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        backoff = 1.0
        while not self._stop.is_set():
            try:
                req = urllib.request.Request(
                    self.api.origin + "/api/events",
                    headers={"Accept": "text/event-stream", "Origin": self.api.origin},
                )
                with self.api._opener.open(req, timeout=30) as resp:
                    backoff = 1.0
                    try:
                        self.connectedChanged.emit(True)
                    except RuntimeError:
                        return
                    ev_name = "state"
                    for raw_line in resp:
                        if self._stop.is_set():
                            return
                        line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
                        if not line:
                            ev_name = "state"
                            continue
                        if line.startswith(":"):
                            continue
                        if line.startswith("event:"):
                            ev_name = line[6:].strip() or "state"
                        elif line.startswith("data:"):
                            try:
                                payload = json.loads(line[5:].strip() or "{}")
                            except ValueError:
                                payload = {}
                            try:
                                self.eventReceived.emit(ev_name, payload if isinstance(payload, dict) else {})
                            except RuntimeError:
                                return
            except Exception:
                try:
                    self.connectedChanged.emit(False)
                except RuntimeError:
                    return
                if self._stop.wait(backoff):
                    return
                backoff = min(10.0, backoff * 1.5)

