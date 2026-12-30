"""Grok Imagine qua Grok API chính hãng của xAI (https://api.grok.com/v1): video + ảnh, trả tiền theo giây / theo ảnh.

Đặc tả (docs.grok.com, đọc 24/12/2026):
  POST /v1/videos/generations {model, prompt, duration 1–15, aspect_ratio, resolution 480p|720p|1080p,
       reference_images [{url}] ≤14 (grok-imagine-video-1.5)} → {request_id}
  GET  /v1/videos/{request_id} → status pending | done (video.url, link tạm thời) | failed (error.code, error.message)
  POST /v1/images/generations {model, prompt, n, aspect_ratio, resolution, response_format b64_json} → data[0].b64_json
  POST /v1/images/edits       {model, prompt, images [{url}] ≤5, ...} — ảnh mẫu gọi trong prompt bằng <IMAGE_0>, <IMAGE_1>…
  Ảnh gửi lên: data:image/...;base64,... Lỗi gửi (401/403/404/429/400) báo ngay bằng HTTP, chưa tạo việc.
Giá: video-1.5 $0,08/giây, video-1.5-lite $0,02/giây, image-2.0 $0,04/ảnh.
Cùng giao diện hàm với runner/kvapi.py để bộ chạy dùng chung. Khóa chỉ lưu trong KeyVault."""
import base64
import http.client
import json
import mimetypes
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .muse_api import MuseAPIError, _message, keep_trying, submitted

BASE_URL = "https://api.grok.com/v1"
NAME = "Grok API"
VIDEO_MODELS = ("grok-imagine-video-1.5", "grok-imagine-video-1.5-lite", "grok-imagine-video")
IMAGE_MODEL = "grok-imagine-image-2.0"
PRICES = {"grok-imagine-video-1.5": 0.08, "grok-imagine-video-1.5-lite": 0.02, "grok-imagine-video": 0.05}
IMAGE_PRICE = 0.04
VIDEO_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9", "5:2")
IMAGE_RATIOS = VIDEO_RATIOS + ("2:1", "1:2")
RESOLUTIONS = ("480p", "720p", "1080p")
MAX_REFS = {"grok-imagine-video-1.5": 14, "grok-imagine-video": 7, "grok-imagine-video-1.5-lite": 0}
MAX_EDIT_IMAGES = 5
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MIMES = ("image/png", "image/jpeg", "image/webp")


def model_for(value):
    return value if value in VIDEO_MODELS else "grok-imagine-video-1.5"


def resolution_for(value):
    return value if value in RESOLUTIONS else "720p"


def ratio_for(aspect, allowed=VIDEO_RATIOS):
    value = str(aspect or "").replace(" ", "")
    if value in allowed:
        return value
    return "9:16" if value in ("4:5", "9:19.5", "9:20") else "16:9"


def seconds_for(duration, default=8):
    match = re.search(r"\d+", str(duration or ""))
    return max(1, min(15, int(match[0]) if match else default))


def cost(model, seconds=8, kind="video"):
    """Tiền USD ước tính (báo trước cho người dùng)."""
    if kind == "image":
        return IMAGE_PRICE
    return round(PRICES.get(model_for(model), 0.08) * seconds_for(seconds), 3)


def data_url(path):
    file = Path(path)
    data = file.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise MuseAPIError(f"Ảnh {file.name} quá lớn (trên 20 MB).", "rejected", unsent=True)
    mime = mimetypes.guess_type(file.name)[0] or "image/png"
    mime = "image/jpeg" if mime == "image/jpg" else mime
    if mime not in MIMES:
        raise MuseAPIError(f"Ảnh {file.name} phải là PNG, JPG hoặc WEBP.", "rejected", unsent=True)
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def grok_tokens(prompt):
    """Câu gọi ảnh của tool (@Image1, @Image2…) → cách Grok gọi ảnh mẫu (<IMAGE_0>, <IMAGE_1>…)."""
    return re.sub(r"@Image\s?(\d+)", lambda m: f"<IMAGE_{max(0, int(m[1]) - 1)}>", str(prompt), flags=re.IGNORECASE)


def explain(status, message):
    low = message.lower()
    if status == 401 or "incorrect api key" in low or "invalid api key" in low:
        return MuseAPIError(f"Khóa {NAME} sai hoặc đã bị xóa. Tạo khóa mới ở console.x.ai › API Keys rồi lưu lại. ({message})",
                            "auth", unsent=True, status=status)
    if status < 500 and any(word in low for word in ("credit", "billing", "spending limit", "exhausted", "payment")):
        return MuseAPIError(f"{NAME} báo hết tiền hoặc chạm hạn mức chi (chưa tạo việc). Nạp thêm ở console.x.ai › Billing "
                            "rồi bấm Chạy lại.", "quota", unsent=True, status=status, code="insufficient_credits")
    if status == 403:
        return MuseAPIError(f"Khóa {NAME} không có quyền dùng tính năng này ({message}).", "auth", unsent=True, status=status)
    if status == 429:
        return MuseAPIError(f"{NAME} báo gửi quá nhanh — tool tự gửi lại sau. ({message})", "quota", unsent=True,
                            status=status)
    if 400 <= status < 500:
        return MuseAPIError(f"{NAME} không nhận yêu cầu: {message}", "rejected", unsent=True, status=status)
    return MuseAPIError(f"Máy chủ {NAME} lỗi ({status}): {message}", "server", unsent=status == 503, status=status)


def request(method, path, key, body=None, timeout=120, opener=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE_URL + path, data=data, method=method, headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "HanaMedia",
        **({"Content-Type": "application/json"} if data is not None else {})})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as response:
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
    """Tải file kết quả từ link tạm thời của xAI: KHÔNG gửi khóa API kèm."""
    if not str(url or "").startswith("https://"):
        raise MuseAPIError(f"{NAME} trả link tải không hợp lệ.", "server")
    req = urllib.request.Request(url, headers={"User-Agent": "HanaMedia", "Accept": "*/*"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise MuseAPIError(f"Không tải được file kết quả (HTTP {error.code}) — link của Grok chỉ giữ thời gian ngắn.",
                           "server") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        raise MuseAPIError(f"Mất mạng khi tải file kết quả ({getattr(error, 'reason', error)}).", "network") from None


def check_key(key, opener=None, **_):
    """Kiểm tra khóa (miễn phí): GET /v1/api-key (thông tin khóa), máy chủ không có thì GET /v1/models."""
    try:
        info = request("GET", "/api-key", key, timeout=30, opener=opener)
    except MuseAPIError as error:
        if error.status != 404:
            raise
        info = {}
        request("GET", "/models", key, timeout=30, opener=opener)
    if info.get("api_key_blocked") or info.get("team_blocked") or info.get("api_key_disabled"):
        raise MuseAPIError(f"Khóa {NAME} hoặc team đang bị khóa trên console.x.ai.", "auth", unsent=True)
    balance = {k: info.get(k) for k in ("name", "redacted_api_key", "team_id") if info.get(k)}
    return {"ok": True, "video": True, "image": True, "models": list(VIDEO_MODELS), "balance": balance}


def create_video(key, prompt, images=(), duration=8, ratio="16:9", opener=None, model="", resolution="720p", **_):
    model = model_for(model)
    images = [p for p in (images or []) if p]
    limit = MAX_REFS[model]
    if images and not limit:
        raise MuseAPIError(f"{model} không nhận ảnh tham chiếu. Chọn grok-imagine-video-1.5 ở Cài đặt › Muse API để giữ "
                           "nhân vật theo ảnh, hoặc bỏ ảnh khỏi prompt.", "rejected", unsent=True)
    if len(images) > limit:
        raise MuseAPIError(f"{model} nhận tối đa {limit} ảnh tham chiếu, prompt này có {len(images)} ảnh.", "rejected",
                           unsent=True)
    body = {"model": model, "prompt": grok_tokens(prompt)[:20000], "duration": seconds_for(duration),
            "aspect_ratio": ratio_for(ratio), "resolution": resolution_for(resolution)}
    if images:
        body["reference_images"] = [{"url": data_url(p)} for p in images]
        if body["resolution"] == "1080p":
            body["resolution"] = "720p"  # video theo ảnh tham chiếu tối đa 720p
    try:
        job = request("POST", "/videos/generations", key, body, timeout=180, opener=opener)
    except MuseAPIError as error:
        if error.kind == "network":  # đã gửi mà không có trả lời: có thể đã nhận việc — không tự gửi lại
            error.unsent = False
        raise
    if not job.get("request_id"):
        raise MuseAPIError(f"{NAME} không trả mã việc.", "server")
    return {**job, "id": job["request_id"]}


FAILURES = {
    "invalid_argument": "prompt / ảnh không hợp lệ hoặc bị chặn kiểm duyệt",
    "permission_denied": "khóa không có quyền tạo video",
    "failed_precondition": "mô hình không hỗ trợ cài đặt này (đổi mô hình hoặc độ phân giải)",
    "service_unavailable": "máy chủ Grok đang quá tải",
    "internal_error": "lỗi nội bộ của Grok",
}


@submitted
def wait_video(key, video_id, opener=None, progress=None, stop=None, sleep=time.sleep, timeout=900, interval=5, **_):
    started = time.monotonic()
    while True:
        try:
            job = request("GET", f"/videos/{video_id}", key, timeout=60, opener=opener)
        except MuseAPIError as error:
            if error.kind not in ("network", "server", "quota") or time.monotonic() - started > timeout:
                raise
            # mất mạng khi đang chờ: hỏi lại tới hết giờ, việc vẫn chạy và đã tính tiền
            job = {"status": "pending"}
        status = str(job.get("status") or "")
        if status == "done":
            return job
        if status == "failed":
            err = job.get("error") or {}
            code = str(err.get("code") or "") if isinstance(err, dict) else ""
            detail = (err.get("message") if isinstance(err, dict) else str(err)) or ""
            raise MuseAPIError(f"{NAME} báo tạo thất bại: {FAILURES.get(code, code or 'không rõ lý do')}. {detail}"[:450]
                               + " Sửa prompt / ảnh nếu cần rồi bấm «Tạo lại».", "rejected", code=code)
        elapsed = time.monotonic() - started
        if progress:
            try:  # Grok không báo %: ước theo thời gian (video thường 1–3 phút)
                progress(min(95, int(elapsed / 150 * 100)), "in_progress")
            except Exception:
                pass
        if stop and stop():
            raise MuseAPIError(f"Đã dừng chờ (việc vẫn chạy trên {NAME}).", "server")
        if elapsed > timeout:
            raise MuseAPIError(f"{NAME} quá lâu không trả kết quả.", "server")
        sleep(interval)


@submitted
@keep_trying
def download_video(key, video_id, target, opener=None, **_):
    job = request("GET", f"/videos/{video_id}", key, timeout=60, opener=opener)
    if job.get("status") != "done":
        raise MuseAPIError(f"Video trên {NAME} chưa xong.", "server")
    content = fetch((job.get("video") or {}).get("url"), opener=opener)
    if len(content) < 1024:
        raise MuseAPIError(f"{NAME} trả về file video rỗng.", "server")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    part.write_bytes(content)
    part.replace(target)
    return target


def generate_image(key, prompt, images=(), aspect="16:9", opener=None, **_):
    """Ảnh nhân vật / cảnh: không có ảnh mẫu → /images/generations; có ảnh mẫu (≤5) → /images/edits."""
    images = [p for p in (images or []) if p]
    if len(images) > MAX_EDIT_IMAGES:
        raise MuseAPIError(f"{NAME} nhận tối đa {MAX_EDIT_IMAGES} ảnh mẫu khi tạo ảnh, tác vụ này có {len(images)} ảnh.",
                           "rejected", unsent=True)
    body = {"model": IMAGE_MODEL, "prompt": grok_tokens(prompt)[:20000], "n": 1, "response_format": "b64_json",
            "aspect_ratio": ratio_for(aspect, IMAGE_RATIOS)}
    path = "/images/generations"
    if images:
        body["images"] = [{"url": data_url(p)} for p in images]
        path = "/images/edits"
    data = request("POST", path, key, body, timeout=300, opener=opener)
    item = (data.get("data") or [{}])[0]
    if item.get("b64_json"):
        content = base64.b64decode(item["b64_json"])
    else:
        content = fetch(item.get("url"), timeout=300, opener=opener)
    if len(content) < 100:
        raise MuseAPIError(f"{NAME} trả về ảnh rỗng (có thể bị chặn kiểm duyệt).", "rejected")
    return content
