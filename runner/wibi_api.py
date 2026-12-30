"""WIBI jobs API. Contract documented at https://wibi.pro/docs."""
import http.client
import json
import mimetypes
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from . import grok_api
from .muse_api import MuseAPIError, duration_for, keep_trying, ratio_for, submitted

NAME = "WIBI"
BASE_URL = "https://api.wibi.pro"
VIDEO_MODEL = "muse-video"
IMAGE_MODEL = "muse-image"
RATIOS = ("16:9", "9:16", "1:1", "21:9", "4:3", "3:4")
HINTS = {401: "Khóa WIBI sai hoặc hết hạn. Kiểm tra lại khóa ở Cài đặt › Video & ảnh bằng API.",
         402: "Hết Credit WIBI. Nạp thêm rồi bấm Chạy.", 403: "Khóa WIBI không có quyền dùng model này.",
         429: "WIBI đang giới hạn tốc độ hoặc đủ số việc chạy cùng lúc."}


def request(method, path, key, body=None, opener=None, raw=None, content_type="application/json", headers=None):
    data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE_URL + path, data=data, method=method, headers={
        "Authorization": f"Bearer {key}", "Content-Type": content_type,
        "Accept": "application/json", "User-Agent": "HanaMedia", **(headers or {})})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=180) as response:
            result = json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            code = json.loads(error.read()).get("error", {}).get("code", "http_error")
        except (ValueError, AttributeError):
            code = "http_error"
        # WIBI explicitly refuses new jobs without charging for these two 503 codes.
        # A failure while polling an existing job must never trigger a new submit.
        if method == "POST" and path == "/v1/jobs" and error.code == 503 and code in ("maintenance", "model_unavailable"):
            reason = "WIBI đang bảo trì" if code == "maintenance" else "Model WIBI tạm thời chưa khả dụng"
            raise MuseAPIError(f"{reason}. Chưa trừ credit, sẽ tự thử lại sau 30 giây. (WIBI: {code}, HTTP 503)",
                               "server", unsent=True, status=503, code=code) from None
        kind = "auth" if error.code in (401, 403) else "quota" if error.code in (402, 429) else "server" if error.code >= 500 else "rejected"
        # A failed submit with a server error may already have created a charged job.
        hint = HINTS.get(error.code) or ("Máy chủ WIBI đang lỗi." if error.code >= 500 else "WIBI không nhận yêu cầu.")
        raise MuseAPIError(f"{hint} (WIBI: {code}, HTTP {error.code})", kind,
                           unsent=error.code < 500 and code != "idempotency_in_progress",
                           status=error.code, code=code) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        raise MuseAPIError(f"Không kết nối được WIBI ({getattr(error, 'reason', error)}).", "network") from None
    except ValueError:
        raise MuseAPIError("WIBI trả về dữ liệu không đọc được.", "server") from None
    if not isinstance(result, dict):
        raise MuseAPIError("WIBI trả về dữ liệu không hợp lệ.", "server")
    return result


def check_key(key, opener=None, **_):
    account = request("GET", "/v1/me", key, opener=opener)
    credits = account.get("creditBalance")
    try:
        credits = float(credits)
        credits = int(credits) if credits == int(credits) else round(credits, 2)
    except (TypeError, ValueError, OverflowError):
        credits = None  # không đọc được số dư: khóa vẫn dùng được, chỉ không hiện số
    return {"ok": True, "video": True, "image": True, "balance": {"credits": credits},
            "models": [VIDEO_MODEL, IMAGE_MODEL]}


def references(key, images, limit, opener=None):
    files = [Path(p) for p in (images or []) if p]
    if len(files) > limit:
        raise MuseAPIError(f"WIBI nhận tối đa {limit} ảnh tham chiếu.", "rejected", unsent=True)
    for file in files:
        if file.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp") or file.stat().st_size > 50 * 1024 * 1024:
            raise MuseAPIError("WIBI nhận ảnh JPEG, PNG, WebP tối đa 50 MB.", "rejected", unsent=True)
    refs = []
    for index, file in enumerate(files):
        boundary = "HanaMedia" + uuid.uuid4().hex
        mime = mimetypes.guess_type(file.name)[0] or "image/png"
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="image{index}{file.suffix.lower()}"\r\n'
                f"Content-Type: {mime}\r\n\r\n").encode() + file.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        try:
            uploaded = request("POST", "/v1/uploads", key, raw=body, opener=opener,
                               content_type=f"multipart/form-data; boundary={boundary}")
        except MuseAPIError as error:
            error.unsent = True  # Uploading a reference never submits a generation.
            raise
        if not uploaded.get("id"):
            raise MuseAPIError("WIBI không trả mã ảnh tải lên.", "server", unsent=True)
        refs.append({"role": "reference", "uploadId": uploaded["id"]})
    return refs


def create_video(key, prompt, images=(), duration=10, ratio="16:9", opener=None, **_):
    ratio = ratio_for(ratio)
    body = {"model": VIDEO_MODEL, "prompt": {"positive": prompt},
            "output": {"audio": True, "aspect": ratio, "durationS": duration_for(duration), "resolution": "720p"},
            "references": references(key, images, 20, opener)}
    job = request("POST", "/v1/jobs", key, body, opener=opener,
                  headers={"Idempotency-Key": str(uuid.uuid4())})
    if not job.get("id"):
        raise MuseAPIError("WIBI không trả mã tác vụ.", "server")
    return job


def video_status(key, video_id, opener=None, **_):
    return request("GET", "/v1/jobs/" + urllib.parse.quote(str(video_id), safe=""), key, opener=opener)


@submitted
def wait_video(key, video_id, opener=None, progress=None, stop=None, sleep=time.sleep, timeout=3600, interval=5, **_):
    started = time.monotonic()
    while True:
        if stop and stop():
            raise MuseAPIError("Đã dừng chờ WIBI. Tác vụ có thể tiếp tục trên máy chủ.", "network")
        try:
            job = video_status(key, video_id, opener)
        except MuseAPIError as error:
            if error.kind not in ("network", "server", "quota") or time.monotonic() - started >= timeout:
                raise
            job = {"status": "running"}  # chập chờn khi đang chờ: việc vẫn chạy và đã tính tiền, hỏi lại tới hết giờ
        status = job.get("status")
        if status == "succeeded":
            return job
        if status in ("failed", "cancelled"):
            error = job.get("error")
            code = str((error.get("code") if isinstance(error, dict) else error) or status)
            detail = str(error.get("message") or "") if isinstance(error, dict) else ""
            raise MuseAPIError(f"WIBI báo tạo thất bại: {detail or code}"[:450] + " Sửa prompt / ảnh nếu cần rồi bấm «Tạo lại».",
                               "rejected", code=code)
        if status not in ("queued", "running"):
            raise MuseAPIError("WIBI trả trạng thái tác vụ không hợp lệ.", "server")
        if progress:
            try:
                progress(int(job.get("progress") or 0), "in_progress" if status == "running" else "queued")
            except Exception:  # noqa: BLE001 - lỗi hiện tiến độ không được làm mất video đã trả tiền
                pass
        if time.monotonic() - started >= timeout:
            raise MuseAPIError("Hết thời gian chờ WIBI. Tác vụ có thể tiếp tục trên máy chủ.", "network")
        sleep(interval)


@submitted
@keep_trying
def result_bytes(key, job_id, kind, opener=None):
    """Hỏi lại việc để lấy link mới rồi tải (link chỉ dùng được thời gian ngắn)."""
    job = video_status(key, job_id, opener)
    if job.get("status") != "succeeded":
        raise MuseAPIError("Kết quả WIBI chưa hoàn thành.", "server")
    content = output_bytes(job, kind, opener)
    if not content:
        raise MuseAPIError("WIBI trả file rỗng.", "server")
    return content


def output_bytes(job, kind, opener=None):
    if job.get("expired"):
        raise MuseAPIError("Kết quả WIBI đã hết hạn lưu trữ.", "rejected")
    url = next((o.get("url") for o in job.get("outputs") or [] if isinstance(o, dict) and o.get("kind") == kind), None)
    if not url:
        raise MuseAPIError("WIBI không trả file kết quả.", "server")
    return grok_api.fetch(url, opener=opener)


def download_video(key, video_id, target, opener=None, **_):
    content = result_bytes(key, video_id, "video", opener)
    if len(content) < 1024:
        raise MuseAPIError("WIBI trả file video rỗng.", "server")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    part.write_bytes(content)
    part.replace(target)
    return target


def generate_image(key, prompt, images=(), aspect="16:9", opener=None, **_):
    aspect = aspect if aspect in ("3:2", "2:3") else ratio_for(aspect)
    body = {"model": IMAGE_MODEL, "prompt": {"positive": prompt}, "output": {"aspect": aspect},
            "references": references(key, images, 10, opener)}
    job = request("POST", "/v1/jobs", key, body, opener=opener,
                  headers={"Idempotency-Key": str(uuid.uuid4())})
    if not job.get("id"):
        raise MuseAPIError("WIBI không trả mã tác vụ ảnh.", "server")
    wait_video(key, job["id"], opener=opener)
    return result_bytes(key, job["id"], "image", opener)
