"""skill.json: metadata mở rộng của một kỹ năng, nằm cạnh SKILL.md.

SKILL.md vẫn là chuẩn chung Claude Code / Codex đọc (frontmatter name + description). Mọi thông tin quản lý (phiên bản,
trạng thái, quyền, schema, kiểm thử...) để riêng trong skill.json để không làm hỏng frontmatter mà engine đọc.
"""
import json
import re
from pathlib import Path

MANIFEST = "skill.json"
STATES = ("Draft", "Testing", "Approved", "Published", "Disabled")
CATEGORIES = ("analysis", "content", "character", "prompt", "rendering", "narration", "editing", "qc", "system", "other")
ENGINES = ("claude", "codex", "gemini")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
VERSION = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
MAX_SKILL_MD = 200_000
# Quyền một kỹ năng có thể khai báo (agent chạy kỹ năng chỉ được làm những việc này). Không có quyền gửi tác vụ tạo video.
SKILL_PERMISSIONS = ("read_input", "write_output", "read_media", "run_ffmpeg", "run_python", "edit_skills", "web_research")
STATUS = ("implemented", "incomplete", "proposed")  # mức hoàn thiện của chức năng kỹ năng đại diện (mục 4 của đề bài)


class ManifestError(ValueError):
    pass


def frontmatter(text):
    """Đọc khối --- ... --- đầu SKILL.md → dict (chỉ các dòng key: value đơn giản). Không có khối → {}."""
    match = re.match(r"^﻿?---\s*\n(.*?)\n---\s*(\n|$)", str(text or ""), re.S)
    if not match:
        return {}
    out = {}
    for line in match.group(1).splitlines():
        found = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if found:
            value = found.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            out[found.group(1)] = value
    return out


def bump(version, part="patch"):
    match = VERSION.match(str(version or ""))
    major, minor, patch = (int(x) for x in match.groups()) if match else (1, 0, 0)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def _text(value, limit):
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(value or "")).strip()[:limit]


def _list(value, limit=20, size=200):
    if not isinstance(value, list):
        return []
    return [_text(v, size) for v in value[:limit] if _text(v, size)]


def default(workflow, name, skill_md_text="", state="Published", category="other"):
    """Manifest sinh tự động cho kỹ năng chưa có skill.json (migration kỹ năng cũ: đang được dùng → Published)."""
    meta = frontmatter(skill_md_text)
    return {
        "id": f"{workflow}/{name}", "name": meta.get("name") or name, "description": _text(meta.get("description"), 600),
        "version": "1.0.0", "category": category, "state": state, "status": "implemented",
        "engines": list(ENGINES), "permissions": ["read_input", "write_output"],
        "input_schema": {}, "output_schema": {}, "dependencies": [], "workflow": [], "validation": [],
        "failure_handling": "", "tests": [], "changelog": [], "migrated": True,
    }


def clean(data, workflow, name):
    """Kiểm tra + chuẩn hóa manifest. Trả về (manifest sạch, danh sách lỗi). Lỗi không rỗng = không dùng được."""
    errors = []
    data = data if isinstance(data, dict) else {}
    if not NAME.match(name):
        errors.append(f"Tên thư mục kỹ năng «{name}» không hợp lệ (chữ thường, số, dấu gạch).")
    state = data.get("state") if data.get("state") in STATES else "Draft"
    if data.get("state") and data.get("state") not in STATES:
        errors.append(f"Trạng thái «{data.get('state')}» không hợp lệ.")
    version = str(data.get("version") or "1.0.0")
    if not VERSION.match(version):
        errors.append(f"Phiên bản «{version}» phải dạng 1.2.3.")
        version = "1.0.0"
    engines = [e for e in data.get("engines") or list(ENGINES) if e in ENGINES] or list(ENGINES)
    perms = [p for p in data.get("permissions") or [] if p in SKILL_PERMISSIONS]
    unknown = [p for p in data.get("permissions") or [] if p not in SKILL_PERMISSIONS]
    if unknown:
        errors.append("Quyền không được hỗ trợ: " + ", ".join(map(str, unknown[:5])))
    tests = []
    for index, test in enumerate(data.get("tests") or []):
        if not isinstance(test, dict):
            continue
        tests.append({"name": _text(test.get("name"), 120) or f"test-{index + 1}",
                      "must_contain": _list(test.get("must_contain"), 30, 400),
                      "must_not_contain": _list(test.get("must_not_contain"), 30, 400),
                      "sections": _list(test.get("sections"), 20, 120)})
    changelog = []
    for entry in (data.get("changelog") or [])[-100:]:
        if isinstance(entry, dict):
            changelog.append({"version": _text(entry.get("version"), 20), "date": _text(entry.get("date"), 30),
                              "note": _text(entry.get("note"), 600), "by": _text(entry.get("by"), 60)})
    record = {
        "id": f"{workflow}/{name}", "name": _text(data.get("name"), 80) or name,
        "description": _text(data.get("description"), 600), "version": version,
        "category": data.get("category") if data.get("category") in CATEGORIES else "other",
        "state": state, "status": data.get("status") if data.get("status") in STATUS else "implemented",
        "engines": engines, "permissions": perms,
        "input_schema": data.get("input_schema") if isinstance(data.get("input_schema"), dict) else {},
        "output_schema": data.get("output_schema") if isinstance(data.get("output_schema"), dict) else {},
        "dependencies": _list(data.get("dependencies"), 20, 120), "workflow": _list(data.get("workflow"), 40, 400),
        "validation": _list(data.get("validation"), 40, 400), "failure_handling": _text(data.get("failure_handling"), 2000),
        "tests": tests, "changelog": changelog,
    }
    if data.get("migrated"):
        record["migrated"] = True
    return record, errors


def read(folder, workflow=""):
    """skill.json của thư mục kỹ năng (sinh mặc định nếu chưa có, không ghi file). Trả về (manifest, lỗi)."""
    folder = Path(folder)
    workflow = workflow or folder.parent.parent.name
    text = ""
    try:
        text = (folder / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    path = folder / MANIFEST
    if not path.is_file():
        return default(workflow, folder.name, text), []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default(workflow, folder.name, text, state="Disabled"), ["skill.json không đọc được (JSON lỗi)."]
    return clean(data, workflow, folder.name)


def write(folder, data):
    path = Path(folder) / MANIFEST
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)


def validate_skill(folder):
    """Kiểm tra định dạng một thư mục kỹ năng (không chạy AI). Trả về danh sách lỗi."""
    folder = Path(folder)
    errors = []
    skill = folder / "SKILL.md"
    if not skill.is_file():
        return ["Thiếu SKILL.md."]
    try:
        size = skill.stat().st_size
        text = skill.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ["SKILL.md phải là văn bản UTF-8."]
    except OSError as error:
        return [f"Không đọc được SKILL.md: {error}"]
    if size > MAX_SKILL_MD:
        errors.append(f"SKILL.md quá lớn ({size // 1000} KB, tối đa {MAX_SKILL_MD // 1000} KB).")
    meta = frontmatter(text)
    if not meta:
        errors.append("SKILL.md thiếu khối frontmatter --- name / description --- ở đầu file.")
    else:
        if not meta.get("name"):
            errors.append("Frontmatter thiếu name.")
        if not meta.get("description"):
            errors.append("Frontmatter thiếu description (engine dựa vào đây để biết khi nào dùng kỹ năng).")
        elif len(meta["description"]) > 1024:
            errors.append("description dài quá 1024 ký tự.")
    _, problems = read(folder)
    errors += problems
    return errors
