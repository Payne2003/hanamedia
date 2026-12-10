"""Voice Analysis Engine — Real FFmpeg Acoustic Analysis + Optional Local Whisper/Faster-Whisper ASR + SHA-256 Cache.

Measures:
- Audio Duration, Speech Segments, Silence Segments, Loudness (LUFS), Peak/Clipping, Noise Level, Audio Quality.
- Language, Transcript, Sentence Boundaries, Word-level Timestamps (when faster-whisper or whisper is installed locally,
  or from sidecar .srt/.txt files if supplied alongside audio).
- SHA-256 disk cache prevents re-analyzing unchanged voiceover files.
- NEVER modifies, truncates, or changes the speed of user voiceover files.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .. import video_tools
from .inputs import AUDIO_EXTS, scan_media_folder


def _file_fingerprint(path: Path) -> str:
    st = path.stat()
    h = hashlib.sha256()
    h.update(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8"))
    with path.open("rb") as fh:
        h.update(fh.read(65536))
    return h.hexdigest()[:24]


def _ffmpeg_audio_stats(path: Path, silence_db: float = -35.0, min_silence: float = 0.35) -> dict[str, Any]:
    """Run real FFmpeg silencedetect + volumedetect + ebur128 in one single pass."""
    exe = video_tools.ffmpeg()
    af = f"silencedetect=noise={silence_db}dB:d={min_silence},volumedetect,ebur128=peak=true"
    proc = video_tools.run([exe, "-hide_banner", "-nostats", "-i", str(path), "-af", af, "-f", "null", "-"], timeout=180)
    err = proc.stderr or ""
    dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    duration = int(dur_m[1]) * 3600 + int(dur_m[2]) * 60 + float(dur_m[3]) if dur_m else 0.0
    sr_m = re.search(r"Audio:.*?(\d{4,6})\s*Hz", err)
    sample_rate = int(sr_m.group(1)) if sr_m else 0

    silences: list[dict[str, float]] = []
    cur_start: float | None = None
    for line in err.splitlines():
        sm = re.search(r"silence_start:\s*([0-9.]+)", line)
        if sm:
            cur_start = float(sm.group(1))
        em = re.search(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", line)
        if em:
            end = float(em.group(1))
            sdur = float(em.group(2))
            start = cur_start if cur_start is not None else max(0.0, end - sdur)
            silences.append({"start": round(start, 3), "end": round(end, 3), "duration": round(sdur, 3)})
            cur_start = None
    if cur_start is not None and duration > cur_start:
        silences.append({"start": round(cur_start, 3), "end": round(duration, 3), "duration": round(duration - cur_start, 3)})

    # Derive speech segments as complement of silence segments
    speech: list[dict[str, float]] = []
    cursor = 0.0
    for s in silences:
        if s["start"] > cursor + 0.05:
            speech.append({"start": round(cursor, 3), "end": round(s["start"], 3), "duration": round(s["start"] - cursor, 3)})
        cursor = max(cursor, s["end"])
    if duration > cursor + 0.05:
        speech.append({"start": round(cursor, 3), "end": round(duration, 3), "duration": round(duration - cursor, 3)})
    if not speech and duration > 0:
        speech.append({"start": 0.0, "end": round(duration, 3), "duration": round(duration, 3)})

    max_v = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", err)
    mean_v = re.search(r"mean_volume:\s*(-?[0-9.]+)\s*dB", err)
    lufs_m = re.search(r"Integrated loudness:\s*\n\s*I:\s*(-?[0-9.]+)\s*LUFS", err)
    tp_m = re.search(r"True peak:\s*\n\s*Peak:\s*(-?[0-9.]+)\s*dBFS", err)

    peak_db = float(tp_m.group(1)) if tp_m else (float(max_v.group(1)) if max_v else -99.0)
    mean_db = float(mean_v.group(1)) if mean_v else -99.0
    loudness_lufs = float(lufs_m.group(1)) if lufs_m else mean_db
    clipping = peak_db >= -0.3
    # Estimate noise floor relative to loudness
    dynamic_span = round(max(0.0, peak_db - mean_db), 1)
    quality = "clipping_warning" if clipping else ("too_quiet" if loudness_lufs < -38.0 else "good")

    return {
        "duration": round(duration, 3),
        "sample_rate": sample_rate,
        "silence_segments": silences,
        "speech_segments": speech,
        "loudness_lufs": round(loudness_lufs, 2),
        "peak_db": round(peak_db, 2),
        "mean_db": round(mean_db, 2),
        "clipping": clipping,
        "noise_level_estimate_db": round(min(mean_db - 12.0, -35.0), 1),
        "dynamic_span_db": dynamic_span,
        "audio_quality": quality,
    }


def _parse_srt_sidecar(srt_path: Path) -> list[dict[str, Any]]:
    """Read optional sidecar .srt file next to voiceover audio if present."""
    raw = srt_path.read_text(encoding="utf-8-sig", errors="replace")
    segments: list[dict[str, Any]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    ts_re = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})")
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        ts_idx = next((i for i, ln in enumerate(lines) if ts_re.search(ln)), None)
        if ts_idx is None:
            continue
        m = ts_re.search(lines[ts_idx])
        assert m is not None
        start = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4]) / 1000.0
        end = int(m[5]) * 3600 + int(m[6]) * 60 + int(m[7]) + int(m[8]) / 1000.0
        text = " ".join(lines[ts_idx + 1:]).strip()
        if text:
            segments.append({"start": round(start, 3), "end": round(end, 3), "text": text, "words": []})
    return segments


def detect_local_asr() -> dict[str, Any]:
    """Check which local ASR backends are installed (faster-whisper or openai-whisper)."""
    for mod_name in ("faster_whisper", "whisper"):
        try:
            __import__(mod_name)
            return {"available": True, "backend": mod_name}
        except Exception:
            continue
    return {"available": False, "backend": "none"}


def _run_local_asr(path: Path, language: str | None = None, device: str = "cpu") -> dict[str, Any]:
    """Run local faster-whisper or whisper if installed; otherwise read sidecar .srt/.txt or report unavailable."""
    srt_sidecar = path.with_suffix(".srt")
    if srt_sidecar.is_file():
        segs = _parse_srt_sidecar(srt_sidecar)
        return {
            "asr_backend": "sidecar_srt",
            "language": language or "unknown",
            "segments": segs,
            "transcript": " ".join(s["text"] for s in segs),
            "word_timestamps": False,
        }
    txt_sidecar = path.with_suffix(".txt")
    if txt_sidecar.is_file():
        text = txt_sidecar.read_text(encoding="utf-8-sig", errors="replace").strip()
        return {
            "asr_backend": "sidecar_txt",
            "language": language or "unknown",
            "segments": [{"start": 0.0, "end": 0.0, "text": text, "words": []}] if text else [],
            "transcript": text,
            "word_timestamps": False,
        }
    asr = detect_local_asr()
    if not asr["available"]:
        return {
            "asr_backend": "unavailable",
            "language": language or "unknown",
            "segments": [],
            "transcript": "",
            "word_timestamps": False,
            "note": "Local ASR model (faster-whisper / whisper) not installed; using acoustic speech-segment boundaries & optional sidecar SRT/TXT.",
        }
    try:
        if asr["backend"] == "faster_whisper":
            from faster_whisper import WhisperModel  # type: ignore

            model = WhisperModel("base", device=device, compute_type="int8" if device == "cpu" else "float16")
            seg_iter, info = model.transcribe(str(path), language=language or None, word_timestamps=True)
            segs = []
            for s in seg_iter:
                words = [{"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)} for w in (s.words or [])]
                segs.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip(), "words": words})
            return {
                "asr_backend": "faster_whisper",
                "language": getattr(info, "language", language or "unknown"),
                "segments": segs,
                "transcript": " ".join(s["text"] for s in segs),
                "word_timestamps": True,
            }
        import whisper  # type: ignore

        model = whisper.load_model("base", device=device)
        res = model.transcribe(str(path), language=language or None, word_timestamps=True)
        segs = []
        for s in res.get("segments") or []:
            words = [{"word": str(w.get("word", "")).strip(), "start": round(float(w.get("start", 0)), 3), "end": round(float(w.get("end", 0)), 3)} for w in (s.get("words") or [])]
            segs.append({"start": round(float(s["start"]), 3), "end": round(float(s["end"]), 3), "text": str(s["text"]).strip(), "words": words})
        return {
            "asr_backend": "whisper",
            "language": str(res.get("language") or language or "unknown"),
            "segments": segs,
            "transcript": str(res.get("text") or "").strip(),
            "word_timestamps": True,
        }
    except Exception as exc:
        return {
            "asr_backend": "error",
            "language": language or "unknown",
            "segments": [],
            "transcript": "",
            "word_timestamps": False,
            "note": f"Local ASR failed: {exc}",
        }


class VoiceAnalysisService:
    """Cached local voiceover analysis service supporting single or multi-file folders."""

    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def analyze_file(self, path: str | Path, *, language: str | None = None, device: str = "cpu", use_asr: bool = True) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        if not target.is_file():
            raise ValueError(f"Không tìm thấy file lời thoại: {target}")
        fp = _file_fingerprint(target)
        cache_path = self.cache_dir / f"voice_{fp}.json"
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if cached.get("fingerprint") == fp:
                    cached["cached"] = True
                    return cached
            except (OSError, ValueError):
                pass

        stats = _ffmpeg_audio_stats(target)
        asr = _run_local_asr(target, language=language, device=device) if use_asr else {
            "asr_backend": "skipped", "language": language or "unknown", "segments": [], "transcript": "", "word_timestamps": False
        }
        # If sidecar TXT had no timestamps, attach full file duration cleanly
        if asr["segments"] and len(asr["segments"]) == 1 and asr["segments"][0]["end"] == 0.0:
            asr["segments"][0]["end"] = stats["duration"]

        word_count = len(asr["transcript"].split()) if asr["transcript"] else 0
        speech_secs = sum(s["duration"] for s in stats["speech_segments"]) or stats["duration"]
        speech_rate_wps = round(word_count / speech_secs, 2) if word_count and speech_secs > 0 else None

        result = {
            "fingerprint": fp,
            "path": str(target),
            "name": target.name,
            **stats,
            "language": asr["language"],
            "asr_backend": asr["asr_backend"],
            "word_timestamps": asr["word_timestamps"],
            "transcript": asr["transcript"],
            "transcript_segments": asr["segments"],
            "speech_rate_wps": speech_rate_wps,
            "note": asr.get("note", ""),
            "cached": False,
            "analyzed_at": time.time(),
        }
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(cache_path)
        return result

    def analyze_folder(self, folder: str | Path, *, language: str | None = None, device: str = "cpu", use_asr: bool = True) -> dict[str, Any]:
        files = scan_media_folder(folder, AUDIO_EXTS)
        analyzed = []
        timeline_offset = 0.0
        for item in files:
            info = self.analyze_file(item["path"], language=language, device=device, use_asr=use_asr)
            info["chapter_hint"] = item["chapter_hint"]
            info["scene_hint"] = item["scene_hint"]
            info["timeline_offset"] = round(timeline_offset, 3)
            timeline_offset += info["duration"]
            analyzed.append(info)
        return {
            "folder": str(Path(folder).expanduser().resolve()),
            "file_count": len(analyzed),
            "total_duration": round(timeline_offset, 3),
            "asr_capability": detect_local_asr(),
            "files": analyzed,
        }
