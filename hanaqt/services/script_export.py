"""Xuất kết quả từ không gian Viết kịch bản (bước 05) — hàm thuần, không đụng giao diện nên kiểm thử được.

Quy ước TXT: UTF-8 (không BOM), mỗi prompt đúng MỘT dòng (xuống dòng bên trong prompt được gộp thành khoảng trắng),
không dòng trống, không đánh số tự động (trừ khi người dùng chọn), giữ đúng thứ tự cảnh, không có tiêu đề.
"""
from __future__ import annotations

import json
import re

SCOPES = ("project", "chapter", "selected", "approved")


def one_line(text) -> str:
    return " ".join(str(text or "").split())


def scene_code(scene, index=0) -> str:
    n = int(scene.get("scene") or index + 1)
    return f"SC{n:03d}"


def select_scenes(scenes, scope="project", chapter="", selected=(), approved=False, locked=()):
    """Chọn cảnh theo phạm vi: cả dự án / một chương / các cảnh đã chọn / các cảnh đã duyệt.

    'Cảnh đã duyệt' = cả kịch bản đã được duyệt (bản duyệt áp cho mọi cảnh) hoặc cảnh đã khóa. Chưa duyệt và không có cảnh khóa → rỗng."""
    scenes = [s for s in scenes if isinstance(s, dict)]
    if scope == "chapter":
        return [s for s in scenes if str(s.get("act") if s.get("act") is not None else "") == str(chapter)]
    if scope == "selected":
        want = {int(x) for x in selected}
        return [s for s in scenes if int(s.get("scene") or 0) in want]
    if scope == "approved":
        if approved:
            return list(scenes)
        lock = {int(x) for x in locked}
        return [s for s in scenes if int(s.get("scene") or 0) in lock]
    return list(scenes)


def prompt_txt(scenes, numbered=False) -> str:
    lines = [one_line(s.get("prompt")) for s in scenes]
    lines = [t for t in lines if t]
    if numbered:
        lines = [f"{i}. {t}" for i, t in enumerate(lines, 1)]
    return "\n".join(lines) + ("\n" if lines else "")


def dialogue_txt(scenes) -> str:
    lines = [one_line(s.get("dialogue")) for s in scenes]
    lines = [t for t in lines if t]
    return "\n".join(lines) + ("\n" if lines else "")


def script_txt(scenes, with_chapters=True) -> str:
    out, last = [], object()
    for i, s in enumerate(scenes):
        act = s.get("act")
        if with_chapters and act is not None and act != last:
            out.append(f"Chương {act}")
            last = act
        title = one_line(s.get("title"))
        body = one_line(s.get("description") or s.get("prompt"))
        out.append(f"{scene_code(s, i)}" + (f" · {title}" if title else "") + (f": {body}" if body else ""))
    return "\n".join(out) + ("\n" if out else "")


def project_json(view, scenes) -> str:
    data = {"name": view.get("name"), "version": view.get("version"), "state": view.get("state"),
            "approved": view.get("approved"), "scenes": scenes}
    return json.dumps(data, ensure_ascii=False, indent=1)


def filename(project_name, kind) -> str:
    base = re.sub(r"[^\w\-. ]+", "", str(project_name or "kich-ban"), flags=re.UNICODE).strip().replace(" ", "-") or "kich-ban"
    return f"{base}-{kind}.{'json' if kind == 'project' else 'txt'}"


def write_text(path, text) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:  # UTF-8 không BOM, LF
        f.write(text)
