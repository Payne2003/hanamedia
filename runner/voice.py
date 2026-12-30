"""HanaMedia AI Voice — nhân bản giọng + đọc văn bản bằng F5-TTS chạy trên máy (chỉ máy Super Admin).

- AI Engine KHÔNG đóng gói trong app: tool tạo môi trường Python riêng (data/voice/engine/venv), cài PyTorch (+CUDA nếu
  có card NVIDIA) và gói f5-tts. Một tiến trình worker nạp mô hình một lần rồi nhận từng đoạn văn bản qua stdin/stdout.
- Hồ sơ giọng: data/voice/profiles/<id>/ (ref.wav 24 kHz mono ≤ 12 giây + profile.json). Phải xác nhận có quyền dùng giọng.
- Tác vụ: data/voice/jobs/<id>/ (job.json + chunk_0001.wav…). Chờ / Đang chạy / Xong / Lỗi; thử lại chạy tiếp từ đoạn
  hỏng; app tắt giữa chừng thì lần mở sau chạy tiếp.
- Giấy phép: mã nguồn F5-TTS là MIT; checkpoint chính thức F5TTS_v1_Base là CC BY-NC 4.0 (chỉ thử nghiệm, không thương mại).
  Chế độ "commercial" chỉ chạy khi đã chỉ định checkpoint riêng (đã có quyền thương mại).
"""
import json
import os
import random
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import video_tools as video

AUDIO_TYPES = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".webm")
MAX_REF_SECONDS = 12  # F5-TTS khuyên ≤ 12 s: mẫu càng dài, đọc càng chậm
MAX_TEXT = 200_000           # ~ 60 phút đọc
CHUNK_CHARS = 220
SAMPLE_RATE = 24000
SILENCE = .28                # khoảng lặng giữa các đoạn (giây)
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_PARALLEL = 4             # tối đa số worker (bản mô hình) đọc cùng lúc
MAX_PROJECT_VOICES = 500     # một dự án (nhiều dòng, mỗi dòng một file voice) tối đa 500 voice
LINE_RETRIES = 3             # số lần thử lại khi đọc một dòng bị lỗi (1 lần đầu + 3 lần thử lại)
RETRY_DELAYS = (1, 2, 4)     # giây chờ theo cấp số nhân giữa các lần thử lại dòng lỗi
_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def voice_slug(text, fallback="dong", max_len=48):
    """Tạo slug ASCII an toàn cho tên tệp (không dấu, không ký tự đặc biệt, tránh tên dành riêng Windows)."""
    raw = str(text or "").replace("đ", "d").replace("Đ", "D")
    ascii_text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:max_len].strip("-")
    if not slug or slug in _WINDOWS_RESERVED:
        slug = fallback if not slug else f"{slug}-line"
    return slug


def line_filename(job):
    """Tên tệp chuẩn cho từng dòng trong dự án: `001_<slug>.mp3`."""
    idx = max(1, int(job.get("index") or 1))
    ext = "wav" if job.get("format") == "wav" else "mp3"
    slug = voice_slug(job.get("title") or job.get("raw_text") or "dong")
    return f"{idx:03d}_{slug}.{ext}"

WORKER_SCRIPT = r'''# HanaMedia AI Voice worker (chạy trong venv của engine). Giao thức: mỗi dòng JSON vào stdin → một dòng JSON ra.
import argparse, json, os, sys, traceback
proto = os.fdopen(os.dup(1), "w", encoding="utf-8")   # kênh giao thức riêng
sys.stdout = sys.stderr                                # mọi print / tiến trình của thư viện → stderr (ghi log)
def send(obj):
    proto.write(json.dumps(obj, ensure_ascii=False) + "\n"); proto.flush()
p = argparse.ArgumentParser()
p.add_argument("--model", default="F5TTS_v1_Base"); p.add_argument("--ckpt", default=""); p.add_argument("--vocab", default="")
p.add_argument("--device", default=""); p.add_argument("--ffmpeg", default="")
a = p.parse_args()
if a.ffmpeg:
    os.environ["PATH"] = os.path.dirname(a.ffmpeg) + os.pathsep + os.environ.get("PATH", "")
    try:
        from pydub import AudioSegment
        AudioSegment.converter = a.ffmpeg
    except Exception:
        pass
try:
    from f5_tts.api import F5TTS
    kw = {"model": a.model}
    if a.ckpt: kw["ckpt_file"] = a.ckpt
    if a.vocab: kw["vocab_file"] = a.vocab
    if a.device: kw["device"] = a.device
    tts = F5TTS(**kw)
    send({"ready": True, "device": str(getattr(tts, "device", ""))})
except Exception as e:
    traceback.print_exc()
    send({"ready": False, "error": f"{type(e).__name__}: {e}"[:800]}); sys.exit(1)
quiet = lambda *x, **k: None
for line in sys.stdin:
    try:
        req = json.loads(line)
    except ValueError:
        continue
    try:
        if req.get("op") == "prepare":  # nhận dạng lời mẫu một lần để lưu vào hồ sơ giọng
            from f5_tts.infer.utils_infer import preprocess_ref_audio_text
            _, text = preprocess_ref_audio_text(req["ref_audio"], req.get("ref_text") or "", show_info=quiet)
            send({"id": req["id"], "ok": True, "ref_text": str(text or "")})
            continue
        if req.get("op") == "ping":
            send({"id": req["id"], "ok": True})
            continue
        tts.infer(ref_file=req["ref_audio"], ref_text=req.get("ref_text") or "", gen_text=req["text"], file_wave=req["out"],
                  speed=float(req.get("speed") or 1.0), nfe_step=int(req.get("nfe") or 32), remove_silence=False,
                  seed=req.get("seed"), show_info=quiet)
        send({"id": req["id"], "ok": True})
    except Exception as e:
        traceback.print_exc()
        send({"id": req.get("id"), "ok": False, "error": f"{type(e).__name__}: {e}"[:800]})
'''


class VoiceError(ValueError):
    pass


def peak_db(path):
    """Mức to nhất (dB) của file âm thanh; -91 nếu câm hoàn toàn / không đọc được."""
    try:
        text = video.run([video.ffmpeg(), "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"], 120).stderr or ""
    except Exception:
        return 0.0
    match = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", text)
    if not match:
        return 0.0
    return -91.0 if match.group(1) == "-inf" else float(match.group(1))


def audio_seconds(path):
    """Độ dài file âm thanh (giây) đọc từ thông tin ffmpeg; 0 nếu không đọc được."""
    try:
        text = video.run([video.ffmpeg(), "-hide_banner", "-i", str(path)], 60).stderr or ""
    except Exception:
        return 0
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    return round(int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3)), 1) if match else 0


def _valid_audio_file(path) -> bool:
    """Kiểm tra file âm thanh hợp lệ (từ chối file hỏng/toàn byte 0 dù kích thước >= 256)."""
    import wave

    p = Path(path)
    try:
        if not p.is_file():
            return False
        size = p.stat().st_size
        if size < 256:
            return False
        with p.open("rb") as fh:
            head = fh.read(8192)
    except OSError:
        return False

    suf = p.suffix.lower()
    if suf == ".wav":
        if len(head) < 44 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return False
        try:
            with wave.open(str(p), "rb") as wf:
                return wf.getnchannels() > 0 and wf.getframerate() > 0 and wf.getnframes() > 0
        except (wave.Error, OSError, EOFError):
            return False

    if suf == ".mp3":
        offset = 0
        if head.startswith(b"ID3") and len(head) >= 10:
            tag_size = (
                ((head[6] & 0x7F) << 21)
                | ((head[7] & 0x7F) << 14)
                | ((head[8] & 0x7F) << 7)
                | (head[9] & 0x7F)
            )
            offset = 10 + tag_size
            if offset >= size - 4:
                return False
        scan = head[offset:] if offset < len(head) else b""
        if not scan:
            try:
                with p.open("rb") as fh:
                    fh.seek(offset)
                    scan = fh.read(4096)
            except OSError:
                return False
        # Require an actual MPEG audio frame sync header (11 bits set, valid layer != 00, valid bitrate != 1111)
        for i in range(max(0, len(scan) - 3)):
            if scan[i] == 0xFF and (scan[i + 1] & 0xE0) == 0xE0 and (scan[i + 1] & 0x06) != 0 and (scan[i + 2] & 0xF0) != 0xF0:
                return True
        return False

    return any(b != 0 for b in head[:64])



LOUDNESS = -16.0  # LUFS: mức YouTube / TikTok chuẩn hoá
REF_MIN, REF_MAX = 8.0, 12.0  # đoạn giọng mẫu tốt nhất cho F5-TTS
# F5-TTS bắt chước cả "màu âm" của giọng mẫu: mẫu bị lọc ồn mạnh / cắt tần cao thì giọng tạo ra bị tối, mất độ sáng (đo trên
# giọng ElevenLabs: lọc afftdn làm mất 7–12 dB ở 3–11 kHz). Vì vậy mặc định chỉ bỏ ù tần thấp; lọc ồn CHỈ khi mẫu có ồn nền.
CLEAN_FILTER = "highpass=f=70"
DENOISE_FILTER = "afftdn=nf=-25"
NOISE_FLOOR_DB = -50  # mẫu thu sạch có khoảng lặng xuống dưới mức này; ồn nền liên tục thì không bao giờ xuống tới
# F5-TTS để lại ~0,3–0,4 giây lặng ở đầu mỗi đoạn: cắt lặng đầu / cuối (chừa 0,08 / 0,12 giây) để khoảng nghỉ = đúng "gap" đã chọn
TRIM_FILTER = (f"silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB:start_silence=0.08,areverse,"
               f"silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB:start_silence=0.12,areverse")
BUILTIN_PRESETS = [
    {"id": "dong-vat", "name": "Kể chuyện động vật", "speed": 0.95, "gap": 0.45, "nfe": 32, "format": "mp3",
     "split": "line", "music_volume": 0.12, "normalize": True},
    {"id": "review", "name": "Review sản phẩm", "speed": 1.1, "gap": 0.2, "nfe": 24, "format": "mp3",
     "split": "sentence", "music_volume": 0.1, "normalize": True},
    {"id": "tin-tuc", "name": "Tin tức / thông báo", "speed": 1.05, "gap": 0.3, "nfe": 32, "format": "mp3",
     "split": "sentence", "music_volume": 0.08, "normalize": True},
]


def speech_spans(path, noise_db=-35, min_silence=0.35):
    """Các khoảng có tiếng nói [(đầu, cuối)] và tổng thời lượng (ưu tiên Silero/Adaptive VAD, dự phòng FFmpeg)."""
    if getattr(video.run, "__module__", "runner.video_tools") == "runner.video_tools" and Path(path).is_file():
        try:
            from .silero_vad import analyze_speech_vad
            vad = analyze_speech_vad(path)
            if vad.get("duration", 0) > 0:
                return list(vad["spans"]), float(vad["duration"])
        except Exception:
            pass
    text = video.run([video.ffmpeg(), "-hide_banner", "-i", str(path), "-af",
                      f"silencedetect=n={noise_db}dB:d={min_silence}", "-f", "null", "-"], 300).stderr or ""
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    total = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3)) if match else 0.0
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", text)]
    spans, cursor = [], 0.0
    for i, start in enumerate(starts):
        start = max(0.0, start)
        if start - cursor > 0.05:
            spans.append((round(cursor, 2), round(start, 2)))
        cursor = ends[i] if i < len(ends) else total
    if total - cursor > 0.05:
        spans.append((round(cursor, 2), round(total, 2)))
    return spans, total


def has_background_noise(path, floor_db=NOISE_FLOOR_DB):
    """True nếu mẫu có ồn nền (ưu tiên VAD phân tích tỉ lệ tín hiệu/nhiễu, dự phòng FFmpeg silencedetect)."""
    if getattr(video.run, "__module__", "runner.video_tools") == "runner.video_tools" and Path(path).is_file():
        try:
            from .silero_vad import analyze_speech_vad
            vad = analyze_speech_vad(path)
            if vad.get("duration", 0) > 0:
                return bool(vad.get("noisy"))
        except Exception:
            pass
    try:
        text = video.run([video.ffmpeg(), "-hide_banner", "-t", "600", "-i", str(path), "-af",
                          f"silencedetect=n={floor_db}dB:d=0.2", "-f", "null", "-"], 300).stderr or ""
    except Exception:
        return True
    return "silence_start" not in text and "silence_end" not in text


def pick_reference(spans, total, shortest=REF_MIN, longest=REF_MAX):
    """Đoạn 8–12 giây rõ nhất: bắt đầu và kết thúc ở chỗ lặng (không cắt giữa chữ), nhiều tiếng nói nhất, ít khoảng lặng.
    File ngắn hơn thì lấy cả đoạn có tiếng (bỏ lặng đầu / cuối)."""
    if not spans:
        return 0.0, min(total, longest)
    if spans[-1][1] - spans[0][0] <= longest:
        return spans[0][0], spans[-1][1]
    best, best_score = None, -1.0
    for i, (start, _) in enumerate(spans):
        for j in range(i, len(spans)):
            end = spans[j][1]
            length = end - start
            if length > longest:
                break
            if length < shortest:
                continue
            speech = sum(b - a for a, b in spans[i:j + 1])
            score = speech / length + length / 100  # ưu tiên ít lặng, rồi tới dài hơn
            if score > best_score:
                best, best_score = (start, end), score
    if best:
        return best
    # không có ranh giới lặng hợp lệ (nói liền một mạch): cắt cửa sổ 12 giây nhiều tiếng nhất
    start = max(spans, key=lambda s: s[1] - s[0])[0]
    return start, min(total, start + longest)


def loudness_filter(path, target=LOUDNESS):
    """Bộ lọc loudnorm 2 lượt: đo trước rồi chỉnh tuyến tính về target LUFS (chuẩn hơn chỉnh 1 lượt)."""
    text = video.run([video.ffmpeg(), "-hide_banner", "-i", str(path), "-af",
                      f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"], 900).stderr or ""
    try:
        data = json.loads(text[text.rindex("{"):text.rindex("}") + 1])
        values = {k: float(data[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    except (ValueError, KeyError):
        return f"loudnorm=I={target}:TP=-1.5:LRA=11"
    if values["input_i"] < -70:  # gần như câm: không kéo ồn lên
        return "anull"
    return (f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={values['input_i']}:measured_TP={values['input_tp']}:"
            f"measured_LRA={values['input_lra']}:measured_thresh={values['input_thresh']}:"
            f"offset={values['target_offset']}:linear=true")


def measured_lufs(path):
    text = video.run([video.ffmpeg(), "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"], 300).stderr or ""
    found = re.findall(r"I:\s*(-?[\d.]+) LUFS", text)
    return float(found[-1]) if found else None


def split_text(text, limit=CHUNK_CHARS):
    """Cắt văn bản thành đoạn ≤ limit ký tự, ưu tiên ranh giới câu → dấu phẩy → khoảng trắng."""
    normalized = "\n".join(str(text or "").splitlines())
    text = re.sub(r"[ \t]+", " ", normalized).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…。])\s+|\n+", text) if s.strip()]
    pieces = []
    for sentence in sentences:
        while len(sentence) > limit:
            cut = max(sentence.rfind(", ", 0, limit), sentence.rfind("; ", 0, limit), sentence.rfind(": ", 0, limit))
            if cut < limit // 3:
                cut = sentence.rfind(" ", 0, limit)
            if cut < limit // 3:
                cut = max(0, limit - 1)
            pieces.append(sentence[:cut + 1].strip())
            sentence = sentence[cut + 1:].strip()
        if sentence:
            pieces.append(sentence)
    chunks, current = [], ""
    for piece in pieces:
        if current and len(current) + 1 + len(piece) > limit:
            chunks.append(current)
            current = piece
        else:
            current = f"{current} {piece}".strip()
    if current:
        chunks.append(current)
    return chunks


PAUSE = re.compile(r"\[\s*(?:ngắt|ngat|nghỉ|nghi|dừng|dung|pause)\s*(\d+(?:[.,]\d+)?)\s*(?:s|giây|giay)?\s*\]", re.IGNORECASE)


def build_chunks(text, split="sentence", limit=CHUNK_CHARS):
    """Đoạn để đọc: [{"text", "pause"}]. split="line": mỗi dòng một đoạn (dòng dài vẫn cắt nhỏ); "sentence": theo câu.
    Thẻ [ngắt 1.5s] trong văn bản = khoảng lặng đúng 1,5 giây sau đoạn đứng trước nó."""
    chunks = []
    position = 0
    text = "\n".join(str(text or "").splitlines())
    for match in list(PAUSE.finditer(text)) + [None]:
        segment = text[position:match.start() if match else len(text)]
        position = match.end() if match else len(text)
        if split == "line":
            pieces = [c for line in segment.splitlines() for c in split_text(line, limit)]
        else:
            pieces = split_text(segment, limit)
        chunks += [{"text": piece, "done": False, "pause": None} for piece in pieces]
        if match and chunks:
            chunks[-1]["pause"] = max(0.0, min(10.0, float(match.group(1).replace(",", "."))))
    return chunks


DIGITS = ("không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín")
SCALES = ("", "nghìn", "triệu", "tỷ", "nghìn tỷ", "triệu tỷ")


def _three(n, full):
    hundreds, tens, units = n // 100, n % 100 // 10, n % 10
    words = []
    if full or hundreds:
        words += [DIGITS[hundreds], "trăm"]
    if tens == 0:
        if units:
            if full or hundreds:
                words.append("linh")
            words.append(DIGITS[units])
    elif tens == 1:
        words.append("mười")
        if units:
            words.append("lăm" if units == 5 else DIGITS[units])
    else:
        words += [DIGITS[tens], "mươi"]
        if units:
            words.append({1: "mốt", 4: "tư", 5: "lăm"}.get(units, DIGITS[units]))
    return words


def number_vi(n):
    """Đọc số nguyên tiếng Việt: 1005 → "một nghìn không trăm linh năm"; 21 → "hai mươi mốt"."""
    n = int(n)
    if n == 0:
        return "không"
    if n < 0:
        return "âm " + number_vi(-n)
    groups = []
    while n:
        groups.append(n % 1000)
        n //= 1000
    words = []
    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if group == 0:
            continue
        words += _three(group, full=bool(words))
        if SCALES[index] if index < len(SCALES) else "":
            words.append(SCALES[index])
    return " ".join(words)


def _num(text):
    """Chuỗi số (1.000.000 / 3,5 / 12) → chữ."""
    text = text.strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
        return number_vi(text.replace(".", ""))
    match = re.fullmatch(r"(\d+)[.,](\d+)", text)
    if match:
        decimals = match.group(2)
        tail = " ".join(DIGITS[int(d)] for d in decimals) if decimals.startswith("0") or len(decimals) > 2 else number_vi(decimals)
        return f"{number_vi(match.group(1))} phẩy {tail}"
    return number_vi(text) if text.isdigit() else text


UNITS = {"km": "ki lô mét", "kg": "ki lô gam", "cm": "xen ti mét", "mm": "mi li mét", "m": "mét", "g": "gam", "ml": "mi li lít",
         "l": "lít", "h": "giờ", "ha": "héc ta", "kw": "ki lô oát", "gb": "gi ga bai", "mb": "mê ga bai"}
ABBREV = [(r"\bTP\.?\s*HCM\b|\bTPHCM\b", "thành phố Hồ Chí Minh"), (r"\bTP\.", "thành phố"), (r"\bHN\b", "Hà Nội"),
          (r"\bVN\b", "Việt Nam"), (r"\bv\.v\.?", "vân vân"), (r"&", " và "), (r"\bkm/h\b", "ki lô mét trên giờ"),
          (r"\bUBND\b", "ủy ban nhân dân"), (r"\bTW\b", "trung ương"), (r"\bĐH\b", "đại học")]


def normalize_vi(text):
    """Chuẩn hóa văn bản tiếng Việt cho TTS: số, ngày tháng, giờ, %, tiền, đơn vị, viết tắt thường gặp → chữ."""
    text = str(text or "")
    for pattern, repl in ABBREV:
        text = re.sub(pattern, repl, text)
    text = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b",
                  lambda m: f"ngày {number_vi(m.group(1))} tháng {number_vi(m.group(2))} năm {number_vi(m.group(3))}", text)
    text = re.sub(r"\b(\d{1,2})/(\d{1,2})\b(?!/)", lambda m: f"ngày {number_vi(m.group(1))} tháng {number_vi(m.group(2))}"
                  if 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12 else m.group(0), text)
    text = re.sub(r"\b([01]?\d|2[0-3])[:h]([0-5]\d)\b", lambda m: f"{number_vi(m.group(1))} giờ" +
                  (f" {number_vi(m.group(2))} phút" if int(m.group(2)) else ""), text)
    number = r"(\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)"
    text = re.sub(number + r"\s*%", lambda m: f"{_num(m.group(1))} phần trăm", text)
    text = re.sub(number + r"\s*(?:đ|đồng|vnđ|vnd)\b", lambda m: f"{_num(m.group(1))} đồng", text, flags=re.IGNORECASE)
    text = re.sub(r"\$\s*" + number, lambda m: f"{_num(m.group(1))} đô la", text)
    text = re.sub(number + r"\s*°\s*C\b", lambda m: f"{_num(m.group(1))} độ C", text)
    text = re.sub(number + r"\s*(km|kg|cm|mm|ml|ha|kw|gb|mb|m|g|l|h)\b",
                  lambda m: f"{_num(m.group(1))} {UNITS[m.group(2).lower()]}", text, flags=re.IGNORECASE)
    text = re.sub(number, lambda m: _num(m.group(1)), text)
    text = re.sub(r"\b([Nn]gày)\s+ngày\b", r"\1", text)
    return re.sub(r"[ \t]{2,}", " ", text)


class EngineWorker:
    """Một tiến trình worker.py (một bản mô hình F5-TTS trong VRAM)."""

    def __init__(self, studio, index):
        self.studio, self.index = studio, index
        self.proc = None
        self._log = None
        self.info = {"ready": False, "device": "", "error": ""}
        self.responses = {}
        self.cond = threading.Condition()
        self.lock = threading.Lock()
        self.busy = False

    def alive(self):
        return bool(self.proc and self.proc.poll() is None)

    def start(self):
        with self.lock:  # trang AI Voice nạp sẵn + hàng đợi có thể gọi cùng lúc
            self._start()

    def _close_log(self):
        handle, self._log = self._log, None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def _start(self):
        studio = self.studio
        if self.alive() and self.info.get("ready"):
            return
        if not studio.installed():
            raise VoiceError("Chưa cài AI Engine. Bấm “Cài AI Engine” trước.")
        config = studio.config()
        if config["mode"] == "commercial" and not config["ckpt"]:
            raise VoiceError("Chế độ thương mại chưa có checkpoint riêng.")
        script = studio.engine_dir / "worker.py"
        script.write_text(WORKER_SCRIPT, encoding="utf-8")
        args = [str(studio.venv_python), str(script), "--model", config["model"]]
        for key in ("ckpt", "vocab", "device"):
            if config[key]:
                args += [f"--{key}", config[key]]
        self._close_log()
        log = open(studio.engine_dir / "worker.log", "a", encoding="utf-8", errors="replace")
        self._log = log
        try:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} luồng {self.index + 1}: đang nạp mô hình {config['model']} "
                      f"{config['ckpt']}\n")
            log.flush()
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            # F5-TTS (pydub) và bộ nhận dạng lời mẫu (transformers) gọi chương trình tên "ffmpeg": đưa bản ffmpeg có sẵn của tool
            # vào thư mục bin riêng với đúng tên đó rồi đặt lên đầu PATH của engine.
            ffmpeg_bin = studio.ensure_ffmpeg()
            if ffmpeg_bin:
                env["PATH"] = str(ffmpeg_bin.parent) + os.pathsep + env.get("PATH", "")
                env["FFMPEG_BINARY"] = env["IMAGEIO_FFMPEG_EXE"] = str(ffmpeg_bin)
                args += ["--ffmpeg", str(ffmpeg_bin)]
            self.proc = studio.popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
                                     errors="replace", cwd=str(studio.engine_dir), env=env, creationflags=FLAGS)
        except Exception:
            self._close_log()
            raise
        self.info = {"ready": False, "device": "", "error": "", "loading": True}
        proc = self.proc  # giữ riêng: người dùng có thể bấm khởi động lại engine (self.proc = None) khi đang nạp
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        deadline = time.time() + 1800  # lần đầu tải checkpoint (~1,3 GB) có thể lâu
        with self.cond:
            while not self.info.get("ready") and not self.info.get("error") and proc.poll() is None:
                self.cond.wait(timeout=2)
                if time.time() > deadline:
                    break
        if not self.info.get("ready"):
            error = self.info.get("error") or "AI Engine không khởi động được (xem nhật ký engine)."
            self.stop()
            raise VoiceError(error)

    def _read(self, proc):
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            with self.cond:
                if "ready" in msg:
                    self.info.update(ready=bool(msg["ready"]), device=msg.get("device", ""), error=msg.get("error", ""),
                                     loading=False)
                elif msg.get("id"):
                    self.responses[msg["id"]] = msg
                self.cond.notify_all()
        with self.cond:
            self.info.update(ready=False, loading=False)
            self.cond.notify_all()

    def stop(self):
        proc, self.proc = self.proc, None
        if proc:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                try:
                    proc.wait(5)
                except (OSError, subprocess.SubprocessError):
                    proc.kill()
                    try:
                        proc.wait(2)
                    except (OSError, subprocess.SubprocessError):
                        pass
            try:
                if proc.stdout and not proc.stdout.closed:
                    proc.stdout.close()
            except OSError:
                pass
        self._close_log()
        self.info = {"ready": False, "device": "", "error": ""}

    def request(self, payload, timeout, slow):
        self.start()
        request_id = uuid.uuid4().hex
        payload = dict(payload, id=request_id)
        try:
            if not self.proc or not self.proc.stdin or self.proc.stdin.closed:
                raise BrokenPipeError("worker stdin closed")
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as error:
            self.stop()
            raise VoiceError(f"Mất kết nối AI Engine ({type(error).__name__}).") from error
        deadline = time.time() + timeout
        with self.cond:
            while request_id not in self.responses:
                if not self.alive():
                    raise VoiceError("AI Engine dừng đột ngột (xem nhật ký engine).")
                if time.time() > deadline:
                    self.stop()
                    raise VoiceError(slow)
                self.cond.wait(timeout=2)
            return self.responses.pop(request_id)


class VoiceStudio:
    def __init__(self, data_dir, runner=subprocess.run, popen=subprocess.Popen, autostart=True):
        self.root = Path(data_dir) / "voice"
        self.engine_dir = self.root / "engine"
        self.profiles_dir = self.root / "profiles"
        self.jobs_dir = self.root / "jobs"
        for folder in (self.engine_dir, self.profiles_dir, self.jobs_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.run_cmd, self.popen = runner, popen
        self.lock = threading.RLock()
        self.install_state = {"running": False, "phase": "", "error": ""}
        self.slots = [EngineWorker(self, index) for index in range(MAX_PARALLEL)]
        self.slot_cond = threading.Condition()
        self.merge_lock = threading.Lock()
        self.oom_limit = 0  # 0 = chưa gặp lỗi hết VRAM; >0 = số luồng tối đa card chịu được
        self.wake = threading.Event()
        self.current = None
        self.active = set()  # tác vụ đang chạy (nhiều tác vụ chạy cùng lúc khi có nhiều luồng)
        for job in self.jobs():  # app tắt giữa chừng: chạy tiếp
            if job["status"] == "running":
                self.update_job(job["id"], status="waiting", note="Tiếp tục sau khi mở lại app")
        if autostart:
            threading.Thread(target=self.loop, daemon=True).start()

    # ---------- cấu hình engine ----------
    @property
    def config_file(self):
        return self.engine_dir / "config.json"

    def config(self):
        try:
            data = json.loads(self.config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {"model": str(data.get("model") or "F5TTS_v1_Base")[:60], "ckpt": str(data.get("ckpt") or "")[:500],
                "vocab": str(data.get("vocab") or "")[:500], "device": str(data.get("device") or "")[:20],
                "mode": "commercial" if data.get("mode") == "commercial" else "development",
                "nfe": int(data.get("nfe") or 32),
                "parallel": max(0, min(MAX_PARALLEL, int(data.get("parallel") or 0)))}

    # ---------- mẫu cài đặt (preset) ----------
    @property
    def presets_file(self):
        return self.root / "presets.json"

    def presets(self):
        try:
            saved = json.loads(self.presets_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = None
        if not isinstance(saved, list):
            saved = [dict(p) for p in BUILTIN_PRESETS]
        return saved

    def save_preset(self, data):
        name = re.sub(r"\s+", " ", str(data.get("name") or "")).strip()[:50]
        if not name:
            raise VoiceError("Đặt tên cho mẫu cài đặt.")
        item = {"id": str(data.get("id") or "") or uuid.uuid4().hex[:8], "name": name,
                "voice": str(data.get("voice") or "")[:12],
                "speed": max(.6, min(1.6, float(data.get("speed") or 1))),
                "gap": max(0.0, min(3.0, float(data.get("gap") if data.get("gap") is not None else SILENCE))),
                "nfe": max(8, min(64, int(data.get("nfe") or 32))),
                "format": "wav" if data.get("format") == "wav" else "mp3",
                "split": "line" if data.get("split") == "line" else "sentence",
                "music_id": str(data.get("music_id") or "")[:40],
                "music_volume": max(0.0, min(1.0, float(data.get("music_volume") if data.get("music_volume") is not None else .12))),
                "normalize": data.get("normalize") is not False}
        if not re.fullmatch(r"[a-z0-9-]{1,40}", item["id"]):
            raise VoiceError("Mẫu không hợp lệ.")
        items = [p for p in self.presets() if p.get("id") != item["id"]]
        items.append(item)
        self.presets_file.parent.mkdir(parents=True, exist_ok=True)
        self.presets_file.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        return items

    def delete_preset(self, preset_id):
        items = [p for p in self.presets() if p.get("id") != preset_id]
        self.presets_file.parent.mkdir(parents=True, exist_ok=True)
        self.presets_file.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        return items

    def save_config(self, data):
        config = self.config()
        for key in ("model", "ckpt", "vocab", "device"):
            if key in data:
                config[key] = str(data.get(key) or "").strip().strip('"')[:500]
        if data.get("mode") in ("development", "commercial"):
            config["mode"] = data["mode"]
        if "nfe" in data:
            config["nfe"] = max(8, min(64, int(data.get("nfe") or 32)))
        if "parallel" in data:
            config["parallel"] = max(0, min(MAX_PARALLEL, int(data.get("parallel") or 0)))
            self.oom_limit = 0
        for key in ("ckpt", "vocab"):
            if config[key] and not Path(config[key]).is_file():
                raise VoiceError(f"Không thấy file {'checkpoint' if key == 'ckpt' else 'vocab'}: {config[key]}")
        if config["mode"] == "commercial" and not config["ckpt"]:
            raise VoiceError("Chế độ thương mại cần chỉ định checkpoint riêng đã có quyền thương mại "
                             "(checkpoint chính thức F5TTS_v1_Base là CC BY-NC, không dùng thương mại).")
        self.config_file.write_text(json.dumps(config, ensure_ascii=False, indent=1), encoding="utf-8")
        self.stop_worker()  # lần tạo tới nạp lại mô hình theo cấu hình mới
        return config

    # ---------- cài engine ----------
    @property
    def venv_python(self):
        sub = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")
        return self.engine_dir / "venv" / sub[0] / sub[1]

    def installed(self):
        return self.venv_python.is_file() and (self.engine_dir / "installed.json").is_file()

    def find_python(self):
        """Python 3.10–3.12 của hệ thống để tạo venv (PyTorch chưa hỗ trợ mọi bản mới nhất)."""
        if os.name == "nt":
            candidates = [["py", "-3.11"], ["py", "-3.10"], ["py", "-3.12"], ["python"]]
        else:
            candidates = [["python3.11"], ["python3.10"], ["python3.12"], ["python3"]]
        for cmd in candidates:
            if not shutil.which(cmd[0]):
                continue
            try:
                out = self.run_cmd(cmd + ["-c", "import sys;print('%d.%d' % sys.version_info[:2])"], capture_output=True,
                                   text=True, timeout=20, creationflags=FLAGS)
            except (OSError, subprocess.SubprocessError):
                continue
            version = (out.stdout or "").strip()
            if out.returncode == 0 and re.fullmatch(r"3\.(1[0-2])", version):
                return cmd, version
        return None, ""

    def gpu(self):
        cached = getattr(self, "_gpu_cache", None)
        if cached and time.time() - cached[0] < 120:
            return cached[1]
        value = self._gpu()
        self._gpu_cache = (time.time(), value)
        return value

    def _gpu(self):
        if not shutil.which("nvidia-smi"):
            return ""
        try:
            out = self.run_cmd(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True,
                               text=True, timeout=15, creationflags=FLAGS)
            return (out.stdout or "").strip().splitlines()[0][:120] if out.returncode == 0 and out.stdout.strip() else ""
        except (OSError, subprocess.SubprocessError, IndexError):
            return ""

    def install(self):
        with self.lock:
            if self.install_state["running"]:
                raise VoiceError("Đang cài AI Engine.")
            python, version = self.find_python()
            if not python:
                raise VoiceError("Chưa có Python 3.10–3.12 trên máy. Cài Python 3.11 từ python.org (tick “Add python.exe to "
                                 "PATH”) rồi bấm cài lại.")
            self.install_state = {"running": True, "phase": "Chuẩn bị", "error": ""}
        threading.Thread(target=self._install, args=(python, version), daemon=True).start()
        return self.status()

    def _install(self, python, version):
        log_path = self.engine_dir / "install.log"
        gpu = self.gpu()
        venv = self.engine_dir / "venv"
        steps = []
        if not self.venv_python.is_file():
            steps.append(("Tạo môi trường Python riêng", python + ["-m", "venv", str(venv)]))
        pip = [str(self.venv_python), "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir"]  # không giữ bản sao ~2,5 GB trong pip cache
        steps.append(("Cập nhật pip", pip + ["--upgrade", "pip", "setuptools", "wheel"]))
        if gpu:
            steps.append(("Cài PyTorch (CUDA, ~2,5 GB)", pip + ["torch", "torchaudio", "--index-url", "https://download.pytorch.org/whl/cu124"]))
        else:
            steps.append(("Cài PyTorch (CPU — máy không có card NVIDIA, sẽ chậm)", pip + ["torch", "torchaudio"]))
        steps.append(("Cài F5-TTS", pip + ["f5-tts"]))
        steps.append(("Kiểm tra", [str(self.venv_python), "-c", "import torch, f5_tts; print('torch', torch.__version__, "
                                                                 "'cuda', torch.cuda.is_available())"]))
        try:
            with open(log_path, "w", encoding="utf-8", errors="replace") as log:
                log.write(f"Python hệ thống {version} · GPU: {gpu or 'không có'}\n")
                for label, cmd in steps:
                    self.install_state["phase"] = label
                    log.write(f"\n=== {label}\n$ {' '.join(cmd)}\n")
                    log.flush()
                    proc = self.popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(self.engine_dir), creationflags=FLAGS)
                    if proc.wait() != 0:
                        raise VoiceError(f"Bước “{label}” lỗi (mã {proc.returncode}). Xem nhật ký cài đặt.")
            (self.engine_dir / "installed.json").write_text(json.dumps({"at": time.time(), "gpu": gpu, "python": version}),
                                                           encoding="utf-8")
            self.install_state = {"running": False, "phase": "Đã cài xong", "error": ""}
        except (OSError, VoiceError) as error:
            self.install_state = {"running": False, "phase": "Lỗi", "error": str(error)[:400]}

    def status(self):
        def tail(path, size=5000):
            try:
                return Path(path).read_text(encoding="utf-8", errors="replace")[-size:]
            except OSError:
                return ""
        python, version = (None, "") if self.install_state["running"] else self.find_python()
        return {"installed": self.installed(), "install": dict(self.install_state), "python": version, "gpu": self.gpu(),
                "config": self.config(), "worker": dict(self.worker_info, running=self.worker_alive()),
                "parallel": self.parallel(), "vram": round(self.gpu_memory(), 1),
                "workers": sum(1 for slot in self.slots if slot.alive() and slot.info.get("ready")),
                "install_log": tail(self.engine_dir / "install.log"), "worker_log": tail(self.engine_dir / "worker.log", 3000)}

    # ---------- worker (nhiều worker chạy song song trên GPU) ----------
    def gpu_memory(self):
        """VRAM (GB) của card NVIDIA lớn nhất; 0 nếu không có / không đọc được."""
        match = re.search(r"(\d+)\s*MiB", self.gpu())
        return int(match.group(1)) / 1024 if match else 0.0

    def parallel(self):
        """Số worker đọc cùng lúc. Mỗi worker nạp một bản mô hình (~1,5 GB VRAM ở FP16): card 4 GB → 2, 6 GB → 3,
        8 GB trở lên → 4. Chạy CPU thì 1 (PyTorch đã dùng hết các nhân CPU cho một worker)."""
        wanted = self.config()["parallel"]
        if self.config()["device"].lower().startswith("cpu"):
            return 1
        vram = self.gpu_memory()
        auto = max(1, min(MAX_PARALLEL, int((vram - 0.9) // 1.5))) if vram else 1
        limit = auto if not wanted else min(wanted, MAX_PARALLEL)
        return max(1, min(limit, self.oom_limit or MAX_PARALLEL))

    @property
    def worker(self):
        return self.slots[0].proc

    @property
    def worker_info(self):
        return self.slots[0].info

    def worker_alive(self):
        return self.slots[0].alive()

    def start_worker(self):
        self.slots[0].start()

    def warm(self):
        """Nạp mô hình sẵn ở nền (khi mở trang AI Voice) để lúc bấm Tạo đọc được ngay."""
        slot = self.slots[0]
        if not self.installed() or self.install_state.get("running") or (slot.alive() and slot.info.get("ready")):
            return False
        if slot.lock.locked():
            return False

        def run():  # nạp lần lượt từng luồng (nạp cùng lúc dễ tràn VRAM)
            for extra in self.slots[:self.parallel()]:
                try:
                    extra.start()
                except VoiceError:
                    break
        threading.Thread(target=run, daemon=True).start()
        return True

    def ensure_ffmpeg(self):
        """Bản sao ffmpeg của tool mang đúng tên ffmpeg(.exe) trong engine/bin. None nếu tool không có ffmpeg."""
        try:
            source = Path(video.ffmpeg())
        except Exception:
            return None
        target = self.engine_dir / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        try:
            if not target.is_file() or target.stat().st_size != source.stat().st_size:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                if os.name != "nt":
                    target.chmod(0o755)
        except OSError:
            return None
        return target

    def stop_worker(self):
        for slot in self.slots:
            slot.stop()

    def stop(self):
        self.stop_worker()

    def acquire(self, timeout):
        """Lấy một worker rảnh trong số `parallel()` worker (worker chưa nạp thì nạp khi dùng tới)."""
        deadline = time.time() + timeout
        with self.slot_cond:
            while True:
                limit = self.parallel()
                for slot in self.slots[:limit]:
                    if not slot.busy:
                        slot.busy = True
                        return slot
                if time.time() > deadline:
                    raise VoiceError("Các luồng AI Engine đều bận quá lâu.")
                self.slot_cond.wait(timeout=1)

    def release(self, slot):
        with self.slot_cond:
            slot.busy = False
            self.slot_cond.notify_all()

    def request(self, payload, timeout=900, slow="Đọc một đoạn quá lâu, đã dừng."):
        for _ in range(MAX_PARALLEL):
            slot = self.acquire(timeout)
            try:
                return slot.request(payload, timeout, slow)
            except VoiceError as error:
                # Card hết VRAM khi nạp thêm bản mô hình / đọc song song: bớt một luồng rồi đọc lại bằng luồng còn lại.
                current = self.parallel()
                if "out of memory" not in str(error).lower() or current == 1:
                    raise
                with self.slot_cond:
                    self.oom_limit = max(1, min(slot.index or current - 1, current - 1))
                for extra in self.slots[self.oom_limit:]:
                    if extra is not slot and not extra.busy:
                        extra.stop()
                if slot.index >= self.oom_limit:
                    slot.stop()
            finally:
                self.release(slot)
        raise VoiceError("Card màn hình không đủ bộ nhớ để đọc.")

    def prepare_ref(self, ref_audio, ref_text=""):
        """Lời mẫu (do Whisper nghe ra nếu trống) — gọi một lần rồi lưu vào hồ sơ giọng."""
        msg = self.request({"op": "prepare", "ref_audio": str(ref_audio), "ref_text": ref_text or ""}, timeout=600,
                           slow="Nhận dạng lời mẫu quá lâu.")
        if not msg.get("ok"):
            raise VoiceError(msg.get("error") or "Không nhận dạng được lời mẫu.")
        return re.sub(r"\s+", " ", str(msg.get("ref_text") or "")).strip()[:1000]

    def ensure_ref_text(self, profile):
        """Hồ sơ chưa có lời mẫu: nhận dạng một lần và lưu, để mỗi đoạn sau không phải chạy Whisper lại."""
        if (profile.get("ref_text") or "").strip():
            return profile["ref_text"]
        folder = self.profiles_dir / profile["id"]
        try:
            text = self.prepare_ref(folder / "ref.wav")
        except (VoiceError, OSError):
            return ""  # để F5-TTS tự nhận dạng như cũ
        if text:
            profile = dict(profile, ref_text=text, ref_text_auto=True)
            (folder / "profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
        return text

    def synth(self, ref_audio, ref_text, text, out, speed=1.0, timeout=900, nfe=None, seed=None):
        out_path = Path(out)
        stage_path = out_path.with_name(f".{out_path.stem}.{uuid.uuid4().hex[:6]}.wav")
        try:
            msg = self.request({"ref_audio": str(ref_audio), "ref_text": ref_text, "text": text, "out": str(stage_path),
                                "speed": speed, "nfe": int(nfe or self.config()["nfe"]), "seed": seed}, timeout)
            if not msg.get("ok") or not _valid_audio_file(stage_path):
                raise VoiceError(msg.get("error") or "Không tạo được âm thanh hợp lệ cho đoạn này.")
            os.replace(stage_path, out_path)
        finally:
            stage_path.unlink(missing_ok=True)

    # ---------- hồ sơ giọng ----------
    def profiles(self):
        out = []
        for file in sorted(self.profiles_dir.glob("*/profile.json")):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                out.append(data)
            except (OSError, ValueError):
                continue
        return sorted(out, key=lambda p: -p.get("created", 0))

    def profile(self, profile_id):
        if not re.fullmatch(r"[a-f0-9]{12}", str(profile_id or "")):
            raise VoiceError("Giọng không hợp lệ.")
        file = self.profiles_dir / profile_id / "profile.json"
        if not file.is_file():
            raise VoiceError("Không tìm thấy giọng.")
        return json.loads(file.read_text(encoding="utf-8"))

    def add_profile(self, raw, filename, name, ref_text, consent, clean=True):
        if not consent:
            raise VoiceError("Cần xác nhận bạn có quyền dùng giọng mẫu này (giọng của chính bạn hoặc đã được đồng ý).")
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:60]
        if not name:
            raise VoiceError("Đặt tên cho giọng.")
        suffix = Path(str(filename or "")).suffix.lower()
        if suffix not in AUDIO_TYPES:
            raise VoiceError("File giọng mẫu phải là " + ", ".join(AUDIO_TYPES) + ".")
        if not raw or len(raw) > 60 * 1024 * 1024:
            raise VoiceError("File giọng mẫu trống hoặc lớn hơn 60 MB.")
        profile_id = uuid.uuid4().hex[:12]
        folder = self.profiles_dir / profile_id
        folder.mkdir(parents=True)
        source = folder / f"source{suffix}"
        source.write_bytes(raw)
        ref = folder / "ref.wav"
        full = folder / "full.wav"
        # 1. đưa về 24 kHz mono (tối đa 10 phút), lọc ồn nếu bật
        denoise = bool(clean) and has_background_noise(source)  # mẫu thu sạch thì KHÔNG lọc ồn (giữ độ sáng của giọng)
        chain = [CLEAN_FILTER, *([DENOISE_FILTER] if denoise else [])] if clean else []
        result = video.run([video.ffmpeg(), "-v", "error", "-y", "-i", str(source), "-t", "600", "-ac", "1", "-ar",
                            str(SAMPLE_RATE), *(["-af", ",".join(chain)] if chain else []), "-c:a", "pcm_s16le", str(full)], 600)
        if result.returncode != 0 or not full.is_file():
            shutil.rmtree(folder, ignore_errors=True)
            raise VoiceError("Không đọc được file âm thanh này. Thử file WAV/MP3 khác.")
        # 2. chọn đoạn 8–12 giây rõ nhất (bắt đầu / kết thúc ở chỗ lặng)
        spans, total = speech_spans(full)
        start, end = pick_reference(spans, total) if clean else (0.0, min(total, MAX_REF_SECONDS))
        ref_text = re.sub(r"\s+", " ", str(ref_text or "")).strip()[:1000]
        cut_inside = clean and (start > 0.5 or end < total - 0.5) and total > REF_MAX
        if cut_inside:
            ref_text = ""  # lời mẫu người dùng gõ là của cả file, không khớp đoạn đã chọn → để tool tự nhận dạng
        # 3. cắt + chuẩn âm lượng giọng mẫu. Chuẩn 2 lượt kiểu tuyến tính (chỉ nhân một hệ số): loudnorm 1 lượt mặc định chỉnh
        # động, làm phẳng nhịp lên xuống của giọng mẫu — mà F5-TTS lại bắt chước đúng nhịp lên xuống đó.
        cut = folder / "cut.wav"
        result = video.run([video.ffmpeg(), "-v", "error", "-y", "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(full),
                            "-af", "afade=t=in:d=0.03", "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(cut)], 300)
        full.unlink(missing_ok=True)
        if result.returncode == 0 and cut.is_file():
            result = video.run([video.ffmpeg(), "-v", "error", "-y", "-i", str(cut), "-af", loudness_filter(cut, -18.0),
                                "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(ref)], 300)
        cut.unlink(missing_ok=True)
        if result.returncode != 0 or not ref.is_file():
            shutil.rmtree(folder, ignore_errors=True)
            raise VoiceError("Không cắt được đoạn giọng mẫu. Thử file WAV/MP3 khác.")
        seconds = audio_seconds(ref)
        if seconds < 2:
            shutil.rmtree(folder, ignore_errors=True)
            raise VoiceError("Không tìm thấy đoạn giọng nói đủ rõ (cần ít nhất vài giây có tiếng nói).")
        data = {"id": profile_id, "name": name, "ref_text": ref_text, "seconds": seconds, "consent": True,
                "created": time.time(), "cleaned": bool(clean), "denoised": denoise, "source_seconds": round(total, 1),
                "segment": [round(start, 2), round(end, 2)]}
        (folder / "profile.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return data

    def delete_profile(self, profile_id):
        self.profile(profile_id)
        shutil.rmtree(self.profiles_dir / profile_id, ignore_errors=True)

    # ---------- tác vụ ----------
    def job_file(self, job_id):
        if not re.fullmatch(r"[a-f0-9]{12}", str(job_id or "")):
            raise VoiceError("Tác vụ không hợp lệ.")
        return self.jobs_dir / job_id / "job.json"

    def load_job(self, job_id):
        try:
            return json.loads(self.job_file(job_id).read_text(encoding="utf-8"))
        except OSError:
            raise VoiceError("Không tìm thấy tác vụ.") from None

    def save_job(self, job):
        file = self.job_file(job["id"])
        temp = file.with_suffix(".tmp")
        temp.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, file)

    def update_job(self, job_id, **fields):
        with self.lock:
            job = self.load_job(job_id)
            job.update(fields, updated=time.time())
            self.save_job(job)
            return job

    retry_delays = RETRY_DELAYS

    def _voice_log(self, message):
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            with (self.root / "voice.log").open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {message}\n")
        except OSError:
            pass

    def public(self, job):
        done = sum(1 for c in job["chunks"] if c.get("done"))
        full_text = str(job.get("raw_text") if job.get("raw_text") is not None else " ".join(c["text"] for c in job["chunks"]))
        return {k: job.get(k) for k in ("id", "title", "profile", "profile_name", "status", "note", "error", "format", "speed",
                                         "created", "updated", "output", "seconds", "split", "gap", "nfe", "group", "group_title",
                                         "index", "seed")} | {"text": full_text[:400], "full_text": full_text} | {
            "total": len(job["chunks"]), "done": done, "chars": sum(len(c["text"]) for c in job["chunks"])}

    def jobs(self):
        out = []
        for file in self.jobs_dir.glob("*/job.json"):
            try:
                out.append(json.loads(file.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return sorted(out, key=lambda j: -j.get("created", 0))

    def create_job(self, profile_id, text, title="", fmt="mp3", speed=1.0, split="sentence", gap=SILENCE, nfe=None, extra=None):
        profile = self.profile(profile_id)
        text = str(text or "")
        if len(text) > MAX_TEXT:
            raise VoiceError(f"Văn bản dài quá {MAX_TEXT:,} ký tự.".replace(",", "."))
        chunks = build_chunks(text, "line" if split == "line" else "sentence")
        if not chunks:
            raise VoiceError("Nhập văn bản cần đọc.")
        speed = max(.6, min(1.6, float(speed or 1.0)))
        job_id = uuid.uuid4().hex[:12]
        (self.jobs_dir / job_id).mkdir(parents=True)
        job = {"id": job_id, "title": re.sub(r"\s+", " ", str(title or "")).strip()[:80] or chunks[0]["text"][:40],
               "profile": profile_id, "profile_name": profile["name"], "format": "wav" if fmt == "wav" else "mp3",
               "speed": speed, "split": "line" if split == "line" else "sentence",
               "gap": max(0.0, min(3.0, float(gap if gap is not None else SILENCE))),
               "nfe": max(8, min(64, int(nfe or self.config()["nfe"]))),
               # seed cố định cả tác vụ: mọi đoạn cùng một "lần gieo" nên giọng nhất quán; "Tạo lại" bản mới thì đổi seed
               "seed": random.randint(1, 2 ** 31 - 1),
               "raw_text": text,
               "status": "waiting", "note": "", "error": "", "output": "", "seconds": 0,
               "created": time.time(), "updated": time.time(), "chunks": chunks, **(extra or {})}
        self.save_job(job)
        self.wake.set()
        return self.public(job)

    def create_batch(self, profile_id, text, title="", fmt="mp3", speed=1.0, gap=SILENCE, nfe=None, group=None, start=False,
                     extra=None):
        """Mỗi dòng một file âm thanh riêng, gom thành một dự án (group). group có sẵn = thêm dòng vào dự án đó."""
        raw_str = str(text or "")
        if len(raw_str) > MAX_TEXT * 4:
            raise VoiceError(f"Văn bản dự án dài quá giới hạn {MAX_TEXT * 4:,} ký tự.".replace(",", "."))
        lines = [line.strip() for line in raw_str.splitlines() if line.strip()]
        if not lines:
            raise VoiceError("Nhập văn bản: mỗi dòng sẽ thành một file âm thanh.")
        profile = self.profile(profile_id)
        with self.lock:
            existing = [j for j in self.jobs() if group and j.get("group") == group]
            if group and not existing:
                raise VoiceError("Không tìm thấy dự án.")
            if len(existing) + len(lines) > MAX_PROJECT_VOICES:
                room = max(0, MAX_PROJECT_VOICES - len(existing))
                raise VoiceError(f"Một dự án tối đa {MAX_PROJECT_VOICES} voice"
                                 + (f" (dự án này đã có {len(existing)}, chỉ thêm được {room} dòng nữa)" if existing else
                                    f" (văn bản có {len(lines)} dòng)")
                                 + ". Chia văn bản thành nhiều dự án.")
            group = group or uuid.uuid4().hex[:12]
            project = existing[0].get("group_title") if existing else (re.sub(r"\s+", " ", str(title or "")).strip()[:80] or "Dự án mới")
            first = max((j.get("index", 0) for j in existing), default=0)
            created = []
            for offset, line in enumerate(lines, 1):
                name = re.sub(r"\s+", " ", PAUSE.sub(" ", line)).strip()[:40] or f"Dòng {first + offset}"
                try:
                    created.append(self.create_job(profile_id, line, name, fmt, speed, "sentence", gap, nfe,
                                                   extra={"group": group, "group_title": project, "index": first + offset,
                                                          "created": time.time() + offset * 1e-3, **(extra or {}),
                                                          **({} if start else {"status": "draft"})}))
                except VoiceError as err:
                    self._voice_log(f"Lưu dòng lỗi {first + offset} khi tạo dự án {group}: {err}")
                    err_id = uuid.uuid4().hex[:12]
                    (self.jobs_dir / err_id).mkdir(parents=True, exist_ok=True)
                    err_job = {
                        "id": err_id,
                        "title": name,
                        "profile": profile_id,
                        "profile_name": profile["name"],
                        "format": "wav" if fmt == "wav" else "mp3",
                        "speed": max(.6, min(1.6, float(speed or 1.0))),
                        "split": "sentence",
                        "gap": max(0.0, min(3.0, float(gap if gap is not None else SILENCE))),
                        "nfe": max(8, min(64, int(nfe or self.config()["nfe"]))),
                        "seed": random.randint(1, 2 ** 31 - 1),
                        "raw_text": line,
                        "status": "error",
                        "note": "",
                        "error": str(err),
                        "output": "",
                        "seconds": 0,
                        "group": group,
                        "group_title": project,
                        "index": first + offset,
                        "created": time.time() + offset * 1e-3,
                        "updated": time.time(),
                        "chunks": [],
                    }
                    self.save_job(err_job)
                    created.append(self.public(err_job))
        self.wake.set()
        return {"group": group, "title": project, "jobs": created}

    def start_group(self, group, settings=None):
        """Bấm "Tạo giọng nói" trong dự án: bỏ qua dòng đã hoàn thành có tệp hợp lệ, chỉ chạy dòng sẵn sàng / lỗi."""
        settings = settings or {}
        count = 0
        for job in self.jobs():
            if job.get("group") != group:
                continue
            folder = self.jobs_dir / job["id"]
            if job["status"] == "done":
                out_name = str(job.get("output") or "")
                out_path = folder / out_name
                if out_name and _valid_audio_file(out_path):
                    continue  # đã hoàn thành và file hợp lệ -> giữ nguyên (resume)
                # File output bị mất/rỗng/hỏng: xếp chạy lại sạch sẽ
                job["status"] = "error"
            if job["status"] in ("draft", "error"):
                if not (job.get("chunks") or []):
                    continue
                fields = {"status": "waiting", "error": "", "note": ""}
                new_profile = job.get("profile")
                new_speed = job.get("speed")
                new_format = job.get("format")
                new_nfe = job.get("nfe")
                if settings.get("profile"):
                    profile = self.profile(settings["profile"])
                    new_profile = profile["id"]
                    fields.update(profile=profile["id"], profile_name=profile["name"])
                if settings.get("speed"):
                    new_speed = max(.6, min(1.6, float(settings["speed"])))
                    fields["speed"] = new_speed
                if settings.get("format") in ("mp3", "wav"):
                    new_format = settings["format"]
                    fields["format"] = new_format
                if settings.get("gap") is not None:
                    fields["gap"] = max(0.0, min(3.0, float(settings["gap"])))
                if settings.get("nfe"):
                    new_nfe = max(8, min(64, int(settings["nfe"])))
                    fields["nfe"] = new_nfe
                for key in ("music", "music_volume", "normalize"):
                    if key in settings:
                        fields[key] = settings[key]
                voice_changed = (
                    new_profile != job.get("profile")
                    or new_speed != job.get("speed")
                    or new_nfe != job.get("nfe")
                    or new_format != job.get("format")
                )
                if voice_changed:
                    chunks = [dict(c, done=False) for c in job.get("chunks") or []]
                    fields["chunks"] = chunks
                    fields["output"] = ""
                    fields["seconds"] = 0
                    for stale in folder.glob("chunk_*.wav"):
                        stale.unlink(missing_ok=True)
                self.update_job(job["id"], **fields)
                count += 1
        if not count:
            raise VoiceError("Không có dòng nào cần tạo (đã xong hết hoặc đang chạy).")
        self.wake.set()
        return count

    def edit(self, job_id, text, name=None):
        """Sửa văn bản của một dòng/tác vụ: đọc lại từ đầu."""
        job = self.load_job(job_id)
        if job["status"] == "running":
            raise VoiceError("Tác vụ đang chạy.")
        chunks = build_chunks(text, job.get("split", "sentence"))
        if not chunks:
            raise VoiceError("Văn bản trống.")
        folder = self.jobs_dir / job_id
        for file in folder.glob("*.*"):
            if file.name != "job.json":
                file.unlink(missing_ok=True)
        job.update(chunks=chunks, raw_text=str(text or ""), status="draft" if job.get("group") else "waiting",
                   error="", note="", output="", seconds=0, updated=time.time())
        if name is not None and str(name).strip():
            job["title"] = re.sub(r"\s+", " ", str(name)).strip()[:60]
        self.save_job(job)
        self.wake.set()
        return self.public(job)

    def save_group(self, group, target_root):
        """Xuất toàn bộ dự án ra thư mục `<slug>_<group>_<mã>/` gồm `001_<slug>.mp3` và `voice_manifest.json`."""
        if not re.fullmatch(r"[a-f0-9]{12}", str(group or "")):
            raise VoiceError("Dự án không hợp lệ.")
        all_jobs = sorted((j for j in self.jobs() if j.get("group") == group),
                          key=lambda j: (j.get("index", 0), j.get("created", 0), j["id"]))
        if not all_jobs:
            raise VoiceError("Không tìm thấy dự án.")
        if any(j.get("status") in ("waiting", "running") for j in all_jobs):
            raise VoiceError("Dự án vẫn còn dòng đang chờ hoặc đang chạy; đợi hoàn thành trước khi xuất.")
        root_dir = Path(target_root)
        root_dir.mkdir(parents=True, exist_ok=True)
        base_slug = voice_slug(all_jobs[0].get("group_title") or "du-an", fallback="du-an")
        stamp = time.strftime("%y%m%d-%H%M%S")
        out_dir = root_dir / f"{base_slug}_{group[:6]}_{stamp}"
        suffix = 2
        while out_dir.exists():
            out_dir = root_dir / f"{base_slug}_{group[:6]}_{stamp}_{suffix}"
            suffix += 1
        out_dir.mkdir(parents=True, exist_ok=True)

        manifest = []
        seen = set()
        for job in all_jobs:
            idx = int(job.get("index") or 0)
            raw_text = str(job.get("raw_text") if job.get("raw_text") is not None else " ".join(c["text"] for c in job.get("chunks") or []))
            status = job.get("status") or ""
            filename = None
            src_name = str(job.get("output") or "")
            src_file = self.jobs_dir / job["id"] / src_name if src_name else None
            if status == "done" and src_file is not None and _valid_audio_file(src_file):
                cand_name = line_filename(job)
                stem, ext = Path(cand_name).stem, Path(cand_name).suffix
                n = 2
                while cand_name.lower() in seen:
                    cand_name = f"{stem}_{n}{ext}"
                    n += 1
                seen.add(cand_name.lower())
                shutil.copy2(src_file, out_dir / cand_name)
                filename = cand_name
            entry = {
                "index": idx,
                "text": raw_text,
                "filename": filename,
                "duration": round(float(job.get("seconds") or 0), 2),
                "status": status if filename else ("error" if status in ("done", "error") else status),
            }
            if job.get("error"):
                entry["error"] = str(job["error"])
            manifest.append(entry)
        (out_dir / "voice_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return out_dir

    def export_group(self, group):
        """Zip mọi file đã xong của một dự án: 001_<slug>.mp3, 002_… (tránh trùng tên giữa các dự án hoặc dòng trùng tên)."""
        import zipfile
        if not re.fullmatch(r"[a-f0-9]{12}", str(group or "")):
            raise VoiceError("Dự án không hợp lệ.")
        all_jobs = sorted((j for j in self.jobs() if j.get("group") == group),
                          key=lambda j: (j.get("index", 0), j.get("created", 0), j["id"]))
        if any(j.get("status") in ("waiting", "running") for j in all_jobs):
            raise VoiceError("Dự án vẫn còn dòng đang chờ hoặc đang chạy; đợi hoàn thành trước khi xuất.")
        jobs = [j for j in all_jobs if j.get("status") == "done" and j.get("output")]
        if not jobs:
            raise VoiceError("Dự án chưa có file nào xong.")
        target = self.root / "exports"
        target.mkdir(exist_ok=True)
        title = voice_slug(jobs[0].get("group_title") or "du-an", fallback="du-an")
        path = target / f"{title}_{group[:6]}.zip"
        seen = set()
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
            for job in jobs:
                file = self.jobs_dir / job["id"] / job["output"]
                if file.is_file():
                    arcname = line_filename(job)
                    stem, ext = Path(arcname).stem, Path(arcname).suffix
                    suffix_num = 2
                    while arcname.lower() in seen:
                        arcname = f"{stem}_{suffix_num}{ext}"
                        suffix_num += 1
                    seen.add(arcname.lower())
                    z.write(file, arcname)
        return path

    def retry(self, job_id, again=False):
        """again=False: chạy tiếp từ đoạn chưa xong. again=True: tạo BẢN MỚI (seed khác, đọc lại mọi đoạn) để chọn bản giống nhất."""
        job = self.load_job(job_id)
        if job["status"] == "running":
            raise VoiceError("Tác vụ đang chạy.")
        if again:
            for chunk in job["chunks"]:
                chunk["done"] = False
            self.save_job(dict(job, chunks=job["chunks"], seed=random.randint(1, 2 ** 31 - 1)))
            job = self.update_job(job_id, status="waiting", error="", note="Tạo bản mới (giọng khác một chút)")
        else:
            job = self.update_job(job_id, status="waiting", error="", note="Chạy tiếp từ đoạn chưa xong")
        self.wake.set()
        return self.public(job)

    def cancel(self, job_id):
        job = self.load_job(job_id)
        if job["status"] in ("waiting", "running"):
            job = self.update_job(job_id, status="error", error="Đã dừng theo yêu cầu.", note="")
        return self.public(job)

    def delete_group(self, group):
        """Xóa cả một dự án (mọi dòng + file âm thanh). Dự án đang có dòng chạy thì phải dừng trước."""
        if not re.fullmatch(r"[a-f0-9]{12}", str(group or "")):
            raise VoiceError("Dự án không hợp lệ.")
        jobs = [j for j in self.jobs() if j.get("group") == group]
        if not jobs:
            raise VoiceError("Không tìm thấy dự án.")
        if any(j["status"] == "running" for j in jobs):
            raise VoiceError("Dự án đang tạo giọng. Dừng các dòng đang chạy rồi xóa.")
        for job in jobs:
            shutil.rmtree(self.jobs_dir / job["id"], ignore_errors=True)
        title = re.sub(r"[^\w\- ]+", "", jobs[0].get("group_title") or "", flags=re.UNICODE).strip()[:50]
        if title:
            (self.root / "exports" / f"{title}_{group[:6]}.zip").unlink(missing_ok=True)
            (self.root / "exports" / f"{title}.zip").unlink(missing_ok=True)
        slug = voice_slug(jobs[0].get("group_title") or "du-an", fallback="du-an")  # tên export_group đang dùng
        (self.root / "exports" / f"{slug}_{group[:6]}.zip").unlink(missing_ok=True)
        return len(jobs)

    def delete_old(self, days=7):
        """Dọn dự án cũ: xóa mọi dự án đã xong hết (không còn dòng chờ / đang chạy) và lần cập nhật cuối quá `days` ngày.
        Trả về (số dự án, số voice) đã xóa."""
        days = max(0, min(3650, int(days)))
        cutoff = time.time() - days * 86400
        groups = {}
        for job in self.jobs():
            if job.get("group"):
                groups.setdefault(job["group"], []).append(job)
        projects = voices = 0
        for group, jobs in groups.items():
            if any(j["status"] in ("waiting", "running", "draft") for j in jobs):
                continue
            if max(j.get("updated", j.get("created", 0)) for j in jobs) > cutoff:
                continue
            voices += self.delete_group(group)
            projects += 1
        return projects, voices

    def delete_job(self, job_id):
        job = self.load_job(job_id)
        if job["status"] == "running":
            raise VoiceError("Tác vụ đang chạy; dừng trước khi xóa.")
        shutil.rmtree(self.jobs_dir / job_id, ignore_errors=True)

    def output_file(self, job_id):
        job = self.load_job(job_id)
        path = self.jobs_dir / job_id / str(job.get("output") or "")
        if not job.get("output") or not path.is_file():
            raise VoiceError("Chưa có file âm thanh.")
        return path

    # ---------- vòng chạy tác vụ ----------
    def loop(self):
        """Chạy cùng lúc tối đa `parallel()` tác vụ (mỗi đoạn văn bản giao cho một luồng AI Engine rảnh)."""
        while True:
            self.wake.wait(5)
            self.wake.clear()
            if not self.installed():
                continue
            with self.lock:
                waiting = sorted((j for j in self.jobs() if j["status"] == "waiting" and j["id"] not in self.active),
                                 key=lambda j: j["created"])
                room = self.parallel() - len(self.active)
                picked = waiting[:max(0, room)]
                self.active.update(j["id"] for j in picked)
            for job in picked:
                threading.Thread(target=self.run_job, args=(job["id"],), daemon=True).start()

    def run_job(self, job_id):
        try:
            self.process(job_id)
        except Exception as error:  # không để vòng chạy chết
            try:
                self.update_job(job_id, status="error", error=str(error)[:400], note="")
            except VoiceError:
                pass
        finally:
            with self.lock:
                self.active.discard(job_id)
            self.wake.set()

    def process(self, job_id):
        job = self.update_job(job_id, status="running", error="", note="Đang nạp AI Engine…")
        profile = self.profile(job["profile"])
        ref = self.profiles_dir / profile["id"] / "ref.wav"
        folder = self.jobs_dir / job_id
        self.current = job_id
        retries = LINE_RETRIES if job.get("group") else 0
        delays = tuple(self.retry_delays) or (0,)
        try:
            if not (profile.get("ref_text") or "").strip():
                self.update_job(job_id, note="Đang nhận dạng lời mẫu (chỉ lần đầu)…")
                profile = dict(profile, ref_text=self.ensure_ref_text(profile))

            last_error = None
            for attempt in range(retries + 1):
                if attempt:
                    wait_s = delays[min(attempt - 1, len(delays) - 1)]
                    self._voice_log(f"Thử lại dòng {job_id} lần {attempt}/{retries} sau {wait_s}s ({last_error})")
                    self.update_job(job_id, note=f"Lỗi tạm thời — thử lại lần {attempt}/{retries}…")
                    if wait_s > 0:
                        time.sleep(wait_s)
                    if self.load_job(job_id)["status"] != "running":
                        return

                cur_job = self.load_job(job_id)
                todo = [
                    index for index, chunk in enumerate(cur_job["chunks"])
                    if not (
                        chunk.get("done")
                        and _valid_audio_file(folder / f"chunk_{index:04d}.wav")
                    )
                ]
                total = len(cur_job["chunks"])
                failed = []

                def read(index):
                    if failed or self.load_job(job_id)["status"] != "running":
                        return  # đoạn khác lỗi hoặc người dùng bấm dừng
                    out = folder / f"chunk_{index:04d}.wav"
                    try:
                        self.synth(ref, profile.get("ref_text", ""), cur_job["chunks"][index]["text"], out, cur_job["speed"],
                                   nfe=cur_job.get("nfe"), seed=cur_job.get("seed"))
                        if not _valid_audio_file(out):
                            raise VoiceError("File âm thanh đoạn tạo ra bị rỗng hoặc hỏng.")
                    except VoiceError as error:
                        failed.append((index, error))
                        return
                    with self.lock:
                        fresh = self.load_job(job_id)
                        if (any(fresh.get(k) != cur_job.get(k) for k in ("profile", "speed", "nfe", "seed"))
                                or [c["text"] for c in fresh["chunks"]] != [c["text"] for c in cur_job["chunks"]]):
                            return  # đã dừng rồi sửa lời / đổi giọng / tạo bản mới: âm thanh này là của bản cũ
                        fresh["chunks"][index]["done"] = True
                        done = sum(1 for c in fresh["chunks"] if c.get("done"))
                        fresh.update(updated=time.time(), note=f"Đang đọc {done}/{total} đoạn"
                                     + (f" · {workers} luồng song song" if workers > 1 else ""))
                        self.save_job(fresh)

                workers = max(1, min(self.parallel(), len(todo)))
                if todo:
                    self.update_job(job_id, note=f"Đang đọc {total - len(todo)}/{total} đoạn"
                                    + (f" · {workers} luồng song song" if workers > 1 else ""))
                if workers == 1:
                    for index in todo:
                        read(index)
                        if failed:
                            break
                else:
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        list(pool.map(read, todo))
                if failed:
                    index, error = min(failed, key=lambda item: item[0])
                    last_error = f"Đoạn {index + 1}: {error}"
                    self._voice_log(f"Lỗi job {job_id} (attempt {attempt + 1}/{retries + 1}): {last_error}")
                    if attempt < retries:
                        continue
                    self.update_job(job_id, status="error", error=last_error, note="")
                    return
                if self.load_job(job_id)["status"] != "running":
                    return
                self.update_job(job_id, note="Đang ghép và xuất file…")
                try:
                    with self.merge_lock:  # ghép bằng ffmpeg lần lượt (last_quiet dùng chung)
                        self.last_quiet = []
                        output, seconds = self.merge(job_id)
                        quiet = self.last_quiet
                except VoiceError as merge_err:
                    last_error = str(merge_err)
                    self._voice_log(f"Lỗi ghép job {job_id} (attempt {attempt + 1}/{retries + 1}): {last_error}")
                    if attempt < retries:
                        continue
                    self.update_job(job_id, status="error", error=last_error[:400], note="")
                    return
                self.update_job(job_id, status="done", output=output, seconds=seconds,
                                note=(f"Cảnh báo: đoạn {', '.join(map(str, quiet[:10]))} gần như không có tiếng — thử giọng mẫu "
                                      "rõ hơn / có lời mẫu, rồi bấm Tạo lại." if quiet else ""))
                return
        finally:
            self.current = None

    def merge(self, job_id):
        job = self.load_job(job_id)
        folder = self.jobs_dir / job_id
        cache = {}

        def _ffmpeg_run(cmd, timeout_s):
            try:
                return video.run(cmd, timeout_s)
            except (subprocess.SubprocessError, OSError) as err:
                raise VoiceError(f"FFmpeg lỗi tạm thời ({type(err).__name__}): {err}") from err

        def concat_line(path):
            escaped = Path(path).name.replace("'", "'\\''")
            return f"file '{escaped}'"

        def silence(seconds):
            key = f"{round(seconds, 2):.2f}"
            if key not in cache:
                path = folder / f"silence_{key.replace('.', '_')}.wav"
                res = _ffmpeg_run([video.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=mono",
                                   "-t", key, "-c:a", "pcm_s16le", str(path)], 60)
                if res.returncode != 0 or not _valid_audio_file(path):
                    raise VoiceError("Tạo khoảng lặng FFmpeg thất bại.")
                cache[key] = path
            return cache[key]
        lines = []
        gap = float(job.get("gap", SILENCE))
        quiet = []
        for index, chunk in enumerate(job["chunks"]):
            # Đưa mọi đoạn về cùng định dạng (PCM 16-bit, 24 kHz, mono) trước khi ghép: F5-TTS / thư viện âm thanh có thể
            # ghi WAV kiểu khác (float, header mở rộng) làm bộ ghép đọc sai sau đoạn đầu.
            source = folder / f"chunk_{index:04d}.wav"
            norm = folder / f"norm_{index:04d}.wav"
            result = _ffmpeg_run([video.ffmpeg(), "-v", "error", "-y", "-i", str(source), "-af", f"aresample={SAMPLE_RATE}",
                                  "-ac", "1", "-c:a", "pcm_s16le", str(norm)], 300)
            if result.returncode != 0 or not norm.is_file() or norm.stat().st_size < 64:
                raise VoiceError(f"Đoạn {index + 1}: file âm thanh hỏng ({(result.stderr or '').strip()[-200:]}).")
            if peak_db(norm) < -45:
                quiet.append(index + 1)
            else:  # cắt lặng đầu / cuối đoạn; hỏng hoặc cắt hết thì giữ nguyên đoạn gốc
                trimmed = folder / f"trim_{index:04d}.wav"
                cut = _ffmpeg_run([video.ffmpeg(), "-v", "error", "-y", "-i", str(norm), "-af", TRIM_FILTER, "-ar", str(SAMPLE_RATE),
                                   "-ac", "1", "-c:a", "pcm_s16le", str(trimmed)], 300)
                if cut.returncode == 0 and trimmed.is_file() and audio_seconds(trimmed) >= 0.2:
                    norm = trimmed
            lines.append(concat_line(norm))
            pause = chunk.get("pause")
            seconds = pause if pause is not None else (gap if index < len(job["chunks"]) - 1 else 0)
            if seconds > 0.01:
                lines.append(concat_line(silence(seconds)))
        listing = folder / "concat.txt"
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        safe = re.sub(r"[^\w\- ]+", "", job["title"], flags=re.UNICODE).strip()[:50] or "voice"
        name = line_filename(job) if job.get("group") else f"{safe}.{job['format']}"
        codec = ["-c:a", "libmp3lame", "-b:a", "192k"] if job["format"] == "mp3" else ["-c:a", "pcm_s16le"]
        voice_only = folder / "_voice.wav"
        result = _ffmpeg_run([video.ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-ar",
                              str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(voice_only)], 1800)
        if result.returncode != 0 or not voice_only.is_file():
            raise VoiceError("Ghép âm thanh lỗi: " + (result.stderr or "")[-300:])
        premix = voice_only
        music = job.get("music")
        if music and Path(music).is_file():  # nhạc nền: lặp cho đủ dài, nhỏ dưới giọng, tắt dần ở cuối
            length = audio_seconds(voice_only) or 1
            volume = max(0.0, min(1.0, float(job.get("music_volume", 0.12))))
            premix = folder / "_mix.wav"
            fade = max(0.0, length - 2.0)
            result = _ffmpeg_run([video.ffmpeg(), "-v", "error", "-y", "-i", str(voice_only), "-stream_loop", "-1", "-i", music,
                                  "-filter_complex", f"[1:a]aresample={SAMPLE_RATE},aformat=channel_layouts=mono,volume={volume},"
                                  f"afade=t=out:st={fade:.2f}:d=2[m];[0:a][m]amix=inputs=2:duration=first:normalize=0[a]",
                                  "-map", "[a]", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(premix)], 1800)
            if result.returncode != 0 or not premix.is_file():
                raise VoiceError("Trộn nhạc nền lỗi: " + (result.stderr or "")[-300:])
        chain = loudness_filter(premix) if job.get("normalize", True) else "anull"
        result = _ffmpeg_run([video.ffmpeg(), "-v", "error", "-y", "-i", str(premix), "-af", chain, "-ar", str(SAMPLE_RATE),
                              "-ac", "1", *codec, str(folder / name)], 1800)
        for temp in (voice_only, folder / "_mix.wav"):
            temp.unlink(missing_ok=True)
        if result.returncode != 0 or not (folder / name).is_file():
            raise VoiceError("Chuẩn hoá âm lượng lỗi: " + (result.stderr or "")[-300:])
        for file in (*folder.glob("norm_*.wav"), *folder.glob("trim_*.wav")):
            file.unlink(missing_ok=True)
        self.last_quiet = quiet
        return name, audio_seconds(folder / name)
