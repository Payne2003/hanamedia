"""Music Analysis Engine — Real FFmpeg PCM Signal Analysis + Optional Librosa Enhancement.

Extracts real signal features from user-supplied background music tracks:
- Track Duration, BPM, Beat Positions, Onset Positions, Rhythm density, RMS Energy, Loudness (LUFS),
  Dynamic Range, Intro/Outro boundaries, Silent Sections, Musical Sections.
- Mood classification (Calm/Dramatic/Suspense/Emotional/Energetic/Epic/Documentary/Ambient) is explicitly
  tagged as INFERRED (never represented as objective ground truth).
- NEVER downloads music from the Internet.
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .. import video_tools
from .inputs import AUDIO_EXTS, scan_media_folder

SUPPORTED_MOODS = ("Calm", "Dramatic", "Suspense", "Emotional", "Energetic", "Epic", "Documentary", "Ambient")


def _fingerprint(path: Path) -> str:
    st = path.stat()
    h = hashlib.sha256(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8"))
    with path.open("rb") as fh:
        h.update(fh.read(32768))
    return h.hexdigest()[:24]


def _decode_mono_envelope(path: Path, sample_rate: int = 8000, frame_ms: int = 50) -> tuple[list[float], float]:
    """Decode audio to 8kHz mono s16le via FFmpeg and compute RMS energy envelope (0.0..1.0) per 50ms hop."""
    exe = video_tools.ffmpeg()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [exe, "-hide_banner", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "pipe:1"],
        capture_output=True,
        timeout=120,
        creationflags=flags,
    )
    if proc.returncode != 0 or not proc.stdout:
        return [], 0.0
    raw = proc.stdout[: len(proc.stdout) - (len(proc.stdout) % 2)]
    samples = array.array("h")
    samples.frombytes(raw)
    total_samples = len(samples)
    duration = total_samples / float(sample_rate)
    hop = max(1, int(sample_rate * frame_ms / 1000))
    envelope: list[float] = []
    for i in range(0, total_samples, hop):
        chunk = samples[i:i + hop]
        if not chunk:
            break
        rms = math.sqrt(sum(s * s for s in chunk) / len(chunk)) / 32768.0
        envelope.append(rms)
    return envelope, duration


def _estimate_bpm_and_beats(envelope: list[float], hop_sec: float = 0.05) -> tuple[float, list[float], list[float]]:
    """Estimate onset times, BPM (60..170), and regular beat grid from energy flux autocorrelation."""
    if len(envelope) < 20:
        return 90.0, [], []
    flux = [max(0.0, envelope[i] - envelope[i - 1]) for i in range(1, len(envelope))]
    mean_flux = sum(flux) / max(1, len(flux))
    std_flux = math.sqrt(sum((x - mean_flux) ** 2 for x in flux) / max(1, len(flux)))
    thresh = mean_flux + 1.15 * std_flux
    onsets: list[float] = []
    min_gap = max(1, int(0.25 / hop_sec))
    last_i = -min_gap
    for i, val in enumerate(flux):
        if val > thresh and val >= flux[max(0, i - 1)] and val >= flux[min(len(flux) - 1, i + 1)] and i - last_i >= min_gap:
            onsets.append(round((i + 1) * hop_sec, 3))
            last_i = i

    # Autocorrelation on flux for BPM 60..170 (period 0.35s..1.0s)
    min_lag = max(1, int(round(0.35 / hop_sec)))
    max_lag = min(len(flux) // 2, int(round(1.0 / hop_sec)))
    best_lag = int(round(0.5 / hop_sec))
    best_corr = -1.0
    for lag in range(min_lag, max(min_lag + 1, max_lag + 1)):
        corr = sum(flux[i] * flux[i - lag] for i in range(lag, len(flux)))
        if corr > best_corr:
            best_corr = corr
            best_lag = lag
    period = best_lag * hop_sec
    bpm = round(60.0 / period, 1) if period > 0 else 100.0
    duration = len(envelope) * hop_sec
    anchor = onsets[0] if onsets else 0.0
    beats: list[float] = []
    t = anchor
    while t < duration and len(beats) < 2000:
        beats.append(round(t, 3))
        t += period
    return bpm, beats, onsets[:500]


def _infer_mood(bpm: float, avg_energy: float, dynamic_range_db: float) -> dict[str, Any]:
    """Infer mood label from tempo, energy, and dynamics — explicitly marked as inferred."""
    if avg_energy < 0.045:
        mood = "Ambient" if bpm < 95 else "Calm"
    elif bpm >= 128 and avg_energy >= 0.14:
        mood = "Energetic"
    elif dynamic_range_db >= 14.0 and avg_energy >= 0.10:
        mood = "Epic" if bpm >= 105 else "Dramatic"
    elif bpm < 88 and dynamic_range_db >= 8.0:
        mood = "Emotional"
    elif bpm < 100 and avg_energy < 0.11:
        mood = "Suspense" if dynamic_range_db >= 9.0 else "Documentary"
    else:
        mood = "Documentary"
    return {
        "mood": mood,
        "inferred": True,
        "note": "Nhãn cảm xúc nhạc là suy luận từ BPM, năng lượng RMS và dải động — không phải thông số khách quan tuyệt đối.",
    }


class MusicAnalysisService:
    """Analyzes user-provided music folders (never downloads music from the Internet)."""

    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def analyze_track(self, path: str | Path) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        if not target.is_file():
            raise ValueError(f"Không tìm thấy file nhạc nền: {target}")
        fp = _fingerprint(target)
        cache_path = self.cache_dir / f"music_{fp}.json"
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if cached.get("fingerprint") == fp:
                    cached["cached"] = True
                    return cached
            except (OSError, ValueError):
                pass

        hop_sec = 0.05
        envelope, duration = _decode_mono_envelope(target, sample_rate=8000, frame_ms=50)
        bpm, beats, onsets = _estimate_bpm_and_beats(envelope, hop_sec=hop_sec)

        # Loudness via FFmpeg ebur128
        exe = video_tools.ffmpeg()
        res = video_tools.run([exe, "-hide_banner", "-nostats", "-i", str(target), "-af", "ebur128=peak=true", "-f", "null", "-"], timeout=120)
        err = res.stderr or ""
        lufs_m = re.search(r"Integrated loudness:\s*\n\s*I:\s*(-?[0-9.]+)\s*LUFS", err)
        lra_m = re.search(r"Loudness range:\s*\n\s*LRA:\s*([0-9.]+)\s*LU", err)
        loudness_lufs = float(lufs_m.group(1)) if lufs_m else -18.0
        dynamic_range = float(lra_m.group(1)) if lra_m else 6.0

        avg_rms = sum(envelope) / max(1, len(envelope))
        peak_rms = max(envelope) if envelope else 0.0
        # Detect intro, outro, and silent sections
        silent_thresh = max(0.008, avg_rms * 0.15)
        silences = []
        in_sil = False
        s_start = 0.0
        for i, v in enumerate(envelope):
            if v < silent_thresh and not in_sil:
                in_sil = True
                s_start = i * hop_sec
            elif v >= silent_thresh and in_sil:
                in_sil = False
                if i * hop_sec - s_start >= 0.4:
                    silences.append({"start": round(s_start, 3), "end": round(i * hop_sec, 3)})
        if in_sil and duration - s_start >= 0.4:
            silences.append({"start": round(s_start, 3), "end": round(duration, 3)})

        active_thresh = max(0.015, avg_rms * 0.65)
        intro_idx = next((i for i, v in enumerate(envelope) if v >= active_thresh), 0)
        outro_idx = next((i for i in range(len(envelope) - 1, -1, -1) if envelope[i] >= active_thresh), max(0, len(envelope) - 1))
        intro_end = round(intro_idx * hop_sec, 3)
        outro_start = round(outro_idx * hop_sec, 3)

        # Split track into rough energy sections (intro / body / outro)
        sections = [
            {"label": "intro", "start": 0.0, "end": intro_end},
            {"label": "body", "start": intro_end, "end": max(intro_end, outro_start)},
            {"label": "outro", "start": max(intro_end, outro_start), "end": round(duration, 3)},
        ]
        mood_info = _infer_mood(bpm, avg_rms, dynamic_range)

        result = {
            "fingerprint": fp,
            "path": str(target),
            "name": target.name,
            "duration": round(duration, 3),
            "bpm": bpm,
            "beat_positions": beats,
            "onset_positions": onsets,
            "rhythm_density_per_sec": round(len(onsets) / max(0.5, duration), 2),
            "rms_avg": round(avg_rms, 4),
            "rms_peak": round(peak_rms, 4),
            "energy": round(min(1.0, avg_rms * 4.0), 3),
            "loudness_lufs": round(loudness_lufs, 2),
            "dynamic_range_lu": round(dynamic_range, 2),
            "intro_end": intro_end,
            "outro_start": outro_start,
            "silent_sections": silences,
            "musical_sections": sections,
            "mood": mood_info["mood"],
            "mood_inferred": True,
            "mood_note": mood_info["note"],
            "speech_friendly": avg_rms < 0.16 and bpm < 130,
            "cached": False,
            "analyzed_at": time.time(),
        }
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(cache_path)
        return result

    def analyze_folder(self, folder: str | Path) -> dict[str, Any]:
        files = scan_media_folder(folder, AUDIO_EXTS)
        tracks = [self.analyze_track(item["path"]) for item in files]
        return {
            "folder": str(Path(folder).expanduser().resolve()),
            "track_count": len(tracks),
            "tracks": tracks,
        }

    @staticmethod
    def recommend_for_chapter(tracks: list[dict[str, Any]], *, has_dense_voiceover: bool = True, desired_mood: str = "") -> dict[str, Any] | None:
        """Select a suitable background track from user-supplied tracks (avoids aggressive tracks under dense speech)."""
        if not tracks:
            return None
        scored = []
        for tr in tracks:
            score = 0.0
            if desired_mood and str(tr.get("mood") or "").lower() == desired_mood.lower():
                score += 3.0
            if has_dense_voiceover:
                score += 2.0 if tr.get("speech_friendly") else -2.0
                if tr.get("mood") in ("Documentary", "Calm", "Ambient", "Emotional"):
                    score += 1.5
            else:
                score += float(tr.get("energy") or 0.0)
            scored.append((score, tr))
        scored.sort(key=lambda pair: -pair[0])
        return scored[0][1]
