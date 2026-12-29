"""Ghép prompt ảnh và prompt video theo cảnh từ `du_an.json`.

Port từ plugin claim-studio (scripts/xuat_prompt.py). Khối style và khối nhân vật được chèn
nguyên văn vào mọi cảnh. Chỉ hỗ trợ Veo 3 (cong_cu = "veo3").
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path

from .project import ProjectError

WORDS_PER_SECOND = {"vi": 3.5, "en": 2.5}
VEO_CLIP_LENGTHS = (4, 6, 8)
SCENE_FIELDS = ("loi", "boi_canh", "goc_may", "hanh_dong", "may_quay")
ASPECTS = ("9:16", "16:9")


@dataclass
class ScenePrompt:
    number: str
    start: float
    end: float
    seconds: float
    clip_seconds: int
    line: str
    image_prompt: str
    video_prompt: str


def timecode(seconds: float, srt: bool = False) -> str:
    ms = round(seconds * 1000)
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    if srt:
        return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"
    text = f"{hours * 60 + minutes:02}:{secs:02}"
    return text + (f".{ms // 100}" if ms else "")


def _sentence(*parts) -> str:
    """Nối các phần thành câu, bỏ phần trống và dấu chấm thừa."""
    clean = [str(p).strip().rstrip(".") for p in parts if p and str(p).strip()]
    return " ".join(p[0].upper() + p[1:] + "." for p in clean)


def validate(data: dict) -> list[str]:
    errors = []
    for key in ("ten", "style", "canh"):
        if not data.get(key):
            errors.append(f"Thiếu trường '{key}'")
    if data.get("ngon_ngu", "vi") not in WORDS_PER_SECOND:
        errors.append("ngon_ngu phải là vi hoặc en")
    if data.get("cong_cu", "veo3") != "veo3":
        errors.append("cong_cu phải là veo3")
    if data.get("ti_le", "16:9") not in ASPECTS:
        errors.append("ti_le phải là 9:16 hoặc 16:9")
    return errors


def build_scenes(data: dict) -> tuple[list[ScenePrompt], float]:
    """Trả về danh sách cảnh đã ghép prompt và tổng thời lượng. Lỗi thì báo tất cả một lần."""
    errors = validate(data)
    if errors:
        raise ProjectError("LỖI\n- " + "\n- ".join(errors))
    lang = data.get("ngon_ngu", "vi")
    ratio = data.get("ti_le", "16:9")
    characters = data.get("nhan_vat", {})
    total = 0.0
    scenes: list[ScenePrompt] = []
    for index, scene in enumerate(data["canh"], 1):
        label = f"Cảnh {index:02}"
        missing = [k for k in SCENE_FIELDS if not str(scene.get(k, "")).strip()]
        if missing:
            errors.append(f"{label}: thiếu {', '.join(missing)}")
            continue
        unknown = [c for c in scene.get("nhan_vat", []) if c not in characters]
        if unknown:
            errors.append(f"{label}: mã nhân vật chưa khai báo: {', '.join(unknown)}")
            continue
        words = len([w for w in scene["loi"].split() if any(ch.isalnum() for ch in w)])
        need = words / WORDS_PER_SECOND[lang]
        seconds = scene.get("giay")
        if seconds is None:
            seconds = max(3, math.ceil(need))
            if seconds > 5:
                errors.append(f"{label}: lời cần khoảng {need:.1f} giây, hãy chia thành hai cảnh")
                continue
        elif not 3 <= seconds <= 5:
            errors.append(f"{label}: giay = {seconds}, phải từ 3 đến 5")
            continue
        clip = next(x for x in VEO_CLIP_LENGTHS if x >= seconds)
        people = "; ".join(characters[c].strip().rstrip(".") for c in scene.get("nhan_vat", []))
        image = _sentence(
            data["style"], scene["goc_may"], people, scene.get("bieu_cam"), scene["boi_canh"],
            f"{ratio} aspect ratio", "No text, no captions, no logo, no watermark", data.get("tranh"),
        )
        video = _sentence(
            f"Animate the provided image as a single continuous {clip}-second shot with no cuts",
            scene["hanh_dong"],
            f"The main action finishes within the first {seconds:g} seconds",
            f"Camera: {scene['may_quay']}",
            "Keep the same art style, face, hair, clothing, colours and lighting as the image",
            "Natural ambient sound only, no speech, no music, no on-screen text",
        )
        scenes.append(ScenePrompt(
            number=f"{index:02}", start=total, end=total + seconds, seconds=seconds,
            clip_seconds=clip, line=scene["loi"].strip(), image_prompt=image, video_prompt=video,
        ))
        total += seconds
    if errors:
        raise ProjectError("LỖI, chưa xuất tệp\n- " + "\n- ".join(errors))
    return scenes, total


def export(data: dict, out_dir: Path | str) -> list[ScenePrompt]:
    """Ghi các tệp kết quả vào `out_dir` (thư mục `Prompt` của dự án)."""
    scenes, total = build_scenes(data)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def write(name: str, text: str) -> None:
        (out / name).write_text(text.rstrip() + "\n", encoding="utf-8")

    write("01_prompt_anh.txt", "\n\n".join(f"SCENE {s.number}\n{s.image_prompt}" for s in scenes))
    write("02_prompt_video.txt", "\n\n".join(f"SCENE {s.number}\n{s.video_prompt}" for s in scenes))
    write("03_loi_doc.txt", "\n".join(s.line for s in scenes))
    write("04_phu_de.srt", "\n\n".join(
        f"{n}\n{timecode(s.start, True)} --> {timecode(s.end, True)}\n{s.line}"
        for n, s in enumerate(scenes, 1)))
    ratio = data.get("ti_le", "16:9")
    tool = data.get("cong_cu", "veo3")
    md = [f"# {data['ten']}", "",
          f"{len(scenes)} cảnh, tổng {timecode(total)}, {ratio}, {tool}. Mốc giờ là ước tính."]
    for s in scenes:
        md += ["", f"## Cảnh {s.number} ({timecode(s.start)}–{timecode(s.end)})", "",
               f"**Lời thoại:** {s.line}", "", f"**Ảnh:** {s.image_prompt}", "",
               f"**Video (tạo {s.clip_seconds} giây, dùng {s.seconds:g} giây):** {s.video_prompt}"]
    write("00_tong_hop.md", "\n".join(md))
    with open(out / "05_bang_canh.csv", "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Cảnh", "Bắt đầu", "Kết thúc", "Giây dùng", "Giây tạo clip",
                         "Lời thoại", "Prompt ảnh", "Prompt video", "Tên tệp", "Trạng thái"])
        for s in scenes:
            writer.writerow([s.number, timecode(s.start), timecode(s.end), s.seconds, s.clip_seconds,
                             s.line, s.image_prompt, s.video_prompt, f"{int(s.number)}.mp4", "Chưa tạo"])
    return scenes
