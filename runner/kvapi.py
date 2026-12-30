"""Muse qua KVAPI (https://muse.careflow-demo.online) — nhà cung cấp API Muse bán theo lượt, không cần Chrome / tài khoản Muse.

Đặc tả (tài liệu KVAPI):
  POST /v1/videos  {prompt, aspect_ratio 16:9|9:16, model muse-1|muse-2, duration_seconds, images[≤5]} → 202 {id, status}
  POST /v1/images  {prompt, aspect_ratio 1:1|16:9|9:16|3:4|4:3, model, images[≤5]}                    → 202 {id, status}
  GET  /v1/videos/{id}, /v1/images/{id} → status queued → generating → done | failed; url / download_url khi done
  GET  /v1/balance → số lượt còn lại. Ảnh: {mime_type, data_base64 (không tiền tố data:), filename}, ≤ 8 MB / ảnh.
  muse-1: chỉ video 10 giây (1 lượt), ảnh 0,5 lượt. muse-2: video 4–30 giây (0,2 lượt / giây), ảnh 1 lượt.
  Lỗi: 400 sai yêu cầu, 401 khóa sai, 402 hết lượt, 413 quá lớn, 429 hàng chờ đầy. Job failed được hoàn lượt 100%.
Cùng giao diện hàm với runner/muse_api.py (Meta) để bộ chạy dùng chung. Khóa vẫn chỉ lưu trong KeyVault."""
import base64
import http.client
import json
import mimetypes
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .muse_api import MuseAPIError, _message, keep_trying, submitted, duration_for

BASE_URL = "https://muse.careflow-demo.online"
MODELS = ("muse-2", "muse-1")
VIDEO_RATIOS = ("16:9", "9:16")
IMAGE_RATIOS = ("1:1", "16:9", "9:16", "3:4", "4:3")
MAX_IMAGES = 5
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MIMES = ("image/png", "image/jpeg", "image/webp")
NAME = "KVAPI"


def base_ok(url):
    """Chỉ nhận https://tên-miền (không đường dẫn, không thông tin đăng nhập) để khóa không bị gửi nhầm chỗ."""
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return False
    return (parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password
            and parts.path in ("", "/") and not parts.query and not parts.fragment)


def clean_base(url):
    url = str(url or "").strip().rstrip("/")
    return url if base_ok(url) else BASE_URL


def model_for(value):
    return value if value in MODELS else "muse-2"


def video_ratio(aspect):
    value = str(aspect or "").replace(" ", "")
    if value in VIDEO_RATIOS:
        return value
    return "9:16" if value in ("3:4", "4:5", "2:3") else "16:9"  # KVAPI chỉ có ngang / dọc


def image_ratio(aspect):
    value = str(aspect or "").replace(" ", "")
    return value if value in IMAGE_RATIOS else "16:9"


def seconds_for(model, duration):
    return 10 if model == "muse-1" else duration_for(duration)


def cost(model, seconds=10, kind="video"):
    """Số lượt KVAPI trừ (để báo trước cho người dùng)."""
    if kind == "image":
        return 0.5 if model == "muse-1" else 1.0
    return 1.0 if model == "muse-1" else round(0.2 * seconds, 2)


def image_item(path):
    file = Path(path)
    data = file.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise MuseAPIError(f"Ảnh {file.name} lớn quá 8 MB, {NAME} không nhận.", "rejected", unsent=True)
    mime = mimetypes.guess_type(file.name)[0] or "image/png"
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime not in MIMES:
        raise MuseAPIError(f"Ảnh {file.name} phải là PNG, JPG hoặc WEBP.", "rejected", unsent=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", file.name)[-80:] or "image.png"
    return {"mime_type": mime, "data_base64": base64.b64encode(data).decode("ascii"), "filename": name}


def images_for(images):
    images = [p for p in (images or []) if p]
    if len(images) > MAX_IMAGES:
        raise MuseAPIError(f"{NAME} chỉ nhận tối đa {MAX_IMAGES} ảnh tham chiếu mỗi lần, prompt này cần {len(images)} ảnh. "
                           "Giảm số nhân vật trong prompt (mỗi prompt ≤ 5 nhân vật) rồi chạy lại.", "rejected", unsent=True)
    return [image_item(p) for p in images]


def explain(status, message):
    low = message.lower()
    if status in (401, 403):
        return MuseAPIError(f"Khóa {NAME} sai, bị khóa hoặc hết hạn. Kiểm tra lại khóa ở Cài đặt › Muse API. ({message})",
                            "auth", unsent=True, status=status)
    if status == 402 or "insufficient balance" in low:
        return MuseAPIError(f"{NAME} báo hết lượt hoặc gói đã hết hạn (không bị trừ lượt). Nạp thêm lượt rồi bấm Chạy lại.",
                            "quota", unsent=True, status=status, code="insufficient_balance")
    if status == 429:
        return MuseAPIError(f"{NAME} đang có quá nhiều việc chờ — tool tự gửi lại sau. ({message})", "quota", unsent=True,
                            status=status)
    if 400 <= status < 500:
        return MuseAPIError(f"{NAME} không nhận yêu cầu: {message}", "rejected", unsent=True, status=status)
    return MuseAPIError(f"Máy chủ {NAME} lỗi ({status}): {message}", "server", unsent=status == 503, status=status)


def request(method, path, key, body=None, timeout=120, opener=None, base=BASE_URL):
    url = clean_base(base) + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "HanaMedia",
        **({"Content-Type": "application/json"} if data is not None else {})})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(req, timeout=timeout) as response:
            content = response.read()
    except urllib.error.HTTPError as error:
        message, _code = _message(error.read(), error.code)
        raise explain(error.code, message) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        raise MuseAPIError(f"Không kết nối được {NAME} ({getattr(error, 'reason', error)}).", "network") from None
    try:
        return json.loads(content or b"{}")
    except ValueError:
        raise MuseAPIError(f"{NAME} trả về dữ liệu không đọc được.", "server") from None


def fetch(url, timeout=600, opener=None):
    """Tải file kết quả (link CDN đã ký sẵn): KHÔNG gửi khóa API tới máy chủ khác."""
    if not str(url or "").startswith("https://"):
        raise MuseAPIError(f"{NAME} trả link tải không hợp lệ.", "server")
    req = urllib.request.Request(url, headers={"User-Agent": "HanaMedia", "Accept": "*/*"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise MuseAPIError(f"Không tải được file kết quả (HTTP {error.code}). Link có hạn khoảng 36 giờ.", "server") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        raise MuseAPIError(f"Mất mạng khi tải file kết quả ({getattr(error, 'reason', error)}).", "network") from None


def check_key(key, opener=None, base=BASE_URL, **_):
    """Kiểm tra khóa bằng GET /v1/balance (không tốn lượt). Trả số lượt còn lại."""
    data = request("GET", "/v1/balance", key, timeout=30, opener=opener, base=base)
    keys = ("remaining_videos", "remaining_images", "remaining_videos_muse2", "remaining_images_muse2", "tier_name",
            "plan_type", "expires_at")
    return {"ok": True, "video": True, "image": True, "models": list(MODELS),
            "balance": {k: data.get(k) for k in keys if k in data}}


def create_video(key, prompt, images=(), duration=10, ratio="16:9", opener=None, model="muse-2", base=BASE_URL, **_):
    model = model_for(model)
    body = {"prompt": str(prompt)[:32000], "aspect_ratio": video_ratio(ratio), "model": model,
            "duration_seconds": seconds_for(model, duration)}
    items = images_for(images)
    if items:
        body["images"] = items
    try:
        job = request("POST", "/v1/videos", key, body, timeout=180, opener=opener, base=base)
    except MuseAPIError as error:
        if error.kind == "network":  # đã gửi mà không có trả lời: có thể đã nhận việc — không tự gửi lại
            error.unsent = False
        raise
    if not job.get("id"):
        raise MuseAPIError(f"{NAME} không trả mã việc: {job.get('error') or ''}".strip(), "server")
    return job


@submitted
def _wait(kind, key, job_id, opener=None, progress=None, stop=None, sleep=time.sleep, timeout=900, interval=5,
          base=BASE_URL):
    started = time.monotonic()
    while True:
        try:
            job = request("GET", f"/v1/{kind}/{job_id}", key, timeout=60, opener=opener, base=base)
        except MuseAPIError as error:
            if error.kind not in ("network", "server", "quota") or time.monotonic() - started > timeout:
                raise
            # mất mạng khi đang chờ: hỏi lại tới hết giờ, việc vẫn chạy và đã tính tiền
            job = {"status": "generating"}
        status = str(job.get("status") or "")
        if status == "done":
            return job
        if status == "failed":
            reason = str(job.get("error") or "tạo thất bại")[:400]
            raise MuseAPIError(f"{NAME} báo tạo thất bại: {reason}. Lượt đã được hoàn tự động — sửa prompt / ảnh nếu cần "
                               "rồi bấm «Tạo lại».", "rejected")
        elapsed = time.monotonic() - started
        if progress:
            try:  # KVAPI không báo %: ước theo thời gian (video thường 60–90 giây)
                progress(min(95, int(elapsed / 90 * 100)) if status == "generating" else 0,
                         "in_progress" if status == "generating" else "queued")
            except Exception:
                pass
        if stop and stop():
            raise MuseAPIError(f"Đã dừng chờ (việc vẫn chạy trên {NAME}).", "server")
        if elapsed > timeout:
            raise MuseAPIError(f"{NAME} quá lâu không trả kết quả.", "server")
        sleep(interval)


def wait_video(key, video_id, opener=None, progress=None, stop=None, sleep=time.sleep, timeout=900, interval=5,
               base=BASE_URL, **_):
    return _wait("videos", key, video_id, opener, progress, stop, sleep, timeout, interval, base)


@submitted
@keep_trying
def download_video(key, video_id, target, opener=None, base=BASE_URL, **_):
    job = request("GET", f"/v1/videos/{video_id}", key, timeout=60, opener=opener, base=base)
    if job.get("status") != "done":
        raise MuseAPIError(f"Video trên {NAME} chưa xong.", "server")
    url = job.get("download_url") or job.get("url")
    if url and not str(url).startswith("https://"):
        url = urllib.parse.urljoin(clean_base(base) + "/", str(url))
    content = fetch(url, opener=opener)
    if len(content) < 1024:
        raise MuseAPIError(f"{NAME} trả về file video rỗng.", "server")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    part.write_bytes(content)
    part.replace(target)
    return target


def generate_image(key, prompt, images=(), aspect="16:9", opener=None, model="muse-2", base=BASE_URL, sleep=time.sleep,
                   **_):
    body = {"prompt": str(prompt)[:32000], "aspect_ratio": image_ratio(aspect), "model": model_for(model)}
    items = images_for(images)
    if items:
        body["images"] = items
    job = request("POST", "/v1/images", key, body, timeout=180, opener=opener, base=base)
    if not job.get("id"):
        raise MuseAPIError(f"{NAME} không trả mã việc tạo ảnh.", "server")
    done = _wait("images", key, job["id"], opener, sleep=sleep, timeout=600, base=base)
    url = done.get("download_url") or done.get("url")
    if url and not str(url).startswith("https://"):
        url = urllib.parse.urljoin(clean_base(base) + "/", str(url))
    data = keep_trying(fetch)(url, timeout=300, opener=opener)
    if len(data) < 100:
        raise MuseAPIError(f"{NAME} trả về ảnh rỗng.", "server")
    return data
