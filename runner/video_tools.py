"""Hậu kỳ video trên máy: đọc thông tin, phóng lên độ phân giải đích (4K…) và ghép nhiều cảnh thành một video dài.

Dùng ffmpeg đóng gói kèm app (thư viện imageio-ffmpeg; không cần cài thêm trên Windows). Phóng to dùng bộ lọc
lanczos: ảnh lớn hơn nhưng KHÔNG thêm chi tiết như AI upscale. File gốc luôn được giữ; kết quả ghi ra file tạm rồi mới
đổi tên, nên lỗi giữa chừng không để lại file hỏng.
"""
import math
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4")
RESOLUTIONS = ("720p", "1080p", "4K")
DURATIONS = (2, 3, 4, 5, 6, 8, 10)  # Muse: tối đa 10 giây mỗi cảnh; 2–3 giây cho cảnh theo từng góc quay
NORMAL_MAX_DURATION = 10
MUSE_NETWORK_DURATIONS = (2, 3, 4, 5, 6, 8, 10, 30)
MUSE_NETWORK_MAX_DURATION = 30
SHORT_SIDE = {"720p": 720, "1080p": 1080, "4K": 2160}
LABELS = {"720p": "720p (HD)", "1080p": "1080p (Full HD)", "4K": "4K (Ultra HD, 3840×2160)"}


class VideoError(RuntimeError):
    pass


def ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        found = shutil.which("ffmpeg")
        if found:
            return found
    raise VideoError("Không tìm thấy ffmpeg để xử lý video. Cài lại app (bản cài có sẵn ffmpeg).")


def target_size(aspect, resolution):
    """Kích thước đích (rộng, cao) — số chẵn — theo tỉ lệ khung và độ phân giải. 4K 16:9 = 3840×2160."""
    if resolution not in SHORT_SIDE:
        return None
    a, b = (int(x) for x in (aspect if aspect in ASPECTS else "16:9").split(":"))
    short = SHORT_SIDE[resolution]
    if a >= b:
        width, height = round(short * a / b), short
    else:
        width, height = short, round(short * b / a)
    return width - width % 2, height - height % 2


def detect_aspect(width, height):
    """Nhận diện tỉ lệ khung hình chuẩn gần nhất ('16:9', '9:16', '1:1', '4:3', '3:4') từ kích thước video gốc."""
    try:
        w, h = float(width or 0), float(height or 0)
    except (TypeError, ValueError):
        return "16:9"
    if w <= 0 or h <= 0:
        return "16:9"
    ratio = w / h
    candidates = (("16:9", 16 / 9), ("9:16", 9 / 16), ("1:1", 1.0), ("4:3", 4 / 3), ("3:4", 3 / 4))
    return min(candidates, key=lambda item: abs(ratio - item[1]))[0]


def run(args, timeout):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired:
        raise VideoError("Xử lý video quá lâu, đã dừng.") from None


def probe(path):
    """{"width", "height", "audio", "duration", ...} của một file video (đọc bằng ffmpeg -i)."""
    result = run([ffmpeg(), "-hide_banner", "-i", str(path)], 60)
    text = result.stderr
    video = re.search(r"Stream #\S+.*?Video:\s*([a-zA-Z0-9_]+).*?(\d{2,5})x(\d{2,5})", text)
    if not video:
        raise VideoError(f"Không đọc được video {Path(path).name}.")
    audio_m = re.search(r"Stream #\S+.*?Audio:\s*([a-zA-Z0-9_]+)(?:,\s*(\d+)\s*Hz)?", text)
    duration = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text)
    seconds = int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3]) if duration else 0.0
    return {
        "width": int(video[2]),
        "height": int(video[3]),
        "vcodec": (video[1] or "").lower(),
        "audio": bool(audio_m),
        "acodec": (audio_m[1] or "").lower() if audio_m else "",
        "sample_rate": int(audio_m[2]) if (audio_m and audio_m[2]) else 0,
        "duration": seconds,
    }


def size_for(aspect, resolution, info):
    """Kích thước đích cho một video: theo tỉ lệ khung đã chọn; không chọn tỉ lệ thì giữ tỉ lệ thật của video."""
    if resolution not in SHORT_SIDE:
        return None
    if aspect in ASPECTS:
        return target_size(aspect, resolution)
    short = SHORT_SIDE[resolution]
    width, height = info["width"], info["height"]
    if width >= height:
        width, height = round(width * short / height), short
    else:
        width, height = short, round(height * short / width)
    return width - width % 2, height - height % 2


def needs_upscale(info, size):
    return bool(size) and (info["width"] < size[0] or info["height"] < size[1])


def fit(size):
    width, height = size
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")


def finish(temporary, destination):
    os.replace(temporary, destination)
    return Path(destination)


CPU_VIDEO = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]


def encode(build, temporary, timeout, video_args):
    """Chạy ffmpeg với bộ mã hóa đã chọn (GPU); GPU lỗi giữa chừng thì làm lại bằng CPU. Trả về kết quả cuối."""
    result = run(build(video_args or CPU_VIDEO), timeout)
    if (result.returncode != 0 or not temporary.is_file()) and video_args and video_args != CPU_VIDEO:
        temporary.unlink(missing_ok=True)
        result = run(build(CPU_VIDEO), timeout)
    return result


def upscale(source, destination, size, timeout=3600, video_args=None):
    """Phóng video lên kích thước đích (giữ tỉ lệ, thêm viền nếu khác tỉ lệ). Không ghi đè file gốc."""
    import uuid
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise VideoError("File đích trùng file gốc.")
    temporary = destination.with_name(f"{destination.stem}.{uuid.uuid4().hex[:8]}.part.mp4")
    temporary.parent.mkdir(parents=True, exist_ok=True)
    def build(video):
        return [ffmpeg(), "-hide_banner", "-y", "-i", str(source), "-vf", fit(size), *video,
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(temporary)]
    try:
        result = encode(build, temporary, timeout, video_args)
        if result.returncode != 0 or not temporary.is_file():
            raise VideoError("ffmpeg không nâng được độ phân giải video.")
        return finish(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def stitch(sources, destination, size=None, timeout=7200, video_args=None):
    """Ghép các cảnh theo thứ tự thành một video. Khi mọi cảnh đã đồng nhất kích thước + H.264/AAC thì ghép stream-copy
    tức thì (~0.2s, không mã hóa lại); khác kích thước hoặc thiếu tiếng thì chuẩn hóa bằng filter_complex."""
    import uuid
    sources = [Path(source) for source in sources]
    if len(sources) < 2:
        raise VideoError("Cần ít nhất 2 cảnh đã xong để ghép.")
    for source in sources:
        if not source.is_file():
            raise VideoError(f"Thiếu file cảnh để ghép: {source.name}")
    infos = [probe(source) for source in sources]
    if not size:
        size = (infos[0]["width"] - infos[0]["width"] % 2, infos[0]["height"] - infos[0]["height"] % 2)
    dest_path = Path(destination)
    token = uuid.uuid4().hex[:8]
    temporary = dest_path.with_name(f"{dest_path.stem}.{token}.part.mp4")
    temporary.parent.mkdir(parents=True, exist_ok=True)

    try:
        first_sr = infos[0].get("sample_rate") or 0
        can_fast_copy = bool(first_sr) and all(
            info["audio"]
            and (info["width"], info["height"]) == size
            and info.get("vcodec") == "h264"
            and info.get("acodec") == "aac"
            and info.get("sample_rate") == first_sr
            for info in infos
        )
        if can_fast_copy:
            list_file = dest_path.with_name(f"{dest_path.stem}.{token}.concat.txt")
            try:
                lines = []
                for src in sources:
                    escaped = str(src.resolve()).replace("'", r"'\''")
                    lines.append(f"file '{escaped}'")
                list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
                fast_res = run(
                    [ffmpeg(), "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
                     "-c", "copy", "-movflags", "+faststart", str(temporary)],
                    min(timeout, 300),
                )
                if fast_res.returncode == 0 and temporary.is_file():
                    out_info = probe(temporary)
                    expected_dur = sum(info["duration"] for info in infos)
                    if out_info["audio"] and (out_info["width"], out_info["height"]) == size and abs(out_info["duration"] - expected_dur) <= 1.0:
                        return finish(temporary, dest_path)
            except Exception:
                pass
            finally:
                list_file.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)

        args = [ffmpeg(), "-hide_banner", "-y"]
        for source in sources:
            args += ["-i", str(source)]
        filters, pairs, silent = [], [], len(sources)
        for index, info in enumerate(infos):
            filters.append(f"[{index}:v]{fit(size)},fps=30,format=yuv420p[v{index}]")
            if info["audio"]:
                filters.append(f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo[a{index}]")
            else:
                args += ["-f", "lavfi", "-t", f"{max(info['duration'], 0.1):.3f}", "-i",
                         "anullsrc=channel_layout=stereo:sample_rate=48000"]
                filters.append(f"[{silent}:a]anull[a{index}]")
                silent += 1
            pairs.append(f"[v{index}][a{index}]")
        filters.append(f"{''.join(pairs)}concat=n={len(sources)}:v=1:a=1[v][a]")
        def build(video):
            return args + ["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]", *video,
                           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(temporary)]
        result = encode(build, temporary, timeout, video_args)
        if result.returncode != 0 or not temporary.is_file():
            raise VideoError("ffmpeg không ghép được các cảnh.")
        return finish(temporary, dest_path)
    finally:
        temporary.unlink(missing_ok=True)


def valid_duration(value, muse_network: bool = False) -> int | float:
    """Kiểm tra và chuẩn hóa thời lượng video (giây).

    - Rỗng / 0 -> 0 (Muse tự quyết).
    - Chế độ thường (`muse_network=False`): tối đa 10 giây (`DURATIONS` cho số nguyên, 1–10 giây cho số thực lẻ).
    - Muse Network (`muse_network=True`): cho phép `MUSE_NETWORK_DURATIONS` (2, 3, 4, 5, 6, 8, 10, 30 giây) hoặc số thực 1–10 giây / 30.0.
    """
    if isinstance(value, bool):
        raise ValueError("Thời lượng video không hợp lệ.")
    if value is None:
        return 0
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return 0
        try:
            parsed: int | float = int(raw)
        except ValueError:
            try:
                parsed = float(raw)
            except ValueError:
                raise ValueError("Thời lượng video không hợp lệ.") from None
            if not math.isfinite(parsed):
                raise ValueError("Thời lượng video không hợp lệ.")
    elif isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Thời lượng video không hợp lệ.")
        parsed = value
    else:
        raise ValueError("Thời lượng video không hợp lệ.")

    if parsed == 0:
        return 0

    if muse_network:
        if isinstance(parsed, int):
            if parsed in MUSE_NETWORK_DURATIONS:
                return parsed
            raise ValueError("Thời lượng Muse Network chỉ hỗ trợ 2–10 giây hoặc 30 giây.")
        if parsed.is_integer():
            whole = int(parsed)
            if whole in MUSE_NETWORK_DURATIONS:
                return whole
            raise ValueError("Thời lượng Muse Network chỉ hỗ trợ 2–10 giây hoặc 30 giây.")
        if 1 <= parsed <= NORMAL_MAX_DURATION:
            return parsed
        raise ValueError("Thời lượng Muse Network chỉ hỗ trợ 2–10 giây hoặc 30 giây.")

    if parsed > NORMAL_MAX_DURATION:
        raise ValueError("Chế độ thường chỉ hỗ trợ tối đa 10 giây (30 giây chỉ dùng cho Muse Network).")
    if isinstance(parsed, int):
        if parsed in DURATIONS:
            return parsed
        raise ValueError("Thời lượng mỗi cảnh phải là 2, 3, 4, 5, 6, 8 hoặc 10 giây (Muse tối đa 10 giây).")
    if 1 <= parsed <= NORMAL_MAX_DURATION:
        if parsed.is_integer():
            whole = int(parsed)
            if whole in DURATIONS:
                return whole
            raise ValueError("Thời lượng mỗi cảnh phải là 2, 3, 4, 5, 6, 8 hoặc 10 giây (Muse tối đa 10 giây).")
        return parsed
    raise ValueError("Thời lượng mỗi cảnh phải là 2, 3, 4, 5, 6, 8 hoặc 10 giây (Muse tối đa 10 giây).")


def request_spec(aspect="", duration=0, resolution="", muse_network=False):
    """Dòng thông số gửi kèm prompt cho Muse (Muse quyết định kết quả thật; tool kiểm tra lại sau khi tải)."""
    parts = []
    if aspect in ASPECTS:
        parts.append(f"tỉ lệ khung {aspect}")
    allowed_durations = MUSE_NETWORK_DURATIONS if muse_network else DURATIONS
    if not isinstance(duration, bool) and duration in allowed_durations:
        parts.append(f"thời lượng {int(duration)} giây")
    if resolution in RESOLUTIONS:
        parts.append(f"độ phân giải {LABELS[resolution]}")
    return ("Thông số video: " + ", ".join(parts) + ".") if parts else ""


POSTER_WIDTH = 640


def poster(source, cache_dir, key=None):
    """Ảnh bìa JPEG (khung hình ở giây thứ 1, rộng tối đa 640px) cho một video; lưu cache theo đường dẫn + thời điểm sửa
    nên video đổi thì ảnh bìa đổi theo. Trả về Path ảnh, hoặc None nếu không đọc được video."""
    import hashlib
    source = Path(source)
    if not source.is_file():
        return None
    stat = source.stat()
    name = hashlib.sha1(f"{key or source.resolve()}|{stat.st_mtime_ns}|{stat.st_size}".encode(), usedforsecurity=False).hexdigest()[:24]
    cache_dir = Path(cache_dir)
    target = cache_dir / f"{name}.jpg"
    if target.is_file() and target.stat().st_size > 0:
        return target
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = cache_dir / f"{name}.{os.getpid()}.{threading.get_ident()}.tmp.jpg"
    try:
        for at in ("1", "0"):  # video ngắn hơn 1 giây: lấy khung đầu
            result = run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-ss", at, "-i", str(source), "-frames:v", "1",
                          "-vf", f"scale='min({POSTER_WIDTH},iw)':-2", "-q:v", "4", str(tmp)], 60)
            if result.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                tmp.replace(target)
                return target
        return None
    except (VideoError, OSError):
        return None
    finally:
        tmp.unlink(missing_ok=True)
