"""Chuyển kịch bản đã duyệt sang "Tạo video hàng loạt" (Studio) — MỘT nơi duy nhất cho mọi trang.

Trước đây AgentsPage.claude_import và SkillsPage._review_to_queue mỗi nơi tự chia prompt theo 200 và tự gọi /api/jobs.
Dịch vụ này gom lại: gói dữ liệu cảnh (mã cảnh, thứ tự, chương, prompt, ảnh tham chiếu, ảnh nhân vật, thời lượng, tỉ lệ,
nhà cung cấp, model) → chia nhóm ≤200 → đưa vào hàng đợi, KHÔNG tự bấm Chạy.

Chống trùng: mã batch sinh tất định từ nội dung (SHA-256 → UUID5). Backend bỏ qua nhóm đã có cùng (batch, vị trí) nên gửi lại
cả gói sau khi bị ngắt giữa chừng không tạo job thứ hai; tiến độ còn được ghi để báo "đã đưa X/Y".

Hàm ở đây chạy ở luồng nền (không đụng widget); gọi qua run_async.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field

CHUNK = 200                  # backend nhận 1–200 prompt mỗi lần (Store.enqueue / Veo enqueue)
MAX_JOBS = 10000             # giới hạn tác vụ của dữ liệu (Store.enqueue)
MAX_IMAGES = 10              # ảnh tham chiếu tối đa mỗi cảnh
_NAMESPACE = uuid.UUID("5b0f3e0e-6d0a-4c43-9a3e-4f1d1e7c9a11")

VEO_ALIASES = {"veo", "veo3", "veo-3", "veo 3", "flow", "google-flow", "google flow"}
VEO_MODELS = ("Veo 3.1 - Fast", "Veo 3.1 - Quality", "Veo 3.1 - Lite")


class TransferError(ValueError):
    """Gói chuyển không hợp lệ (báo thẳng cho người dùng, chưa gửi gì lên hàng đợi)."""


@dataclass
class Scene:
    prompt: str
    order: int = 0                    # thứ tự trong dự án, bắt đầu từ 1
    code: str = ""                    # mã cảnh hiển thị (SC001…)
    scene_id: str | None = None       # id cảnh của Reference Studio (hex32) nếu có
    chapter: str = ""
    duration: float = 0
    images: list = field(default_factory=list)       # token ảnh tham chiếu riêng của cảnh (hex32)
    characters: list = field(default_factory=list)   # token ảnh nhân vật (hex32)


@dataclass
class Package:
    project_id: str
    project_name: str
    scenes: list
    script_version: int | str = 0
    provider: str = "muse"            # muse | veo | flow
    model: str = ""                   # Veo: "Veo 3.1 - Fast"… (Muse: để trống, Muse tự quyết)
    aspect: str = "16:9"
    duration: float = 0
    source: str = ""                  # nguồn hiển thị trong hàng đợi, vd "script:<tên dự án>"

    def prompts(self):
        return [s.prompt.strip() for s in self.scenes]


def route(provider: str) -> str:
    """'muse' hoặc 'veo'. Flow là Veo chạy qua Chrome (Google Flow) nên dùng chung hàng đợi Veo."""
    p = str(provider or "muse").strip().lower()
    return "veo" if p in VEO_ALIASES or p.startswith("veo") else "muse"


def chunk_ranges(total: int, size: int = CHUNK):
    return [(a, min(a + size, total)) for a in range(0, total, size)]


def validate(pkg: Package, mode_route: str | None = None) -> None:
    if not pkg.scenes:
        raise TransferError("Kịch bản chưa có prompt nào để đưa vào hàng đợi.")
    if len(pkg.scenes) > MAX_JOBS:
        raise TransferError(f"Một lần chuyển tối đa {MAX_JOBS} cảnh (đang có {len(pkg.scenes)}). Hãy chuyển theo chương.")
    empty = [s.order or i + 1 for i, s in enumerate(pkg.scenes) if not str(s.prompt or "").strip()]
    if empty:
        raise TransferError("Cảnh " + ", ".join(str(n) for n in empty[:20]) + (" …" if len(empty) > 20 else "")
                            + " chưa có prompt. Viết hoặc bỏ cảnh trước khi chuyển.")
    for i, s in enumerate(pkg.scenes):
        if len(s.prompt) > 20000:
            raise TransferError(f"Cảnh {s.order or i + 1}: prompt dài quá 20.000 ký tự.")
        if len(set(s.images) | set(s.characters)) > MAX_IMAGES:
            raise TransferError(f"Cảnh {s.order or i + 1}: ảnh tham chiếu cộng ảnh nhân vật vượt {MAX_IMAGES} ảnh.")
    if (mode_route or route(pkg.provider)) == "veo" and pkg.model and pkg.model not in VEO_MODELS:
        raise TransferError("Mô hình Veo không hợp lệ.")


def signature(pkg: Package, extra="") -> str:
    """Dấu vân tay nội dung: đổi prompt / ảnh / thứ tự / cài đặt thì đổi mã batch (không chạm batch cũ)."""
    h = hashlib.sha256()
    h.update(repr((pkg.project_id, pkg.script_version, route(pkg.provider), pkg.model, pkg.aspect, pkg.duration, extra)).encode())
    for s in pkg.scenes:
        h.update(repr((s.order, s.code, s.scene_id, s.prompt.strip(), list(s.images), list(s.characters))).encode())
    return h.hexdigest()


def batch_id(sig: str, part: str = "") -> str:
    return str(uuid.uuid5(_NAMESPACE, sig + part))


def muse_bodies(pkg: Package, options: dict, cost: float, sig: str | None = None, first_start: int = 0):
    """Các thân POST /api/jobs, mỗi nhóm ≤200, cùng một batch, `append` = vị trí nhóm."""
    sig = sig or signature(pkg)
    batch = batch_id(sig)
    n = len(pkg.scenes)
    out = []
    source = pkg.source or "script:" + str(pkg.project_name)
    for a, b in chunk_ranges(n):
        if a < first_start:
            continue
        group = pkg.scenes[a:b]
        out.append({
            "prompts": [s.prompt.strip() for s in group], "cost": cost, "mode": "text", "batch": batch, "append": a,
            "more": b < n, "images": [list(dict.fromkeys(list(s.images))) for s in group],
            "sources": [source for _ in group],
            "scene_ids": [s.scene_id if s.scene_id else None for s in group],
            "options": dict(options, aspect=pkg.aspect or options.get("aspect") or "16:9", duration=0, folder=pkg.project_name),
        })
    return out


def veo_bodies(pkg: Package, method: str, sig: str | None = None):
    """Thân POST /api/veo/enqueue. Mỗi nhóm ≤200 một batch riêng nhưng tất định → gửi lại là 'duplicate', không trùng."""
    from runner.store import ensure_prompt_video_spec
    sig = sig or signature(pkg, method)
    model = pkg.model if pkg.model in VEO_MODELS else VEO_MODELS[0]
    aspect = pkg.aspect if pkg.aspect in ("16:9", "9:16") else "16:9"
    out = []
    for a, b in chunk_ranges(len(pkg.scenes)):
        prompts = [ensure_prompt_video_spec(s.prompt.strip(), aspect=aspect, duration=8) for s in pkg.scenes[a:b]]
        out.append({"prompts": prompts, "expected_count": len(prompts), "model": model, "aspect": aspect,
                    "provider": method if method in ("chrome", "api") else "chrome", "batch": batch_id(sig, f"#veo{a}")})
    return out


class MemoryResume:
    """Nơi nhớ tiến độ khi chạy thử / không có QSettings."""

    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def put(self, key, value):
        self.data[key] = value

    def drop(self, key):
        self.data.pop(key, None)


class PrefsResume:
    """Ghi tiến độ vào tùy chọn cục bộ của giao diện (không chứa bí mật) để mở lại app vẫn tiếp tục được."""
    NAME = "hana-transfer-progress"

    def __init__(self):
        from ..settings_store import prefs
        self.prefs = prefs

    def _all(self):
        return self.prefs.get_json(self.NAME, {}) or {}

    def get(self, key):
        return self._all().get(key)

    def put(self, key, value):
        data = self._all()
        data[key] = value
        if len(data) > 50:  # giữ gọn: bỏ mục cũ nhất
            data.pop(next(iter(data)))
        self.prefs.set_json(self.NAME, data)

    def drop(self, key):
        data = self._all()
        if data.pop(key, None) is not None:
            self.prefs.set_json(self.NAME, data)


def _fixed_option_errors(message: str) -> bool:
    return "Ảnh nhân vật cố định không còn" in message or "Nick Muse đã chọn không còn" in message


def transfer(api, pkg: Package, *, options=None, cost=1.0, valid_accounts=None, resume=None, progress=None,
             veo_method="chrome", mark=None, salt=""):
    """Đưa cả gói vào hàng đợi (CHẠY Ở LUỒNG NỀN). Không bấm Chạy. Trả {"count","chunks","provider","batch","resumed"}.

    - Gửi lại cả gói là an toàn: nhóm đã có được backend bỏ qua (trả 0). Tiến độ đã ghi chỉ dùng để báo cáo & bỏ qua nhóm đã xong.
    - Ảnh nhân vật cố định / nick Muse đã bị xóa: bỏ khỏi cài đặt rồi gửi lại nhóm đó (không bỏ cảnh).
    - salt: đổi chuỗi này để cố ý xếp lại cùng nội dung lần nữa (nút «Đưa lại»).
    - mark(): gọi một lần sau khi XONG hết (đánh dấu kết quả Agent đã nhập)."""
    validate(pkg)
    resume = resume if resume is not None else MemoryResume()
    options = dict(options or {})
    if options.get("account_id") and valid_accounts is not None and options["account_id"] not in valid_accounts:
        options["account_id"] = None
    sig = signature(pkg, (repr(sorted((k, repr(v)) for k, v in options.items())) if route(pkg.provider) == "muse" else veo_method) + salt)
    which = route(pkg.provider)
    key = pkg.project_id or sig
    state = resume.get(key)
    resumed = bool(state and state.get("sig") == sig and state.get("done", 0) > 0)
    done_chunks = state.get("done", 0) if resumed else 0
    resume.put(key, {"sig": sig, "done": done_chunks, "total": len(chunk_ranges(len(pkg.scenes))), "provider": which})
    bodies = muse_bodies(pkg, options, cost, sig) if which == "muse" else veo_bodies(pkg, veo_method, sig)
    for index, body in enumerate(bodies):
        if index < done_chunks:
            continue
        try:
            api.post("/api/jobs" if which == "muse" else "/api/veo/enqueue", body)
        except Exception as error:  # noqa: BLE001
            if which == "muse" and _fixed_option_errors(str(error)):
                for b in bodies[index:]:
                    b["options"] = dict(b["options"], characters=[], account_id=None)
                api.post("/api/jobs", bodies[index])
            else:
                resume.put(key, {"sig": sig, "done": index, "total": len(bodies), "provider": which})
                raise
        resume.put(key, {"sig": sig, "done": index + 1, "total": len(bodies), "provider": which})
        if progress:
            progress(index + 1, len(bodies))
    if mark:
        mark()
    resume.drop(key)
    return {"count": len(pkg.scenes), "chunks": len(bodies), "provider": which, "batch": bodies[0].get("batch") if bodies else "",
            "resumed": resumed}


def package_from_read(r: dict, file: str, options: dict | None = None, *, provider="muse", model="") -> Package:
    """Dựng gói từ kết quả POST /api/claude/read (prompts + ảnh theo thứ tự cảnh của dự án đã duyệt)."""
    options = options or {}
    prompts = list(r.get("prompts") or [])
    images = list(r.get("images") or [])
    scene_ids = list(r.get("scene_ids") or [])
    chars = [t for t in (options.get("characters") or []) if isinstance(t, str)]
    scenes = []
    for i, p in enumerate(prompts):
        imgs = list(images[i]) if i < len(images) and isinstance(images[i], list) else []
        sid = scene_ids[i] if i < len(scene_ids) else None
        scenes.append(Scene(prompt=str(p), order=i + 1, code=f"{i + 1:03d}", scene_id=sid if isinstance(sid, str) else None,
                            images=imgs, characters=chars))
    name = str(r.get("name") or "")
    return Package(project_id=str(r.get("folder_key") or file or name), project_name=name, scenes=scenes,
                   script_version=r.get("version") or r.get("signature") or 0, provider=provider, model=model,
                   aspect=r.get("aspect") or options.get("aspect") or "16:9", duration=options.get("duration") or 0,
                   source="claude:" + name)


def studio_target(studio) -> dict:
    """Nơi nhận theo trang Tạo video hàng loạt đang mở: Muse hay Veo 3 (mô hình, tỉ lệ, Google Flow / API).

    Trước đây luôn gửi sang Muse nên khi đang ở Veo 3 thì hàng đợi Veo trống."""
    if getattr(studio, "provider", "muse") != "veo":
        return {"provider": "muse", "model": "", "aspect": "", "veo_method": "chrome"}
    veo = getattr(studio, "veo", None) or {}
    return {"provider": "veo", "model": studio.veo_model.currentData() or VEO_MODELS[0],
            "aspect": studio.veo_aspect.currentData() or "16:9", "veo_method": veo.get("method") or "chrome"}


def apply_target(pkg: Package, target: dict) -> Package:
    if target.get("provider") == "veo":
        pkg.provider, pkg.model = "veo", target.get("model") or VEO_MODELS[0]
        pkg.aspect = target.get("aspect") or pkg.aspect
    return pkg
