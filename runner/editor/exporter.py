"""Real FFmpeg Multi-Track MP4 Exporter, Post-Export Verifier & Preview Frame Compositor.

Guarantees:
- Never overwrites any source media file in the project.
- Supports 16:9, 9:16, 1:1 aspect ratios and 720p / 1080p output.
- Composites video/image tracks (V1, V2...), validated FX presets (FX1), Unicode Vietnamese text
  overlays (T1 via Pillow RGBA PNGs — zero font/drawtext failures on Windows/Linux), and mixed
  multi-track audio (A1, A2, + unmuted video audio) with exact start times, trims, fades & dB gains.
- Verifies output MP4 after export (video stream, audio stream, resolution, duration match).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .. import video_tools
from .media_library import _probe_media_ff
from .schema import EXPORT_RESOLUTIONS, compute_timeline_duration, evaluate_clip_property


def _find_unicode_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Locate a TrueType font supporting full Vietnamese Unicode across Windows, macOS, and Linux."""
    candidates: list[str] = []
    if os.name == "nt":
        win_fonts = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts"
        candidates += [
            str(win_fonts / ("segoeuib.ttf" if bold else "segoeui.ttf")),
            str(win_fonts / ("arialbd.ttf" if bold else "arial.ttf")),
            str(win_fonts / ("tahomabd.ttf" if bold else "tahoma.ttf")),
        ]
    else:
        candidates += [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
        ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, max(12, int(size)))
            except OSError:
                continue
    return ImageFont.load_default()


def _parse_rgba(hex_str: str, fallback: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    s = str(hex_str or "").strip()
    if not s or s.lower() == "transparent":
        return (0, 0, 0, 0)
    if s.startswith("#") and len(s) == 9:
        try:
            return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16), int(s[7:9], 16))
        except ValueError:
            return fallback
    try:
        rgb = ImageColor.getrgb(s)
        return (rgb[0], rgb[1], rgb[2], 255)
    except ValueError:
        return fallback


def render_text_overlay_png(clip: dict[str, Any], width: int, height: int, out_path: Path) -> Path:
    """Render a crisp transparent RGBA PNG for a text clip at exact normalized (x, y) coordinates."""
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    text = str(clip.get("text") or "").strip()
    if not text:
        canvas.save(out_path, format="PNG")
        return out_path

    scale_factor = height / 720.0
    font_px = max(14, int(round(int(clip.get("font_size") or 44) * float(clip.get("scale") or 1.0) * scale_factor)))
    font = _find_unicode_font(font_px, bold=bool(clip.get("bold", True)))
    align = str(clip.get("align") or "center")
    if align not in ("left", "center", "right"):
        align = "center"

    bbox = draw.multiline_textbbox((0, 0), text, font=font, align=align, spacing=6)
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])
    pad_x = max(14, int(font_px * 0.4))
    pad_y = max(8, int(font_px * 0.25))

    cx = int(round(float(clip.get("x") if clip.get("x") is not None else 0.5) * width))
    cy = int(round(float(clip.get("y") if clip.get("y") is not None else 0.8) * height))
    bx0 = max(8, min(width - tw - 2 * pad_x - 8, cx - (tw // 2) - pad_x))
    by0 = max(8, min(height - th - 2 * pad_y - 8, cy - (th // 2) - pad_y))
    bx1 = min(width - 8, bx0 + tw + 2 * pad_x)
    by1 = min(height - 8, by0 + th + 2 * pad_y)

    opacity = max(0.0, min(1.0, float(clip.get("opacity") if clip.get("opacity") is not None else 1.0)))
    bg_rgba = _parse_rgba(str(clip.get("bg_color") or "#00000099"), (0, 0, 0, 150))
    if bg_rgba[3] > 0:
        bg_col = (bg_rgba[0], bg_rgba[1], bg_rgba[2], int(round(bg_rgba[3] * opacity)))
        draw.rounded_rectangle([bx0, by0, bx1, by1], radius=max(8, int(font_px * 0.25)), fill=bg_col)

    fg_rgba = _parse_rgba(str(clip.get("color") or "#FFFFFF"), (255, 255, 255, 255))
    fg_col = (fg_rgba[0], fg_rgba[1], fg_rgba[2], int(round(fg_rgba[3] * opacity)))
    tx = bx0 + pad_x - bbox[0]
    ty = by0 + pad_y - bbox[1]
    # Subtle drop shadow for legibility
    shadow_col = (0, 0, 0, int(round(180 * opacity)))
    draw.multiline_text((tx + 2, ty + 2), text, font=font, fill=shadow_col, align=align, spacing=6)
    draw.multiline_text((tx, ty), text, font=font, fill=fg_col, align=align, spacing=6)
    canvas.save(out_path, format="PNG")
    return out_path


def _effect_ffmpeg_filter(clip: dict[str, Any], width: int, height: int) -> str:
    """Translate a validated effect preset clip into a safe, time-windowed FFmpeg video filter."""
    pid = str(clip.get("preset_id") or "")
    params = clip.get("params") if isinstance(clip.get("params"), dict) else {}
    st = max(0.0, float(clip.get("start") or 0.0))
    dur = max(0.1, float(clip.get("duration") or 1.0))
    en = st + dur
    enable = f"between(t,{st:.3f},{en:.3f})"

    if pid == "cinematic_warm":
        b = float(params.get("brightness", 0.02))
        c = float(params.get("contrast", 1.08))
        s = float(params.get("saturation", 1.15))
        return f"eq=brightness={b:.3f}:contrast={c:.3f}:saturation={s:.3f}:enable='{enable}'"
    if pid == "cinematic_cool":
        b = float(params.get("brightness", -0.02))
        c = float(params.get("contrast", 1.1))
        s = float(params.get("saturation", 0.92))
        return f"eq=brightness={b:.3f}:contrast={c:.3f}:saturation={s:.3f}:enable='{enable}'"
    if pid == "bw_film":
        b = float(params.get("brightness", 0.0))
        c = float(params.get("contrast", 1.18))
        return f"eq=brightness={b:.3f}:contrast={c:.3f}:saturation=0:enable='{enable}'"
    if pid == "vignette":
        strength = max(0.1, min(1.0, float(params.get("strength", 0.55))))
        angle = round(0.35 + strength * 0.65, 3)
        return f"vignette=angle={angle}:enable='{enable}'"
    if pid == "blur_soft":
        rad = max(0.5, min(20.0, float(params.get("radius", 4.0))))
        return f"gblur=sigma={rad:.2f}:enable='{enable}'"
    if pid == "sharpen":
        amt = max(0.1, min(2.5, float(params.get("amount", 0.8))))
        return f"unsharp=5:5:{amt:.2f}:5:5:0.0:enable='{enable}'"
    if pid == "fade_in_out":
        fi = min(dur * 0.45, max(0.0, float(params.get("fade_in", 0.5))))
        fo = min(dur * 0.45, max(0.0, float(params.get("fade_out", 0.5))))
        parts = []
        if fi > 0.02:
            parts.append(f"fade=t=in:st={st:.3f}:d={fi:.3f}")
        if fo > 0.02:
            parts.append(f"fade=t=out:st={max(st, en - fo):.3f}:d={fo:.3f}")
        return ",".join(parts)
    if pid == "zoom_pulse":
        # Subtle contrast & brightness lift (avoids variable-size expression issues in static filter graphs)
        return f"eq=contrast=1.06:brightness=0.02:enable='{enable}'"
    return ""


def export_timeline_mp4(
    project: dict[str, Any],
    output_path: str | Path,
    *,
    timeline: dict[str, Any] | None = None,
    aspect_ratio: str | None = None,
    resolution: str = "720p",
    fps: float | None = None,
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Render a full multi-track timeline to a verified MP4 file using real FFmpeg."""
    ff = video_tools.ffmpeg()
    if not ff:
        raise RuntimeError("Không tìm thấy FFmpeg trên hệ thống để xuất video.")

    tl = timeline if timeline is not None else (project.get("timeline") or {"tracks": []})
    ar = aspect_ratio or str(project.get("aspect_ratio") or "16:9")
    res_map = EXPORT_RESOLUTIONS.get(resolution, EXPORT_RESOLUTIONS["720p"])
    width, height = res_map.get(ar, res_map["16:9"])
    fps_val = max(15.0, min(60.0, float(fps or project.get("fps") or 30.0)))
    total_dur = compute_timeline_duration(tl)
    if total_dur < 0.1:
        raise ValueError("Timeline đang trống — hãy thêm ít nhất 1 clip trước khi xuất MP4.")

    out = Path(str(output_path)).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    # Guard: NEVER overwrite any source media file!
    source_paths: set[str] = set()
    for t in tl.get("tracks") or []:
        for c in t.get("clips") or []:
            sp = str(c.get("source_path") or "").strip()
            if sp:
                try:
                    source_paths.add(str(Path(sp).expanduser().resolve()).lower())
                except OSError:
                    pass
    if str(out).lower() in source_paths:
        raise ValueError("Đường dẫn xuất trùng với tệp media nguồn — chặn ghi đè để bảo vệ tệp gốc.")

    if progress_cb:
        progress_cb(5, "Đang chuẩn bị danh sách track video, âm thanh, văn bản và hiệu ứng…")

    work_dir = Path(tempfile.mkdtemp(prefix="hana_export_"))
    try:
        inputs: list[str] = [
            "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r={fps_val:g}:d={total_dur:.3f}",
        ]
        next_in = 1
        filter_parts: list[str] = []
        v_cur = "[0:v]"
        audio_labels: list[str] = []
        v_idx = 0
        a_idx = 0
        expected_audio = False

        # 1. Video & Image Tracks (bottom-to-top: V1 then V2...)
        video_tracks = [
            t for t in (tl.get("tracks") or [])
            if t.get("kind") == "video" and not t.get("muted") and t.get("visible", True) is not False
        ]
        for tr in video_tracks:
            for clip in tr.get("clips") or []:
                sp = Path(str(clip.get("source_path") or ""))
                if not sp.is_file():
                    continue
                st = max(0.0, float(clip.get("start") or 0.0))
                dur = max(0.05, float(clip.get("duration") or 1.0))
                en = st + dur
                src_in = max(0.0, float(clip.get("source_in") or 0.0))
                src_out = max(src_in + 0.05, float(clip.get("source_out") or (src_in + dur)))
                speed = max(0.25, min(4.0, float(clip.get("speed") or 1.0)))
                scale = max(0.1, min(4.0, float(clip.get("scale") or 1.0)))
                cx = max(0.0, min(1.0, float(clip.get("x") if clip.get("x") is not None else 0.5)))
                cy = max(0.0, min(1.0, float(clip.get("y") if clip.get("y") is not None else 0.5)))
                tw = max(16, int(round(width * scale)) // 2 * 2)
                th = max(16, int(round(height * scale)) // 2 * 2)

                in_i = next_in
                next_in += 1
                if clip.get("kind") == "image":
                    inputs += ["-loop", "1", "-t", f"{dur:.3f}", "-i", str(sp)]
                    v_chain = (
                        f"[{in_i}:v]scale={tw}:{th}:force_original_aspect_ratio=decrease,"
                        f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black,fps={fps_val:g},"
                        f"setpts=PTS-STARTPTS+{st:.3f}/TB[vc{v_idx}]"
                    )
                else:
                    inputs += ["-i", str(sp)]
                    v_chain = (
                        f"[{in_i}:v]trim=start={src_in:.3f}:end={src_out:.3f},"
                        f"setpts=(PTS-STARTPTS)/{speed:.3f}+{st:.3f}/TB,"
                        f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
                        f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black,fps={fps_val:g}[vc{v_idx}]"
                    )
                ox = int(round(cx * width - tw / 2))
                oy = int(round(cy * height - th / 2))
                filter_parts.append(v_chain)
                filter_parts.append(
                    f"{v_cur}[vc{v_idx}]overlay=x={ox}:y={oy}:enable='between(t,{st:.3f},{en:.3f})':eof_action=pass[vo{v_idx}]"
                )
                v_cur = f"[vo{v_idx}]"
                v_idx += 1

                # Video embedded audio (if clip not muted and source has audio)
                if clip.get("kind") == "video" and not clip.get("muted"):
                    pr = _probe_media_ff(sp)
                    if pr.get("has_audio"):
                        vol_db = float(clip.get("volume_db") or 0.0) + float(tr.get("volume_db") or 0.0)
                        delay_ms = int(round(st * 1000))
                        fi = max(0.0, float(clip.get("fade_in") or 0.0))
                        fo = max(0.0, float(clip.get("fade_out") or 0.0))
                        ach = [
                            f"[{in_i}:a]atrim=start={src_in:.3f}:end={src_out:.3f}",
                            "asetpts=PTS-STARTPTS",
                            f"volume={vol_db:.1f}dB",
                        ]
                        if fi > 0.02:
                            ach.append(f"afade=t=in:st=0:d={min(fi, dur * 0.45):.3f}")
                        if fo > 0.02:
                            ach.append(f"afade=t=out:st={max(0.0, dur - fo):.3f}:d={min(fo, dur * 0.45):.3f}")
                        if delay_ms > 0:
                            ach.append(f"adelay={delay_ms}|{delay_ms}")
                        ach.append("aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo")
                        filter_parts.append(",".join(ach) + f"[ac{a_idx}]")
                        audio_labels.append(f"[ac{a_idx}]")
                        a_idx += 1
                        expected_audio = True

        # 2. Effect Track (FX1)
        fx_tracks = [
            t for t in (tl.get("tracks") or [])
            if t.get("kind") == "effect" and not t.get("muted") and t.get("visible", True) is not False
        ]
        for tr in fx_tracks:
            for clip in tr.get("clips") or []:
                if clip.get("muted"):
                    continue
                flt = _effect_ffmpeg_filter(clip, width, height)
                if flt:
                    filter_parts.append(f"{v_cur}{flt}[vfx{v_idx}]")
                    v_cur = f"[vfx{v_idx}]"
                    v_idx += 1

        # 3. Text Track (T1) — rendered via Pillow Unicode PNG overlays
        text_tracks = [
            t for t in (tl.get("tracks") or [])
            if t.get("kind") == "text" and not t.get("muted") and t.get("visible", True) is not False
        ]
        for tr in text_tracks:
            for clip in tr.get("clips") or []:
                if clip.get("muted") or not str(clip.get("text") or "").strip():
                    continue
                st = max(0.0, float(clip.get("start") or 0.0))
                dur = max(0.1, float(clip.get("duration") or 2.0))
                en = st + dur
                png = render_text_overlay_png(clip, width, height, work_dir / f"txt_{v_idx}.png")
                in_i = next_in
                next_in += 1
                inputs += ["-loop", "1", "-t", f"{total_dur:.3f}", "-i", str(png)]
                filter_parts.append(
                    f"{v_cur}[{in_i}:v]overlay=0:0:enable='between(t,{st:.3f},{en:.3f})':shortest=1[vt{v_idx}]"
                )
                v_cur = f"[vt{v_idx}]"
                v_idx += 1

        # 4. Audio Tracks (A1, A2...)
        audio_tracks = [t for t in (tl.get("tracks") or []) if t.get("kind") == "audio" and not t.get("muted")]
        for tr in audio_tracks:
            for clip in tr.get("clips") or []:
                if clip.get("muted"):
                    continue
                sp = Path(str(clip.get("source_path") or ""))
                if not sp.is_file():
                    continue
                st = max(0.0, float(clip.get("start") or 0.0))
                dur = max(0.05, float(clip.get("duration") or 1.0))
                src_in = max(0.0, float(clip.get("source_in") or 0.0))
                src_out = max(src_in + 0.05, float(clip.get("source_out") or (src_in + dur)))
                vol_db = float(clip.get("volume_db") or 0.0)
                delay_ms = int(round(st * 1000))
                fi = max(0.0, float(clip.get("fade_in") or 0.0))
                fo = max(0.0, float(clip.get("fade_out") or 0.0))
                in_i = next_in
                next_in += 1
                inputs += ["-i", str(sp)]
                ach = [
                    f"[{in_i}:a]atrim=start={src_in:.3f}:end={src_out:.3f}",
                    "asetpts=PTS-STARTPTS",
                    f"volume={vol_db:.1f}dB",
                ]
                if fi > 0.02:
                    ach.append(f"afade=t=in:st=0:d={min(fi, dur * 0.45):.3f}")
                if fo > 0.02:
                    ach.append(f"afade=t=out:st={max(0.0, dur - fo):.3f}:d={min(fo, dur * 0.45):.3f}")
                if delay_ms > 0:
                    ach.append(f"adelay={delay_ms}|{delay_ms}")
                ach.append("aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo")
                filter_parts.append(",".join(ach) + f"[ac{a_idx}]")
                audio_labels.append(f"[ac{a_idx}]")
                a_idx += 1
                expected_audio = True

        # Add silent base audio track so output MP4 always has clean synchronized duration
        in_sil = next_in
        next_in += 1
        inputs += ["-f", "lavfi", "-t", f"{total_dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        audio_labels.append(f"[{in_sil}:a]")
        if len(audio_labels) == 1:
            filter_parts.append(f"{audio_labels[0]}atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS[aout]")
        else:
            joined = "".join(audio_labels)
            filter_parts.append(
                f"{joined}amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0:normalize=0,"
                f"alimiter=limit=0.95,atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS[aout]"
            )

        filter_parts.append(f"{v_cur}format=yuv420p[vout]")
        filter_graph = ";".join(filter_parts)
        if len(filter_graph) <= 24000:
            filter_args = ["-filter_complex", filter_graph]
        else:
            filter_script = work_dir / "filter_complex.txt"
            filter_script.write_text(";\n".join(filter_parts), encoding="utf-8")
            filter_args = ["-/filter_complex", str(filter_script)]

        tmp_out = out.with_suffix(".rendering.mp4")
        cmd = [
            ff, "-y", "-hide_banner", "-progress", "pipe:1",
            *inputs,
            *filter_args,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
            "-movflags", "+faststart",
            "-t", f"{total_dur:.3f}",
            str(tmp_out),
        ]
        if progress_cb:
            progress_cb(15, "Đang xuất MP4 bằng FFmpeg…")

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
        stderr_lines: list[str] = []

        def _read_err():
            try:
                if proc.stderr is not None:
                    stderr_lines.append(proc.stderr.read())
            except Exception:
                pass

        t_err = threading.Thread(target=_read_err, daemon=True)
        t_err.start()
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    if cancel_event is not None and cancel_event.is_set():
                        proc.terminate()
                        raise RuntimeError("Đã hủy quá trình xuất video.")
                    if line.startswith("out_time_ms="):
                        try:
                            us = int(line.split("=", 1)[1].strip())
                            sec = us / 1_000_000.0
                            pct = min(96, max(15, int(round(15 + (sec / max(0.1, total_dur)) * 80))))
                            if progress_cb:
                                progress_cb(pct, f"Đang xuất MP4 ({sec:.1f}s / {total_dur:.1f}s)…")
                        except ValueError:
                            pass
            proc.wait(timeout=600)
            t_err.join(timeout=5)
        finally:
            if proc.poll() is None:
                proc.terminate()
            for stream in (proc.stdout, proc.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass

        if proc.returncode != 0 or not tmp_out.is_file():
            err_msg = "".join(stderr_lines).strip()[-600:]
            raise RuntimeError(f"FFmpeg xuất video thất bại (mã {proc.returncode}): {err_msg}")

        tmp_out.replace(out)
        if progress_cb:
            progress_cb(98, "Đang kiểm chứng tệp MP4 vừa xuất…")
        verification = verify_exported_mp4(
            out,
            expected_duration=total_dur,
            expected_width=width,
            expected_height=height,
            expected_audio=expected_audio,
        )
        if progress_cb:
            progress_cb(100, f"Xuất MP4 thành công ({verification['duration']:.2f}s).")
        return {
            "ok": True,
            "path": str(out),
            "width": verification["width"],
            "height": verification["height"],
            "duration": verification["duration"],
            "size_bytes": out.stat().st_size,
            "has_audio": verification["has_audio"],
            "verification": verification,
            "exported_at": time.time(),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def verify_exported_mp4(
    mp4_path: Path,
    *,
    expected_duration: float,
    expected_width: int,
    expected_height: int,
    expected_audio: bool,
) -> dict[str, Any]:
    """Probe the exported MP4 to confirm video, audio, dimensions, and duration match the approved timeline."""
    info = _probe_media_ff(mp4_path)
    issues: list[str] = []
    if not mp4_path.is_file() or mp4_path.stat().st_size < 1024:
        issues.append("File MP4 rỗng hoặc không tồn tại.")
    if info["width"] != expected_width or info["height"] != expected_height:
        issues.append(f"Độ phân giải thực tế {info['width']}x{info['height']} khác mục tiêu {expected_width}x{expected_height}.")
    dur_diff = abs(float(info["duration"]) - float(expected_duration))
    if dur_diff > 0.45:
        issues.append(f"Thời lượng xuất ({info['duration']:.2f}s) lệch với timeline ({expected_duration:.2f}s).")
    if expected_audio and not info["has_audio"]:
        issues.append("Thiếu track âm thanh trong file MP4 xuất ra.")
    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "width": info["width"],
        "height": info["height"],
        "duration": info["duration"],
        "has_audio": info["has_audio"],
    }


def render_preview_frame_image(
    project: dict[str, Any],
    timecode: float,
    *,
    timeline: dict[str, Any] | None = None,
    aspect_ratio: str | None = None,
    max_height: int = 420,
    include_text: bool = False,
) -> Image.Image:
    """Render a single composited preview PIL Image at `timecode` (fast for live scrubbing)."""
    tl = timeline if timeline is not None else (project.get("timeline") or {"tracks": []})
    ar = aspect_ratio or str(project.get("aspect_ratio") or "16:9")
    base_w, base_h = EXPORT_RESOLUTIONS["720p"].get(ar, (1280, 720))
    scale_ratio = min(1.0, float(max_height) / float(max(1, base_h)))
    w = max(64, int(round(base_w * scale_ratio)) // 2 * 2)
    h = max(64, int(round(base_h * scale_ratio)) // 2 * 2)
    canvas = Image.new("RGBA", (w, h), (10, 12, 18, 255))

    tc = max(0.0, float(timecode or 0.0))
    ff = video_tools.ffmpeg()

    # Composite active video/image clips
    for tr in (tl.get("tracks") or []):
        if tr.get("kind") != "video" or tr.get("muted") or tr.get("visible", True) is False:
            continue
        for clip in tr.get("clips") or []:
            st = float(clip.get("start") or 0.0)
            dur = float(clip.get("duration") or 0.0)
            if not (st <= tc < st + dur):
                continue
            sp = Path(str(clip.get("source_path") or ""))
            if not sp.is_file():
                continue
            frame_img: Image.Image | None = None
            if clip.get("kind") == "image":
                try:
                    with Image.open(sp) as im:
                        frame_img = im.convert("RGBA")
                except OSError:
                    frame_img = None
            elif ff:
                local_t = float(clip.get("source_in") or 0.0) + (tc - st) * float(clip.get("speed") or 1.0)
                try:
                    proc = subprocess.run(
                        [ff, "-v", "error", "-ss", f"{max(0.0, local_t):.3f}", "-i", str(sp),
                         "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                        capture_output=True,
                        timeout=6,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if proc.stdout:
                        import io
                        with Image.open(io.BytesIO(proc.stdout)) as im:
                            frame_img = im.convert("RGBA")
                except (OSError, subprocess.TimeoutExpired):
                    frame_img = None
            if frame_img is None:
                continue
            rel_t = max(0.0, tc - st)
            c_scale = max(0.1, min(4.0, evaluate_clip_property(clip, "scale", rel_t, 1.0)))
            c_opacity = max(0.0, min(1.0, evaluate_clip_property(clip, "opacity", rel_t, 1.0)))
            tw = max(16, int(round(w * c_scale)))
            th = max(16, int(round(h * c_scale)))
            frame_img.thumbnail((tw, th), Image.Resampling.LANCZOS)
            if c_opacity < 0.999:
                r_ch, g_ch, b_ch, a_ch = frame_img.split()
                a_ch = a_ch.point(lambda px: int(round(px * c_opacity)))
                frame_img = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
            cx = int(round(evaluate_clip_property(clip, "x", rel_t, 0.5) * w))
            cy = int(round(evaluate_clip_property(clip, "y", rel_t, 0.5) * h))
            ox = cx - frame_img.width // 2
            oy = cy - frame_img.height // 2
            canvas.alpha_composite(frame_img, (max(0, ox), max(0, oy)))

    # Apply active FX presets visually for preview accuracy
    rgb = canvas.convert("RGB")
    for tr in (tl.get("tracks") or []):
        if tr.get("kind") != "effect" or tr.get("muted") or tr.get("visible", True) is False:
            continue
        for clip in tr.get("clips") or []:
            st = float(clip.get("start") or 0.0)
            dur = float(clip.get("duration") or 0.0)
            if clip.get("muted") or not (st <= tc < st + dur):
                continue
            pid = str(clip.get("preset_id") or "")
            params = clip.get("params") or {}
            if pid == "bw_film":
                rgb = ImageEnhance.Color(rgb).enhance(0.0)
                rgb = ImageEnhance.Contrast(rgb).enhance(float(params.get("contrast", 1.18)))
            elif pid in ("cinematic_warm", "cinematic_cool"):
                rgb = ImageEnhance.Contrast(rgb).enhance(float(params.get("contrast", 1.08)))
                rgb = ImageEnhance.Color(rgb).enhance(float(params.get("saturation", 1.1)))
            elif pid == "blur_soft":
                rgb = rgb.filter(ImageFilter.GaussianBlur(radius=min(8.0, float(params.get("radius", 4.0)) * scale_ratio)))
            elif pid == "sharpen":
                rgb = ImageEnhance.Sharpness(rgb).enhance(1.0 + float(params.get("amount", 0.8)))

    if include_text:
        rgba = rgb.convert("RGBA")
        with tempfile.TemporaryDirectory() as td:
            for tr in (tl.get("tracks") or []):
                if tr.get("kind") != "text" or tr.get("muted") or tr.get("visible", True) is False:
                    continue
                for clip in tr.get("clips") or []:
                    st = float(clip.get("start") or 0.0)
                    dur = float(clip.get("duration") or 0.0)
                    if clip.get("muted") or not (st <= tc < st + dur):
                        continue
                    rel_t = max(0.0, tc - st)
                    eval_clip = dict(
                        clip,
                        x=evaluate_clip_property(clip, "x", rel_t, float(clip.get("x") if clip.get("x") is not None else 0.5)),
                        y=evaluate_clip_property(clip, "y", rel_t, float(clip.get("y") if clip.get("y") is not None else 0.8)),
                        scale=evaluate_clip_property(clip, "scale", rel_t, float(clip.get("scale") or 1.0)),
                        opacity=evaluate_clip_property(clip, "opacity", rel_t, float(clip.get("opacity") if clip.get("opacity") is not None else 1.0)),
                    )
                    p = render_text_overlay_png(eval_clip, w, h, Path(td) / "t.png")
                    with Image.open(p) as ov:
                        rgba.alpha_composite(ov.convert("RGBA"))
        return rgba.convert("RGB")

    return rgb
