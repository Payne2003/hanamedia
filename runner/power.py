"""Giữ máy không tự ngủ khi bộ chạy đang tạo video (màn hình vẫn được tắt).

Máy ngủ/ngủ đông giữa đêm làm Chrome mất kết nối với tool (lỗi "invalid session id"), tác vụ đang chờ video bị
gián đoạn. Windows: SetThreadExecutionState (gắn với LUỒNG gọi — phải gọi từ cùng một luồng sống lâu).
macOS: tiến trình `caffeinate -i` đi theo app. Máy khác: không làm gì.
"""
import os
import subprocess
import sys
import threading

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class KeepAwake:
    def __init__(self):
        self.on = False
        self.process = None
        self.lock = threading.Lock()

    def set(self, wanted):
        wanted = bool(wanted)
        with self.lock:
            if wanted == self.on:
                if not (wanted and sys.platform == "darwin" and self.process and self.process.poll() is not None):
                    return self.on
            try:
                if sys.platform == "win32":
                    import ctypes
                    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if wanted else 0)
                    ctypes.windll.kernel32.SetThreadExecutionState(flags)
                elif sys.platform == "darwin":
                    if wanted:
                        if self.process is not None and self.process.poll() is None:
                            self.on = True
                            return self.on
                        self.process = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    elif self.process is not None:
                        proc, self.process = self.process, None
                        if proc.poll() is None:
                            proc.terminate()
                            try:
                                proc.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                                proc.wait(timeout=2)
            except Exception:
                return self.on  # không giữ được thì thôi, không làm hỏng bộ chạy
            self.on = wanted
            return self.on
