"""Mở kết nối HTTPS bền với VPN / đổi mạng, có dự phòng chứng chỉ và chính sách retry chuẩn hóa.

- Mỗi lần gọi đọc lại cấu hình proxy hiện tại của hệ thống (tránh proxy VPN cũ đã tắt).
- Kết nối hỏng (không phải lỗi HTTP cuối) thì thử lại: certifi khi lỗi chứng chỉ, rồi bỏ proxy chết.
- Hỗ trợ rewind stream body (seek về vị trí ban đầu) trước khi thử lại để upload không bị gửi 0 byte.
- Chính sách retry chuẩn hóa (`urlopen_retry`): exponential backoff có giới hạn + jitter + cancellation +
  xử lý HTTP 429/503/504 và ConnectionReset/Timeout/HTTPException; không tự retry vô hạn hay gửi trùng request
  tính phí không idempotent khi trạng thái gửi chưa xác định.
- Luôn xác minh chứng chỉ TLS — không bao giờ tắt kiểm tra.
"""
import http.client
import random
import socket
import ssl
import time
import urllib.error
import urllib.request

RETRYABLE_HTTP = (429, 503, 504)
TRANSIENT_ERRORS = (
    urllib.error.URLError,
    ssl.SSLError,
    socket.timeout,
    TimeoutError,
    ConnectionError,
    http.client.HTTPException,
)


class NetworkError(urllib.error.URLError):
    """Mọi cách kết nối đều hỏng. `attempts`: lỗi của từng cách (để ghi nhật ký)."""

    def __init__(self, attempts):
        self.attempts = attempts
        super().__init__("; ".join(attempts))


class NetworkCancelled(NetworkError):
    """Yêu cầu mạng đã bị hủy theo yêu cầu người dùng / tắt app."""

    def __init__(self, message="Yêu cầu mạng đã bị hủy."):
        super().__init__([message])


def _ssl_failure(error):
    reason = getattr(error, "reason", error)
    return isinstance(reason, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(reason)


def certifi_context():
    import certifi
    return ssl.create_default_context(cafile=certifi.where())


def system_proxies():
    return urllib.request.getproxies()


def describe(error):
    reason = getattr(error, "reason", None)
    if isinstance(error, urllib.error.URLError) and reason is not None:
        error = reason
    return f"{type(error).__name__}: {str(error)[:120]}"


def _record_stream_pos(request):
    data = getattr(request, "data", None)
    if data is not None and hasattr(data, "tell") and hasattr(data, "seek"):
        try:
            return data.tell()
        except (OSError, ValueError):
            return None
    return None


def _rewind_stream(request, pos):
    if pos is None:
        return True
    data = getattr(request, "data", None)
    if data is not None and hasattr(data, "seek"):
        try:
            data.seek(pos)
            return True
        except (OSError, ValueError):
            return False
    return True


def _retry_after_seconds(error, cap):
    headers = getattr(error, "headers", None)
    if not headers:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, min(float(raw), float(cap)))
    except ValueError:
        return None


def _wait(seconds, cancel=None, sleep=time.sleep):
    if seconds <= 0:
        return
    if cancel is not None:
        if cancel.wait(seconds):
            raise NetworkCancelled()
    else:
        sleep(seconds)


def urlopen(request, timeout=20, handlers=(), proxies=None, cancel=None, allow_proxy_fallback=True):
    """handlers: handler urllib thêm vào (vd. chặn chuyển hướng); các lần thử lại vẫn giữ chúng.
    Lỗi HTTP (404, 403…) trả về ngay — máy chủ đã trả lời, đổi đường mạng không giúp gì."""
    if cancel is not None and cancel.is_set():
        raise NetworkCancelled()
    stream_pos = _record_stream_pos(request)
    proxies = system_proxies() if proxies is None else proxies
    can_fallback = bool(allow_proxy_fallback) and getattr(request, "_hana_allow_proxy_fallback", True)
    routes = [("proxy hệ thống" if proxies else "trực tiếp", proxies)]
    if proxies and can_fallback:
        routes.append(("trực tiếp, bỏ proxy", {}))
    attempts = []
    first_try = True
    for label, route in routes:
        contexts = [None]
        for context in contexts:
            if cancel is not None and cancel.is_set():
                raise NetworkCancelled()
            if not first_try and not _rewind_stream(request, stream_pos):
                attempts.append(f"{label}: không đặt lại được luồng dữ liệu để thử lại")
                raise NetworkError(attempts)
            first_try = False
            extra = [urllib.request.HTTPSHandler(context=context)] if context is not None else []
            opener = urllib.request.build_opener(urllib.request.ProxyHandler(route), *handlers, *extra)
            try:
                return opener.open(request, timeout=timeout)
            except urllib.error.HTTPError:
                raise
            except TRANSIENT_ERRORS as error:
                attempts.append(f"{label}{' + certifi' if context is not None else ''}: {describe(error)}")
                if context is None and _ssl_failure(error):
                    try:
                        contexts.append(certifi_context())
                    except ImportError:
                        pass
    raise NetworkError(attempts)


def urlopen_retry(request, timeout=20, handlers=(), proxies=None, *,
                  retries=3, retry_statuses=RETRYABLE_HTTP, base_delay=0.5, max_delay=12.0,
                  cancel=None, idempotent=True, sleep=time.sleep):
    """Mở kết nối với exponential backoff có giới hạn + jitter + cancellation + rewind stream upload.

    idempotent=False: dùng cho request tính phí / tạo tác vụ chưa rõ trạng thái server — CHỈ retry lỗi HTTP
    429/503 (server từ chối rõ ràng trước khi xử lý), KHÔNG tự gửi lại khi timeout / connection reset sau khi đã gửi.
    """
    stream_pos = _record_stream_pos(request)
    if not idempotent and isinstance(request, urllib.request.Request):
        setattr(request, "_hana_allow_proxy_fallback", False)
    max_attempts = max(1, int(retries) + 1)
    for attempt in range(max_attempts):
        if cancel is not None and cancel.is_set():
            raise NetworkCancelled()
        if attempt > 0 and not _rewind_stream(request, stream_pos):
            raise NetworkError(["Không đặt lại được luồng dữ liệu upload để thử lại."])
        try:
            return urlopen(request, timeout=timeout, handlers=handlers, proxies=proxies, cancel=cancel)
        except NetworkCancelled:
            raise
        except urllib.error.HTTPError as error:
            if error.code not in retry_statuses or attempt + 1 >= max_attempts:
                raise
            if not idempotent and error.code == 504:
                raise  # 504 Gateway Timeout: server gốc có thể đã nhận và tính phí
            delay = _retry_after_seconds(error, max_delay)
            if delay is None:
                delay = min(max_delay, base_delay * (2 ** attempt)) * random.uniform(0.5, 1.0)
            _wait(delay, cancel, sleep)
        except TRANSIENT_ERRORS:
            if not idempotent or attempt + 1 >= max_attempts:
                raise
            delay = min(max_delay, base_delay * (2 ** attempt)) * random.uniform(0.5, 1.0)
            _wait(delay, cancel, sleep)
