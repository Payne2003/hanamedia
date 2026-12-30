"""Theo dõi một lượt cài nền (Git / Node.js / Python): hiện từng bước, tiến trình và lỗi theo ngôn ngữ giao diện."""
from PySide6.QtCore import QTimer

from ..api import run_async
from ..i18n import i18n


def ui_lang():
    return "en" if str(i18n.locale).startswith("en") else "vi"


def watch_install(page, api, job, on_step, on_done, interval=1500):
    """Hỏi trạng thái mỗi `interval` ms. on_step(job) mỗi khi bước đổi; on_done(job) khi xong / lỗi. Trả QTimer."""
    timer = QTimer(page)
    timer.setInterval(interval)
    last = {"step": None, "busy": False, "errors": 0}

    def show(j):
        if j.get("step") != last["step"]:
            last["step"] = j.get("step")
            on_step(j)
        if j.get("state") != "running":
            timer.stop()
            timer.deleteLater()
            on_done(j)

    def tick():
        if last["busy"]:
            return
        last["busy"] = True

        def ok(r):
            last.update(busy=False, errors=0)
            show(r.get("job") or {})

        def fail(error):
            last["busy"] = False
            last["errors"] += 1
            if last["errors"] < 4:   # mất kết nối thoáng qua: bộ cài vẫn chạy, hỏi lại ở nhịp sau
                return
            timer.stop()
            timer.deleteLater()
            on_done({"state": "error", "message": str(error), "log": []})
        run_async(lambda: api.post("/api/claude/install-status", {"id": job.get("id")}), ok, fail)
    timer.timeout.connect(tick)
    show(job)
    if job.get("state") == "running":
        timer.start()
    return timer
