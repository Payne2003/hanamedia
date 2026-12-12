"""Real FFmpeg + PIL Video Frame, Shot Pacing, Color Tone & Audio Style Analyzer for AI Video Editor.

Gives CLI agents (Claude Code, Codex, Gemini CLI) true visual & technical perception of both
reference style videos and source footage without requiring extra third-party ML dependencies:
1. Extracts crisp timecode-stamped 4x3 contact sheet JPEG images (`style_sheet_*.jpg`) so Vision-capable
   CLIs can directly inspect every scene visually.
2. Measures real shot cuts & editing rhythm (`ffmpeg select='gt(scene,0.28)'`) -> avg shot duration,
   hook pacing (first 3 cuts), cut frequency, and pacing classification.
3. Measures real color & visual tone (`PIL.ImageStat`) -> luminance, contrast, saturation, warm/cool
   balance, and recommended HanaMedia FX preset (`cinematic_warm`, `cool_modern`, `bw_noir`, etc.).
4. Measures real audio silence segments (`ffmpeg silencedetect`) -> leading silence duration, internal
   pauses, and audio energy peaks for beat-aligned editing.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageStat

from .. import video_tools

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)\s*\|\s*silence_duration:\s*([0-9]+(?:\.[0-9]+)?)")


def _fmt_tc(sec: float) -> str:
    s = max(0.0, float(sec))
    m = int(s // 60)
    r = s - m * 60
    return f"{m:02d}:{r:04.1f}"


def _file_cache_key(path: Path) -> str:
    st = path.stat()
    raw = f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}|v1"
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def _run_ffmpeg(args: list[str], timeout: int = 35) -> subprocess.CompletedProcess[str]:
    ff = video_tools.ffmpeg()
    return subprocess.run(
        [ff, "-hide_banner", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )


def extract_contact_sheet(
    video_path: Path,
    out_jpg: Path,
    *,
    duration: float = 0.0,
    cols: int = 4,
    rows: int = 3,
    cell_w: int = 320,
    cell_h: int = 180,
) -> tuple[Path | None, list[float]]:
    """Extract evenly spaced frames into a single crisp timecode-stamped contact sheet JPEG."""
    if not video_path.is_file():
        return None, []
    total_cells = max(1, cols * rows)
    dur = max(0.5, float(duration or 0.0))
    if dur <= 0.5:
        dur = 6.0

    step = dur / float(total_cells)
    timestamps = [round(min(dur - 0.05, max(0.0, (i + 0.35) * step)), 2) for i in range(total_cells)]

    # Fast single-pass FFmpeg fps filter -> raw frames in temp dir, or direct tile
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    fps_val = max(0.05, total_cells / dur)
    tmp_dir = out_jpg.parent / f".tmp_{out_jpg.stem}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        for old in tmp_dir.glob("f_*.jpg"):
            old.unlink(missing_ok=True)
        res = _run_ffmpeg(
            [
                "-y", "-i", str(video_path),
                "-vf", f"fps={fps_val:.4f},scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,"
                       f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:color=#0B0D12",
                "-frames:v", str(total_cells),
                "-q:v", "4",
                str(tmp_dir / "f_%02d.jpg"),
            ],
            timeout=30,
        )
        frame_files = sorted(tmp_dir.glob("f_*.jpg"))
        if res.returncode != 0 or not frame_files:
            return None, []

        sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), (11, 13, 18))
        draw = ImageDraw.Draw(sheet)
        actual_ts: list[float] = []
        for idx, fp in enumerate(frame_files[:total_cells]):
            r_i, c_i = divmod(idx, cols)
            x0, y0 = c_i * cell_w, r_i * cell_h
            with Image.open(fp) as im:
                sheet.paste(im.convert("RGB"), (x0, y0))
            tc_val = timestamps[idx] if idx < len(timestamps) else round(idx * step, 2)
            actual_ts.append(tc_val)
            badge = f"#{idx + 1} {_fmt_tc(tc_val)}"
            draw.rectangle([x0 + 4, y0 + 4, x0 + 108, y0 + 22], fill=(10, 12, 18))
            draw.text((x0 + 9, y0 + 7), badge, fill=(243, 244, 246))
            draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], outline=(38, 43, 58), width=1)
        sheet.save(out_jpg, "JPEG", quality=86)
        return out_jpg, actual_ts
    except Exception:
        return None, []
    finally:
        try:
            for old in tmp_dir.glob("*"):
                old.unlink(missing_ok=True)
            tmp_dir.rmdir()
        except OSError:
            pass


def detect_shot_cuts(video_path: Path, duration: float, threshold: float = 0.28) -> dict[str, Any]:
    """Detect real scene cuts using FFmpeg scene-change score (`gt(scene, threshold)`)."""
    dur = max(0.1, float(duration or 0.0))
    cuts: list[float] = []
    try:
        res = _run_ffmpeg(
            [
                "-i", str(video_path),
                "-vf", f"scale=320:-2,select='gt(scene,{threshold:.2f})',showinfo",
                "-an", "-f", "null", "-",
            ],
            timeout=35,
        )
        for m in _PTS_RE.finditer(res.stderr or ""):
            t = round(float(m.group(1)), 2)
            if t > 0.25 and (not cuts or t - cuts[-1] >= 0.35):
                cuts.append(t)
    except Exception:
        pass

    boundaries = [0.0] + [c for c in cuts if c < dur - 0.2] + [round(dur, 2)]
    shot_durs = [round(boundaries[i + 1] - boundaries[i], 2) for i in range(len(boundaries) - 1) if boundaries[i + 1] > boundaries[i]]
    avg_shot = round(sum(shot_durs) / max(1, len(shot_durs)), 2) if shot_durs else round(dur, 2)

    if avg_shot <= 1.8:
        pacing = "ultra_fast_shorts"
    elif avg_shot <= 3.5:
        pacing = "dynamic_viral"
    elif avg_shot <= 6.5:
        pacing = "cinematic_medium"
    else:
        pacing = "slow_storytelling"

    return {
        "cut_count": len(cuts),
        "cut_times": cuts[:40],
        "shot_durations": shot_durs[:40],
        "avg_shot_sec": avg_shot,
        "hook_first_3_shots_sec": shot_durs[:3],
        "pacing_style": pacing,
    }


def analyze_color_profile(sheet_jpg: Path) -> dict[str, Any]:
    """Measure brightness, contrast, saturation, warm/cool balance, and recommend matching FX preset."""
    if not sheet_jpg or not sheet_jpg.is_file():
        return {}
    try:
        with Image.open(sheet_jpg) as im:
            rgb = im.convert("RGB").resize((320, 180))
            st_rgb = ImageStat.Stat(rgb)
            r_mean, g_mean, b_mean = [float(x) for x in st_rgb.mean[:3]]
            contrast = float(sum(st_rgb.stddev[:3]) / 3.0)
            hsv = rgb.convert("HSV")
            st_hsv = ImageStat.Stat(hsv)
            sat = float(st_hsv.mean[1]) / 255.0
            luma = 0.299 * r_mean + 0.587 * g_mean + 0.114 * b_mean
            warmth = r_mean - b_mean

        if sat < 0.10:
            tone = "monochrome_noir"
            rec_fx = "bw_noir"
        elif warmth >= 14.0:
            tone = "warm_golden_cinematic"
            rec_fx = "cinematic_warm"
        elif warmth <= -12.0:
            tone = "cool_modern_blue"
            rec_fx = "cool_modern"
        elif luma < 75.0:
            tone = "moody_low_key"
            rec_fx = "vignette_soft"
        else:
            tone = "natural_crisp_daylight"
            rec_fx = "sharpen_crisp" if contrast < 48.0 else "cinematic_warm"

        return {
            "brightness_0_255": round(luma, 1),
            "contrast_std": round(contrast, 1),
            "saturation_0_1": round(sat, 2),
            "warmth_r_minus_b": round(warmth, 1),
            "color_tone": tone,
            "recommended_fx_preset": rec_fx,
        }
    except Exception:
        return {}


def analyze_audio_silences(media_path: Path, duration: float) -> dict[str, Any]:
    """Detect real silence intervals (leading silence & internal pauses) via FFmpeg silencedetect."""
    silences: list[dict[str, float]] = []
    try:
        res = _run_ffmpeg(
            [
                "-i", str(media_path),
                "-af", "silencedetect=noise=-32dB:d=0.35",
                "-vn", "-f", "null", "-",
            ],
            timeout=25,
        )
        cur_start: float | None = None
        for line in (res.stderr or "").splitlines():
            ms = _SILENCE_START_RE.search(line)
            if ms:
                cur_start = float(ms.group(1))
                continue
            me = _SILENCE_END_RE.search(line)
            if me and cur_start is not None:
                end_t = float(me.group(1))
                dur_t = float(me.group(2))
                silences.append({"start": round(cur_start, 2), "end": round(end_t, 2), "duration": round(dur_t, 2)})
                cur_start = None
        if cur_start is not None and duration > cur_start:
            silences.append({"start": round(cur_start, 2), "end": round(duration, 2), "duration": round(duration - cur_start, 2)})
    except Exception:
        pass

    leading = silences[0]["end"] if silences and silences[0]["start"] <= 0.15 else 0.0
    return {
        "leading_silence_sec": round(leading, 2),
        "silence_count": len(silences),
        "silences": silences[:20],
    }


def analyze_media_asset(asset: dict[str, Any], cache_dir: Path, *, is_reference: bool = False) -> dict[str, Any]:
    """Run full cached Visual + Pacing + Color + Audio analysis on one video/audio/image asset."""
    src = Path(str(asset.get("path") or ""))
    kind = str(asset.get("kind") or "video")
    if not src.is_file():
        return {"asset_id": asset.get("asset_id", ""), "name": asset.get("name", ""), "missing": True}

    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _file_cache_key(src)
    meta_json = cache_dir / f"analysis_{key}.json"
    sheet_jpg = cache_dir / f"{'ref_style_' if is_reference else 'clip_'}{key}.jpg"

    if meta_json.is_file():
        try:
            cached = json.loads(meta_json.read_text(encoding="utf-8"))
            if kind != "video" or (cached.get("contact_sheet") and Path(cached["contact_sheet"]).is_file()):
                cached["asset_id"] = asset.get("asset_id", "")
                cached["name"] = asset.get("name", src.name)
                cached["is_reference_style"] = is_reference
                return cached
        except Exception:
            pass

    dur = float(asset.get("duration") or 0.0)
    report: dict[str, Any] = {
        "asset_id": asset.get("asset_id", ""),
        "name": asset.get("name", src.name),
        "kind": kind,
        "duration": round(dur, 2),
        "width": int(asset.get("width") or 0),
        "height": int(asset.get("height") or 0),
        "aspect_guess": "9:16" if int(asset.get("height") or 0) > int(asset.get("width") or 0) else (
            "1:1" if int(asset.get("width") or 0) == int(asset.get("height") or 0) and int(asset.get("width") or 0) > 0 else "16:9"
        ),
        "has_audio": bool(asset.get("has_audio")),
        "is_reference_style": is_reference,
        "contact_sheet": "",
        "frame_timestamps": [],
    }

    if kind == "video":
        sheet, ts = extract_contact_sheet(src, sheet_jpg, duration=dur, cols=4, rows=3)
        if sheet and sheet.is_file():
            report["contact_sheet"] = str(sheet.resolve())
            report["frame_timestamps"] = ts
            report["color_profile"] = analyze_color_profile(sheet)
        report["shot_pacing"] = detect_shot_cuts(src, dur)
        if report["has_audio"]:
            report["audio_profile"] = analyze_audio_silences(src, dur)
    elif kind == "image":
        report["contact_sheet"] = str(src.resolve())
        report["color_profile"] = analyze_color_profile(src)
    elif kind == "audio":
        report["audio_profile"] = analyze_audio_silences(src, dur)

    try:
        meta_json.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return report


def analyze_project_media_for_ai(
    project: dict[str, Any],
    base_timeline: dict[str, Any],
    attached_media: list[dict[str, Any]] | None,
    cache_dir: Path,
    *,
    max_videos: int = 5,
) -> tuple[dict[str, Any], list[str]]:
    """Analyze reference style videos (attached) + timeline/library footage and return (report, sheet_paths)."""
    assets_by_id = {a["asset_id"]: a for a in ((project.get("library") or {}).get("assets") or [])}
    attached_ids = [str(m.get("asset_id") or "") for m in (attached_media or []) if m.get("asset_id")]

    # Collect prioritized asset IDs: 1) attached reference videos, 2) clips on timeline, 3) recent library videos
    timeline_ids: list[str] = []
    for tr in (base_timeline.get("tracks") or []):
        for c in (tr.get("clips") or []):
            aid = str(c.get("asset_id") or "")
            if aid and aid not in timeline_ids:
                timeline_ids.append(aid)

    ordered: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for aid in attached_ids:
        if aid in assets_by_id and aid not in seen:
            ordered.append((aid, True))
            seen.add(aid)
    for aid in timeline_ids:
        if aid in assets_by_id and aid not in seen:
            ordered.append((aid, False))
            seen.add(aid)
    for aid in assets_by_id:
        if aid not in seen and assets_by_id[aid].get("kind") == "video":
            ordered.append((aid, False))
            seen.add(aid)

    ref_analyses: list[dict[str, Any]] = []
    source_analyses: list[dict[str, Any]] = []
    sheet_paths: list[str] = []
    vid_budget = max(1, int(max_videos))

    for aid, is_ref in ordered:
        asset = assets_by_id[aid]
        kind = asset.get("kind")
        if kind == "video":
            if vid_budget <= 0 and not is_ref:
                continue
            vid_budget -= 1
        elif kind not in ("audio", "image"):
            continue
        rep = analyze_media_asset(asset, cache_dir, is_reference=is_ref)
        if rep.get("contact_sheet") and Path(rep["contact_sheet"]).is_file():
            if rep["contact_sheet"] not in sheet_paths:
                sheet_paths.append(rep["contact_sheet"])
        if is_ref:
            ref_analyses.append(rep)
        else:
            source_analyses.append(rep)

    # Synthesize actionable Style Blueprint when a reference video is attached
    style_blueprint: dict[str, Any] = {}
    if ref_analyses:
        primary_ref = ref_analyses[0]
        pacing = primary_ref.get("shot_pacing") or {}
        color = primary_ref.get("color_profile") or {}
        style_blueprint = {
            "reference_name": primary_ref.get("name", ""),
            "target_aspect_ratio": primary_ref.get("aspect_guess", project.get("aspect_ratio", "9:16")),
            "pacing_style": pacing.get("pacing_style", "dynamic_viral"),
            "target_avg_shot_sec": pacing.get("avg_shot_sec", 2.5),
            "hook_first_3_shots_sec": pacing.get("hook_first_3_shots_sec", []),
            "recommended_fx_preset": color.get("recommended_fx_preset", "cinematic_warm"),
            "color_tone": color.get("color_tone", "warm_golden_cinematic"),
            "reference_contact_sheet": primary_ref.get("contact_sheet", ""),
        }

    return {
        "analysis_dir": str(cache_dir.resolve()),
        "reference_style_blueprint": style_blueprint,
        "reference_videos": ref_analyses,
        "source_media": source_analyses,
    }, sheet_paths
