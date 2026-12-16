"""ApiClient: lớp HTTP duy nhất giữa giao diện Qt và backend loopback."""
import json
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

STALE_KEY = "Mở tool tại địa chỉ"  # câu backend trả khi khóa phiên cũ (app.py invalid_message)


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
            payload = error.read()
            try:
                parsed = json.loads(payload or b"{}")
            except ValueError:
                parsed = {"error": payload.decode("utf-8", "replace")[:300]}
            return error.code, parsed
        except (urllib.error.URLError, OSError) as error:
            raise ApiError(f"Không kết nối được bộ chạy: {error}") from error

    def get(self, path, timeout=None):
        status, data = self._send("GET", path, timeout=timeout)
        if status != 200:
            raise ApiError((data or {}).get("error") or f"Lỗi {status}", status, data)
        return data

    def get_bytes(self, path, timeout=None):
        status, data = self._send("GET", path, timeout=timeout)
        if status != 200:
            raise ApiError((data or {}).get("error") if isinstance(data, dict) else f"Lỗi {status}", status)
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
            raise ApiError((data or {}).get("error") or "Yêu cầu thất bại.", status, data)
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
