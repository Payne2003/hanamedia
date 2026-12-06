"""Tạo ảnh tham chiếu (Master / ảnh cảnh) của Reference Studio bằng Veo 3 (Google) thay cho Muse.

Hai cách, theo Cài đặt › Veo 3 & Google Flow:
- "api": Google API key (cùng khóa của Veo 3) → mô hình ảnh Gemini (Nano Banana), gửi kèm ảnh Master làm ảnh tham chiếu.
- "chrome": Google Flow trong Chrome (hồ sơ google-flow của tool) → chế độ Hình ảnh, tải ảnh Master lên làm thành phần,
  điền prompt, bấm Tạo rồi tải ảnh về.
Đã gửi yêu cầu mà không rõ kết quả thì KHÔNG tự gửi lại (giống Muse): tác vụ thành "chưa rõ" để người dùng kiểm tra.
"""
import base64
import json
import mimetypes
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .ai_api import NoRedirect

BASE = "https://generativelanguage.googleapis.com/v1beta/"
IMAGE_MODELS = {"nano-banana": ("Nano Banana · nhanh", "gemini-2.5-flash-image"),
                "nano-banana-pro": ("Nano Banana Pro · đẹp hơn", "gemini-3-pro-image-preview")}
API_ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4")


class Rejected(ValueError):
    """Google trả lời rõ ràng là không tạo ảnh (lỗi HTTP, chặn nội dung...): không tốn ảnh, chạy lại được."""


class Unknown(ValueError):
    """Đã gửi nhưng không rõ kết quả (mất mạng, hết giờ chờ...): không tự gửi lại."""


class Blocked(ValueError):
    """Flow cần người dùng xử lý (đăng nhập, CAPTCHA, hết tín dụng): dừng chạy, tác vụ chưa gửi về hàng chờ."""


def image_part(path):
    path = Path(path)
    data = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    return {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode("ascii")}}


def api_request(url, key, payload, timeout=240, opener=None):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "generativelanguage.googleapis.com" or parsed.username or parsed.port:
        raise Rejected("Địa chỉ Google API không hợp lệ.")
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with (opener or urllib.request.build_opener(NoRedirect())).open(req, timeout=timeout) as response:
            return json.loads(response.read(80_000_000) or b"{}")
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = (json.loads(error.read(200_000) or b"{}").get("error") or {}).get("message", "")
        except Exception:
            pass
        hint = {400: "Prompt hoặc ảnh tham chiếu không hợp lệ", 401: "API key sai", 403: "API key chưa có quyền dùng mô hình ảnh",
                404: "Mô hình ảnh không có cho khóa này", 429: "Hết hạn mức Google API (thử lại sau)"}.get(error.code, "Google API lỗi")
        raise Rejected(f"{hint} (HTTP {error.code}){': ' + detail[:200] if detail else ''}.") from None
    except (TimeoutError, OSError, ValueError) as error:
        raise Unknown(f"Không nhận được trả lời từ Google API ({type(error).__name__}). Ảnh có thể chưa được tạo; "
                      "bấm Tạo lại nếu cần.") from None


def generate_api(key, prompt, input_files=(), aspect="16:9", model="nano-banana", opener=None):
    """Tạo MỘT ảnh qua Google API. Trả về bytes ảnh. Ảnh Master (nếu có) gửi kèm làm ảnh tham chiếu."""
    if not key:
        raise Rejected("Chưa có Google API key. Lưu khóa ở Cài đặt › Veo 3 & Google Flow.")
    if model not in IMAGE_MODELS:
        model = "nano-banana"
    parts = [{"text": prompt}] + [image_part(f) for f in input_files]
    config = {"responseModalities": ["IMAGE"]}
    if aspect in API_ASPECTS:
        config["imageConfig"] = {"aspectRatio": aspect}
    result = api_request(BASE + "models/" + IMAGE_MODELS[model][1] + ":generateContent", key,
                         {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}, opener=opener)
    for candidate in result.get("candidates") or []:
        for part in (candidate.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data") or {}
            if inline.get("data"):
                try:
                    return base64.b64decode(inline["data"])
                except ValueError:
                    raise Rejected("Google API trả ảnh hỏng.") from None
    reason = ((result.get("promptFeedback") or {}).get("blockReason")
              or next((c.get("finishReason") for c in result.get("candidates") or [] if c.get("finishReason")), ""))
    raise Rejected("Google API không trả ảnh" + (f" ({reason}: prompt có thể vi phạm chính sách nội dung)" if reason else "") + ".")


# ---------------------------------------------------------------------------------------------------------------------
# Google Flow trong Chrome
FLOW_SETTLE = 900  # tối đa 15 phút chờ một ảnh


def check_page(state):
    if state.get("login"):
        raise Blocked("Hãy đăng nhập Google Flow (Cài đặt › Veo 3 › Đăng nhập Google) rồi bật lại.")
    if state.get("captcha"):
        raise Blocked("Google Flow yêu cầu xác minh CAPTCHA trong Chrome.")
    if state.get("quota"):
        raise Blocked("Google Flow báo hết lượt hoặc tín dụng.")


class FlowImages:
    """Chạy lần lượt các tác vụ ảnh bằng Google Flow trong MỘT cửa sổ Chrome / một dự án Flow (chạy trên luồng Flow của
    bộ chạy). claim() trả (task, None) hoặc None; refs: ReferenceStudio."""

    def __init__(self, refs, claim, open_flow, status=lambda text: None, stop=lambda: False, wake=lambda: None):
        self.refs, self.claim, self.open_flow = refs, claim, open_flow
        self.status, self.stop, self.wake = status, stop, wake

    def run(self):
        from .hana_short.veo import FlowVeo, UPLOAD_CALL, wait_download  # noqa: F401
        folder = Path(tempfile.mkdtemp(prefix="flow-ref-"))
        flow = FlowVeo({}, lambda: self.open_flow(folder))
        project = ""
        try:
            while not self.stop():
                claimed = self.claim()
                if not claimed:
                    return
                task = claimed[0]
                try:
                    project = self.one(flow, folder, task, project)
                except Blocked as error:
                    self.status(str(error))
                    raise
                finally:
                    self.wake()
        finally:
            flow.close()
            import shutil
            shutil.rmtree(folder, ignore_errors=True)

    def one(self, flow, folder, task, project):
        from .hana_short.veo import UPLOAD_CALL, wait_download
        refs, task_id = self.refs, task["id"]
        submitted = False
        try:
            refs.phase(task_id, "Mở Google Flow", 10)
            state = flow.call("state")
            check_page(state)
            if not project or not state.get("onProject") or state.get("url") != project:
                opened = flow.call("openNewProject")
                if not opened.get("ok"):
                    if flow.call("state").get("login"):
                        raise Blocked("Hãy đăng nhập Google Flow (Cài đặt › Veo 3 › Đăng nhập Google) rồi bật lại.")
                    raise ValueError(opened.get("detail") or "Không mở được dự án Google Flow.")
                project = opened["url"]
            refs.phase(task_id, "Chọn chế độ Hình ảnh", 15)
            settings = flow.call("applySettings", {"kind": ["Hình ảnh", "Image"], "aspect_ratio": task.get("aspect") or "16:9",
                                                   "outputs": "x1"})
            if not settings.get("ok"):
                raise ValueError(settings.get("detail") or "Flow chưa chuyển sang chế độ Hình ảnh.")
            files = task.get("input_files") or []
            if files:
                refs.phase(task_id, f"Tải {len(files)} ảnh Master lên Flow", 20)
                payload = []
                for f in files:
                    part = image_part(f)["inline_data"]
                    payload.append({"b64": part["data"], "filename": Path(f).name, "mime": part["mime_type"]})
                before_chips = flow.call("promptChips")
                up = flow.driver.execute_async_script(UPLOAD_CALL, payload)
                if not isinstance(up, dict) or not up.get("ok"):
                    raise ValueError((up or {}).get("detail") or "Không tải được ảnh Master lên Flow.")
                deadline = time.monotonic() + 60
                while flow.call("promptChips") < before_chips + len(files):
                    if time.monotonic() > deadline:
                        raise ValueError("Flow chưa nhận đủ ảnh Master vào ô prompt.")
                    time.sleep(1)
            prompt = flow.call("setPrompt", task["prompt"])
            if not prompt.get("ok"):
                raise ValueError(prompt.get("detail") or "Flow chưa nhận prompt.")
            before = flow.call("snapshot")
            check_page(flow.call("state"))
            if self.stop():
                refs.fail(task_id, "Bộ chạy dừng trước khi gửi.", unsent=True)
                return project
            refs.submitting(task_id, "Veo 3 (Google Flow)")
            refs.phase(task_id, "Đã gửi Google Flow, chờ ảnh", 40, url=project)
            submitted = True
            result = flow.call("clickGenerateAndConfirm", 60, before)
            if not result.get("ok"):
                if result.get("unknown") is False:
                    submitted = False
                    refs.unsubmit(task_id)
                raise ValueError(result.get("detail") or "Flow chưa xác nhận yêu cầu tạo ảnh.")
            evidence = {**result["evidence"], "kind": "image"}
            deadline = time.monotonic() + FLOW_SETTLE
            while time.monotonic() < deadline and not self.stop():
                check_page(flow.call("state"))
                watched = flow.call("watch", evidence, before["keys"], 8)
                if watched["state"] != "running":
                    break
                refs.phase(task_id, "Google Flow đang tạo ảnh" + (f" · {watched['tile']['percent']}"
                                                                  if (watched.get("tile") or {}).get("percent") else ""), 60)
            else:
                raise ValueError("Đã dừng chờ ảnh từ Google Flow.")
            if watched["state"] == "failed":
                raise Rejected(watched.get("detail") or "Google Flow báo tạo ảnh thất bại.")
            tile = watched.get("tile") or {}
            if watched["state"] != "done" or not tile.get("key"):
                raise ValueError(watched.get("detail") or "Chưa xác định được ảnh của prompt này.")
            refs.phase(task_id, "Tải ảnh về", 85)
            names = {p.name for p in folder.iterdir()}
            download = flow.call("download", tile["key"], 0)
            if not download.get("ok"):
                raise ValueError(download.get("detail") or "Không tải được ảnh từ Flow.")
            path = wait_download(folder, names, 120)
            if not path:
                raise ValueError("Flow chưa tải ảnh về.")
            data = path.read_bytes()
            path.unlink(missing_ok=True)
            refs.complete(task_id, data, f"{task['kind']}-{task_id[:8]}{path.suffix or '.png'}")
            return project
        except Blocked as error:
            if submitted:
                refs.fail(task_id, f"Đã gửi Google Flow nhưng {error} Kiểm tra dự án: {project}", uncertain=True)
            else:
                refs.fail(task_id, str(error), unsent=True)  # chưa gửi: về hàng chờ, không tính lượt
            raise
        except Rejected as error:
            refs.fail(task_id, str(error))
            return project
        except Exception as error:
            message = str(error)[:400]
            if submitted:
                refs.fail(task_id, f"{message} · Kiểm tra dự án Flow: {project}", uncertain=True)
            else:
                refs.fail(task_id, message)
            return ""  # mở dự án mới cho tác vụ sau (trang có thể đang ở trạng thái lạ)
