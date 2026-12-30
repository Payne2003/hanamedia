"""Grok Imagine qua sangtaoai.pro (bán lại theo Credit / gói Grok vô hạn), cổng tương thích OpenAI.

Đặc tả (sangtaoai.pro/api-docs, đọc 24/12/2026). Gốc https://sangtaoai.pro/api, khóa ở header Authorization: Bearer.
  POST /v1/videos {model grok-imagine-video-1.5, prompt, seconds (tự chọn mốc gần nhất 6/8/10/15), aspect_ratio,
       resolution 480p|720p|1080p, reference_images [{url}] (data:image…, gọi trong prompt bằng <IMAGE_0>…), use_pass}
       → {id, status queued}
  GET  /v1/videos/{id} → queued | in_progress | completed (video_url) | failed (error.message, tự hoàn tiền)
  POST /v1/images/generations | /v1/images/edits {model, prompt, aspect_ratio, response_format b64_json, images [{image_url}]}
       (chờ ảnh xong mới trả)
  GET  /account/credits → {credits, concurrency}; GET /account/ai/grok-pass → gói vô hạn (active, threads)
Muse Video 2 (model muse-video, server sv59, 138 Credit/video): POST /v1/generations {model, server, prompt, ref_type,
  image_urls [url…] (≤20, tải trước qua POST /account/ai/uploads), aspect_ratio, duration 3–30, upscale4k goc|2k|4k}
  → {id}; GET /v1/generations/{id} → queued | processing | succeeded (output.files[0].url) | failed | cancelled.
  Gói Grok vô hạn (use_pass) chỉ áp dụng cho model Grok.
Gói Grok vô hạn: gửi use_pass true → 0 Credit với 720p (1080p tính thêm phí nâng nét).
Lỗi: 400 sai tham số / hết số dư, 401 khóa sai, 403 bị khóa, 409 quá số luồng / SV bảo trì, 429 gọi quá nhanh."""
import base64
import http.client
import json
import mimetypes
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import grok_api
from .muse_api import MuseAPIError, _message, keep_trying, submitted

BASE_URL = "https://sangtaoai.pro/api"
NAME = "SangTaoAI"
VIDEO_MODELS = ("grok-imagine-video-1.5", "muse-video")
MUSE_MODEL = "muse-video"
MUSE_SERVER = "sv59"
MUSE_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
MUSE_MAX_REFS = 20
MUSE_MAX_BYTES = 50 * 1024 * 1024
IMAGE_MODELS = ("nano-banana-pro", "gpt-image-2")
SECONDS = (6, 8, 10, 15)
RESOLUTIONS = ("480p", "720p", "1080p")
MAX_REFS = 5  # grok-video-1.5 trên sangtaoai nhận tối đa 5 ảnh tham chiếu
MAX_EDIT_IMAGES = 5


def model_for(value):
    return value if value in VIDEO_MODELS else VIDEO_MODELS[0]


def is_muse(model):
    return model == MUSE_MODEL


def muse_tokens(prompt):
    """@ImageN của tool → @Ảnh N (cách gọi ảnh tham chiếu của Muse)."""
    return re.sub(r"@Image\s?(\d+)", lambda m: f"@Ảnh {m[1]}", str(prompt), flags=re.IGNORECASE)


def muse_duration(duration):
    match = re.search(r"\d+", str(duration or ""))
    return max(3, min(30, int(match[0]) if match else 3))


def muse_upscale(resolution):
    return "2k" if resolution == "1080p" else "goc"


def image_model_for(value):
    return value if value in IMAGE_MODELS else IMAGE_MODELS[0]


def resolution_for(value):
    return value if value in RESOLUTIONS else "720p"


def seconds_for(duration):
    """Mốc gần nhất model nhận (6/8/10/15) — làm tròn lên để không cắt mất cảnh."""
    want = grok_api.seconds_for(duration)
    return next((s for s in SECONDS if s >= want), SECONDS[-1])


def explain(status, message, code=""):
    low = f"{message} {code}".lower()
    if status == 401:
        return MuseAPIError(f"Khóa {NAME} sai, hết hạn hoặc đã thu hồi. Tạo khóa mới ở sangtaoai.pro › API cho nhà phát "
                            f"triển rồi lưu lại. ({message})", "auth", unsent=True, status=status, code=code)
    if status < 500 and any(w in low for w in ("số dư", "so du", "insufficient", "balance", "credit", "không đủ")):
        return MuseAPIError(f"{NAME} báo không đủ Credit (chưa tạo đơn, chưa trừ tiền). Nạp thêm ở sangtaoai.pro hoặc bật "
                            "«Dùng gói Grok vô hạn» rồi bấm Chạy lại.", "quota", unsent=True, status=status,
                            code="insufficient_credits")
    if status == 403:
        return MuseAPIError(f"Khóa {NAME} không được gọi lệnh này hoặc tài khoản đang bị tạm khóa tạo đơn ({message}).",
                            "auth", unsent=True, status=status, code=code)
    if status in (409, 429):
        return MuseAPIError(f"{NAME} đang bận (quá số luồng / máy chủ bảo trì / gọi quá nhanh) — tool tự gửi lại sau. "
                            f"({message})", "quota", unsent=True, status=status, code=code)
    if 400 <= status < 500:
        return MuseAPIError(f"{NAME} không nhận yêu cầu: {message}", "rejected", unsent=True, status=status, code=code)
    return MuseAPIError(f"Máy chủ {NAME} lỗi ({status}): {message}", "server", unsent=status == 503, status=status)


def _error_text(raw, status):
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {}
    if isinstance(data, dict) and data.get("message") and not isinstance(data.get("error"), dict):
        return str(data["message"])[:500], str(data.get("code") or "")
    return _message(raw, status)


def request(method, path, key, body=None, timeout=120, opener=None, raw=None, content_type="application/json", headers=None):
    if raw is not None:
        data = raw
    else:
        data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "HanaMedia",
                   **(headers or {})}
    if data is not None:
        req_headers["Content-Type"] = content_type
    req = urllib.request.Request(BASE_URL + path, data=data, method=method, headers=req_headers)
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as response:
            content = response.read()
    except urllib.error.HTTPError as error:
        message, code = _error_text(error.read(), error.code)
        raise explain(error.code, message, code) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        raise MuseAPIError(f"Không kết nối được {NAME} ({getattr(error, 'reason', error)}).", "network") from None
    try:
        return json.loads(content or b"{}")
    except ValueError:
        raise MuseAPIError(f"{NAME} trả về dữ liệu không đọc được.", "server") from None


def check_key(key, opener=None, **_):
    """Miễn phí: số dư Credit + trạng thái gói Grok vô hạn (nếu có)."""
    credits = request("GET", "/account/credits", key, timeout=30, opener=opener)
    balance = {"credits": credits.get("credits"), "concurrency": credits.get("concurrency")}
    try:
        grok_pass = request("GET", "/account/ai/grok-pass", key, timeout=30, opener=opener)
        if grok_pass.get("active"):
            balance["pass_threads"] = grok_pass.get("threads")
            balance["pass_hours"] = round(float(grok_pass.get("expiresInSec") or 0) / 3600, 1)
    except MuseAPIError as error:
        if error.kind == "auth" and error.status == 401:
            raise
    return {"ok": True, "video": True, "image": True, "models": list(VIDEO_MODELS),
            "balance": {k: v for k, v in balance.items() if v is not None}}


def upload(key, path, index=1, opener=None):
    """Tải 1 ảnh lên sangtaoai (POST /account/ai/uploads) → URL công khai dùng làm ảnh tham chiếu Muse."""
    file = Path(path)
    data = file.read_bytes()
    if len(data) > MUSE_MAX_BYTES:
        raise MuseAPIError(f"Ảnh {file.name} lớn quá 50 MB, {NAME} không nhận.", "rejected", unsent=True)
    boundary = "HanaMedia" + uuid.uuid4().hex
    mime = mimetypes.guess_type(file.name)[0] or "image/png"
    ext = file.suffix.lower() if file.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
    name = f"image{index}{ext}"  # tên ASCII: tránh lỗi header với tên tiếng Việt
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    result = request("POST", "/account/ai/uploads", key, raw=body, timeout=300, opener=opener,
                     content_type=f"multipart/form-data; boundary={boundary}")
    if not result.get("url"):
        raise MuseAPIError(f"{NAME} không trả link ảnh sau khi tải lên.", "server")
    return result["url"]


def _create_muse(key, prompt, images, duration, ratio, opener, resolution):
    if len(images) > MUSE_MAX_REFS:
        raise MuseAPIError(f"{NAME} (Muse Video 2) nhận tối đa {MUSE_MAX_REFS} ảnh tham chiếu, prompt này có {len(images)} ảnh.",
                           "rejected", unsent=True)
    try:
        urls = [upload(key, p, i, opener) for i, p in enumerate(images, 1)]
    except MuseAPIError as error:
        error.unsent = True  # mới tải ảnh lên, chưa đặt đơn: chạy lại không bị tính tiền hai lần
        raise
    body = {"model": MUSE_MODEL, "server": MUSE_SERVER, "prompt": muse_tokens(prompt)[:8000], "ref_type": "image",
            "aspect_ratio": grok_api.ratio_for(ratio, MUSE_RATIOS), "duration": muse_duration(duration),
            "upscale4k": muse_upscale(resolution)}
    if urls:
        body["image_urls"] = urls
    try:
        gen = request("POST", "/v1/generations", key, body, timeout=180, opener=opener,
                      headers={"Idempotency-Key": uuid.uuid4().hex})
    except MuseAPIError as error:
        if error.kind == "network":
            error.unsent = False
        raise
    if not gen.get("id"):
        raise MuseAPIError(f"{NAME} không trả mã đơn.", "server")
    return {"id": gen["id"], "status": gen.get("status", "")}


def create_video(key, prompt, images=(), duration=8, ratio="16:9", opener=None, model="", resolution="720p",
                 use_pass=False, **_):
    images = [p for p in (images or []) if p]
    if is_muse(model):
        return _create_muse(key, prompt, images, duration, ratio, opener, resolution)
    if len(images) > MAX_REFS:
        raise MuseAPIError(f"{NAME} (Grok Video 1.5) nhận tối đa {MAX_REFS} ảnh tham chiếu, prompt này có {len(images)} ảnh.",
                           "rejected", unsent=True)
    body = {"model": model_for(model), "prompt": grok_api.grok_tokens(prompt)[:20000],
            "seconds": str(seconds_for(duration)), "aspect_ratio": grok_api.ratio_for(ratio, ("16:9", "9:16", "1:1", "4:3",
                                                                                               "3:4", "3:2", "2:3")),
            "resolution": resolution_for(resolution)}
    if images:
        body["reference_images"] = [{"url": grok_api.data_url(p)} for p in images]
        if body["resolution"] == "1080p":
            body["resolution"] = "720p"  # chế độ ảnh tham chiếu tối đa 720p
    if use_pass:
        body["use_pass"] = True
    try:
        job = request("POST", "/v1/videos", key, body, timeout=180, opener=opener)
    except MuseAPIError as error:
        if error.kind == "network":  # đã gửi mà mất trả lời: có thể đã tạo đơn — không tự gửi lại
            error.unsent = False
        raise
    if not job.get("id"):
        raise MuseAPIError(f"{NAME} không trả mã đơn.", "server")
    return job


def _poll_path(model, video_id):
    return f"/v1/generations/{video_id}" if is_muse(model) else f"/v1/videos/{video_id}"


@submitted
def wait_video(key, video_id, opener=None, progress=None, stop=None, sleep=time.sleep, timeout=1200, interval=8,
               model="", **_):
    started = time.monotonic()
    while True:
        try:
            job = request("GET", _poll_path(model, video_id), key, timeout=60, opener=opener)
        except MuseAPIError as error:
            if error.kind not in ("network", "server", "quota") or time.monotonic() - started > timeout:
                raise
            # mất mạng khi đang chờ: hỏi lại tới hết giờ, việc vẫn chạy và đã tính tiền
            job = {"status": "in_progress"}
        status = str(job.get("status") or "")
        if status in ("completed", "succeeded"):
            return job
        if status in ("failed", "cancelled"):
            err = job.get("error") or {}
            detail = (err.get("message") if isinstance(err, dict) else str(err)) or status
            raise MuseAPIError(f"{NAME} báo tạo thất bại (đơn được hoàn tiền): {detail}"[:450]
                               + " Sửa prompt / ảnh nếu cần rồi bấm «Tạo lại».", "rejected")
        if progress:
            try:
                pct = int(job.get("progress") or 0) or int((time.monotonic() - started) / 180 * 100)
                progress(min(95, pct), "queued" if status == "queued" else "in_progress")
            except Exception:
                pass
        if stop and stop():
            raise MuseAPIError(f"Đã dừng chờ (đơn vẫn chạy trên {NAME}).", "server")
        if time.monotonic() - started > timeout:
            raise MuseAPIError(f"{NAME} quá lâu không trả kết quả.", "server")
        sleep(interval)


def _video_url(job):
    url = job.get("video_url")
    if not url:
        files = (job.get("output") or {}).get("files") or []
        url = next((f.get("url") for f in files if f.get("url")), "")
    return url


@submitted
@keep_trying
def download_video(key, video_id, target, opener=None, model="", **_):
    job = request("GET", _poll_path(model, video_id), key, timeout=60, opener=opener)
    if job.get("status") not in ("completed", "succeeded"):
        raise MuseAPIError(f"Video trên {NAME} chưa xong.", "server")
    content = grok_api.fetch(_video_url(job), opener=opener)  # link file: không gửi khóa API kèm
    if len(content) < 1024:
        raise MuseAPIError(f"{NAME} trả về file video rỗng.", "server")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    part.write_bytes(content)
    part.replace(target)
    return target


def generate_image(key, prompt, images=(), aspect="16:9", opener=None, image_model="", use_pass=False, **_):
    images = [p for p in (images or []) if p]
    if len(images) > MAX_EDIT_IMAGES:
        raise MuseAPIError(f"{NAME} nhận tối đa {MAX_EDIT_IMAGES} ảnh mẫu khi tạo ảnh, tác vụ này có {len(images)} ảnh.",
                           "rejected", unsent=True)
    body = {"model": image_model_for(image_model), "prompt": grok_api.grok_tokens(prompt)[:20000], "n": 1,
            "aspect_ratio": grok_api.ratio_for(aspect, grok_api.IMAGE_RATIOS), "response_format": "b64_json"}
    path = "/v1/images/generations"
    if images:
        body["images"] = [{"image_url": grok_api.data_url(p)} for p in images]
        path = "/v1/images/edits"
    data = request("POST", path, key, body, timeout=600, opener=opener)
    item = (data.get("data") or [{}])[0]
    content = base64.b64decode(item["b64_json"]) if item.get("b64_json") else grok_api.fetch(item.get("url"), 300, opener)
    if len(content) < 100:
        raise MuseAPIError(f"{NAME} trả về ảnh rỗng.", "rejected")
    return content
