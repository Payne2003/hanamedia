r"""Kết nối skill `video-style-remake` với HanaMedia:
- Bước setup: đọc 5 đầu vào (Video mẫu, dự án HanaMedia\output\<dự án>, thư mục clip Studio,
  thư mục lời thoại, thư mục nhạc thương mại) -> ghi `Kịch bản\<dự án>\hana_job.json` (CHỈ ĐỌC nguồn).
- Bước preview: cắt/khớp nhịp theo `Style\<mẫu>\style_dna.json`, vẽ chữ/nhãn/CTA thành lớp PNG
  trong suốt từ HTML bằng Playwright (`omit_background=True`), chồng lên khung hình mẫu bằng FFmpeg
  -> lưu `Final\<dự án>\preview\` và DỪNG chờ người dùng duyệt.
- Bước render: CHỈ chạy sau khi có `preview\.approved`; nối clip theo nhịp mẫu, chồng lớp HTML trong suốt,
  trộn thoại + nhạc (`sidechaincompress` + `loudnorm -14 LUFS`), xuất `Final\<dự án>\<tên>_v01.mp4`
  (tăng số phiên bản, không bao giờ ghi đè).
"""
from __future__ import annotations

import datetime as _dt
import functools
import html as _html
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

VID_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
AUD_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}

_MERGED_HINTS = re.compile(
    r"(?:^|[\s_-])(ghep|merged|final|full|complete|preview|silent|contact_sheet)(?:[\s_.-]|$)|_v\d+$",
    re.IGNORECASE,
)
_SCENE_LABEL_RE = re.compile(r"(?:canh|scene|shot|clip)\s*[_-]?\s*0*(\d+)", re.IGNORECASE)
_LEADING_NUM_RE = re.compile(r"^0*(\d+)(?:[\s_.-]|$)")
_COPY_SUFFIX_RE = re.compile(r"\((\d+)\)\s*$")


def _strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFD", str(text or ""))
    return "".join(c for c in norm if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D")


def slugify_project(text: str, maxlen: int = 60) -> str:
    raw = re.sub(r"[^\w\-]+", "-", str(text or "").strip()).strip("-")
    return (raw or "hana-project")[:maxlen].strip("-") or "hana-project"


def natkey(path: Path | str) -> list[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", Path(path).name)]


def find_ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    la = os.environ.get("LOCALAPPDATA", "")
    cands: list[Path] = []
    if la:
        pk = Path(la) / "Microsoft" / "WinGet" / "Packages"
        if pk.exists():
            cands.extend(pk.glob("*FFmpeg*/**/bin/ffmpeg.exe"))
        cands.append(Path(la) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe")
    for extra in (r"C:\ffmpeg\bin", r"C:\Program Files\ffmpeg\bin"):
        cands.append(Path(extra) / "ffmpeg.exe")
    for c in cands:
        if c.exists():
            return str(c)
    raise RuntimeError("Không tìm thấy FFmpeg. Cài FFmpeg hoặc kiểm tra gói imageio-ffmpeg.")


def probe_media(path: Path | str) -> dict[str, Any]:
    """Đọc duration_s, width, height, fps, has_audio bằng ffmpeg -i (không phụ thuộc ffprobe riêng)."""
    info: dict[str, Any] = {
        "duration_s": None,
        "width": None,
        "height": None,
        "fps": None,
        "has_audio": False,
    }
    p = Path(path)
    if not p.is_file():
        return info
    try:
        r = subprocess.run(
            [find_ffmpeg(), "-hide_banner", "-i", str(p)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        err = r.stderr or ""
        m_dur = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", err)
        if m_dur:
            info["duration_s"] = round(int(m_dur[1]) * 3600 + int(m_dur[2]) * 60 + float(m_dur[3]), 3)
        m_vid = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})(?:\s*\[|,|\s)", err)
        if m_vid:
            info["width"] = int(m_vid[1])
            info["height"] = int(m_vid[2])
        m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", err)
        if m_fps:
            info["fps"] = round(float(m_fps[1]), 3)
        if re.search(r"Stream\s+#\d+:\d+.*?Audio:", err):
            info["has_audio"] = True
    except Exception:
        pass
    return info


def media_duration(path: Path | str) -> float | None:
    return probe_media(path).get("duration_s")


def assert_safe_output_path(target: Path, readonly_dirs: list[Path | str | None]) -> Path:
    """Chặn tuyệt đối mọi ghi vào Video Mẫu, Soucre, input/ của HanaMedia và các thư mục nguồn."""
    resolved = Path(target).resolve()
    protected: list[Path] = []
    for item in readonly_dirs:
        if not item:
            continue
        p = Path(item).resolve()
        protected.append(p.parent if p.is_file() else p)
    for prot in protected:
        try:
            resolved.relative_to(prot)
        except ValueError:
            continue
        raise PermissionError(f"CẤM ghi vào thư mục nguồn chỉ-đọc: {prot} ({resolved})")
    for part in resolved.parts:
        low = _strip_accents(part).lower()
        if low in ("video mau", "soucre"):
            raise PermissionError(f"CẤM ghi vào thư mục chỉ-đọc: {part} ({resolved})")
    return resolved


def scan_media_files(folder: Path | str | None, exts: set[str], *, exclude_merged: bool = False) -> list[Path]:
    if not folder:
        return []
    d = Path(folder)
    if not d.exists():
        return []
    if d.is_file():
        return [d] if d.suffix.lower() in exts else []
    found: list[Path] = []
    for p in d.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        if exclude_merged:
            norm_stem = _strip_accents(p.stem)
            if _MERGED_HINTS.search(norm_stem):
                continue
            if any(part.lower() in ("_work", "preview", "final") for part in p.relative_to(d).parts[:-1]):
                continue
        found.append(p)
    return sorted(found, key=natkey)


def extract_scene_number(stem: str) -> tuple[int | None, int]:
    """Rút số cảnh và số bản sao từ tên file clip Studio.

    Hỗ trợ các kiểu đặt tên thật của HanaMedia và người dùng:
    - "Cảnh 01.mp4", "Cảnh 01 (2).mp4" -> (1, 0), (1, 2)
    - "Scene_02.mp4", "clip-3.mp4" -> (2, 0), (3, 0)
    - "01_mo-dau.mp4", "1.mp4" -> (1, 0)
    """
    norm = _strip_accents(stem).strip()
    copy_num = 0
    m_copy = _COPY_SUFFIX_RE.search(norm)
    if m_copy:
        copy_num = int(m_copy.group(1))
        norm = norm[: m_copy.start()].strip()
    m_lbl = _SCENE_LABEL_RE.search(norm)
    if m_lbl:
        return int(m_lbl.group(1)), copy_num
    m_lead = _LEADING_NUM_RE.match(norm)
    if m_lead:
        return int(m_lead.group(1)), copy_num
    m_any = re.search(r"\d+", norm)
    if m_any:
        return int(m_any.group(0)), copy_num
    return None, copy_num


def match_clips_to_scenes(scenes: list[dict[str, Any]], clips: list[Path]) -> list[dict[str, Any]]:
    """Khớp danh sách cảnh trong hanamedia_*.json với file clip Studio theo tên (ưu tiên bản mới nhất nếu có (2)) hoặc thứ tự."""
    by_num: dict[int, list[tuple[int, float, Path]]] = {}
    for c in clips:
        num, copy_num = extract_scene_number(c.stem)
        if num is not None:
            try:
                mtime = c.stat().st_mtime
            except OSError:
                mtime = 0.0
            by_num.setdefault(num, []).append((copy_num, mtime, c))

    rows: list[dict[str, Any]] = []
    for idx, sc in enumerate(scenes):
        scene_num = int(sc.get("scene", idx + 1))
        candidates_raw = by_num.get(scene_num, [])
        chosen: Path | None = None
        matched_by = "NONE"
        candidates_str: list[str] = []
        if candidates_raw:
            ordered = sorted(candidates_raw, key=lambda x: (x[0], x[1], natkey(x[2])))
            chosen = ordered[-1][2]  # nếu có bản tạo lại "Cảnh 01 (2).mp4", ưu tiên bản mới hơn
            matched_by = "name" if len(ordered) == 1 else "name_latest"
            candidates_str = [str(x[2]) for x in ordered]
        elif len(clips) == len(scenes):
            chosen = clips[idx]
            matched_by = "order"
        rows.append({
            "scene": scene_num,
            "planned_s": sc.get("duration"),
            "dialogue": str(sc.get("dialogue") or sc.get("narration") or "").strip(),
            "prompt": str(sc.get("prompt") or "").strip(),
            "clip": str(chosen) if chosen else None,
            "clip_s": media_duration(chosen) if chosen else None,
            "matched_by": matched_by,
            "candidates": candidates_str,
        })
    return rows


def find_matching_style_dna(work_root: Path, sample_path: Path | str) -> Path | None:
    """Tìm Style/<mẫu>/style_dna.json ứng với video mẫu (theo source.txt hoặc tên slug)."""
    style_root = Path(work_root) / "Style"
    if not style_root.is_dir():
        return None
    sample_name = Path(sample_path).name.lower()
    sample_stem = _strip_accents(Path(sample_path).stem).lower()
    all_dnas = sorted(style_root.glob("*/style_dna.json"))
    for dna_path in all_dnas:
        src_txt = dna_path.parent / "source.txt"
        if src_txt.is_file():
            txt = src_txt.read_text(encoding="utf-8", errors="ignore").lower()
            if sample_name in txt or (sample_stem and sample_stem in _strip_accents(txt)):
                return dna_path
        folder_norm = _strip_accents(dna_path.parent.name).lower()
        if sample_stem and sample_stem in folder_norm:
            return dna_path
    return None


def detect_sample_cuts_ffmpeg(sample_path: Path, threshold: float = 0.30) -> dict[str, Any]:
    """Phân tích nhanh nhịp cắt + kích thước/fps của video mẫu bằng FFmpeg khi chưa có Style/<mẫu>/style_dna.json."""
    info = probe_media(sample_path)
    dur = float(info.get("duration_s") or 0.0)
    w = int(info.get("width") or 1920)
    h = int(info.get("height") or 1080)
    fps = float(info.get("fps") or 30.0)
    cut_times: list[float] = []
    if sample_path.is_file() and dur > 0.2:
        try:
            r = subprocess.run(
                [
                    find_ffmpeg(), "-hide_banner", "-i", str(sample_path),
                    "-vf", f"select='gt(scene,{threshold})',showinfo",
                    "-f", "null", "-",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
            )
            for m in re.finditer(r"pts_time:([\d.]+)", r.stderr or ""):
                t = round(float(m.group(1)), 3)
                if 0.25 < t < dur - 0.25:
                    if not cut_times or (t - cut_times[-1]) >= 0.35:
                        cut_times.append(t)
        except Exception:
            pass
    pts = [0.0] + cut_times + ([dur] if dur > 0 else [])
    shots = [round(pts[i + 1] - pts[i], 3) for i in range(len(pts) - 1) if pts[i + 1] - pts[i] > 0.1]
    if not shots and dur > 0:
        shots = [round(dur, 3)]
    mean_s = round(sum(shots) / len(shots), 3) if shots else 3.0
    aspect = "9:16" if h > w else ("1:1" if abs(w - h) < 10 else "16:9")
    return {
        "schema_version": "1.0-ffmpeg-fallback",
        "source": {"file": str(sample_path)},
        "video": {"width": w, "height": h, "fps": fps, "duration_s": dur, "aspect_ratio": aspect},
        "cuts": {
            "count": len(cut_times),
            "times_s": cut_times,
            "shot_lengths_s": shots,
            "mean_shot_s": mean_s,
            "median_shot_s": sorted(shots)[len(shots) // 2] if shots else mean_s,
            "engine": "ffmpeg-scdet",
        },
        "palette": [
            {"hex": "#0f172a", "share": 0.45},
            {"hex": "#f97316", "share": 0.25},
            {"hex": "#ffffff", "share": 0.20},
        ],
        "visual_notes": {"font_guess": "Inter, Segoe UI, sans-serif", "material": "glass", "mood": "cinematic"},
    }


def load_style_dna(style_dna_path: Path | str | None, work_root: Path, sample_path: Path | str) -> tuple[dict[str, Any], str]:
    cand: Path | None = None
    if style_dna_path:
        p = Path(style_dna_path)
        cand = (p / "style_dna.json") if p.is_dir() else p
    if cand is None or not cand.is_file():
        cand = find_matching_style_dna(work_root, sample_path)
    if cand and cand.is_file():
        return json.loads(cand.read_text(encoding="utf-8")), str(cand)
    return detect_sample_cuts_ffmpeg(Path(sample_path)), ""


def claude_code_prompt(project_name: str) -> str:
    return (
        f"Dùng skill video-style-remake. Đọc Kịch bản\\{project_name}\\hana_job.json, "
        "phân tích video mẫu, dựng lại clip theo nhịp mẫu, thêm thoại và nhạc. "
        "Dừng ở ảnh xem trước chờ tôi duyệt. Không sửa Video Mẫu, Soucre và các thư mục Hana."
    )


def _explain_timeout(fn):
    """FFmpeg/Playwright quá giờ: báo đúng việc bị quá giờ (app.py hiểu TimeoutExpired là lỗi hộp chọn thư mục)."""
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"FFmpeg xử lý quá {error.timeout:.0f} giây nên đã dừng. Đóng bớt ứng dụng nặng "
                               "hoặc dùng clip ngắn hơn rồi thử lại.") from error
    return wrapped


def setup_hana_job(
    *,
    sample: Path | str,
    hana_dir: Path | str,
    clips_dir: Path | str | None = None,
    voice_dir: Path | str | None = None,
    music_dir: Path | str | None = None,
    work_root: Path | str = "D:/Edit",
    style_dna: Path | str | None = None,
    overlay_label: str = "",
    overlay_cta: str = "",
) -> dict[str, Any]:
    """Tạo Kịch bản/<dự-án>/hana_job.json (chỉ ĐỌC các thư mục nguồn, không ghi vào đó)."""
    sample_p = Path(sample)
    if not sample_p.is_file():
        raise FileNotFoundError(f"Không tìm thấy video mẫu: {sample_p}")
    hana_p = Path(hana_dir)
    if not hana_p.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục dự án Hana: {hana_p}")
    js = sorted(hana_p.glob("hanamedia_*.json"))
    if not js:
        raise FileNotFoundError(f"Không thấy hanamedia_*.json trong {hana_p}. Chọn đúng thư mục dự án trong HanaMedia\\output.")
    meta = json.loads(js[0].read_text(encoding="utf-8"))
    scenes = list(meta.get("scenes") or [])
    if not scenes:
        raise ValueError(f"File {js[0].name} chưa có danh sách cảnh (scenes).")

    clips = scan_media_files(clips_dir or hana_p, VID_EXTS, exclude_merged=True)
    if not clips:
        raise FileNotFoundError("Chưa thấy file clip .mp4 nào. Chọn thư mục chứa clip Studio đã tải về.")

    rows = match_clips_to_scenes(scenes, clips)
    missing = [r["scene"] for r in rows if not r["clip"]]
    project_name = slugify_project(meta.get("project") or hana_p.name)
    root_p = Path(work_root)
    out_dir = root_p / "Kịch bản" / project_name
    assert_safe_output_path(out_dir / "hana_job.json", [sample_p, hana_p, clips_dir, voice_dir, music_dir])
    out_dir.mkdir(parents=True, exist_ok=True)

    dna_found = str(style_dna) if style_dna and Path(style_dna).exists() else ""
    if not dna_found:
        auto_dna = find_matching_style_dna(root_p, sample_p)
        dna_found = str(auto_dna) if auto_dna else ""

    voices = [{"file": str(p), "s": media_duration(p)} for p in scan_media_files(voice_dir, AUD_EXTS)]
    musics = [{"file": str(p), "s": media_duration(p)} for p in scan_media_files(music_dir, AUD_EXTS)]

    job = {
        "project": project_name,
        "sample": str(sample_p),
        "style_dna": dna_found,
        "hana_project": str(hana_p),
        "clips_dir": str(Path(clips_dir)) if clips_dir else str(hana_p),
        "title": meta.get("title") or meta.get("character") or project_name,
        "aspect": meta.get("aspect") or "",
        "scenes": rows,
        "voice": voices,
        "music": musics,
        "overlays": {
            "label": str(overlay_label or "").strip(),
            "cta": str(overlay_cta or "").strip(),
            "show_captions": True,
        },
        "notes": "Chỉ đọc các thư mục nguồn. Nhạc phải có giấy phép thương mại.",
        "created_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    job_path = out_dir / "hana_job.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    # Job mới: lần duyệt cũ hết hiệu lực, nếu không bước render sẽ xuất theo cut_plan của job trước.
    (root_p / "Final" / project_name / "preview" / ".approved").unlink(missing_ok=True)

    return {
        "project": project_name,
        "job_path": str(job_path),
        "work_root": str(root_p),
        "style_dna": dna_found,
        "total_scenes": len(rows),
        "matched_scenes": len(rows) - len(missing),
        "missing_scenes": missing,
        "voice_count": len(voices),
        "music_count": len(musics),
        "claude_prompt": claude_code_prompt(project_name),
        "job": job,
    }


def _target_dimensions(job: dict[str, Any], dna: dict[str, Any]) -> tuple[int, int, int, str]:
    aspect = str(job.get("aspect") or dna.get("video", {}).get("aspect_ratio") or "16:9").strip()
    v = dna.get("video") or {}
    w = int(v.get("width") or 0)
    h = int(v.get("height") or 0)
    if aspect == "9:16":
        if not (w and h and h > w):
            w, h = 1080, 1920
    elif aspect == "1:1":
        if not (w and h and abs(w - h) < 16):
            w, h = 1080, 1080
    else:
        aspect = "16:9"
        if not (w and h and w >= h):
            w, h = 1920, 1080
    w = max(320, w - (w % 2))
    h = max(320, h - (h % 2))
    raw_fps = float(v.get("fps") or 30.0)
    fps = 60 if raw_fps >= 50 else 30
    return w, h, fps, aspect


def build_cut_plan(job: dict[str, Any], dna: dict[str, Any]) -> dict[str, Any]:
    """Lập kế hoạch cắt/nối từng clip theo nhịp cắt (shot_lengths_s) của Style DNA."""
    w, h, fps, aspect = _target_dimensions(job, dna)
    shot_lengths = [float(x) for x in (dna.get("cuts", {}).get("shot_lengths_s") or []) if float(x) >= 0.4]
    mean_shot = float(dna.get("cuts", {}).get("mean_shot_s") or 3.0)
    overlays_cfg = job.get("overlays") or {}
    label_text = str(overlays_cfg.get("label") or "").strip()
    cta_text = str(overlays_cfg.get("cta") or "").strip()
    show_captions = overlays_cfg.get("show_captions", True) is not False

    valid_scenes = [s for s in (job.get("scenes") or []) if s.get("clip") and Path(str(s["clip"])).is_file()]
    if not valid_scenes:
        raise ValueError("Không có cảnh nào có file clip hợp lệ để dựng.")

    cuts: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, sc in enumerate(valid_scenes):
        clip_path = Path(str(sc["clip"]))
        clip_s = float(sc.get("clip_s") or media_duration(clip_path) or 3.0)
        if shot_lengths:
            rhythm_s = shot_lengths[idx % len(shot_lengths)]
        elif sc.get("planned_s"):
            rhythm_s = float(sc["planned_s"])
        else:
            rhythm_s = mean_shot
        target_s = round(max(0.5, min(clip_s, rhythm_s)), 3)
        clip_start = 0.0
        if clip_s > target_s + 0.4:
            # Chọn vùng giữa-đầu tránh khung chuyển mờ ở 0.0s nếu clip dư dài
            clip_start = round(min(0.25, (clip_s - target_s) * 0.2), 3)
        t0 = round(cursor, 3)
        t1 = round(cursor + target_s, 3)
        cursor = t1
        caption = str(sc.get("dialogue") or "").strip() if show_captions else ""
        is_last = idx == len(valid_scenes) - 1
        cuts.append({
            "index": idx,
            "scene": int(sc.get("scene", idx + 1)),
            "clip": str(clip_path),
            "clip_start": clip_start,
            "duration_s": target_s,
            "t0": t0,
            "t1": t1,
            "caption": caption,
            "label": label_text,
            "cta": cta_text if is_last else "",
        })

    return {
        "project": str(job.get("project") or "hana-project"),
        "title": str(job.get("title") or ""),
        "width": w,
        "height": h,
        "fps": fps,
        "aspect": aspect,
        "duration_s": round(cursor, 3),
        "cuts": cuts,
        "palette": dna.get("palette") or [],
        "visual_notes": dna.get("visual_notes") or {},
    }


def _wrap_caption(text: str, max_words_per_line: int = 7) -> str:
    words = str(text or "").split()
    if not words:
        return ""
    lines = [" ".join(words[i:i + max_words_per_line]) for i in range(0, min(len(words), max_words_per_line * 2), max_words_per_line)]
    return "\n".join(lines)


def _accent_hex(palette: list[Any]) -> str:
    for item in palette or []:
        hx = item.get("hex") if isinstance(item, dict) else str(item)
        if isinstance(hx, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", hx):
            # Chọn màu nổi bật làm điểm nhấn nhãn/CTA (tránh quá tối hoặc trắng tinh)
            r, g, b = int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            if 45 < lum < 225:
                return hx
    return "#FD780F"


def build_overlay_html(cut: dict[str, Any], plan: dict[str, Any]) -> str:
    """Tạo HTML nền trong suốt cho chữ / nhãn góc / CTA theo bảng màu của Style DNA."""
    w, h = int(plan["width"]), int(plan["height"])
    vertical = h > w
    accent = _accent_hex(plan.get("palette") or [])
    caption_raw = _wrap_caption(cut.get("caption") or "", 6 if vertical else 9)
    label_raw = str(cut.get("label") or "").strip()
    cta_raw = str(cut.get("cta") or "").strip()

    safe_top = int(h * (0.09 if vertical else 0.05))
    safe_bot = int(h * (0.18 if vertical else 0.07))
    safe_x = int(w * (0.06 if vertical else 0.05))
    cap_size = max(24, int(min(w, h) * (0.044 if vertical else 0.036)))
    lbl_size = max(18, int(min(w, h) * 0.024))
    cta_size = max(22, int(min(w, h) * 0.032))

    label_html = (
        f'<div class="badge"><span class="dot"></span>{_html.escape(label_raw)}</div>'
        if label_raw else ""
    )
    cap_html = (
        f'<div class="caption">{_html.escape(caption_raw).replace(chr(10), "<br/>")}</div>'
        if caption_raw else ""
    )
    cta_html = (
        f'<div class="cta">{_html.escape(cta_raw)}</div>'
        if cta_raw else ""
    )
    return f"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8"/>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {w}px; height: {h}px; overflow: hidden;
    background: transparent !important;
    font-family: "Segoe UI", "Inter", "Noto Sans", Arial, sans-serif;
  }}
  .stage {{
    position: relative; width: {w}px; height: {h}px;
    padding: {safe_top}px {safe_x}px {safe_bot}px {safe_x}px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .top-row {{ display: flex; justify-content: flex-start; align-items: center; }}
  .badge {{
    display: inline-flex; align-items: center; gap: 10px;
    padding: 10px 20px; border-radius: 999px;
    background: rgba(10, 15, 28, 0.72);
    border: 2px solid {accent};
    color: #ffffff; font-size: {lbl_size}px; font-weight: 700;
    letter-spacing: 0.4px; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.38);
  }}
  .dot {{ width: 10px; height: 10px; border-radius: 50%; background: {accent}; }}
  .bottom-col {{
    display: flex; flex-direction: column; align-items: center; gap: 14px;
    text-align: center;
  }}
  .caption {{
    display: inline-block; max-width: 92%;
    padding: 14px 26px; border-radius: 16px;
    background: rgba(10, 15, 28, 0.70);
    color: #ffffff; font-size: {cap_size}px; font-weight: 800; line-height: 1.28;
    text-shadow: 0 3px 10px rgba(0, 0, 0, 0.85);
    border: 1px solid rgba(255, 255, 255, 0.16);
  }}
  .cta {{
    display: inline-block; padding: 14px 32px; border-radius: 999px;
    background: {accent}; color: #ffffff;
    font-size: {cta_size}px; font-weight: 800; letter-spacing: 0.5px;
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
  }}
</style>
</head>
<body>
  <div class="stage">
    <div class="top-row">{label_html}</div>
    <div class="bottom-col">{cap_html}{cta_html}</div>
  </div>
</body>
</html>
"""


def _find_chrome_for_playwright() -> str | None:
    for env_key in ("HANAMEDIA_CHROME", "CHROME_PATH"):
        v = os.environ.get(env_key, "").strip()
        if v and Path(v).is_file():
            return v
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    if sys.platform == "win32":
        for root in (os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("LOCALAPPDATA", "")):
            if not root:
                continue
            for rel in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
                cand = Path(root) / rel
                if cand.is_file():
                    return str(cand)
    elif sys.platform == "darwin":
        for cand in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ):
            if Path(cand).is_file():
                return cand
    return None


def _render_overlay_pillow_fallback(cut: dict[str, Any], plan: dict[str, Any], out_png: Path) -> None:
    from PIL import Image, ImageDraw
    w, h = int(plan["width"]), int(plan["height"])
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    lbl = str(cut.get("label") or "").strip()
    cap = _wrap_caption(cut.get("caption") or "", 7)
    cta = str(cut.get("cta") or "").strip()
    if lbl:
        draw.rounded_rectangle([40, 40, min(w - 40, 40 + max(180, len(lbl) * 12)), 92], radius=22,
                               fill=(10, 15, 28, 195), outline=(253, 120, 15, 255), width=2)
        draw.text((62, 58), lbl, fill=(255, 255, 255, 255))
    if cap:
        y0 = int(h * 0.76)
        draw.rounded_rectangle([int(w * 0.1), y0, int(w * 0.9), y0 + 84], radius=16, fill=(10, 15, 28, 185))
        draw.text((int(w * 0.14), y0 + 24), cap, fill=(255, 255, 255, 255))
    if cta:
        y0 = int(h * 0.87)
        draw.rounded_rectangle([int(w * 0.25), y0, int(w * 0.75), y0 + 58], radius=26, fill=(253, 120, 15, 235))
        draw.text((int(w * 0.32), y0 + 20), cta, fill=(255, 255, 255, 255))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_png), format="PNG")


def render_overlay_pngs(plan: dict[str, Any], out_dir: Path, *, prefer_playwright: bool = True) -> tuple[dict[int, Path], str]:
    """Vẽ chữ/nhãn/CTA thành lớp PNG trong suốt (RGBA) bằng Playwright `omit_background=True`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    needed = [
        c for c in plan["cuts"]
        if str(c.get("caption") or "").strip() or str(c.get("label") or "").strip() or str(c.get("cta") or "").strip()
    ]
    if not needed:
        return {}, "none"

    w, h = int(plan["width"]), int(plan["height"])
    result: dict[int, Path] = {}
    if prefer_playwright:
        try:
            from playwright.sync_api import sync_playwright
            chrome_exe = _find_chrome_for_playwright()
            launch_kw: dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--force-color-profile=srgb"],
            }
            if chrome_exe:
                launch_kw["executable_path"] = chrome_exe
            with sync_playwright() as p:
                browser = p.chromium.launch(**launch_kw)
                try:
                    page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
                    for cut in needed:
                        idx = int(cut["index"])
                        png_path = out_dir / f"overlay_{idx:03d}.png"
                        page.set_content(build_overlay_html(cut, plan), wait_until="load")
                        page.screenshot(path=str(png_path), type="png", omit_background=True)
                        result[idx] = png_path
                finally:
                    browser.close()
            return result, "playwright"
        except Exception:
            result.clear()

    for cut in needed:
        idx = int(cut["index"])
        png_path = out_dir / f"overlay_{idx:03d}.png"
        _render_overlay_pillow_fallback(cut, plan, png_path)
        result[idx] = png_path
    return result, "pillow_fallback"


def next_version_path(final_dir: Path, name: str) -> Path:
    """Trả đường dẫn Final/<dự-án>/<tên>_vNN.mp4 tiếp theo, không bao giờ ghi đè bản cũ."""
    safe = slugify_project(name)
    existing = [
        int(m.group(1))
        for p in final_dir.glob(f"{safe}_v*.mp4")
        if (m := re.search(r"_v(\d+)\.mp4$", p.name))
    ]
    ver = (max(existing) + 1) if existing else 1
    return final_dir / f"{safe}_v{ver:02d}.mp4"


def _make_contact_sheet(images: list[Path], out_path: Path) -> Path | None:
    if not images:
        return None
    try:
        from PIL import Image
        cols = min(3, len(images))
        rows = (len(images) + cols - 1) // cols
        tw, th = 420, 236
        first = Image.open(images[0])
        if first.height > first.width:
            tw, th = 270, 480
        first.close()
        sheet = Image.new("RGB", (cols * tw, rows * th), (15, 20, 32))
        for idx, p in enumerate(images):
            with Image.open(p) as im:
                thumb = im.convert("RGB").resize((tw, th))
                r, c = divmod(idx, cols)
                sheet.paste(thumb, (c * tw, r * th))
        sheet.save(str(out_path), format="JPEG", quality=88)
        return out_path
    except Exception:
        return None


@_explain_timeout
def generate_previews(
    job_path: Path | str,
    *,
    work_root: Path | str | None = None,
    style_dna: Path | str | None = None,
    max_previews: int = 12,
    prefer_playwright: bool = True,
) -> dict[str, Any]:
    """Xuất ảnh xem trước từng cảnh (có chồng lớp HTML trong suốt) vào Final/<dự-án>/preview/ và DỪNG chờ duyệt."""
    jp = Path(job_path)
    job = json.loads(jp.read_text(encoding="utf-8"))
    root_p = Path(work_root) if work_root else jp.parent.parent.parent
    project = str(job.get("project") or jp.parent.name)
    fin_dir = root_p / "Final" / project
    prev_dir = fin_dir / "preview"
    work_dir = fin_dir / "_work"
    readonly = [job.get("sample"), job.get("hana_project"), job.get("clips_dir")]
    assert_safe_output_path(prev_dir / "contact_sheet.jpg", readonly)
    prev_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    # Xóa dấu duyệt cũ mỗi khi xuất ảnh xem trước mới
    (prev_dir / ".approved").unlink(missing_ok=True)
    for old in prev_dir.glob("scene_*.jpg"):
        old.unlink(missing_ok=True)

    dna, dna_used = load_style_dna(style_dna or job.get("style_dna"), root_p, job["sample"])
    plan = build_cut_plan(job, dna)
    plan["style_dna_used"] = dna_used
    (work_dir / "cut_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    overlay_map, renderer = render_overlay_pngs(plan, work_dir / "overlays", prefer_playwright=prefer_playwright)
    ff = find_ffmpeg()
    w, h = int(plan["width"]), int(plan["height"])
    cuts = list(plan["cuts"])
    if len(cuts) > max_previews:
        step = len(cuts) / max_previews
        sampled = [cuts[min(len(cuts) - 1, int(i * step))] for i in range(max_previews)]
    else:
        sampled = cuts

    preview_files: list[Path] = []
    for cut in sampled:
        idx = int(cut["index"])
        mid_t = round(float(cut["clip_start"]) + float(cut["duration_s"]) * 0.5, 3)
        out_jpg = prev_dir / f"scene_{int(cut['scene']):03d}_t{float(cut['t0']):06.2f}s.jpg"
        scale_crop = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
        ov = overlay_map.get(idx)
        if ov and ov.is_file():
            cmd = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", str(mid_t), "-i", str(cut["clip"]),
                "-i", str(ov),
                "-filter_complex", f"[0:v]{scale_crop}[bg];[bg][1:v]overlay=0:0:format=auto[out]",
                "-map", "[out]", "-frames:v", "1", "-q:v", "3", str(out_jpg),
            ]
        else:
            cmd = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", str(mid_t), "-i", str(cut["clip"]),
                "-vf", scale_crop, "-frames:v", "1", "-q:v", "3", str(out_jpg),
            ]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if r.returncode != 0 or not out_jpg.is_file():
            raise RuntimeError(f"Không xuất được ảnh xem trước cảnh {cut['scene']}: {r.stderr[:240]}")
        preview_files.append(out_jpg)

    sheet = _make_contact_sheet(preview_files, prev_dir / "contact_sheet.jpg")
    return {
        "project": project,
        "final_dir": str(fin_dir),
        "preview_dir": str(prev_dir),
        "previews": [str(p) for p in preview_files],
        "contact_sheet": str(sheet) if sheet else "",
        "overlay_renderer": renderer,
        "style_dna_used": dna_used,
        "plan": plan,
        "approved": False,
    }


def approve_preview(job_path: Path | str, *, work_root: Path | str | None = None) -> Path:
    """Đánh dấu người dùng đã xem và duyệt ảnh xem trước."""
    jp = Path(job_path)
    job = json.loads(jp.read_text(encoding="utf-8"))
    root_p = Path(work_root) if work_root else jp.parent.parent.parent
    project = str(job.get("project") or jp.parent.name)
    prev_dir = root_p / "Final" / project / "preview"
    if not prev_dir.is_dir() or not list(prev_dir.glob("scene_*.jpg")):
        raise RuntimeError("Chưa có ảnh xem trước. Hãy chạy bước «Xuất ảnh xem trước» trước khi duyệt.")
    marker = prev_dir / ".approved"
    marker.write_text(f"approved_at={_dt.datetime.now().isoformat()}\n", encoding="utf-8")
    return marker


def _mix_audio_ffmpeg(
    job: dict[str, Any],
    total_duration_s: float,
    work_dir: Path,
    *,
    target_lufs: float = -14.0,
) -> tuple[Path, dict[str, Any]]:
    """Trộn thoại + nhạc nền (ducking khi có giọng) rồi chuẩn hóa loudnorm -14 LUFS bằng FFmpeg."""
    ff = find_ffmpeg()
    voice_files = [Path(x["file"]) for x in (job.get("voice") or []) if x.get("file") and Path(x["file"]).is_file()]
    music_files = [Path(x["file"]) for x in (job.get("music") or []) if x.get("file") and Path(x["file"]).is_file()]
    out_wav = work_dir / "mix_loudnorm.wav"
    dur = max(0.5, float(total_duration_s))
    info: dict[str, Any] = {
        "voice_files": len(voice_files),
        "music_files": len(music_files),
        "target_lufs": target_lufs,
        "ducking": False,
    }

    voice_wav: Path | None = None
    if voice_files:
        voice_wav = work_dir / "voice_all.wav"
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error"]
        for vf in voice_files:
            cmd += ["-i", str(vf)]
        fparts = [f"[{i}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[v{i}]" for i in range(len(voice_files))]
        vrefs = "".join(f"[v{i}]" for i in range(len(voice_files)))
        fparts.append(f"{vrefs}concat=n={len(voice_files)}:v=0:a=1,apad=whole_dur={dur:.3f},atrim=0:{dur:.3f}[vout]")
        cmd += ["-filter_complex", ";".join(fparts), "-map", "[vout]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(voice_wav)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        if r.returncode != 0:
            raise RuntimeError(f"Lỗi ghép lời thoại: {r.stderr[:240]}")

    music_wav: Path | None = None
    if music_files:
        music_wav = work_dir / "music_all.wav"
        fade_d = min(1.5, dur * 0.25)
        fade_st = max(0.0, dur - fade_d)
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-i", str(music_files[0]),
            "-t", f"{dur:.3f}",
            "-af", f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,afade=t=out:st={fade_st:.3f}:d={fade_d:.3f}",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(music_wav),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        if r.returncode != 0:
            raise RuntimeError(f"Lỗi xử lý nhạc nền: {r.stderr[:240]}")

    loudnorm = f"loudnorm=I={target_lufs:.1f}:TP=-1.0:LRA=11"
    if voice_wav and music_wav:
        info["ducking"] = True
        fc = (
            "[0:a]volume=1.0,asplit=2[vmain][vkey];"
            "[1:a]volume=-10dB[mbase];"
            "[mbase][vkey]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=300:makeup=1[mduck];"
            f"[vmain][mduck]amix=inputs=2:duration=first:normalize=0,{loudnorm}[aout]"
        )
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(voice_wav), "-i", str(music_wav),
            "-filter_complex", fc, "-map", "[aout]",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out_wav),
        ]
    elif voice_wav:
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(voice_wav), "-af", loudnorm,
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out_wav),
        ]
    elif music_wav:
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(music_wav), "-af", loudnorm,
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out_wav),
        ]
    else:
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-t", f"{dur:.3f}", "-c:a", "pcm_s16le", str(out_wav),
        ]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    if r.returncode != 0 or not out_wav.is_file():
        raise RuntimeError(f"Lỗi trộn âm thanh / loudnorm -14 LUFS: {r.stderr[:240]}")
    return out_wav, info


@_explain_timeout
def assemble_final(
    job_path: Path | str,
    *,
    work_root: Path | str | None = None,
    style_dna: Path | str | None = None,
    output_name: str = "",
    prefer_playwright: bool = True,
    crf: int = 18,
    preset: str = "medium",
) -> dict[str, Any]:
    """Ghép clip theo nhịp mẫu + chồng HTML overlay trong suốt + trộn thoại/nhạc (-14 LUFS) -> Final/<dự-án>/<tên>_v01.mp4."""
    jp = Path(job_path)
    job = json.loads(jp.read_text(encoding="utf-8"))
    root_p = Path(work_root) if work_root else jp.parent.parent.parent
    project = str(job.get("project") or jp.parent.name)
    fin_dir = root_p / "Final" / project
    prev_dir = fin_dir / "preview"
    work_dir = fin_dir / "_work"
    readonly = [job.get("sample"), job.get("hana_project"), job.get("clips_dir")]
    assert_safe_output_path(fin_dir / "check.mp4", readonly)

    if not (prev_dir / ".approved").is_file():
        raise RuntimeError(
            "Chưa duyệt ảnh xem trước (preview). Hãy xem ảnh trong Final\\<dự-án>\\preview và bấm «Duyệt» trước khi xuất video."
        )

    plan_file = work_dir / "cut_plan.json"
    if plan_file.is_file():
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
    else:
        dna, dna_used = load_style_dna(style_dna or job.get("style_dna"), root_p, job["sample"])
        plan = build_cut_plan(job, dna)
        plan["style_dna_used"] = dna_used

    work_dir.mkdir(parents=True, exist_ok=True)
    overlay_dir = work_dir / "overlays"
    overlay_map: dict[int, Path] = {}
    renderer = "cached"
    # Tái sử dụng overlay PNG vừa duyệt trong preview; nếu thiếu thì render lại bằng Playwright
    missing_ov = False
    for cut in plan["cuts"]:
        has_text = bool(str(cut.get("caption") or "").strip() or str(cut.get("label") or "").strip() or str(cut.get("cta") or "").strip())
        if has_text:
            p_ov = overlay_dir / f"overlay_{int(cut['index']):03d}.png"
            if p_ov.is_file():
                overlay_map[int(cut["index"])] = p_ov
            else:
                missing_ov = True
    if missing_ov:
        overlay_map, renderer = render_overlay_pngs(plan, overlay_dir, prefer_playwright=prefer_playwright)

    ff = find_ffmpeg()
    w, h, fps = int(plan["width"]), int(plan["height"]), int(plan["fps"])
    cuts = list(plan["cuts"])

    # Bước 1: cắt, chuẩn hóa kích thước & ghép nối từng đoạn clip theo đúng nhịp mẫu
    seg_files: list[Path] = []
    for cut in cuts:
        idx = int(cut["index"])
        seg = work_dir / f"seg_{idx:03d}.mp4"
        scale_crop = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps},setsar=1,format=yuv420p"
        ov = overlay_map.get(idx)
        if ov and ov.is_file():
            cmd = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", str(cut["clip_start"]), "-t", str(cut["duration_s"]), "-i", str(cut["clip"]),
                "-loop", "1", "-t", str(cut["duration_s"]), "-i", str(ov),
                "-filter_complex", f"[0:v]{scale_crop}[bg];[bg][1:v]overlay=0:0:shortest=1:format=auto[vout]",
                "-map", "[vout]", "-an",
                "-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
                str(seg),
            ]
        else:
            cmd = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", str(cut["clip_start"]), "-t", str(cut["duration_s"]), "-i", str(cut["clip"]),
                "-vf", scale_crop, "-an",
                "-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
                str(seg),
            ]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if r.returncode != 0 or not seg.is_file():
            raise RuntimeError(f"Lỗi cắt/chồng chữ cảnh {cut['scene']}: {r.stderr[:260]}")
        seg_files.append(seg)

    concat_list = work_dir / "concat.txt"
    concat_lines = ["file '" + s.resolve().as_posix().replace("'", "'\\''") + "'" for s in seg_files]
    concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    silent_mp4 = work_dir / "video_silent.mp4"
    r_cat = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_list),
            "-c", "copy", str(silent_mp4),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if r_cat.returncode != 0 or not silent_mp4.is_file():
        raise RuntimeError(f"Lỗi nối các cảnh video: {r_cat.stderr[:260]}")

    # Bước 2: trộn thoại + nhạc nền chuẩn -14 LUFS
    actual_dur = float(media_duration(silent_mp4) or plan["duration_s"])
    mix_wav, audio_info = _mix_audio_ffmpeg(job, actual_dur, work_dir, target_lufs=-14.0)

    # Bước 3: xuất Final/<dự-án>/<tên>_vNN.mp4 (không ghi đè, ghi tạm .part rồi đổi tên nguyên tử)
    base_name = slugify_project(output_name or project)
    target_mp4 = next_version_path(fin_dir, base_name)
    assert_safe_output_path(target_mp4, readonly)
    part_mp4 = work_dir / (target_mp4.name + ".part.mp4")
    part_mp4.unlink(missing_ok=True)
    r_mux = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(silent_mp4), "-i", str(mix_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
            "-shortest", "-movflags", "+faststart", str(part_mp4),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if r_mux.returncode != 0 or not part_mp4.is_file() or part_mp4.stat().st_size == 0:
        raise RuntimeError(f"Lỗi đóng gói video cuối: {r_mux.stderr[:260]}")
    os.replace(str(part_mp4), str(target_mp4))
    out_probe = probe_media(target_mp4)
    return {
        "project": project,
        "output": str(target_mp4),
        "final_dir": str(fin_dir),
        "size_bytes": target_mp4.stat().st_size,
        "duration_s": out_probe.get("duration_s") or actual_dur,
        "width": out_probe.get("width") or w,
        "height": out_probe.get("height") or h,
        "has_audio": bool(out_probe.get("has_audio")),
        "overlay_renderer": renderer,
        "audio": audio_info,
    }


def launch_claude_code_remake(work_root: Path | str, project_name: str) -> dict[str, Any]:
    """Mở cửa sổ dòng lệnh tại thư mục làm việc (vd D:\\Edit) gọi Claude Code với đúng câu lệnh giao việc."""
    root = Path(work_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    prompt = claude_code_prompt(project_name)
    claude_exe = shutil.which("claude")
    opened = False
    note_msg = ""
    if claude_exe:
        try:
            if sys.platform == "win32":
                # Mở cửa sổ PowerShell mới tại root và chạy claude với prompt (không dùng shell=True)
                ps_script = f'Set-Location -LiteralPath "{root}"; claude "{prompt}"'
                subprocess.Popen(
                    ["powershell.exe", "-NoExit", "-Command", ps_script],
                    cwd=str(root),
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                )
                opened = True
            elif sys.platform == "darwin":
                script = f'tell application "Terminal" to do script "cd {str(root)!r} && claude {prompt!r}"'
                subprocess.Popen(["osascript", "-e", script])
                opened = True
            else:
                term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal")
                if term:
                    subprocess.Popen([term, "-e", claude_exe, prompt], cwd=str(root))
                    opened = True
                else:
                    note_msg = "Không thấy terminal đồ họa; hãy dán câu lệnh vào cửa sổ Claude Code."
        except Exception as err:
            note_msg = f"Không tự mở được cửa sổ Claude Code ({err}); hãy sao chép câu lệnh để dán."
    else:
        note_msg = "Chưa thấy lệnh `claude` trong PATH; hãy sao chép câu lệnh bên dưới và dán vào Claude Code."
    return {
        "opened": opened,
        "claude_found": bool(claude_exe),
        "work_root": str(root),
        "prompt": prompt,
        "note": note_msg,
    }

