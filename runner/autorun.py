"""Tự chạy workflow khi gửi video (máy chủ và máy khách): mỗi video vào hàng đợi, lần lượt
chép vào input/ (dọn dự án cũ) → gọi Claude Code / Codex chạy workflow → đợi xong → video kế tiếp.
Chỉ một lần chạy tại một thời điểm, vì mọi workflow dùng chung thư mục input/."""
import threading
import time
from pathlib import Path


LOGIN_WORDS = ("login", "log in", "logged", "api key", "authenticat", "unauthorized", "401", "credential", "sign in")


def explain(engine, code, log):
    """Lý do dừng đọc được từ cuối nhật ký (khách không xem được khung nhật ký của Super Admin)."""
    lines = [line.strip() for line in log.splitlines() if line.strip() and not line.startswith("# ")]
    tail = " · ".join(lines[-3:])[-260:]
    name = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}.get(engine, str(engine or "Agent CLI"))
    if any(word in tail.lower() for word in LOGIN_WORDS):
        return (f"{name} chưa đăng nhập trên máy này (đăng nhập trên web hay app desktop không tính) — "
                f"bấm Kiểm tra máy → Đăng nhập cạnh {name}. Chi tiết: {tail}")
    return f"{name} dừng với mã {code}: {tail or 'không có thông báo'}"


class AutoRunner:
    def __init__(self, workflows, prepare, engine_pref=lambda: "auto", pick=None, poll=2.0, show_window=lambda: False,
                 chat=lambda: False, done=None, chat_timeout=3 * 3600, after=None):
        self.workflows = workflows
        self.prepare = prepare          # prepare(video) -> kết quả bridge.send (chép video, điểm cắt, gói ảnh)
        self.engine_pref = engine_pref  # "auto" | "claude" | "codex"
        self.show_window = show_window  # mở cửa sổ xem trực tiếp Claude / Codex đang làm gì
        self.chat = chat                # True: mở cửa sổ trò chuyện Claude / Codex (người dùng chat tiếp được)
        self.done = done                # done(slug, project) -> bool: workflow đã ghi xong kết quả
        self.chat_timeout = chat_timeout
        self.after = after              # after(slug, project, engine) -> chữ báo thêm: việc làm tiếp khi một video xong
        if pick is None:
            from .agent_cli import pick as pick_engine
            pick = pick_engine
        self.pick = pick
        self.poll = poll
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.queue = []
        self.current = None
        self.history = []
        self.thread = None

    def busy(self):
        return any(self.workflows.running(slug) for slug in list(self.workflows.runs))

    def engine(self):
        return self.pick(self.engine_pref() or "auto")

    def enqueue(self, video, slug="wildlife"):
        video = str(video)
        if not Path(video).is_file():
            raise ValueError("Không thấy file video đã chọn.")
        with self.lock:
            item = {"video": video, "name": Path(video).name, "slug": slug, "added": time.time()}
            self.queue.append(item)
            position = len(self.queue) + (1 if self.current or self.busy() else 0)
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self.loop, daemon=True)
                self.thread.start()
        self.wake.set()
        return position

    def remove(self, index):
        with self.lock:
            if 0 <= index < len(self.queue):
                self.queue.pop(index)

    def note(self, item, ok, message):
        current = self.current or {}
        if ok and self.after and current.get("project"):
            try:
                extra = self.after(item["slug"], current["project"], current.get("engine"))
            except Exception as error:  # việc làm tiếp lỗi không làm hỏng kết quả video
                extra = f"Chưa tự tách sườn được: {error}"
            if extra:
                message = f"{message} {extra}"
        self.history.insert(0, {"name": item["name"], "slug": item["slug"], "ok": ok, "message": message[:300],
                                "time": time.time()})
        del self.history[20:]

    def loop(self):
        while True:
            with self.lock:
                item = self.queue.pop(0) if self.queue and not self.busy() else None
                if item:
                    self.current = dict(item, phase="prepare", started=time.time())
            if not item:
                if not self.queue:
                    with self.lock:
                        if not self.queue:
                            self.thread = None
                            return
                self.wake.wait(self.poll)
                self.wake.clear()
                continue
            self.run_one(item)

    def run_one(self, item):
        try:
            engine = self.engine()
            if not engine:
                raise ValueError("Máy chưa có Claude Code, Codex hay Gemini CLI. Mở Cài đặt workflow → Kiểm tra máy để cài.")
            sent = self.prepare(item["video"])
            project = (sent or {}).get("name", "")
            self.current.update(phase="running", engine=engine, project=project)
            if self.chat() and self.done:
                self.current.update(chat=True)
                process = self.workflows.open_chat(item["slug"], engine, project)
                start = time.time()
                while True:
                    if self.done(item["slug"], project):
                        self.note(item, True, "Xong (trong cửa sổ trò chuyện — bạn vẫn trò chuyện tiếp được ở đó).")
                        return
                    if process is not None and process.poll() is not None:
                        ok = self.done(item["slug"], project)
                        self.note(item, ok, "Xong." if ok else "Cửa sổ trò chuyện đã đóng trước khi có kết quả.")
                        return
                    if time.time() - start > self.chat_timeout:
                        self.note(item, False, "Quá 3 giờ chưa thấy kết quả — chuyển sang video kế tiếp.")
                        return
                    time.sleep(self.poll)
            self.workflows.run(item["slug"], engine, "run")
            if self.show_window():
                try:
                    from .agent_cli import watch_log
                    watch_log(self.workflows.runs[item["slug"]]["log"])
                except Exception:
                    pass  # không mở được cửa sổ xem thì vẫn chạy nền bình thường
            while self.workflows.running(item["slug"]):
                time.sleep(self.poll)
            info = self.workflows.status(item["slug"])
            code = info.get("code")
            self.note(item, code == 0, "Xong." if code == 0 else explain(engine, code, info.get("log") or ""))
        except Exception as error:  # một video lỗi không chặn các video sau
            self.note(item, False, str(error) or type(error).__name__)
        finally:
            with self.lock:
                self.current = None

    def status(self):
        with self.lock:
            return {"queue": [{"name": q["name"], "slug": q["slug"]} for q in self.queue],
                    "current": dict(self.current) if self.current else None, "history": list(self.history[:8])}
