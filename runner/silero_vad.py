"""Voice Activity Detection (VAD) & clean speech reference scorer for HanaMedia AI Voice.

Uses Silero VAD ONNX if configured (`onnxruntime` + local `.onnx` model), and always provides a fast,
zero-dependency adaptive Short-Time Energy + Zero-Crossing Rate WAV analyzer so reference speech selection
works reliably offline inside Windows/Linux/macOS desktop builds.
"""
from __future__ import annotations

import array
import math
import os
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

from . import video_tools as video

TARGET_SR = 16_000
FRAME_MS = 30
FRAME_SAMPLES = TARGET_SR * FRAME_MS // 1000  # 480 samples


def _read_wav_mono_16k(path: Path) -> tuple[list[float], float]:
    """Read mono/stereo PCM16 WAV into [-1.0, 1.0] float list; converts non-16k WAV or compressed files cleanly."""
    suffix = path.suffix.lower()
    if suffix == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                n = wf.getnframes()
                if sr == TARGET_SR and ch == 1 and sw == 2 and n > 0:
                    raw = wf.readframes(n)
                    arr = array.array("h")
                    arr.frombytes(raw)
                    return [s / 32768.0 for s in arr], n / float(sr)
        except (wave.Error, OSError, EOFError):
            pass

    # Resample to 16k mono PCM16 using PyAV if available, else ffmpeg CLI
    try:
        import av  # type: ignore

        samples: list[float] = []
        with av.open(str(path)) as container:
            resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=TARGET_SR)
            for frame in container.decode(audio=0):
                for out_frame in resampler.resample(frame):
                    buf = out_frame.planes[0].to_bytes()
                    arr = array.array("h")
                    arr.frombytes(buf)
                    samples.extend(s / 32768.0 for s in arr)
        return samples, len(samples) / float(TARGET_SR)
    except Exception:
        pass

    with tempfile.TemporaryDirectory() as tmp:
        tmp_wav = Path(tmp) / "vad_16k.wav"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            [video.ffmpeg(), "-v", "error", "-y", "-i", str(path), "-ar", str(TARGET_SR), "-ac", "1", "-c:a", "pcm_s16le", str(tmp_wav)],
            capture_output=True,
            timeout=120,
            creationflags=flags,
            check=True,
        )
        with wave.open(str(tmp_wav), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
            arr = array.array("h")
            arr.frombytes(raw)
            return [s / 32768.0 for s in arr], len(arr) / float(TARGET_SR)


def _silero_onnx_probs(samples: list[float]) -> list[float] | None:
    """Run local Silero VAD ONNX model if explicitly installed and present."""
    model_path = os.environ.get("HANAMEDIA_SILERO_VAD_ONNX", "").strip()
    if not model_path or not Path(model_path).is_file():
        return None
    try:
        import numpy as np  # type: ignore
        import onnxruntime as ort  # type: ignore

        sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        chunk = 512
        state = np.zeros((2, 1, 128), dtype=np.float32)
        sr = np.array([TARGET_SR], dtype=np.int64)
        probs: list[float] = []
        for i in range(0, len(samples) - chunk + 1, chunk):
            x = np.array([samples[i:i + chunk]], dtype=np.float32)
            out, state = sess.run(None, {"input": x, "state": state, "sr": sr})
            probs.append(float(out[0][0]))
        return probs
    except Exception:
        return None


def analyze_speech_vad(path: str | Path) -> dict[str, Any]:
    """Analyze speech spans vs ambient background noise using Silero ONNX (if present) or adaptive energy/ZCR VAD."""
    p = Path(path)
    samples, total = _read_wav_mono_16k(p)
    if not samples or total <= 0:
        return {"duration": 0.0, "spans": [], "noisy": True, "snr_db": 0.0, "backend": "empty"}

    onnx_probs = _silero_onnx_probs(samples)
    if onnx_probs:
        frame_sec = 512.0 / TARGET_SR
        active = [prob >= 0.5 for prob in onnx_probs]
        noise_db = -55.0
        speech_db = -18.0
        backend = "silero_onnx"
    else:
        frame_sec = FRAME_MS / 1000.0
        energies: list[float] = []
        zcrs: list[float] = []
        for start in range(0, len(samples), FRAME_SAMPLES):
            win = samples[start:start + FRAME_SAMPLES]
            if len(win) < FRAME_SAMPLES // 2:
                continue
            rms = math.sqrt(sum(x * x for x in win) / len(win))
            crossings = sum(1 for i in range(1, len(win)) if (win[i] >= 0) != (win[i - 1] >= 0)) / len(win)
            energies.append(rms)
            zcrs.append(crossings)
        if not energies:
            return {"duration": total, "spans": [], "noisy": True, "snr_db": 0.0, "backend": "adaptive_vad"}

        sorted_e = sorted(energies)
        floor_rms = sorted_e[min(len(sorted_e) - 1, max(0, int(len(sorted_e) * 0.05)))]
        peak_rms = sorted_e[min(len(sorted_e) - 1, int(len(sorted_e) * 0.92))]
        thresh = max(floor_rms * 2.6, 0.008, floor_rms + 0.14 * max(0.0, peak_rms - floor_rms))
        # Human speech typically has voiced energy above noise floor and moderate ZCR (< 0.42)
        active = [e >= thresh and z <= 0.45 for e, z in zip(energies, zcrs)]
        noise_db = 20.0 * math.log10(max(floor_rms, 1e-6))
        speech_db = 20.0 * math.log10(max(peak_rms, 1e-6))
        backend = "adaptive_vad"

    spans: list[tuple[float, float]] = []
    in_speech = False
    start_t = 0.0
    gap_budget = 0
    max_gap_frames = max(1, int(0.30 / frame_sec))

    for idx, flag in enumerate(active):
        t = idx * frame_sec
        if flag:
            if not in_speech:
                start_t = t
                in_speech = True
            gap_budget = 0
        elif in_speech:
            gap_budget += 1
            if gap_budget > max_gap_frames:
                end_t = (idx - gap_budget + 1) * frame_sec
                if end_t - start_t >= 0.18:
                    spans.append((round(start_t, 2), round(min(total, end_t), 2)))
                in_speech = False
                gap_budget = 0
    if in_speech:
        end_t = min(total, len(active) * frame_sec)
        if end_t - start_t >= 0.18:
            spans.append((round(start_t, 2), round(end_t, 2)))

    snr_db = round(speech_db - noise_db, 1)
    noisy = noise_db > -48.0 or (noise_db > -50.0 and snr_db < 24.0)
    return {
        "duration": round(total, 2),
        "spans": spans,
        "noisy": bool(noisy),
        "snr_db": snr_db,
        "noise_db": round(noise_db, 1),
        "backend": backend,
    }


def pick_clean_reference_vad(path: str | Path, shortest: float = 8.0, longest: float = 12.0) -> tuple[float, float, dict[str, Any]]:
    """Select the cleanest, most speech-dense [start, end] clip for voice cloning."""
    info = analyze_speech_vad(path)
    spans = info["spans"]
    total = float(info["duration"] or 0.0)
    if not spans or total <= 0:
        return 0.0, min(total or longest, longest), info
    if spans[-1][1] - spans[0][0] <= longest:
        return spans[0][0], spans[-1][1], info

    best = None
    best_score = -1.0
    for i, (start, _) in enumerate(spans):
        for j in range(i, len(spans)):
            end = spans[j][1]
            length = end - start
            if length > longest:
                break
            if length < shortest:
                continue
            speech = sum(b - a for a, b in spans[i:j + 1])
            score = (speech / length) + length / 100.0
            if score > best_score:
                best = (start, end)
                best_score = score
    if best:
        return best[0], best[1], info
    longest_span = max(spans, key=lambda s: s[1] - s[0])
    return longest_span[0], min(total, longest_span[0] + longest), info
