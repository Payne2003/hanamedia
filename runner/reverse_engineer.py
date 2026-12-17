"""Phân tích ngược video mẫu theo MASTER PROMPT V3.0 (Wildlife Documentary — frame-by-frame reverse engineering).

Phần công cụ (đo đạc được, không suy đoán): xác minh file, tìm ứng viên điểm cắt bằng sai khác khung hình, trích
khung hình kiểm tra cho từng shot, kiểm tra chất lượng timeline, thống kê nhịp dựng và xuất Excel 5 sheet.
Phần AI (agent) chỉ mô tả những gì thấy trong khung hình được gửi; mọi mục thiếu bằng chứng ghi "Chưa xác minh".
"""
import re
import statistics
import subprocess
from pathlib import Path

from . import video_tools as video

SAMPLE = (32, 18)  # khung hình thu nhỏ để đo sai khác giữa các frame
MIN_SHOT = 0.25    # hai điểm cắt gần hơn mức này được gộp (nháy sáng, rung)


def clock(seconds):
    seconds = max(0.0, float(seconds))
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes):02d}:{rest:06.3f}"


def pyav_frame_differences(path, stop=None, timeout=1800):
    """Giải mã và thu nhỏ 32×18 trực tiếp trong RAM bằng PyAV (nhanh hơn nhiều lần và không tốn subprocess FFmpeg)."""
    import time as _time

    p = Path(path)
    if not p.is_file() or getattr(subprocess.Popen, "__module__", "") != "subprocess" or getattr(video.ffmpeg, "__module__", "runner.video_tools") != "runner.video_tools":
        return None
    try:
        import av  # type: ignore

        width, height = SAMPLE
        row_bytes = width * 3
        size = row_bytes * height
        interp = getattr(getattr(getattr(av, "video", None), "reformatter", None), "Interpolation", None)
        area_interp = getattr(interp, "AREA", None)
        deadline = _time.monotonic() + max(1.0, float(timeout or 1800))
        previous = None
        scores = []
        times = []
        with av.open(str(p)) as container:
            vstreams = [s for s in container.streams if s.type == "video"]
            if not vstreams:
                return None
            stream = vstreams[0]
            tb = float(stream.time_base) if stream.time_base else 0.0
            for frame in container.decode(video=0):
                if stop is not None and stop.is_set():
                    from .production_media import Stopped
                    raise Stopped("Đã dừng tìm điểm cắt theo yêu cầu.")
                if _time.monotonic() > deadline:
                    raise RuntimeError("Quá thời gian phân tích khung hình PyAV.")
                if frame.pts is None or not tb:
                    continue
                t = float(frame.pts * tb)
                if t < 0:
                    continue
                if area_interp is not None:
                    small = frame.reformat(width=width, height=height, format="rgb24", interpolation=area_interp)
                else:
                    small = frame.reformat(width=width, height=height, format="rgb24")
                plane = small.planes[0]
                raw = bytes(plane)
                stride = getattr(plane, "line_size", row_bytes) or row_bytes
                if stride == row_bytes:
                    chunk = raw[:size]
                elif stride > row_bytes and len(raw) >= stride * (height - 1) + row_bytes:
                    chunk = b"".join(raw[y * stride : y * stride + row_bytes] for y in range(height))
                else:
                    continue
                if len(chunk) < size:
                    continue
                if previous is not None:
                    scores.append(sum(abs(a - b) for a, b in zip(chunk, previous)) / (size * 255))
                previous = chunk
                times.append(t)
        return (scores, times) if times else None
    except ImportError:
        return None
    except RuntimeError:
        raise
    except Exception:
        return None


def frame_differences(path, stop=None, timeout=1800):
    """Sai khác trung bình (0–1) giữa từng cặp khung hình liên tiếp, đo trên ảnh thu nhỏ 32×18.
    Ưu tiên PyAV trong RAM; nếu không đọc được thì dùng FFmpeg như cũ."""
    pyav_res = pyav_frame_differences(path, stop=stop, timeout=timeout)
    if pyav_res is not None:
        return pyav_res
    scores, times = _frame_differences(path, stop, timeout, ["-fps_mode", "passthrough"])
    if not scores and not times:
        scores, times = _frame_differences(path, stop, timeout, ["-vsync", "0"])
    return scores, times


def _frame_differences(path, stop, timeout, sync):
    import threading
    import time

    width, height = SAMPLE
    size = width * height * 3
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # showinfo ghi mốc từng khung ở mức "info": trước đây chạy -v error nên KHÔNG BAO GIỜ có mốc thật và điểm cắt / chuyển động
    # bị suy ra từ fps danh nghĩa (sai với video có tốc độ khung hình biến đổi). passthrough: không nhân / bỏ khung để tính
    # lại thời gian, nên mỗi điểm số khớp đúng một cặp khung và mốc của nó.
    process = subprocess.Popen([video.ffmpeg(), "-hide_banner", "-nostats", "-v", "info", "-i", str(path), "-map", "0:v:0", "-vf",
                                f"scale={width}:{height}:flags=area,showinfo", *sync, "-f", "rawvideo",
                                "-pix_fmt", "rgb24", "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=flags)
    pts_line = re.compile(r"pts_time:\s*(-?[\d.]+)")
    found = []

    def read_log():  # chỉ giữ mốc thời gian (nhật ký info của video dài rất lớn)
        for raw in process.stderr:
            match = pts_line.search(raw.decode("utf-8", "replace"))
            if match:
                found.append(float(match.group(1)))

    reader = threading.Thread(target=read_log, daemon=True)
    reader.start()
    deadline = time.monotonic() + max(1.0, float(timeout or 1800))
    done_event = threading.Event()
    timed_out = threading.Event()

    def _watchdog():
        while not done_event.wait(0.25):
            if (stop is not None and stop.is_set()) or time.monotonic() > deadline:
                if stop is None or not stop.is_set():
                    timed_out.set()
                try:
                    process.kill()
                except OSError:
                    pass
                return

    watchdog = threading.Thread(target=_watchdog, daemon=True)
    watchdog.start()
    previous, scores = None, []
    try:
        while True:
            if stop is not None and stop.is_set():
                from .production_media import Stopped
                raise Stopped("Đã dừng tìm điểm cắt theo yêu cầu.")
            if timed_out.is_set() or time.monotonic() > deadline:
                raise RuntimeError("Quá thời gian phân tích khung hình FFmpeg.")
            chunk = process.stdout.read(size)
            if stop is not None and stop.is_set():
                from .production_media import Stopped
                raise Stopped("Đã dừng tìm điểm cắt theo yêu cầu.")
            if timed_out.is_set():
                raise RuntimeError("Quá thời gian phân tích khung hình FFmpeg.")
            if len(chunk) < size:
                break
            if previous is not None:
                scores.append(sum(abs(a - b) for a, b in zip(chunk, previous)) / (size * 255))
            previous = chunk
        process.wait(max(0.1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise RuntimeError("Quá thời gian phân tích khung hình FFmpeg.") from None
    finally:
        done_event.set()
        if process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass
        reader.join(5)
        if process.stderr is not None:
            try:
                process.stderr.close()
            except OSError:
                pass
        watchdog.join(1)
    return scores, [t for t in found if t >= 0]


def quick_shots_with_metrics(path, stop=None):
    """Đo điểm cắt + tái sử dụng scores/times từ một lượt giải mã FFmpeg duy nhất (không giải mã lại video 3 lần)."""
    info = video.probe(path)
    text = video.run([video.ffmpeg(), "-hide_banner", "-i", str(path)], 60).stderr
    match = re.search(r"(\d+(?:\.\d+)?) fps", text)
    fps = float(match.group(1)) if match else 0.0
    scores, times = frame_differences(path, stop)
    duration = float(info.get("duration") or 0.0)
    if duration <= 0.0 and times:
        step = (1.0 / fps) if fps else 0.04
        duration = float(times[-1]) + step
    shots = detect_shots_from_metrics(scores, times, duration, fps)
    return shots, duration, scores, times


def quick_shots(path, stop=None):
    """Đo điểm cắt nhanh (không giải mã kiểm tra toàn bộ như verify_source): dùng cho Gemini viết kịch bản đủ cảnh."""
    shots, duration, _scores, _times = quick_shots_with_metrics(path, stop)
    return shots, duration


MOTION_SEGMENT = 10.0  # giây: chia đoạn video thành từng khúc để đo độ chuyển động
MOTION_FAST, MOTION_MEDIUM = .035, .018
STATIC_FPS = 0.5  # khúc gần như đứng yên: 1 khung mỗi 2 giây là đủ (ảnh khung hình đã có chi tiết) → bớt một nửa token  # sai khác trung vị giữa hai khung liên tiếp (ảnh 32×18, thang 0–1)


def motion_plan(path, length, stop=None, segment=MOTION_SEGMENT):
    """Số khung/giây Gemini nên xem cho từng khúc ~10 giây: khúc chuyển động mạnh (rượt đuổi, đánh nhau, máy lia nhanh)
    xem 5 khung/giây, khúc vừa 3, khúc tĩnh 1. Dùng trung vị nên vài điểm cắt cảnh không làm khúc bị coi là "nhanh".
    Trả về [(bắt đầu, kết thúc, khung/giây)] đã gộp các khúc liền nhau cùng mức; lỗi đo thì trả [] (xem 1 khung/giây)."""
    try:
        scores, times = frame_differences(path, stop, timeout=300)
    except Exception:
        if stop is not None and stop.is_set():
            raise
        return []
    if not scores:
        return []
    if len(times) < len(scores) + 1:
        step = float(length) / max(1, len(scores))
        times = [i * step for i in range(len(scores) + 1)]
    plan = []
    at = 0.0
    while at < float(length) - .05:
        end = min(float(length), at + segment)
        inside = [score for score, time in zip(scores, times[1:]) if at <= time < end]
        level = statistics.median(inside) if inside else 0
        fps = 5 if level >= MOTION_FAST else 3 if level >= MOTION_MEDIUM else STATIC_FPS
        if plan and plan[-1][2] == fps:
            plan[-1] = (plan[-1][0], round(end, 2), fps)
        else:
            plan.append((round(at, 2), round(end, 2), fps))
        at = end
    return plan


def cut_clip(path, start, length, target, stop=None):
    """Cắt một đoạn video gốc (giây start, dài length) thành file nhẹ 480p không tiếng để gửi AI từng đoạn.
    Mã hóa lại (không copy) để đoạn bắt đầu đúng giây, không lệch về khung khóa trước đó."""
    if stop is not None and stop.is_set():
        raise video.VideoError("Đã dừng.")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    result = video.run([video.ffmpeg(), "-v", "error", "-y", "-ss", f"{max(0.0, start):.3f}", "-i", str(path),
                        "-t", f"{max(0.5, length):.3f}", "-vf", "scale=-2:480", "-an", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", str(target)], 600)
    if result.returncode != 0 or not target.is_file() or target.stat().st_size < 1000:
        raise video.VideoError(f"Không cắt được đoạn {start:.0f}–{start + length:.0f}s của video gốc.")
    return target


TILE = (320, 180)


def contact_sheets(path, windows, folder, stop=None, status=lambda text: None, columns=6, max_sheets=8, tile=None):
    """Ảnh khung hình cho Gemini: mỗi hàng một cảnh, mỗi ô một góc máy (khung giữa của góc đó), ô đen = không có góc.
    Gộp thành tối đa `max_sheets` ảnh (Gemini web nhận giới hạn số tệp mỗi tin nhắn). Trả về danh sách ảnh JPG."""
    import math
    import shutil
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if not windows:
        return []
    if all(w.get("shot") for w in windows):
        # Chia cảnh theo góc quay (mỗi cảnh một góc): xếp các cảnh liền nhau từ trái sang phải, mỗi hàng `columns` cảnh.
        windows = [{"start": 0.0, "angles": [(float(w["start"]), float(w["end"])) for w in windows[i:i + columns]]}
                   for i in range(0, len(windows), columns)]
    rows = max(6, math.ceil(len(windows) / max_sheets))
    width, height = tile or TILE
    fit = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black"
    black = folder / "black.jpg"
    res_black = video.run([video.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}",
                           "-frames:v", "1", str(black)], 30)
    if res_black.returncode != 0 or not black.is_file():
        raise RuntimeError("FFmpeg không tạo được ô đen mẫu.")
    sheets = []
    temp_dirs = []
    try:
        for first in range(0, len(windows), rows):
            group = windows[first:first + rows]
            cols = min(columns, max(len(w["angles"]) for w in group))
            tiles = folder / f"tiles-{len(sheets) + 1}"
            tiles.mkdir(exist_ok=True)
            temp_dirs.append(tiles)
            index = 0
            for number, window in enumerate(group, first + 1):
                angles = window["angles"]
                if len(angles) > cols:  # nhiều góc hơn số ô: lấy đều
                    angles = [angles[round(i * (len(angles) - 1) / (cols - 1))] for i in range(cols)] if cols > 1 else angles[:1]
                status(f"Đang trích khung hình cảnh {number}/{len(windows)} bằng FFmpeg…")
                for column in range(cols):
                    if stop is not None and stop.is_set():
                        raise RuntimeError("Đã dừng.")
                    index += 1
                    target = tiles / f"{index:04d}.jpg"
                    if column < len(angles):
                        a, b = angles[column]
                        moment = window["start"] + (a + b) / 2
                        video.run([video.ffmpeg(), "-v", "error", "-y", "-ss", f"{moment:.2f}", "-i", str(path), "-frames:v", "1",
                                   "-vf", fit, "-q:v", "4", str(target)], 60)
                    if not target.is_file():
                        target.write_bytes(black.read_bytes())
            sheet = folder / f"khung-hinh-{len(sheets) + 1}.jpg"
            sheet_res = video.run(
                [video.ffmpeg(), "-v", "error", "-y", "-framerate", "1", "-start_number", "1", "-i", str(tiles / "%04d.jpg"),
                 "-vf", f"tile={cols}x{len(group)}", "-frames:v", "1", "-q:v", "3", str(sheet)],
                120,
            )
            if sheet_res.returncode != 0 or not sheet.is_file() or sheet.stat().st_size == 0:
                raise RuntimeError(f"FFmpeg không tạo được tờ ảnh {sheet.name}.")
            sheets.append(sheet)
    finally:
        for d in temp_dirs:
            shutil.rmtree(d, ignore_errors=True)
        black.unlink(missing_ok=True)
    return sheets


def detect_shots_from_metrics(scores, times, duration, fps=0.0):
    """Tính danh sách shot liên tục từ (scores, times) đã đo sẵn."""
    if not times or len(times) < len(scores) + 1:
        step = 1 / fps if fps else 1 / 25
        times = [i * step for i in range(len(scores) + 1)]
    cuts = []
    for index, score in enumerate(scores):
        window = scores[max(0, index - 6):index] + scores[index + 1:index + 7]
        local = statistics.median(window) if window else 0
        if score >= .08 and score >= 3 * local + .04:
            cuts.append((times[index + 1], score, local))
    merged = []
    for cut in cuts:
        if merged and cut[0] - merged[-1][0] < MIN_SHOT:
            if cut[1] > merged[-1][1]:
                merged[-1] = cut
            continue
        if cut[0] < MIN_SHOT or duration - cut[0] < MIN_SHOT:
            continue
        merged.append(cut)
    bounds = [0.0] + [c[0] for c in merged] + [float(duration)]
    shots = []
    for number, (start, end) in enumerate(zip(bounds, bounds[1:]), 1):
        cut = merged[number - 2] if number > 1 else None
        score = cut[1] if cut else None
        confidence = ("Đầu video" if cut is None else "Cao" if score >= .25 else "Trung bình" if score >= .14 else "Thấp")
        shots.append(dict(id=f"{number:03d}", start=round(start, 3), end=round(end, 3), duration=round(end - start, 3),
                          cut_score=round(score, 4) if score is not None else None, cut_confidence=confidence))
    return shots


def detect_shots(path, duration, fps, stop=None):
    """GIAI ĐOẠN 3: ứng viên điểm cắt = khung hình sai khác mạnh so với cả tuyệt đối lẫn xung quanh.
    Trả về danh sách shot liên tục phủ toàn bộ thời lượng, kèm điểm số và mức tin cậy của điểm cắt đầu shot."""
    scores, times = frame_differences(path, stop)
    return detect_shots_from_metrics(scores, times, duration, fps)


def scene_frames(path, window, folder, stop=None, limit=3):
    """Vài khung hình nhỏ (384×216) của một cảnh: khung giữa từng góc máy (tối đa `limit`). Dùng khi nhờ AI sửa góc
    quay của vài cảnh mà không gửi lại cả video."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    angles = list(window.get("angles") or [(0.0, float(window["end"]) - float(window["start"]))])
    if len(angles) > limit:
        angles = [angles[round(i * (len(angles) - 1) / (limit - 1))] for i in range(limit)] if limit > 1 else angles[:1]
    frames = []
    for index, (a, b) in enumerate(angles, 1):
        if stop is not None and stop.is_set():
            raise RuntimeError("Đã dừng.")
        moment = float(window["start"]) + (float(a) + float(b)) / 2
        target = folder / f"canh-{float(window['start']):.2f}-{index}.jpg"
        video.run([video.ffmpeg(), "-v", "error", "-y", "-ss", f"{moment:.2f}", "-i", str(path), "-frames:v", "1", "-vf",
                   "scale=384:216:force_original_aspect_ratio=decrease", "-q:v", "5", str(target)], 60)
        if target.is_file() and target.stat().st_size:
            frames.append(target)
    return frames
