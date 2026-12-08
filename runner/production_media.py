"""Interruptible FFmpeg runner shared by video analysis modules."""
import subprocess
import tempfile
import time
from types import SimpleNamespace

from . import video_tools as video


class Stopped(ValueError):
    pass


def run(args, timeout, stop=None):
    """FFmpeg có thể dừng giữa chừng: bấm Dừng agent / đóng app thì tắt hẳn tiến trình, không để chạy ngầm."""
    if stop is None:
        return video.run(args, timeout)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors,
                                   creationflags=flags)
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if stop.is_set():
                    raise Stopped('Đã dừng xử lý video theo yêu cầu.')
                if time.monotonic() > deadline:
                    raise video.VideoError('Xử lý video quá lâu, đã dừng.')
                stop.wait(.2)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        errors.seek(0)
        return SimpleNamespace(returncode=process.returncode,
                               stderr=errors.read()[-20000:].decode('utf-8', 'replace'), stdout='')
