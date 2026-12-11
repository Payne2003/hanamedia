"""AI Video Editor Input System — Script, Video, Voiceover, Music, SFX & Output Folder Scanner.

Supports:
- Script: TXT, Markdown, JSON, DOCX (pure-Python stdlib XML reader), Clipboard text, ChatGPT script, HanaMedia project.
- Video: MP4, MOV, MKV, WEBM.
- Voiceover / Music / SFX: WAV, MP3, M4A, FLAC, AAC, OGG.
Never requires Text-to-Speech or AI Music generation; never modifies source files.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".webm"})
AUDIO_EXTS = frozenset({".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"})
SCRIPT_EXTS = frozenset({".txt", ".md", ".json", ".docx"})

CHAPTER_RE = re.compile(r"(?i)(?:ch(?:apter)?|chương|chuong|part|phan|hồi|hoi|act)\s*[_ -]?(\d{1,3})")
SCENE_RE = re.compile(r"(?i)(?:sc(?:ene)?|cảnh|canh|shot|clip|prompt|s)\s*[_ -]?(\d{1,4})")


def natural_key(value: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", str(value or ""))]


def extract_chapter_scene(filename: str) -> dict[str, int | None]:
    stem = Path(filename).stem
    ch = CHAPTER_RE.search(stem)
    sc = SCENE_RE.search(stem)
    nums = [int(n) for n in re.findall(r"\d+", stem)]
    return {
        "chapter": int(ch.group(1)) if ch else None,
        # Không có chữ scene/cảnh: chỉ tin số khi tên file gọn (≤ 2 cụm số, số ≤ 4 chữ số) — tên tải từ Muse thường có
        # số ngẫu nhiên dài, đoán theo đó dễ ghép nhầm cảnh.
        "scene": int(sc.group(1)) if sc else (nums[-1] if nums and not ch and len(nums) <= 2 and nums[-1] < 10000 else None),
    }


def read_docx_text(path: Path) -> str:
    """Read paragraph text from a .docx archive safely using Python stdlib (no python-docx required)."""
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError(f"{path.name} không phải file DOCX hợp lệ.")
        xml_bytes = zf.read("word/document.xml")
    if len(xml_bytes) > 20_000_000:
        raise ValueError("File DOCX quá lớn (> 20 MB).")
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for para in root.iter():
        if para.tag.endswith("}p") or para.tag == "p":
            texts = [node.text for node in para.iter() if (node.tag.endswith("}t") or node.tag == "t") and node.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    return "\n".join(paragraphs)


def parse_script_input(
    *,
    script_path: str | Path | None = None,
    script_text: str | None = None,
) -> dict[str, Any]:
    """Parse script from file (TXT/MD/JSON/DOCX) or raw text/clipboard into structured scenes."""
    source_kind = "clipboard"
    raw_text = ""
    raw_json: Any = None

    if script_path:
        path = Path(script_path).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"Không tìm thấy file kịch bản: {path}")
        ext = path.suffix.lower()
        if ext not in SCRIPT_EXTS:
            raise ValueError(f"Định dạng kịch bản không hỗ trợ: {ext} (hỗ trợ TXT, MD, JSON, DOCX).")
        source_kind = ext.lstrip(".")
        if ext == ".docx":
            raw_text = read_docx_text(path)
        elif ext == ".json":
            raw_json = json.loads(path.read_text(encoding="utf-8-sig"))
        else:
            raw_text = path.read_text(encoding="utf-8-sig", errors="replace")
    elif script_text and str(script_text).strip():
        text_str = str(script_text).strip()
        if text_str.startswith(("{", "[")):
            try:
                raw_json = json.loads(text_str)
                source_kind = "json_text"
            except ValueError:
                raw_text = text_str
        else:
            raw_text = text_str
    else:
        return {"source": "none", "title": "", "scenes": [], "raw_text": ""}

    scenes: list[dict[str, Any]] = []
    title = ""
    if raw_json is not None:
        from ..claude_bridge import normalize_scene, scene_list_from_json

        raw_scenes, info = scene_list_from_json(raw_json)
        if isinstance(info, dict):
            title = str(info.get("name") or info.get("title") or info.get("video") or "")
        for idx, item in enumerate(raw_scenes or [], 1):
            norm = normalize_scene(item) if isinstance(item, (dict, str)) else {}
            if not isinstance(norm, dict):
                continue
            prompt = str(norm.get("prompt") or "").strip()
            voice_text = str(norm.get("voiceover") or norm.get("dialogue") or norm.get("description") or prompt).strip()
            if not (prompt or voice_text):
                continue
            scenes.append({
                "scene_id": str(norm.get("scene_code") or f"SCENE_{idx:03d}"),
                "ordinal": idx,
                "chapter": norm.get("chapter") or norm.get("act") or 1,
                "script_text": voice_text,
                "prompt": prompt or voice_text,
                "visual_subject": str(norm.get("title") or norm.get("subject") or "")[:200],
                "characters": list(norm.get("characters") or []) if isinstance(norm.get("characters"), list) else [],
                "duration": norm.get("duration"),
            })
        raw_text = "\n".join(s["script_text"] for s in scenes)
    else:
        chapter = 1
        blocks = [b.strip() for b in re.split(r"\n\s*\n+", raw_text.replace("\r\n", "\n")) if b.strip()]
        if len(blocks) == 1 and "\n" in blocks[0]:
            blocks = [line.strip() for line in blocks[0].splitlines() if line.strip()]
        for block in blocks:
            ch_match = re.match(r"^(?:#+\s*)?(?:chapter|chương|hồi|act)\s*(\d+)\b(.*)$", block, re.I)
            if ch_match and len(block) < 120:
                chapter = int(ch_match.group(1))
                continue
            idx = len(scenes) + 1
            cleaned = re.sub(r"^(?:scene|cảnh)\s*\d+\s*[:|\-–—.]\s*", "", block, flags=re.I).strip()
            if not cleaned:
                continue
            scenes.append({
                "scene_id": f"SCENE_{idx:03d}",
                "ordinal": idx,
                "chapter": chapter,
                "script_text": cleaned,
                "prompt": cleaned,
                "visual_subject": "",
                "characters": [],
                "duration": None,
            })

    return {
        "source": source_kind,
        "title": title or (Path(script_path).stem if script_path else "Kịch bản dựng video"),
        "scene_count": len(scenes),
        "scenes": scenes,
        "raw_text": raw_text,
    }


def scan_media_folder(folder: str | Path | None, extensions: frozenset[str], recursive: bool = False) -> list[dict[str, Any]]:
    """Scan a user folder for video or audio files in deterministic natural-sorted order."""
    if not folder:
        return []
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Thư mục không tồn tại: {root}")
    iterator = root.rglob("*") if recursive else root.iterdir()
    found = [p for p in iterator if p.is_file() and p.suffix.lower() in extensions and not p.name.startswith(".")]
    found.sort(key=lambda p: natural_key(str(p.relative_to(root))))
    items: list[dict[str, Any]] = []
    for idx, path in enumerate(found, 1):
        hints = extract_chapter_scene(path.name)
        stat = path.stat()
        items.append({
            "index": idx,
            "name": path.name,
            "stem": path.stem,
            "path": str(path),
            "ext": path.suffix.lower(),
            "size_bytes": stat.st_size,
            "mtime": stat.st_mtime,
            "chapter_hint": hints["chapter"],
            "scene_hint": hints["scene"],
        })
    return items


def scan_editor_inputs(config: dict[str, Any]) -> dict[str, Any]:
    """Scan all 6 AI Video Editor input sources without forcing TTS or AI music."""
    script = parse_script_input(
        script_path=config.get("script_path"),
        script_text=config.get("script_text"),
    )
    videos = scan_media_folder(config.get("video_folder"), VIDEO_EXTS, recursive=bool(config.get("recursive")))
    voiceovers = scan_media_folder(config.get("voiceover_folder"), AUDIO_EXTS, recursive=bool(config.get("recursive")))
    music = scan_media_folder(config.get("music_folder"), AUDIO_EXTS, recursive=bool(config.get("recursive")))
    sfx = scan_media_folder(config.get("sfx_folder"), AUDIO_EXTS, recursive=bool(config.get("recursive")))
    output_folder = str(Path(config["output_folder"]).expanduser().resolve()) if config.get("output_folder") else ""
    return {
        "script": script,
        "videos": videos,
        "voiceovers": voiceovers,
        "music": music,
        "sfx": sfx,
        "output_folder": output_folder,
        "counts": {
            "scenes": len(script["scenes"]),
            "videos": len(videos),
            "voiceovers": len(voiceovers),
            "music": len(music),
            "sfx": len(sfx),
        },
        "tts_required": False,
        "ai_music_required": False,
    }
