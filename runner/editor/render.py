"""FFmpeg Render Engine — Safe, Validated, Non-Destructive Video Rendering with Queue & Cancellation.

Supports:
- Resolutions: 720p, 1080p, 2K, 4K (honestly warns if upscaling from lower-res sources; never claims native 4K).
- Aspect Ratios: 16:9, 9:16, 1:1, 21:9.
- Video Codecs: H.264 (libx264 / verified HW encoders), H.265 (libx265 / verified HW encoders).
- Audio Codec: AAC 48kHz stereo.
- Background render queue, live progress reporting, clean cancellation, temp file cleanup.
- NEVER overwrites any source video/audio file.
- NEVER executes AI-generated shell strings (`shell=False` validated argv only).
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .. import video_tools
from .audio_mix import mix_timeline_audio
from .video_assets import _probe_video_full

ASPECT_RATIOS: dict[str, tuple[int, int]] = {
    "16:9": (16, 9),
    "9:16": (9, 16),
    "1:1": (1, 1),
    "21:9": (21, 9),
}

RESOLUTION_SHORT_SIDE: dict[str, int] = {
    "720p": 720,
    "1080p": 1080,
    "2k": 1440,
    "4k": 2160,
}

ALLOWED_VIDEO_CODECS = ("h264", "h265")


def compute_dimensions(resolution: str = "1080p", aspect_ratio: str = "16:9") -> tuple[int, int]:
    res_key = str(resolution or "1080p").lower()
    short_side = RESOLUTION_SHORT_SIDE.get(res_key, 1080)
    ar_w, ar_h = ASPECT_RATIOS.get(str(aspect_ratio or "16:9"), (16, 9))
    if ar_w >= ar_h:
        height = short_side
        width = int(round(short_side * ar_w / ar_h))
    else:
        width = short_side
        height = int(round(short_side * ar_h / ar_w))
    # Force even dimensions for YUV420P encoders
    width -= width % 2
    height -= height % 2
    return max(256, width), max(256, height)


def detect_available_encoders() -> dict[str, Any]:
    """Probe bundled FFmpeg for actual H.264/H.265 CPU & hardware encoders on this machine."""
    exe = video_tools.ffmpeg()
    res = video_tools.run([exe, "-hide_banner", "-encoders"], timeout=20)
    out = res.stdout or ""
    candidates = {
        "h264_cpu": ["libx264"],
        "h265_cpu": ["libx265"],
        "h264_hw": ["h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox", "h264_vaapi"],
        "h265_hw": ["hevc_nvenc", "hevc_qsv", "hevc_amf", "hevc_videotoolbox", "hevc_vaapi"],
    }
    found: dict[str, list[str]] = {}
    for group, names in candidates.items():
        found[group] = [name for name in names if f" {name} " in out]
    return {
        "ffmpeg": exe,
        "encoders": found,
        "supports_h264": bool(found["h264_cpu"] or found["h264_hw"]),
        "supports_h265": bool(found["h265_cpu"] or found["h265_hw"]),
    }


def _collect_source_paths(timeline_state: dict[str, Any]) -> set[Path]:
    sources: set[Path] = set()
    for tr in (timeline_state.get("tracks") or {}).values():
        for c in tr.get("clips") or []:
            src = c.get("source")
            if src:
                try:
                    sources.add(Path(src).expanduser().resolve())
                except OSError:
                    pass
    return sources


FADE_SEC = 0.35


def _collect_ordered_video_clips(timeline_state: dict[str, Any]) -> list[dict[str, Any]]:
    """Chuỗi hình V1 + V2 (B-roll) theo thứ tự timeline, kèm khoảng trống / cảnh thiếu video thành màn đen giữ chỗ
    để hình luôn dài đúng bằng timeline → thoại, nhạc đặt theo timeline không bao giờ lệch."""
    tracks = timeline_state.get("tracks") or {}
    raw: list[tuple[float, int, int, str, dict[str, Any]]] = []
    for tid in ("V1", "V2"):
        tr = tracks.get(tid) or {}
        for pos, c in enumerate(tr.get("clips") or []):
            raw.append((float(c.get("timeline_in") or 0.0), 0 if tid == "V1" else 1, pos, tid, c))
    raw.sort(key=lambda it: (it[0], it[1], it[2]))
    out: list[dict[str, Any]] = []
    cursor = 0.0
    for t_in, _o, _p, tid, c in raw:
        t_out = float(c.get("timeline_out") or 0.0)
        if t_out <= cursor + 0.02:
            continue  # chồng lấn hoàn toàn với đoạn trước
        if t_in > cursor + 0.04:
            out.append({"_kind": "black", "_track": "gap", "scene_id": "", "duration": round(t_in - cursor, 3)})
            cursor = t_in
        start = max(t_in, cursor)
        dur = round(t_out - start, 3)
        muted = bool((tracks.get(tid) or {}).get("muted"))
        src = str(c.get("source") or "")
        usable = bool(src) and Path(src).is_file() and not muted
        out.append({**c, "_kind": "clip" if usable else "black", "_track": tid, "duration": dur,
                    "_skip_head": round(start - t_in, 3)})
        cursor = t_out
    return out


def render_timeline_video(
    timeline_state: dict[str, Any],
    output_path: str | Path,
    *,
    resolution: str = "1080p",
    aspect_ratio: str = "16:9",
    fps: float = 30.0,
    codec: str = "h264",
    use_hardware: bool = False,
    audio_options: dict[str, Any] | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Render multitrack timeline to a validated MP4/MKV output without modifying any source file."""
    def _emit(pct: float, msg: str) -> None:
        if on_progress:
            try:
                on_progress(round(max(0.0, min(100.0, pct)), 1), msg)
            except Exception:
                pass

    target = Path(output_path).expanduser().resolve()
    sources = _collect_source_paths(timeline_state)
    if target in sources:
        raise ValueError("Đường dẫn xuất video trùng với file nguồn — bị chặn để bảo vệ dữ liệu gốc.")
    target.parent.mkdir(parents=True, exist_ok=True)

    video_clips = _collect_ordered_video_clips(timeline_state)
    if not any(c["_kind"] == "clip" for c in video_clips):
        raise ValueError("Timeline không có clip video hợp lệ nào để render (kiểm tra trạng thái MISSING ASSET).")

    codec_key = str(codec or "h264").lower()
    if codec_key not in ALLOWED_VIDEO_CODECS:
        raise ValueError(f"Codec không hỗ trợ: {codec_key} (chỉ hỗ trợ h264, h265).")

    width, height = compute_dimensions(resolution, aspect_ratio)
    target_fps = max(15.0, min(60.0, float(fps or 30.0)))

    # Detect upscaling honestly
    max_src_height = 0
    for c in video_clips:
        if c["_kind"] != "clip":
            continue
        meta = _probe_video_full(Path(c["source"]))
        max_src_height = max(max_src_height, int(meta.get("height") or 0))
    upscaled = max_src_height > 0 and height > max_src_height
    upscale_warning = (
        f"Nguồn cao nhất {max_src_height}p nhưng đang xuất {height}p (video được phóng to/upscale, không phải {resolution.upper()} gốc)."
        if upscaled
        else ""
    )

    enc_info = detect_available_encoders()
    if codec_key == "h265":
        vcodec = (enc_info["encoders"]["h265_hw"][0] if (use_hardware and enc_info["encoders"]["h265_hw"]) else "libx265")
    else:
        vcodec = (enc_info["encoders"]["h264_hw"][0] if (use_hardware and enc_info["encoders"]["h264_hw"]) else "libx264")

    exe = video_tools.ffmpeg()
    t0 = time.time()
    tmp_dir = Path(tempfile.mkdtemp(prefix="hana_render_"))
    try:
        _emit(5.0, "Đang chuẩn bị các đoạn video chuẩn hóa...")
        seg_paths: list[Path] = []
        total_video_dur = 0.0
        placeholders = 0
        for idx, clip in enumerate(video_clips):
            if cancel_event and cancel_event.is_set():
                return {"ok": False, "cancelled": True, "error": "Người dùng đã hủy render."}
            out_dur = max(0.04, float(clip["duration"]))
            seg_out = tmp_dir / f"seg_{idx:04d}.mp4"
            nxt = video_clips[idx + 1] if idx + 1 < len(video_clips) else None
            fades: list[str] = []
            if clip.get("transition") in ("fade_from_black", "dip_to_black") and out_dur > FADE_SEC * 2:
                fades.append(f"fade=t=in:st=0:d={FADE_SEC}")
            if nxt and nxt.get("transition") == "dip_to_black" and out_dur > FADE_SEC * 2:
                fades.append(f"fade=t=out:st={out_dur - FADE_SEC:.3f}:d={FADE_SEC}")
            if clip["_kind"] == "black":
                placeholders += 1 if clip.get("_track") != "gap" else 0
                cmd = [
                    exe, "-y", "-hide_banner", "-v", "error",
                    "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r={target_fps}",
                    "-t", f"{out_dur:.3f}", "-vf", "format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(seg_out),
                ]
            else:
                speed = float(clip.get("speed_factor") or 1.0)
                speed = speed if 0.5 <= speed <= 2.0 else 1.0
                src_in = max(0.0, float(clip.get("source_in") or 0.0)) + float(clip.get("_skip_head") or 0.0) * speed
                src_out = float(clip.get("source_out") or 0.0)
                freeze = max(0.0, float(clip.get("freeze_tail_sec") or 0.0))
                read_dur = max(0.1, min(src_out - src_in, max(0.1, out_dur - freeze) * speed)) if src_out > src_in else out_dur * speed
                vf_parts = [
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease",
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
                    f"fps={target_fps}",
                    "format=yuv420p",
                ]
                if abs(speed - 1.0) > 0.01:
                    vf_parts.insert(0, f"setpts=PTS/{speed:.3f}")
                # luôn kéo dài khung cuối đủ out_dur (nguồn ngắn hơn dự tính / giữ khung cuối) rồi cắt đúng bằng timeline
                vf_parts.append(f"tpad=stop_mode=clone:stop_duration={freeze + out_dur:.3f}")
                vf_parts.extend(fades)
                cmd = [
                    exe, "-y", "-hide_banner", "-v", "error",
                    "-ss", f"{src_in:.3f}", "-t", f"{read_dur:.3f}",
                    "-i", str(clip["source"]),
                    "-an",
                    "-vf", ",".join(vf_parts),
                    "-t", f"{out_dur:.3f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-movflags", "+faststart",
                    str(seg_out),
                ]
            res = _run_cancellable(cmd, cancel_event=cancel_event, timeout=300)
            if res.get("cancelled"):
                return {"ok": False, "cancelled": True, "error": "Người dùng đã hủy render."}
            if res["returncode"] != 0 or not seg_out.is_file():
                name = Path(clip["source"]).name if clip.get("source") else "màn đen giữ chỗ"
                raise RuntimeError(f"Render đoạn {idx + 1} ({name}) thất bại: {res['stderr'][:300]}")
            seg_paths.append(seg_out)
            total_video_dur += out_dur
            _emit(5.0 + 50.0 * ((idx + 1) / len(video_clips)), f"Đã chuẩn hóa đoạn {idx + 1}/{len(video_clips)}")

        if cancel_event and cancel_event.is_set():
            return {"ok": False, "cancelled": True, "error": "Người dùng đã hủy render."}

        _emit(60.0, "Đang ghép chuỗi hình ảnh...")
        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in seg_paths), encoding="utf-8")
        video_only = tmp_dir / "video_only.mp4"
        c_res = _run_cancellable(
            [exe, "-y", "-hide_banner", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(video_only)],
            cancel_event=cancel_event,
            timeout=300,
        )
        if c_res.get("cancelled"):
            return {"ok": False, "cancelled": True, "error": "Người dùng đã hủy render."}
        if c_res["returncode"] != 0 or not video_only.is_file():
            raise RuntimeError(f"Ghép chuỗi video thất bại: {c_res['stderr'][:300]}")

        _emit(72.0, "Đang hòa âm & chuẩn hóa loudness (-14 LUFS)...")
        master_wav = tmp_dir / "master_audio.wav"
        a_opts = dict(audio_options or {})
        mix_info = mix_timeline_audio(
            timeline_state,
            master_wav,
            total_duration=max(total_video_dur, 0.5),
            ducking_enabled=bool(a_opts.get("ducking_enabled", True)),
            music_fade_in=float(a_opts.get("music_fade_in", 1.2)),
            music_fade_out=float(a_opts.get("music_fade_out", 1.8)),
            voice_denoise=bool(a_opts.get("voice_denoise", False)),
            target_lufs=float(a_opts.get("target_lufs", -14.0)),
            true_peak_dbtp=float(a_opts.get("true_peak_dbtp", -1.0)),
            lra=float(a_opts.get("lra", 11.0)),
        )
        if not mix_info.get("ok"):
            raise RuntimeError(f"Hòa âm thất bại: {mix_info.get('error', 'unknown')}")

        if cancel_event and cancel_event.is_set():
            return {"ok": False, "cancelled": True, "error": "Người dùng đã hủy render."}

        _emit(85.0, f"Đang xuất file thành phẩm ({vcodec} + AAC)...")
        # Write to temporary target in output directory then atomically replace so failed renders never leave broken output
        staging_out = target.with_name(f".{target.stem}.rendering{target.suffix}")
        final_cmd = [
            exe, "-y", "-hide_banner", "-v", "error",
            "-i", str(video_only),
            "-i", str(master_wav),
            "-map", "0:v:0", "-map", "1:a:0",
        ]
        if vcodec == "libx264":
            final_cmd.extend(["-c:v", "copy"])
        else:
            final_cmd.extend(["-c:v", vcodec, "-crf", "22"])
        final_cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", "-movflags", "+faststart", str(staging_out)])

        f_res = _run_cancellable(final_cmd, cancel_event=cancel_event, timeout=600)
        if f_res.get("cancelled"):
            staging_out.unlink(missing_ok=True)
            return {"ok": False, "cancelled": True, "error": "Người dùng đã hủy render."}
        if f_res["returncode"] != 0 or not staging_out.is_file():
            staging_out.unlink(missing_ok=True)
            raise RuntimeError(f"Xuất file cuối thất bại: {f_res['stderr'][:300]}")

        staging_out.replace(target)
        out_meta = _probe_video_full(target)
        _emit(100.0, "Hoàn tất xuất video.")
        return {
            "ok": True,
            "cancelled": False,
            "output_path": str(target),
            "width": width,
            "height": height,
            "fps": target_fps,
            "codec": vcodec,
            "upscaled": upscaled,
            "upscale_warning": upscale_warning,
            "missing_placeholders": placeholders,
            "missing_warning": (f"{placeholders} đoạn thiếu video được thay bằng màn đen giữ chỗ để thoại không lệch — "
                                "hãy thay clip cho các cảnh MISSING ASSET rồi render lại.") if placeholders else "",
            "audio_mix": mix_info,
            "output_meta": out_meta,
            "render_seconds": round(time.time() - t0, 2),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _run_cancellable(cmd: list[str], *, cancel_event: threading.Event | None, timeout: int = 300) -> dict[str, Any]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=flags)
    deadline = time.time() + timeout
    while proc.poll() is None:
        if cancel_event and cancel_event.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            return {"returncode": -1, "stdout": "", "stderr": "cancelled", "cancelled": True}
        if time.time() > deadline:
            proc.kill()
            return {"returncode": -1, "stdout": "", "stderr": "FFmpeg timeout", "cancelled": False}
        time.sleep(0.1)
    out, err = proc.communicate()
    return {"returncode": proc.returncode, "stdout": out, "stderr": err, "cancelled": False}
