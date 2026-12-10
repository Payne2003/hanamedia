"""Automatic Audio Mixing Engine — Ducking, Fades, Crossfades & Two-Pass FFmpeg Loudnorm.

Principles:
- Voiceover (A1): Keep clear, never cut words, never alter speech speed, optional denoise only when requested.
- Background Music (A2): Fade in/out, crossfade, automatic ducking under active voiceover via sidechain compression
  (or smooth gain automation), never masks narration.
- Original Video Audio (A3): Keep / reduce / mute / ambient per project/track control.
- Sound Effects (A4): Optional mixed overlay.
- Final Audio Normalization: Two-pass FFmpeg `loudnorm` applied to the FINAL mixed master ONLY
  (YouTube preset default: -14 LUFS integrated, -1.0 dBTP true peak, configurable LRA).
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

from .. import video_tools

YOUTUBE_LOUDNORM_PRESET = {
    "target_lufs": -14.0,
    "true_peak_dbtp": -1.0,
    "lra": 11.0,
}


def _db_to_linear(db: float) -> float:
    return round(10.0 ** (float(db) / 20.0), 5)


def _active_audio_tracks(timeline_state: dict[str, Any]) -> set[str]:
    tracks = timeline_state.get("tracks") or {}
    audio_ids = ("A1", "A2", "A3", "A4")
    soloed = {tid for tid in audio_ids if (tracks.get(tid) or {}).get("solo")}
    if soloed:
        return soloed
    return {tid for tid in audio_ids if not (tracks.get(tid) or {}).get("muted")}


def _build_track_stem(
    clips: list[dict[str, Any]],
    total_duration: float,
    out_wav: Path,
    *,
    track_gain_db: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    denoise: bool = False,
) -> bool:
    """Render one audio track's clips onto a synchronized 48kHz stereo WAV stem."""
    valid = [c for c in clips if c.get("source") and Path(c["source"]).is_file() and float(c.get("timeline_out", 0)) > float(c.get("timeline_in", 0))]
    if not valid:
        return False

    exe = video_tools.ffmpeg()
    cmd = [exe, "-y", "-hide_banner", "-v", "error"]
    filters: list[str] = []
    labels: list[str] = []

    for idx, c in enumerate(valid):
        src_in = max(0.0, float(c.get("source_in") or 0.0))
        src_out = float(c.get("source_out") or 0.0)
        tl_in = max(0.0, float(c.get("timeline_in") or 0.0))
        seg_dur = max(0.05, (src_out - src_in) if src_out > src_in else (float(c.get("timeline_out", 0)) - tl_in))
        cmd.extend(["-ss", f"{src_in:.3f}", "-t", f"{seg_dur:.3f}", "-i", str(c["source"])])
        delay_ms = int(round(tl_in * 1000))
        gain_lin = _db_to_linear(float(c.get("gain_db", 0.0)) + track_gain_db)
        chain = f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={gain_lin}"
        if denoise:
            chain += ",afftdn=nf=-25"
        if delay_ms > 0:
            chain += f",adelay={delay_ms}|{delay_ms}"
        lbl = f"s{idx}"
        filters.append(f"{chain}[{lbl}]")
        labels.append(f"[{lbl}]")

    if len(labels) == 1:
        mix_chain = f"{labels[0]}apad=whole_dur={total_duration:.3f}"
    else:
        mix_chain = f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,apad=whole_dur={total_duration:.3f}"
    mix_chain += f",atrim=0:{total_duration:.3f}"
    if fade_in_sec > 0.05:
        mix_chain += f",afade=t=in:st=0:d={fade_in_sec:.2f}"
    if fade_out_sec > 0.05 and total_duration > fade_out_sec + 0.1:
        mix_chain += f",afade=t=out:st={max(0.0, total_duration - fade_out_sec):.2f}:d={fade_out_sec:.2f}"
    filters.append(f"{mix_chain}[out]")

    cmd.extend(["-filter_complex", ";".join(filters), "-map", "[out]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out_wav)])
    res = video_tools.run(cmd, timeout=300)
    return res.returncode == 0 and out_wav.is_file()


def two_pass_loudnorm(
    input_wav: Path,
    output_wav: Path,
    *,
    target_lufs: float = -14.0,
    true_peak_dbtp: float = -1.0,
    lra: float = 11.0,
) -> dict[str, Any]:
    """Run real two-pass FFmpeg EBU R128 loudness normalization on the final master mix."""
    exe = video_tools.ffmpeg()
    p1_filter = f"loudnorm=I={target_lufs}:TP={true_peak_dbtp}:LRA={lra}:print_format=json"
    p1 = video_tools.run([exe, "-hide_banner", "-i", str(input_wav), "-af", p1_filter, "-f", "null", "-"], timeout=240)
    err = p1.stderr or ""
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    measured: dict[str, Any] = {}
    if match:
        try:
            measured = json.loads(match.group(0))
        except ValueError:
            measured = {}

    if measured and all(k in measured for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
        try:
            # Guard against -inf silence tracks (linear mode requires finite measurements)
            float(measured["input_i"])
            is_finite = measured["input_i"] not in ("-inf", "inf", "nan")
        except (TypeError, ValueError):
            is_finite = False
        if is_finite:
            p2_filter = (
                f"loudnorm=I={target_lufs}:TP={true_peak_dbtp}:LRA={lra}:"
                f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
                f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
                f"offset={measured['target_offset']}:linear=true"
            )
            p2 = video_tools.run([exe, "-y", "-hide_banner", "-v", "error", "-i", str(input_wav), "-af", p2_filter, "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(output_wav)], timeout=240)
            if p2.returncode == 0 and output_wav.is_file():
                return {"two_pass": True, "measured": measured, "target_lufs": target_lufs, "true_peak_dbtp": true_peak_dbtp}

    # Single-pass fallback if audio was pure silence or JSON couldn't be measured
    fb = video_tools.run([exe, "-y", "-hide_banner", "-v", "error", "-i", str(input_wav), "-af", f"loudnorm=I={target_lufs}:TP={true_peak_dbtp}:LRA={lra}", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(output_wav)], timeout=240)
    return {"two_pass": False, "fallback_ok": fb.returncode == 0, "measured": measured, "target_lufs": target_lufs, "true_peak_dbtp": true_peak_dbtp}


def mix_timeline_audio(
    timeline_state: dict[str, Any],
    output_wav: str | Path,
    *,
    total_duration: float,
    ducking_enabled: bool = True,
    ducking_threshold: float = 0.03,
    ducking_ratio: float = 6.0,
    music_fade_in: float = 1.2,
    music_fade_out: float = 1.8,
    voice_denoise: bool = False,
    target_lufs: float = -14.0,
    true_peak_dbtp: float = -1.0,
    lra: float = 11.0,
) -> dict[str, Any]:
    """Mix A1 (Voiceover), A2 (Music with ducking), A3 (Original), A4 (SFX) and two-pass loudnorm master."""
    target = Path(output_wav).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.5, float(total_duration))
    active = _active_audio_tracks(timeline_state)
    tracks = timeline_state.get("tracks") or {}

    with tempfile.TemporaryDirectory(prefix="hana_mix_") as tmp_dir:
        tmp = Path(tmp_dir)
        stems: dict[str, Path] = {}
        for tid in ("A1", "A2", "A3", "A4"):
            if tid not in active:
                continue
            tr = tracks.get(tid) or {}
            stem_path = tmp / f"stem_{tid}.wav"
            ok = _build_track_stem(
                tr.get("clips") or [],
                dur,
                stem_path,
                track_gain_db=float(tr.get("volume_db") or 0.0),
                fade_in_sec=music_fade_in if tid == "A2" else 0.0,
                fade_out_sec=music_fade_out if tid == "A2" else 0.0,
                denoise=voice_denoise if tid == "A1" else False,
            )
            if ok:
                stems[tid] = stem_path

        exe = video_tools.ffmpeg()
        if not stems:
            # Generate clean silent stereo master so video container still has valid audio stream
            res = video_tools.run(
                [exe, "-y", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{dur:.3f}", "-c:a", "pcm_s16le", str(target)],
                timeout=60,
            )
            return {"ok": res.returncode == 0, "stems_used": [], "ducking_applied": False, "two_pass": False, "silent_master": True, "output": str(target)}

        pre_master = tmp / "pre_master.wav"
        cmd = [exe, "-y", "-hide_banner", "-v", "error"]
        ordered_ids = [tid for tid in ("A1", "A2", "A3", "A4") if tid in stems]
        for tid in ordered_ids:
            cmd.extend(["-i", str(stems[tid])])

        ducking_applied = False
        if len(ordered_ids) == 1:
            cmd.extend(["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(pre_master)])
        else:
            idx_map = {tid: i for i, tid in enumerate(ordered_ids)}
            filters: list[str] = []
            mix_inputs: list[str] = []
            if ducking_enabled and "A1" in idx_map and "A2" in idx_map:
                # Split voiceover stem so it both drives sidechain compression on A2 and enters the final mix untouched
                filters.append(f"[{idx_map['A1']}:a]asplit=2[vo_main][vo_sc]")
                filters.append(
                    f"[{idx_map['A2']}:a][vo_sc]sidechaincompress=threshold={ducking_threshold}:ratio={ducking_ratio}:attack=25:release=350[mus_ducked]"
                )
                mix_inputs.extend(["[vo_main]", "[mus_ducked]"])
                ducking_applied = True
                for tid in ("A3", "A4"):
                    if tid in idx_map:
                        mix_inputs.append(f"[{idx_map[tid]}:a]")
            else:
                mix_inputs = [f"[{idx_map[tid]}:a]" for tid in ordered_ids]
            filters.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=longest:normalize=0,atrim=0:{dur:.3f}[mix]")
            cmd.extend(["-filter_complex", ";".join(filters), "-map", "[mix]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(pre_master)])

        mix_res = video_tools.run(cmd, timeout=300)
        if mix_res.returncode != 0 or not pre_master.is_file():
            return {"ok": False, "error": (mix_res.stderr or "Audio mix failed")[:400], "stems_used": ordered_ids}

        norm = two_pass_loudnorm(pre_master, target, target_lufs=target_lufs, true_peak_dbtp=true_peak_dbtp, lra=lra)
        return {
            "ok": target.is_file(),
            "output": str(target),
            "stems_used": ordered_ids,
            "ducking_applied": ducking_applied,
            **norm,
        }
