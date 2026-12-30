"""Thư viện sườn kịch bản theo hồi.

  <HanaMedia>/outlines/<tên-sườn>/outline.json   sườn (đọc thẳng được bởi Claude Code / Codex)
  <HanaMedia>/outlines/<tên-sườn>/outline.md     bản dễ đọc
  <HanaMedia>/outlines/<tên-sườn>/versions/v<n>.json   mỗi lần lưu một phiên bản (quay lại được)
  <HanaMedia>/outlines/_drafts/<mã>.json         sườn AI vừa tách (chờ người dùng xem, sửa, lưu vào thư viện)
Viết kịch bản theo sườn: HanaMedia gọi Claude Code / Codex (chạy nền hoặc mở cửa sổ chat có sẵn lệnh) với kỹ năng
story-outline-writer → output/<dự án>/hanamedia_<dự án>.json → tự kiểm theo sườn → Duyệt kịch bản (không tự vào Studio).
"""
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from .security import redact

MAX_ACTS = 12
MAX_SOURCE = 60_000
TEXT = {"name": 80, "genre": 80, "language": 10, "hook": 1500, "ending": 1500, "example": 4000, "notes": 3000}


class OutlineError(ValueError):
    pass


def _t(value, limit):
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(value or "")).strip()[:limit]


def _number(value, low=0, high=10_000):
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


def clean(data):
    """Chuẩn hóa sườn. Trả về (sườn, cảnh báo). Lỗi nặng → OutlineError."""
    if not isinstance(data, dict):
        raise OutlineError("Sườn không hợp lệ.")
    out = {k: _t(data.get(k), n) for k, n in TEXT.items()}
    if not out["name"]:
        raise OutlineError("Đặt tên sườn.")
    out["language"] = out["language"] or "vi"
    source = data.get("source") if isinstance(data.get("source"), dict) else {}
    out["source"] = {"title": _t(source.get("title"), 200), "url": _t(source.get("url"), 500), "note": _t(source.get("note"), 1000)}
    out["tags"] = [_t(t, 40) for t in (data.get("tags") or [])[:20] if _t(t, 40)] if isinstance(data.get("tags"), list) else []
    out["duration"] = _number(data.get("duration"), 5, 7200)
    out["characters"] = [{"role": _t(c.get("role"), 80), "description": _t(c.get("description"), 600)}
                         for c in (data.get("characters") or [])[:20] if isinstance(c, dict) and _t(c.get("role"), 80)] \
        if isinstance(data.get("characters"), list) else []
    out["rules"] = [_t(r, 400) for r in (data.get("rules") or [])[:40] if _t(r, 400)] if isinstance(data.get("rules"), list) else []
    acts = []
    for index, act in enumerate((data.get("acts") or [])[:MAX_ACTS] if isinstance(data.get("acts"), list) else []):
        if not isinstance(act, dict):
            continue
        events = act.get("events")
        if isinstance(events, str):
            events = [e for e in re.split(r"\n+|;\s*", events) if e.strip()]
        if not isinstance(events, list):
            events = []
        acts.append({"title": _t(act.get("title"), 120) or f"Hồi {index + 1}", "purpose": _t(act.get("purpose"), 800),
                     "events": [_t(e, 400) for e in events[:12] if _t(e, 400)],
                     "emotion": _t(act.get("emotion"), 200), "share": _number(act.get("share"), 0, 100),
                     "turning_point": _t(act.get("turning_point"), 600)})
    if not acts:
        raise OutlineError("Sườn cần ít nhất một hồi.")
    warnings = []
    shares = [a["share"] for a in acts]
    if all(s is None for s in shares):
        for act in acts:
            act["share"] = round(100 / len(acts), 1)
        warnings.append("Chưa có tỉ lệ thời lượng: chia đều cho các hồi.")
    elif any(s is None for s in shares):
        known = sum(s for s in shares if s is not None)
        rest = [a for a in acts if a["share"] is None]
        for act in rest:
            act["share"] = round(max(0.0, 100 - known) / len(rest), 1)
        warnings.append("Một số hồi thiếu tỉ lệ: chia phần còn lại.")
    total = sum(a["share"] for a in acts)
    if abs(total - 100) > 5:
        warnings.append(f"Tổng tỉ lệ các hồi là {total:g}% (nên là 100%).")
    out["acts"] = acts
    return out, warnings


def to_markdown(outline):
    lines = [f"# Sườn: {outline['name']}", ""]
    meta = [f"Thể loại: {outline['genre']}" if outline["genre"] else "",
            f"Thời lượng mục tiêu: {outline['duration']:g} giây" if outline.get("duration") else "",
            f"Học từ: {outline['source']['title']}" if outline["source"]["title"] else ""]
    lines += [f"- {m}" for m in meta if m]
    if outline["hook"]:
        lines += ["", "## Hook mở đầu", outline["hook"]]
    for index, act in enumerate(outline["acts"], 1):
        lines += ["", f"## {index}. {act['title']} ({act['share']:g}%)"]
        if act["purpose"]:
            lines.append(f"- Mục đích: {act['purpose']}")
        lines += [f"- Sự kiện: {e}" for e in act["events"]]
        if act["emotion"]:
            lines.append(f"- Cảm xúc: {act['emotion']}")
        if act["turning_point"]:
            lines.append(f"- Điểm ngoặt: {act['turning_point']}")
    if outline["ending"]:
        lines += ["", "## Kết", outline["ending"]]
    if outline["characters"]:
        lines += ["", "## Vai nhân vật"] + [f"- {c['role']}: {c['description']}" for c in outline["characters"]]
    if outline["rules"]:
        lines += ["", "## Luật riêng"] + [f"- {r}" for r in outline["rules"]]
    if outline["example"]:
        lines += ["", "## Ví dụ", outline["example"]]
    return "\n".join(lines) + "\n"


def check_script(outline, data):
    """Kiểm kịch bản theo sườn. Trả về {"ok", "errors", "warnings", "acts": [...]} (errors = thiếu hồi / thiếu trường)."""
    scenes = [s for s in (data.get("scenes") or []) if isinstance(s, dict)]
    errors, warnings = [], []
    acts = outline["acts"]
    totals = [0.0] * len(acts)
    for scene in scenes:
        number = scene.get("scene", "?")
        act = scene.get("act")
        try:
            act = int(act)
        except (TypeError, ValueError):
            act = None
        duration = _number(scene.get("duration"), 0.1, 600)
        if not str(scene.get("prompt") or "").strip():
            errors.append(f"Cảnh {number} thiếu prompt.")
        if act is None or not 1 <= act <= len(acts):
            errors.append(f"Cảnh {number} không ghi hồi (act) hợp lệ.")
        else:
            totals[act - 1] += duration if duration is not None else 8.0
    total = sum(totals)
    report = []
    for index, act in enumerate(acts):
        share = round(100 * totals[index] / total, 1) if total else 0
        diff = round(share - act["share"], 1)
        report.append({"act": index + 1, "title": act["title"], "seconds": round(totals[index], 1), "share": share,
                       "expected": act["share"], "diff": diff})
        if not totals[index]:
            errors.append(f"Thiếu hồi {index + 1} «{act['title']}».")
        elif abs(diff) > 10:
            warnings.append(f"Hồi {index + 1} chiếm {share:g}% (sườn {act['share']:g}%), lệch {abs(diff):g} điểm.")
    target = outline.get("duration")
    if target and total and abs(total - target) / target > .2:
        warnings.append(f"Tổng thời lượng {total:g} giây, mục tiêu {target:g} giây.")
    if not scenes:
        errors.append("Kịch bản không có cảnh nào.")
    return {"ok": not errors, "errors": errors[:50], "warnings": warnings[:50], "acts": report, "seconds": round(total, 1)}


class Outlines:
    def __init__(self, home_getter, runner=None, review=None):
        self.home_getter = home_getter
        self.runner = runner
        self.review = review

    @property
    def home(self):
        return Path(self.home_getter())

    @property
    def root(self):
        return self.home / "outlines"

    def folder(self, slug):
        if not re.fullmatch(r"[a-z0-9-]{1,50}", str(slug or "")) or slug.startswith("-"):
            raise OutlineError("Tên sườn không hợp lệ.")
        return self.root / slug

    # ---- thư viện ----
    def list(self):
        out = []
        for path in sorted(self.root.glob("*/outline.json")) if self.root.is_dir() else []:
            if path.parent.name.startswith("_"):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({"slug": path.parent.name, "name": data.get("name"), "genre": data.get("genre", ""),
                        "acts": len(data.get("acts") or []), "tags": data.get("tags") or [],
                        "source": (data.get("source") or {}).get("title", ""), "version": data.get("version", 1),
                        "updated": data.get("updated")})
        out.sort(key=lambda o: -(o["updated"] or 0))
        return out

    def get(self, slug):
        path = self.folder(slug) / "outline.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise OutlineError("Không tìm thấy sườn.") from None
        data["slug"] = slug
        data["versions"] = self.versions(slug)
        return data

    def versions(self, slug):
        folder = self.folder(slug) / "versions"
        out = []
        for path in sorted(folder.glob("v*.json"), key=lambda p: int(p.stem[1:]) if p.stem[1:].isdigit() else 0) if folder.is_dir() else []:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({"version": data.get("version"), "updated": data.get("updated"), "by": data.get("by"),
                        "note": data.get("note", "")})
        return list(reversed(out))

    def save(self, data, actor, slug=None, note=""):
        from ..workflows import slugify
        outline, warnings = clean(data)
        if slug:
            folder = self.folder(slug)
            if not (folder / "outline.json").is_file():
                raise OutlineError("Không tìm thấy sườn.")
            version = int(json.loads((folder / "outline.json").read_text(encoding="utf-8")).get("version", 1)) + 1
        else:
            base = slugify(outline["name"])[:40] or "suon"
            slug, n = base, 2
            while (self.root / slug).exists():
                slug, n = f"{base}-{n}", n + 1
            folder = self.folder(slug)
            version = 1
        outline.update(version=version, updated=time.time(), by=str(actor)[:40], note=redact(note)[:300])
        (folder / "versions").mkdir(parents=True, exist_ok=True)
        text = json.dumps(outline, ensure_ascii=False, indent=1)
        (folder / "versions" / f"v{version}.json").write_text(text, encoding="utf-8")
        temp = folder / "outline.tmp"
        temp.write_text(text, encoding="utf-8")
        temp.replace(folder / "outline.json")
        (folder / "outline.md").write_text(to_markdown(outline), encoding="utf-8", newline="\n")
        return dict(self.get(slug), warnings=warnings)

    def revert(self, slug, version, actor):
        path = self.folder(slug) / "versions" / f"v{int(version)}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise OutlineError("Không có phiên bản này.") from None
        return self.save(data, actor, slug, f"Quay lại bản v{int(version)}")

    def delete(self, slug, actor):
        folder = self.folder(slug)
        if not folder.is_dir():
            raise OutlineError("Không tìm thấy sườn.")
        trash = self.root / "_deleted" / f"{slug}-{int(time.time())}"
        trash.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder), str(trash))  # không xóa hẳn

    # ---- tách sườn bằng AI ----
    def drafts(self):
        folder = self.root / "_drafts"
        out = []
        for path in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.is_dir() else []:
            if path.stem.endswith("-meta"):
                continue
            meta = {}
            try:
                meta = json.loads((folder / f"{path.stem}-meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                outline, warnings = clean(data)
                out.append({"id": path.stem, "outline": outline, "warnings": warnings, "error": "", **meta})
            except (OSError, ValueError) as error:
                out.append({"id": path.stem, "outline": None, "warnings": [], "error": str(error)[:300], **meta})
        return out

    def extract(self, engine, actor, text="", input_file="", chat=False):
        """Nhờ Claude Code / Codex tách sườn theo hồi từ đoạn chat / truyện (text) hoặc một file trong thư mục HanaMedia."""
        if not self.runner:
            raise OutlineError("Chưa có bộ chạy engine.")
        draft_id = uuid.uuid4().hex[:12]
        drafts = self.root / "_drafts"
        drafts.mkdir(parents=True, exist_ok=True)
        if text.strip():
            source = drafts / f"{draft_id}-source.md"
            source.write_text(redact(text)[:MAX_SOURCE], encoding="utf-8", newline="\n")
        elif input_file:
            source = Path(input_file).expanduser().resolve()
            if not source.is_file() or not source.is_relative_to(self.home.resolve()):
                raise OutlineError("File nguồn phải nằm trong thư mục HanaMedia.")
        else:
            raise OutlineError("Dán đoạn chat / câu chuyện hoặc chọn file nguồn.")
        output = drafts / f"{draft_id}.json"
        (drafts / f"{draft_id}-meta.json").write_text(json.dumps({"engine": engine, "at": time.time(), "by": actor,
                                                                  "source": source.name}, ensure_ascii=False), encoding="utf-8")
        from ..story_skills import EXTRACTOR, SLUG
        rel = lambda p: p.relative_to(self.home).as_posix()
        prompt = "\n".join([
            f"Dùng kỹ năng {EXTRACTOR} (bản gốc: workflows/{SLUG}/skills/{EXTRACTOR}/SKILL.md).",
            f"- Nguồn cần học sườn: {rel(source)}",
            f"- Ghi sườn (JSON đúng mẫu trong kỹ năng) vào: {rel(output)}",
            "- CHỈ ghi file đó. Không sửa file nào khác, không chạy workflow, không tạo video, không hỏi lại giữa chừng.",
        ])
        return self.runner.start("outline-extract", engine, prompt, "Tách sườn kịch bản", chat=chat)

    def promote(self, draft_id, data, actor):
        """Lưu bản nháp (đã được người dùng xem / sửa) vào thư viện."""
        if not re.fullmatch(r"[a-f0-9]{12}", str(draft_id or "")):
            raise OutlineError("Mã bản nháp không hợp lệ.")
        saved = self.save(data, actor, note="Từ bản AI tách")
        for suffix in (".json", "-meta.json", "-source.md"):
            (self.root / "_drafts" / f"{draft_id}{suffix}").unlink(missing_ok=True)
        return saved

    # ---- viết kịch bản theo sườn ----
    def project_name(self, topic):
        from ..workflows import slugify
        base = slugify(topic)[:36] or "kich-ban"
        name, n = base, 2
        while (self.home / "output" / name).exists():
            name, n = f"{base}-{n}", n + 1
        return name

    def plan(self, slug, actor, topic, characters="", duration=None, language="en", note="", engine=""):
        """Chuẩn bị một lần viết kịch bản theo sườn: tên dự án + các dòng lệnh cho Agent (dùng chung cho Skill Center và
        workflow «Kịch bản theo sườn» ở Không gian Agent). Ghi _runs/<dự án>.json để «Lấy kết quả» / Duyệt kịch bản."""
        outline = self.get(slug)
        topic = _t(topic, 2000)
        if not topic:
            raise OutlineError("Nhập chủ đề / ý tưởng câu chuyện mới.")
        seconds = _number(duration, 5, 7200) or outline.get("duration") or 60
        project = self.project_name(topic)
        from ..story_skills import SLUG, WRITER
        lines = [
            f"Dùng kỹ năng {WRITER} (bản gốc: workflows/{SLUG}/skills/{WRITER}/SKILL.md).",
            f"- Sườn: outlines/{slug}/outline.json (đọc kỹ từng hồi, hook, ending, rules).",
            f"- DỰ ÁN: {project} → ghi output/{project}/hanamedia_{project}.json và output/{project}/kich-ban_{project}.md.",
            f"- Chủ đề mới: {redact(topic)}",
            f"- Nhân vật mới: {redact(_t(characters, 2000)) or '(tự đặt phù hợp chủ đề)'}",
            f"- Thời lượng mục tiêu: {seconds:g} giây · Ngôn ngữ lời thoại: {_t(language, 10) or 'en'}",
            "- Prompt video mỗi cảnh viết TIẾNG ANH theo kiểu đơn giản (câu bối cảnh + «1. … 2. …»), áp kiểu cho TỪNG cảnh; cảnh kịch tính "
            "viết mạnh theo mục «Cảnh kịch tính», chọn khung trong «Mẫu prompt Muse theo chủ đề» ở cuối kỹ năng.",
            "- BẮT BUỘC ghi kèm thông số video (tỷ lệ khung hình & thời lượng) ở cuối mỗi prompt: «Aspect ratio <16:9|9:16|...>, duration <số> seconds.» "
            "(mặc định 16:9 và thời lượng cảnh 8 seconds nếu ghi chú không yêu cầu tỷ lệ khác).",
        ]
        if note.strip():
            lines.append(f"- Ghi chú thêm: {redact(_t(note, 2000))}")
        lines += [f"- Ghi tiến độ vào output/_status/{SLUG}.json.",
                  "- CHỈ tạo kịch bản & prompt văn bản (KHÔNG tự tạo ảnh / anh-tham-chieu/). KHÔNG đưa vào Studio, KHÔNG tạo video, KHÔNG hỏi lại người dùng giữa chừng. Kịch bản sẽ chờ người dùng duyệt."]
        meta = {"outline": slug, "outline_version": outline.get("version"), "project": project, "topic": topic,
                "engine": engine, "by": actor, "at": time.time()}
        runs = self.root / "_runs"
        runs.mkdir(parents=True, exist_ok=True)
        (runs / f"{project}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return project, lines

    def write(self, slug, engine, actor, topic, characters="", duration=None, language="en", note="", chat=False):
        if not self.runner:
            raise OutlineError("Chưa có bộ chạy engine.")
        project, lines = self.plan(slug, actor, topic, characters, duration, language, note, engine)

        def finish(info):
            result = self.collect(project)
            return {"project": project, "check": result.get("check")}

        task = self.runner.start("outline-write", engine, "\n".join(lines), f"Kịch bản «{project}» theo sườn {slug}",
                                 on_finish=None if chat else finish, chat=chat, meta={"project": project})
        return dict(task, project=project)

    def collect(self, project):
        """Sau khi Agent viết xong: kiểm theo sườn + mở bản duyệt (Reviewing). Gọi được nhiều lần (chế độ chat)."""
        if not re.fullmatch(r"[a-z0-9-]{1,50}", str(project or "")):
            raise OutlineError("Tên dự án không hợp lệ.")
        try:
            meta = json.loads((self.root / "_runs" / f"{project}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise OutlineError("Không có lần viết kịch bản này.") from None
        file = self.home / "output" / project / f"hanamedia_{project}.json"
        if not file.is_file():  # tool có thể đã đổi tên thư mục thành "<Nhân vật> - <dự án>"
            found = sorted((self.home / "output").glob(f"*/hanamedia_{project}.json"))
            file = found[0] if found else file
        if not file.is_file():
            return {"project": project, "ready": False, "message": "Agent chưa ghi kết quả."}
        try:
            data = json.loads(file.read_text(encoding="utf-8-sig"))
        except ValueError:
            return {"project": project, "ready": False, "message": "File kết quả chưa đúng JSON (có thể đang ghi dở)."}
        outline = self.get(meta["outline"])
        check = check_script(outline, data if isinstance(data, dict) else {})
        folder = file.parent / "_review"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "outline_check.json").write_text(json.dumps(check, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "outline.json").write_text(json.dumps({k: v for k, v in outline.items() if k != "versions"},
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
        state = ""
        if self.review:
            try:
                state = self.review.require(file, "Reviewing")
            except ValueError as error:
                check["errors"].append(str(error))
        return {"project": project, "ready": True, "file": str(file), "check": check, "review": state}
