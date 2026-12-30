"""Gọi Claude Code / Codex chạy nền cho MỘT việc của Skill Center (tách sườn, viết kịch bản theo sườn, viết lại một cảnh,
đề xuất sửa kỹ năng). Cùng cách gọi với Workflows.run: đăng nhập là của chính CLI, tool không giữ API key.

Mỗi việc: <HanaMedia>/skillcenter/tasks/<mã>/ gồm prompt.md, run.log (đã che thông tin xác thực khi đọc ra), task.json.
"""
import json
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

from ..agent_cli import model_for
from .security import redact

MAX_LOG = 200_000


class EngineError(ValueError):
    pass


class EngineRunner:
    def __init__(self, home_getter, finder=None):
        self.home_getter = home_getter
        self.finder = finder
        self.lock = threading.Lock()
        self.booted = time.time()
        self.tasks = {}  # mã -> {"process", "info"}

    @property
    def home(self):
        return Path(self.home_getter())

    @property
    def root(self):
        return self.home / "skillcenter" / "tasks"

    def find(self, engine):
        if self.finder:
            return self.finder(engine)
        from ..agent_cli import find
        return find(engine)

    def command(self, engine, exe, chat=False):
        from ..workflows import CLAUDE_NO_MCP, CLAUDE_TOOLS, codex_safe_args
        model = model_for(engine, self.home)
        if engine == "claude":
            args = [exe] + ([] if chat else ["-p"]) + ["--permission-mode", "acceptEdits", "--allowedTools", CLAUDE_TOOLS,
                                                           *CLAUDE_NO_MCP]
            return args + (["--model", model] if model else [])
        if engine == "gemini":
            if chat:
                return [exe, "--approval-mode", "auto_edit"] + (["-m", model] if model else [])
            return [exe, "-p", "", "--output-format", "stream-json", "--approval-mode", "auto_edit"] + (["-m", model] if model else [])
        if chat:
            return [exe, "-s", "workspace-write", "-a", "on-request", "-C", str(self.home)] + (["-m", model] if model else [])
        return [exe, "exec", "--json", "-s", "workspace-write", *codex_safe_args(), "--skip-git-repo-check", "-C", str(self.home)] + \
            (["-m", model] if model else []) + ["-"]

    def start(self, kind, engine, prompt, label="", on_finish=None, chat=False, meta=None):
        """Chạy nền (chat=False) hoặc mở cửa sổ trò chuyện có sẵn lệnh (chat=True, người dùng tự theo dõi / chat tiếp)."""
        from ..agent_cli import ENGINE_NAMES, ENGINES
        if engine not in ENGINES:
            raise EngineError("Chọn Claude Code, Codex hoặc Gemini CLI.")
        exe = self.find(engine)
        if not exe:
            raise EngineError(f"Máy chưa cài {ENGINE_NAMES[engine]}."
                              + " Vào AI Skill Center › Cài đặt để cài, hoặc chép lệnh chạy tay.")
        task_id = uuid.uuid4().hex[:12]
        folder = self.root / task_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "prompt.md").write_text(prompt, encoding="utf-8", newline="\n")
        info = {"id": task_id, "kind": kind, "engine": engine, "label": str(label)[:200], "chat": bool(chat),
                "started": time.time(), "finished": None, "code": None, "state": "Running"}
        info.update({k: v for k, v in (meta or {}).items() if k not in info})  # vd dự án / file để «Lấy kết quả» sau
        self._write(folder, info)
        if chat:
            return self._chat(folder, info, exe)
        log = open(folder / "run.log", "w", encoding="utf-8", errors="replace")
        log.write(f"# {engine} · {kind} · {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n")
        log.flush()
        args = self.command(engine, exe)
        stdin_prompt = prompt
        from ..workflows import line_parser_for, pump_stream, run_env
        if engine == "claude":
            args += ["--output-format", "stream-json", "--verbose"]
        try:
            process = subprocess.Popen(args, cwd=str(self.home), stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), text=True,
                                       encoding="utf-8", errors="replace", env=run_env())
        except OSError as error:  # không chạy được CLI: đóng log (Windows khóa file đang mở) và ghi việc là lỗi
            message = redact(f"Không chạy được {engine}: {error}")[:600]
            log.write(message + "\n")
            log.close()
            info.update(finished=time.time(), state="Failed", error=message)
            self._write(folder, info)
            raise EngineError(message) from None
        try:
            process.stdin.write(stdin_prompt)
            process.stdin.close()
        except OSError:
            pass
        with self.lock:
            self.tasks[task_id] = {"process": process, "info": info}
        # nhật ký dễ đọc cho cả 3 engine (Claude / Codex / Gemini CLI → chữ tiếng Việt, không hiện dòng lệnh)
        reader = threading.Thread(target=pump_stream, args=(process.stdout, log, line_parser_for(engine)),
                                  daemon=True)
        reader.start()
        threading.Thread(target=self._finish, args=(folder, info, process, log, on_finish, reader), daemon=True).start()
        return dict(info)

    def _chat(self, folder, info, exe):
        from ..agent_cli import WINDOWS, open_terminal
        rel = (folder / "prompt.md").relative_to(self.home).as_posix()
        short = f"Đây là lệnh từ HanaMedia AI Skill Center. Đọc file {rel} và làm đúng theo hướng dẫn trong đó."
        args = self.command(info["engine"], exe, chat=True) + [short]
        if WINDOWS:
            from ..workflows import run_env
            subprocess.Popen(args, cwd=str(self.home), env=run_env(), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        else:
            quote = lambda value: "'" + str(value).replace("'", "'\\''") + "'"
            open_terminal(f"cd {quote(self.home)} && " + " ".join(quote(a) for a in args), "HanaMedia - AI Skill Center")
        info.update(state="Chat", note="Đang chạy trong cửa sổ trò chuyện: xong thì bấm Kiểm tra kết quả.")
        self._write(folder, info)
        return dict(info)

    def _finish(self, folder, info, process, log, on_finish, reader=None):
        try:
            process.wait()
            if reader is not None:
                reader.join(timeout=5)
            elif process.stdout is not None:
                time.sleep(.3)
            try:
                log.write(f"\n\n# Kết thúc (mã {process.returncode}) · {time.strftime('%H:%M:%S')}\n")
            except OSError:
                pass
        finally:
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass
            try:
                log.close()
            except OSError:
                pass
        info.update(finished=time.time(), code=process.returncode,
                    state="Completed" if process.returncode == 0 else "Failed")
        reason = ""
        if process.returncode == 0:
            from ..workflows import blocked_reason
            try:
                reason = blocked_reason((folder / "run.log").read_text(encoding="utf-8", errors="replace"))
            except OSError:
                reason = ""
            if reason:  # Codex thoát mã 0 nhưng mọi lệnh bị từ chối: không báo «Thành công»
                info.update(code=1, state="Failed", error=reason)
        if on_finish:
            try:
                extra = on_finish(info) or {}
                info.update(extra)
            except Exception as error:  # kết quả AI ghi sai định dạng → việc này lỗi, không làm sập luồng
                info.update(state="Failed", error=redact(str(error))[:600])
        if reason:  # bước nhận kết quả không được ghi đè lỗi bị chặn quyền
            info.update(code=1, state="Failed", error=reason)
        self._write(folder, info)

    @staticmethod
    def _write(folder, info):
        temp = folder / "task.tmp"
        temp.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        for attempt in range(40):  # Windows: không thay được file khi giao diện đang đọc task.json → đợi chút rồi thử lại
            try:
                temp.replace(folder / "task.json")
                return
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(.05)

    @staticmethod
    def _read(path):
        for attempt in range(20):  # Windows: đọc đúng lúc file đang được thay (task.tmp → task.json) báo lỗi tạm thời
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                if attempt == 19 or not path.parent.is_dir():
                    raise
                time.sleep(.05)

    def _settle(self, info):
        """Việc còn ghi «Running» từ lần mở app trước: không còn ai theo dõi, báo lỗi thay vì «đang chạy» mãi."""
        if info.get("state") == "Running" and info.get("id") not in self.tasks and float(info.get("started") or 0) < self.booted:
            info.update(state="Failed", error="Việc bị gián đoạn vì app đã đóng khi đang chạy. Chạy lại nếu cần.")
        return info

    def get(self, task_id):
        if not re.fullmatch(r"[a-f0-9]{12}", str(task_id or "")):
            raise EngineError("Mã việc không hợp lệ.")
        folder = self.root / task_id
        try:
            info = self._read(folder / "task.json")
        except (OSError, ValueError):
            raise EngineError("Không tìm thấy việc này.") from None
        live = self.tasks.get(task_id)
        if live and live["process"].poll() is None:
            info["state"] = "Running"
        self._settle(info)
        info["log"] = self.log(task_id)
        return info

    def log(self, task_id, limit=8000):
        try:
            text = (self.root / task_id / "run.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return redact(text[-limit:])

    def list(self, limit=50):
        out = []
        for path in sorted(self.root.glob("*/task.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit] \
                if self.root.is_dir() else []:
            try:
                out.append(self._settle(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
        return out

    def stop(self, task_id):
        live = self.tasks.get(task_id)
        if live and live["process"].poll() is None:
            from ..workflows import kill_tree
            kill_tree(live["process"])
            return True
        return False
