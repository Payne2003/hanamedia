"""Muse qua API chính thức của Meta (Meta Model API, https://api.meta.ai/v1) — không cần Chrome / tài khoản Muse.

Video: Muse Video 2 (`muse-video-2.0`) — POST /v1/videos (JSON) trả về việc ngay, hỏi GET /v1/videos/{id} tới khi
`completed`, tải MP4 ở GET /v1/videos/{id}/content. Ảnh đính kèm gửi trong `reference_images` (base64 data URL) và gọi
tên @Image1… theo thứ tự trong prompt. Ảnh: Muse Image 2 (`muse-image-2.0`) — /v1/images/generations (chỉ chữ) hoặc
/v1/images/edits (kèm ảnh, JSON `images`), trả ảnh base64.

Trả phí theo Meta: video khoảng $0.08 / giây, ảnh khoảng $0.01 / ảnh. Khóa lưu mã hóa trong KeyVault (`_muse_api`)."""
import base64
import functools
import http.client
import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = "https://api.meta.ai/v1"
VIDEO_MODEL = "muse-video-2.0"
IMAGE_MODEL = "muse-image-2.0"
RATIOS = ("16:9", "9:16", "4:3", "3:4", "1:1", "21:9")
IMAGE_SIZES = {"16:9": "1536x1024", "9:16": "1024x1536", "1:1": "1024x1024", "4:3": "1536x1024", "3:4": "1024x1536",
               "21:9": "1536x1024"}
ENV_KEYS = ("HANAMEDIA_MUSE_API_KEY", "MODEL_API_KEY")
VAULT_RECORD = "_muse_api"
MAX_IMAGES = 20  # Muse Video 2 nhận tối đa 20 ảnh tham chiếu
MAX_IMAGE_BYTES = 15 * 1024 * 1024


class MuseAPIError(Exception):
    """kind: auth (khóa sai / hết quyền), quota (429 / hết tiền), rejected (Meta từ chối nội dung / yêu cầu sai),
    server (máy chủ Meta lỗi), network (mất mạng). unsent=True: chắc chắn Meta CHƯA nhận việc, gửi lại an toàn."""

    def __init__(self, message, kind="server", unsent=False, status=0, code=""):
        super().__init__(message)
        self.kind, self.unsent, self.status, self.code = kind, unsent, status, code


def submitted(func):
    """Bọc các hàm chạy SAU khi việc đã được nhận (chờ, tải kết quả): lỗi 429 / 401 / 503 lúc hỏi trạng thái không có nghĩa
    là "chưa gửi". Để unsent=True ở đây thì bộ chạy sẽ gửi lại prompt và người dùng mất tiền hai lần."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except MuseAPIError as error:
            error.unsent = False
            raise
    return wrapper


RETRY_WAITS = (3, 10, 30)  # giây chờ giữa các lần tải lại file kết quả


def keep_trying(func):
    """Tải kết quả đã trả tiền: chập chờn một lần (đứt mạng giữa file, máy chủ bận) thì tải lại, không bỏ mất video."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        for wait in RETRY_WAITS:
            try:
                return func(*args, **kwargs)
            except MuseAPIError as error:
                if error.kind not in ("network", "server", "quota"):
                    raise
            time.sleep(wait)
        return func(*args, **kwargs)
    return wrapper


def key_ok(key):
    return isinstance(key, str) and bool(re.fullmatch(r"[A-Za-z0-9._:\-+/=]{8,400}", key))


def credential(vault):
    """(khóa, nguồn). Biến môi trường được ưu tiên (máy chủ / chạy thử), rồi tới KeyVault."""
    for name in ENV_KEYS:
        if os.environ.get(name):
            return os.environ[name], "environment"
    try:
        return str((vault.private_record(VAULT_RECORD) or {}).get("key") or ""), "local"
    except Exception:
        return "", "local"


def ratio_for(aspect):
    value = str(aspect or "").replace(" ", "")
    return value if value in RATIOS else "16:9"


def duration_for(value, default=10):
    """Số giây Muse Video 2 nhận: 4–30, mặc định 10 (đọc được cả "8s", "8 giây", 8)."""
    match = re.search(r"\d+", str(value or ""))
    seconds = int(match[0]) if match else default
    return max(4, min(30, seconds))


def data_url(path):
    file = Path(path)
    data = file.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise MuseAPIError(f"Ảnh {file.name} lớn quá 15 MB, Muse API không nhận.", "rejected", unsent=True)
    mime = mimetypes.guess_type(file.name)[0] or "image/png"
    if not mime.startswith("image/"):
        mime = "image/png"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _message(raw, status):
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {}
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or f"HTTP {status}")[:500], str(error.get("code") or error.get("type") or "")
    if isinstance(error, str):
        return error[:500], ""
    return (raw or b"").decode("utf-8", "replace")[:300] or f"HTTP {status}", ""


def explain(status, message, code):
    if status in (401, 403):
        return MuseAPIError("Khóa Muse API sai, hết hạn hoặc chưa được bật Muse Video/Image. Kiểm tra lại khóa ở Cài đặt › "
                            f"Muse API. (Meta: {message})", "auth", unsent=True, status=status, code=code)
    if status == 429 or code in ("insufficient_quota", "rate_limit_exceeded"):
        return MuseAPIError(f"Muse API đang giới hạn tốc độ hoặc hết hạn mức / tiền trong tài khoản Meta. (Meta: {message})",
                            "quota", unsent=True, status=status, code=code)
    if code == "content_policy_violation":
        return MuseAPIError(f"Meta từ chối nội dung (chính sách an toàn). Sửa prompt hoặc ảnh rồi chạy lại. (Meta: {message})",
                            "rejected", unsent=True, status=status, code=code)
    if 400 <= status < 500:
        return MuseAPIError(f"Muse API không nhận yêu cầu: {message}", "rejected", unsent=True, status=status, code=code)
    # 5xx: 503 là máy chủ bận chưa nhận việc; lỗi khác không chắc việc đã được tạo hay chưa
    return MuseAPIError(f"Máy chủ Muse API lỗi ({status}): {message}", "server", unsent=status == 503, status=status, code=code)


def request(method, path, key, body=None, timeout=120, opener=None, raw=False):
    """Gọi Meta Model API. raw=True trả bytes (tải MP4). Lỗi mạng: MuseAPIError(kind='network')."""
    url = path if path.startswith("https://") else BASE_URL + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json" if not raw else "*/*",
        "User-Agent": "HanaMedia", **({"Content-Type": "application/json"} if data is not None else {})})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(req, timeout=timeout) as response:
            content = response.read()
    except urllib.error.HTTPError as error:
        message, code = _message(error.read(), error.code)
        raise explain(error.code, message, code) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        reason = getattr(error, "reason", error)
        raise MuseAPIError(f"Không kết nối được Muse API ({reason}).", "network") from None
    if raw:
        return content
    try:
        return json.loads(content or b"{}")
    except ValueError:
        raise MuseAPIError("Muse API trả về dữ liệu không đọc được.", "server") from None


def check_key(key, opener=None):
    """Kiểm tra khóa bằng GET /v1/models (miễn phí, không tạo gì). Trả danh sách model Muse thấy được."""
    data = request("GET", "/models", key, timeout=30, opener=opener)
    models = [str(m.get("id")) for m in data.get("data") or [] if isinstance(m, dict) and m.get("id")]
    return {"ok": True, "models": models, "video": VIDEO_MODEL in models or not models,
            "image": IMAGE_MODEL in models or not models}


def create_video(key, prompt, images=(), duration=10, ratio="16:9", opener=None, safety_id=""):
    images = list(images or [])[:MAX_IMAGES]
    body = {"model": VIDEO_MODEL, "prompt": str(prompt), "duration": duration_for(duration), "ratio": ratio_for(ratio)}
    if images:
        body["reference_images"] = [{"image_url": data_url(path)} for path in images]
    if safety_id:
        body["safety_identifier"] = str(safety_id)[:64]
    try:
        job = request("POST", "/videos", key, body, timeout=180, opener=opener)
    except MuseAPIError as error:
        if error.kind == "network":  # đã gửi đi nhưng không có trả lời: có thể Meta đã nhận việc — KHÔNG tự gửi lại
            error.unsent = False
        raise
    if not job.get("id"):
        raise MuseAPIError("Muse API không trả mã việc tạo video.", "server")
    return job


def video_status(key, video_id, opener=None):
    return request("GET", f"/videos/{video_id}", key, timeout=60, opener=opener)


@submitted
def wait_video(key, video_id, opener=None, progress=None, stop=None, sleep=time.sleep, timeout=2700, interval=15):
    """Hỏi trạng thái tới khi xong. Trả job đã hoàn thành; lỗi / quá giờ thì MuseAPIError (việc đã gửi, không gửi lại)."""
    started = time.monotonic()
    while True:
        try:
            job = video_status(key, video_id, opener)
        except MuseAPIError as error:
            if error.kind not in ("network", "server", "quota") or time.monotonic() - started > timeout:
                raise
            # mất mạng khi đang chờ: hỏi lại tới hết giờ, việc vẫn chạy bên Meta (đã tính tiền)
            job = {"status": "in_progress"}
        status = str(job.get("status") or "")
        if status == "completed":
            return job
        if status in ("failed", "cancelled", "expired"):
            error = job.get("error") if isinstance(job.get("error"), dict) else {}
            code = str(error.get("code") or "")
            message = str(error.get("message") or "Muse API báo tạo video thất bại.")[:500]
            if code == "content_policy_violation":
                message = "Video bị Meta chặn sau khi tạo (chính sách an toàn). Sửa prompt hoặc ảnh rồi chạy lại. " \
                          f"(Meta: {message})"
            raise MuseAPIError(message, "rejected" if code == "content_policy_violation" else "server", code=code)
        if progress:
            try:
                progress(int(job.get("progress") or 0), status)
            except Exception:
                pass
        if stop and stop():
            raise MuseAPIError("Đã dừng chờ video (việc vẫn chạy trên Meta).", "server")
        if time.monotonic() - started > timeout:
            raise MuseAPIError("Muse API quá lâu không trả video.", "server")
        sleep(interval)


@submitted
@keep_trying
def download_video(key, video_id, target, opener=None):
    content = request("GET", f"/videos/{video_id}/content", key, timeout=600, opener=opener, raw=True)
    if len(content) < 1024:
        raise MuseAPIError("Muse API trả về file video rỗng.", "server")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    part.write_bytes(content)
    part.replace(target)
    return target


def generate_image(key, prompt, images=(), aspect="16:9", opener=None, safety_id=""):
    """Một ảnh bằng Muse Image 2; có ảnh đầu vào (ảnh Master) thì dùng images/edits. Trả bytes ảnh."""
    images = list(images or [])[:10]  # Muse Image 2 nhận tối đa 10 ảnh đầu vào
    body = {"model": IMAGE_MODEL, "prompt": str(prompt), "size": IMAGE_SIZES.get(ratio_for(aspect), "1536x1024")}
    if safety_id:
        body["safety_identifier"] = str(safety_id)[:64]
    path = "/images/generations"
    if images:
        body["images"] = [{"image_url": data_url(p)} for p in images]
        path = "/images/edits"
    try:
        data = request("POST", path, key, body, timeout=300, opener=opener)
    except MuseAPIError as error:
        if error.kind != "rejected" or error.code == "content_policy_violation" or "size" not in str(error).lower():
            raise
        body.pop("size")  # cỡ ảnh không được hỗ trợ: để Meta tự chọn
        data = request("POST", path, key, body, timeout=300, opener=opener)
    items = data.get("data") or []
    encoded = items[0].get("b64_json") if items and isinstance(items[0], dict) else ""
    if not encoded:
        raise MuseAPIError("Muse API không trả ảnh.", "server")
    try:
        return base64.b64decode(encoded)
    except ValueError:
        raise MuseAPIError("Ảnh Muse API trả về bị hỏng.", "server") from None


# ---------- chọn nhà cung cấp: KVAPI (mua theo lượt) hoặc Meta Model API chính thức ----------
PROVIDERS = ("kvapi", "grok", "sangtao", "wibi", "meta")
PROVIDER_NAMES = {"kvapi": "KVAPI", "grok": "Grok API (xAI)", "sangtao": "SangTaoAI (Grok)", "wibi": "WIBI", "meta": "Meta Model API"}
GROK_RECORD = "_grok_api"
GROK_ENV_KEYS = ("XAI_API_KEY",)
SANGTAO_RECORD = "_sangtao_api"
SANGTAO_ENV_KEYS = ("SANGTAOAI_API_KEY",)
OWN_KEYS = {"grok": (GROK_RECORD, GROK_ENV_KEYS), "sangtao": (SANGTAO_RECORD, SANGTAO_ENV_KEYS),
            "wibi": ("_wibi_api", ("WIBI_API_KEY",))}


def provider_for(value):
    return value if value in PROVIDERS else "kvapi"


def provider_name(store):
    """Tên nhà cung cấp đang chọn để hiện lên giao diện / hàng đợi (vd «SangTaoAI (Grok)»)."""
    return PROVIDER_NAMES[provider_for(store.setting("muse_api_provider", "kvapi"))]


def record_for(provider):
    """Mỗi nhà cung cấp một ô khóa riêng trong KeyVault: đổi qua lại không phải dán lại khóa."""
    return OWN_KEYS.get(provider_for(provider), (VAULT_RECORD,))[0]


# ---- ô chọn nguồn API trong Studio: mỗi lựa chọn = (nhà cung cấp, model) ----
CHOICES = (
    ("wibi", "Muse Video · WIBI (720p, 4–30 giây)"),
    ("kvapi-muse-2", "Muse 2 · KVAPI (video 4–30 giây)"),
    ("kvapi-muse-1", "Muse 1 · KVAPI (video 10 giây, rẻ)"),
    ("sangtao-muse", "Muse Video 2 · SangTaoAI (138 Credit/video)"),
    ("sangtao-grok", "Grok Video 1.5 · SangTaoAI"),
    ("grok", "Grok Video 1.5 · xAI chính hãng"),
    ("meta", "Meta Model API"),
)


def choice_of(store):
    provider = provider_for(store.setting("muse_api_provider", "kvapi"))
    if provider == "kvapi":
        return "kvapi-muse-1" if store.setting("muse_api_model", "muse-2") == "muse-1" else "kvapi-muse-2"
    if provider == "sangtao":
        return "sangtao-muse" if store.setting("sangtao_video_model", "") == "muse-video" else "sangtao-grok"
    return provider


def apply_choice(store, choice):
    """Đổi nguồn theo lựa chọn trong Studio; trả về True nếu hợp lệ."""
    ids = dict(CHOICES)
    if choice not in ids:
        return False
    if choice.startswith("kvapi-"):
        store.save_setting("muse_api_provider", "kvapi")
        store.save_setting("muse_api_model", "muse-1" if choice.endswith("1") else "muse-2")
    elif choice.startswith("sangtao-"):
        store.save_setting("muse_api_provider", "sangtao")
        store.save_setting("sangtao_video_model", "muse-video" if choice == "sangtao-muse" else "grok-imagine-video-1.5")
    else:
        store.save_setting("muse_api_provider", choice)
    store.save_setting("muse_api_checked", {})
    return True


class Pinned:
    """Đọc cài đặt như thể đang chọn nguồn `choice`, không đổi cài đặt thật. Dùng cho việc đã đặt ở một nguồn: người dùng đổi
    nguồn giữa chừng thì vẫn hỏi trạng thái và tải video đúng nơi đã trả tiền."""

    def __init__(self, store, choice):
        self.store, self.values = store, {}
        apply_choice(self, choice)  # việc cũ chưa ghi nguồn (choice rỗng): dùng nguồn đang chọn

    def setting(self, name, default=None):
        return self.values.get(name, self.store.setting(name, default))

    def save_setting(self, name, value):
        self.values[name] = value


def credential_for(store, vault):
    """(khóa, nguồn) của nhà cung cấp đang chọn."""
    provider = provider_for(store.setting("muse_api_provider", "kvapi"))
    if provider not in OWN_KEYS:
        return credential(vault)
    record, env_keys = OWN_KEYS[provider]
    for name in env_keys:
        if os.environ.get(name):
            return os.environ[name], "environment"
    try:
        return str((vault.private_record(record) or {}).get("key") or ""), "local"
    except Exception:
        return "", "local"


class Client:
    """Cùng bộ hàm (check_key, create_video, wait_video, download_video, generate_image) cho mọi nhà cung cấp."""

    def __init__(self, module, name, **extra):
        self.module, self.name, self.extra = module, name, extra

    def __getattr__(self, attr):
        func = getattr(self.module, attr)
        return lambda *a, **kw: func(*a, **{**self.extra, **kw})


def client(provider="kvapi", model="muse-2", base="", resolution="720p", use_pass=False, image_model="", video_model=""):
    import sys
    provider = provider_for(provider)
    if provider == "wibi":
        from . import wibi_api
        return Client(wibi_api, wibi_api.NAME)
    if provider == "meta":
        return Client(sys.modules[__name__], PROVIDER_NAMES["meta"])
    if provider == "sangtao":
        from . import sangtao_api
        return Client(sangtao_api, sangtao_api.NAME, model=sangtao_api.model_for(video_model or model),
                      resolution=sangtao_api.resolution_for(resolution), use_pass=bool(use_pass),
                      image_model=sangtao_api.image_model_for(image_model))
    if provider == "grok":
        from . import grok_api
        return Client(grok_api, grok_api.NAME, model=grok_api.model_for(model),
                      resolution=grok_api.resolution_for(resolution))
    from . import kvapi
    return Client(kvapi, PROVIDER_NAMES["kvapi"], model=kvapi.model_for(model), base=kvapi.clean_base(base))


def client_from(store):
    provider = provider_for(store.setting("muse_api_provider", "kvapi"))
    if provider == "grok":
        return client("grok", store.setting("grok_api_model", ""), resolution=store.setting("grok_api_resolution", "720p"))
    if provider == "sangtao":
        return client("sangtao", resolution=store.setting("sangtao_resolution", "720p"),
                      use_pass=store.setting("sangtao_use_pass", False), image_model=store.setting("sangtao_image_model", ""),
                      video_model=store.setting("sangtao_video_model", "grok-imagine-video-1.5"))
    return client(provider, store.setting("muse_api_model", "muse-2"), store.setting("muse_api_base", ""))
