"""Nhiều workflow trong Không gian Agent (chỉ máy Super Admin dùng).

Mỗi workflow là một thư mục  <HanaMedia>/workflows/<slug>/ :
  workflow.json      tên, câu lệnh chạy, vai của từng agent (Master + 3 bàn) gắn với kỹ năng nào
  skills/<tên>/      BẢN GỐC các kỹ năng (SKILL.md + tài liệu) — AI sửa ở đây khi có yêu cầu thay đổi
  requests.md        yêu cầu sửa kỹ năng chưa xử lý (nhập từ ô "Yêu cầu thay đổi" trong tool)
  requests-done.md   yêu cầu đã xử lý (AI chuyển sang sau khi sửa)
  CHANGELOG.md       AI ghi tóm tắt mỗi lần sửa kỹ năng
  runs/<thời gian>.log  nhật ký mỗi lần tool tự gọi Claude Code / Codex
Trước khi chạy, tool chép kỹ năng sang  <HanaMedia>/.claude/skills/  (Claude Code),  <HanaMedia>/.agents/skills/  và
~/.codex/skills/  (Codex), có bảo vệ bản người dùng tự sửa (xem skillcenter/installer.py), và đóng gói zip cho Claude
desktop (dist/). Tiến độ: AI ghi  output/_status/<slug>.json .
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import zipfile
from pathlib import Path
from .agent_cli import model_for


def kill_tree(process):
    """Dừng cả cây tiến trình: codex / gemini trên Windows là file .cmd, terminate() chỉ tắt cmd.exe còn AI vẫn chạy tiếp."""
    if os.name == "nt":
        try:
            done = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=15,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if done.returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    process.terminate()


SLOTS = ("conductor", "analyst", "writer", "studio")  # Master + 3 bàn trong không gian 3D
SLOT_NAMES = {"conductor": "Master Agent", "analyst": "Agent 1", "writer": "Agent 2", "studio": "Agent 3"}
MAX_REQUEST = 6000
MAX_LOG = 400_000
DEFAULT = {
    "slug": "wildlife", "name": "Động vật hoang dã", "builtin": True,
    "command": "Chạy hanamedia-wildlife-workflow",
    "description": "Phân tích video đối thủ → prompt 8–10 giây cho Meta Muse → Studio.",
    "agents": {
        "conductor": {"name": "Master Agent", "role": "Điều phối", "skill": "hanamedia-wildlife-workflow"},
        "analyst": {"name": "Agent 1", "role": "Phân tích video", "skill": "phan-tich-video-doi-thu"},
        "writer": {"name": "Agent 2", "role": "Viết prompt", "skill": "wildlife-motion-prompt-meta"},
        "studio": {"name": "Agent 3", "role": "Studio · Muse", "skill": ""},
    },
}


BUILTIN = ("wildlife", "thoai-phim", "universal", "kich-ban")


CLAUDE_TOOLS = ",".join(["Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "Skill", "TodoWrite"] + [
    f"Bash({cmd}:*)" for cmd in ("python", "python3", "py", "ffmpeg", "ffprobe", "ls", "dir", "mkdir", "cp", "copy", "mv",
                                 "move", "cat", "type", "head", "tail", "wc", "find", "pwd", "echo", "cd")] + [
    # Windows: Claude Code chạy lệnh bằng PowerShell — cho phép các lệnh xem / đọc thư mục, python, ffmpeg như bên Bash
    f"PowerShell({cmd}:*)" for cmd in ("Get-ChildItem", "Get-Content", "Test-Path", "Get-Item", "Resolve-Path", "Measure-Object",
                                       "New-Item", "Copy-Item", "Move-Item", "ls", "dir", "cat", "type", "python", "py", "ffmpeg",
                                       "ffprobe", "Set-Location", "cd", "pwd", "echo", "Write-Output")])
# Không cho workflow dùng MCP / connector (vidIQ, ElevenLabs, Canva… trong tài khoản claude.ai): workflow chỉ viết prompt ra
# file, gọi công cụ tạo ảnh / video là tự ý tiêu credit của người dùng. Cờ + biến môi trường đi cùng mọi lần chạy Claude.
CLAUDE_NO_MCP = ["--strict-mcp-config"]
# Codex chạy ngầm không có ai bấm «đồng ý»: tắt hỏi quyền (cấu hình approvals của người dùng làm mọi lệnh bị từ chối).
# Vẫn giữ -s workspace-write / read-only: chỉ ghi được trong thư mục HanaMedia.
CODEX_NO_ASK = ["-c", 'approval_policy="never"']
# Windows: approval_policy="never" mà chưa có sandbox Windows thì Codex chặn MỌI lệnh («blocked by policy»).
# Sandbox «unelevated» không cần quyền quản trị; người dùng đã tự chọn sandbox (mxc / elevated) thì giữ nguyên.
CODEX_WINDOWS_SANDBOX = ["-c", 'windows.sandbox="unelevated"']
BLOCKED_MARKERS = ("approval request failed", "approval request was rejected", "rejected(\"approval",
                   "blocked by policy")


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def user_windows_sandbox(home=None):
    """Sandbox Windows người dùng đã chọn trong config.toml của Codex ("" = chưa chọn)."""
    try:
        text = (Path(home) if home else codex_home()).joinpath("config.toml").read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        import tomllib
        value = (tomllib.loads(text).get("windows") or {}).get("sandbox")
        return str(value or "")
    except Exception:  # file viết sai cú pháp: đọc thô
        match = re.search(r"(?ms)^\[windows\][^\[]*?^\s*sandbox\s*=\s*[\"']?([\w-]+)", text)
        return match.group(1) if match else ""


def codex_safe_args(windows=None, home=None):
    """Cờ cho mọi lần gọi codex exec chạy ngầm: không hỏi quyền, và trên Windows bật sandbox để lệnh không bị chặn."""
    if windows is None:
        from .agent_cli import WINDOWS as windows
    args = list(CODEX_NO_ASK)
    if windows and not user_windows_sandbox(home):
        args += CODEX_WINDOWS_SANDBOX
    return args


def blocked_reason(text):
    """Agent thoát mã 0 nhưng mọi lệnh bị từ chối quyền → câu báo lỗi dễ hiểu (rỗng = không bị chặn)."""
    low = str(text or "").lower()
    if any(marker in low for marker in BLOCKED_MARKERS):
        return ("Codex bị chặn quyền chạy lệnh (approval request failed / blocked by policy) nên chưa làm được gì. "
                "Cập nhật HanaMedia bản mới rồi chạy lại. Nếu vẫn bị trên Windows: mở file "
                "C:\\Users\\<tên bạn>\\.codex\\config.toml, thêm hai dòng [windows] và sandbox = \"unelevated\" "
                "ở cuối file, lưu lại rồi chạy lại.")
    return ""


def run_env():
    """Biến môi trường cho Claude / Codex: thêm ffmpeg của tool vào PATH (máy khách thường không cài ffmpeg riêng)."""
    env = dict(os.environ)
    try:
        from . import video_tools
        folder = str(Path(video_tools.ffmpeg()).parent)
        env["PATH"] = folder + os.pathsep + env.get("PATH", "")
    except Exception:
        pass
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"  # tắt connector của tài khoản claude.ai (xem CLAUDE_NO_MCP)
    return env


def _short(value, limit=160):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _name(path):
    return Path(str(path or "")).name or str(path or "")


def describe_command(command):
    """Dòng lệnh shell → mô tả tiếng Việt dễ hiểu (người dùng không cần đọc lệnh)."""
    text = " ".join(command) if isinstance(command, list) else str(command or "")
    low = text.lower()
    files = re.findall(r"[\w\-. ]+\.(?:json|md|txt|mp4|mov|jpg|jpeg|png|wav|mp3|py|srt)", text, re.I)
    target = f" «{_short(files[0].strip(), 60)}»" if files else ""
    if "ffmpeg" in low or "ffprobe" in low:
        return "Xử lý video / âm thanh" + target
    if re.search(r"\bpython(3|w)?(\.exe)?\b|\.py\b", low):
        return "Chạy công cụ Python" + target
    if any(k in low for k in ("set-content", "out-file", "add-content", "new-item", "copy-item", "move-item", "apply_patch",
                              "writealltext", " > ", ">>", "mkdir", "cp ", "mv ")):
        return "Ghi / sắp xếp file" + target
    if any(k in low for k in ("system.drawing", "bitmap", ".save(", "magick", "pillow", "pil ")):
        return "Tạo / cắt ảnh để xem kỹ cảnh" + target
    if any(k in low for k in ("get-content", "cat ", "type ", "head ", "tail ", "select-string", "rg ", "grep ", "findstr",
                              "get-childitem", "ls ", "dir ", "find ", "test-path", "sed -n")):
        return "Đọc / tìm file" + target
    return "Chạy lệnh hệ thống" + target


TOOL_NAMES = {"Read": "Đọc file", "Write": "Ghi file", "Edit": "Sửa file", "MultiEdit": "Sửa file", "Glob": "Tìm file",
              "Grep": "Tìm trong file", "LS": "Xem thư mục", "Skill": "Dùng kỹ năng", "TodoWrite": "Cập nhật danh sách việc",
              "WebFetch": "Đọc trang web", "WebSearch": "Tìm trên mạng", "Task": "Giao việc cho agent phụ"}


def describe_tool(name, data):
    data = data if isinstance(data, dict) else {}
    if name == "Bash":
        return describe_command(data.get("command"))
    label = TOOL_NAMES.get(name, f"Dùng công cụ {name}")
    detail = data.get("skill") or _name(data.get("file_path") or data.get("path") or "") or data.get("pattern") \
        or data.get("description") or ""
    return label + (f" «{_short(detail, 60)}»" if detail else "")


def stream_line(line):
    """Một dòng stream-json của Claude Code → dòng nhật ký dễ đọc (None = bỏ qua)."""
    line = line.strip()
    if not line:
        return None
    try:
        event = json.loads(line)
    except ValueError:
        return line  # thông báo thường (vd lỗi đăng nhập) giữ nguyên
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    if kind == "system" and event.get("subtype") == "init":
        return f"▶ Claude Code bắt đầu làm việc · model {event.get('model', '?')}"
    if kind == "assistant":
        out = []
        for part in (event.get("message") or {}).get("content") or []:
            if part.get("type") == "text" and part.get("text", "").strip():
                out.append("💬 " + _short(part["text"], 600))
            elif part.get("type") == "tool_use":
                out.append("  • " + describe_tool(part.get("name"), part.get("input")))
        return "\n".join(out) or None
    if kind == "user":
        for part in (event.get("message") or {}).get("content") or []:
            if isinstance(part, dict) and part.get("type") == "tool_result" and part.get("is_error"):
                content = part.get("content")
                if isinstance(content, list):
                    content = " ".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
                return f"    ✕ Bước này lỗi: {_short(content, 200)}"
        return None
    if kind == "result":
        head = "✕ DỪNG VÌ LỖI" if event.get("is_error") else "✓ HOÀN TẤT"
        return f"\n{head}: {_short(event.get('result') or event.get('subtype'), 1500)}"
    return None


def codex_line(line):
    """Một sự kiện JSON của `codex exec --json` → dòng nhật ký dễ đọc (None = bỏ qua). Hỗ trợ cả dạng cũ {"msg": …}."""
    line = line.strip()
    if not line:
        return None
    try:
        event = json.loads(line)
    except ValueError:
        return line if not line.startswith(("{", "[")) else None
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    item = event.get("item") if isinstance(event.get("item"), dict) else {}
    itype = item.get("type") or item.get("item_type")
    if kind == "thread.started":
        return "▶ Codex bắt đầu làm việc"
    if kind == "item.started" and itype == "command_execution":
        return "  • " + describe_command(item.get("command"))
    if kind == "item.completed":
        if itype in ("agent_message", "assistant_message"):
            text = item.get("text") or ""
            return "💬 " + _short(text, 600) if text.strip() else None
        if itype == "command_execution":
            code = item.get("exit_code")
            return f"    ✕ Lệnh này lỗi (mã {code}), Codex sẽ thử cách khác" if code not in (0, None) else None
        if itype == "file_change":
            changes = item.get("changes") or []
            names = ", ".join(_name(c.get("path")) for c in changes if isinstance(c, dict))[:200]
            return f"  • Ghi / sửa file «{names}»" if names else "  • Ghi / sửa file"
        if itype == "todo_list":
            items = item.get("items") or []
            done = sum(1 for i in items if isinstance(i, dict) and i.get("completed"))
            return f"  • Kế hoạch: xong {done}/{len(items)} việc" if items else None
        if itype == "web_search":
            return "  • Tìm trên mạng"
        if itype == "error":
            return f"    ✕ {_short(item.get('message'), 300)}"
        return None
    if kind == "turn.completed":
        return "\n✓ HOÀN TẤT lượt làm việc."
    if kind in ("turn.failed", "error"):
        error = event.get("error") if isinstance(event.get("error"), dict) else {}
        return f"\n✕ DỪNG VÌ LỖI: {_short(error.get('message') or event.get('message'), 600)}"
    msg = event.get("msg") if isinstance(event.get("msg"), dict) else None  # bản Codex cũ
    if msg:
        mtype = msg.get("type")
        if mtype == "agent_message":
            return "💬 " + _short(msg.get("message"), 600)
        if mtype == "exec_command_begin":
            return "  • " + describe_command(msg.get("command"))
        if mtype == "exec_command_end" and msg.get("exit_code") not in (0, None):
            return f"    ✕ Lệnh này lỗi (mã {msg.get('exit_code')}), Codex sẽ thử cách khác"
        if mtype == "patch_apply_begin":
            return "  • Ghi / sửa file"
        if mtype == "task_complete":
            return "\n✓ HOÀN TẤT lượt làm việc."
        if mtype == "error":
            return f"\n✕ DỪNG VÌ LỖI: {_short(msg.get('message'), 600)}"
    return None


def gemini_line(line):
    """Một sự kiện JSON của `gemini -p "" --output-format stream-json` → dòng nhật ký dễ đọc (None = bỏ qua)."""
    line = line.strip()
    if not line:
        return None
    try:
        event = json.loads(line)
    except ValueError:
        return line if not line.startswith(("{", "[")) else None
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    if kind == "init":
        return f"▶ Gemini CLI bắt đầu làm việc · model {event.get('model', 'mặc định')}"
    if kind == "message":
        if event.get("role") == "assistant":
            text = event.get("content") or event.get("text") or ""
            return "💬 " + _short(text, 600) if str(text).strip() else None
        return None
    if kind == "tool_use":
        return "  • " + describe_tool(event.get("tool_name") or event.get("name"), event.get("parameters") or event.get("input"))
    if kind == "tool_result":
        if event.get("status") == "error" or event.get("is_error"):
            return f"    ✕ Bước này lỗi: {_short(event.get('output') or event.get('error'), 200)}"
        return None
    if kind == "result":
        if event.get("status") == "error" or event.get("is_error"):
            return f"\n✕ DỪNG VÌ LỖI: {_short(event.get('error') or event.get('response'), 600)}"
        resp = event.get("response") or event.get("result") or ""
        return f"\n✓ HOÀN TẤT{(': ' + _short(resp, 1500)) if str(resp).strip() else '.'}"
    if kind == "error":
        err = event.get("error") if isinstance(event.get("error"), dict) else {}
        return f"\n✕ DỪNG VÌ LỖI: {_short(err.get('message') or event.get('message') or event.get('error'), 600)}"
    return None


def line_parser_for(engine):
    return {"claude": stream_line, "codex": codex_line, "gemini": gemini_line}.get(engine, codex_line)


def pump_stream(stdout, log, parse=None):
    parse = parse or stream_line
    for line in stdout:
        text = parse(line)
        if text is None:
            continue
        try:
            log.write(text + "\n")
            log.flush()
        except (OSError, ValueError):
            return


class WorkflowError(ValueError):
    pass


def slugify(text):
    text = str(text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40] or "workflow"


def clean(text, limit):
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(text or "")).strip()[:limit]


class Workflows:
    def __init__(self, folder_getter):
        self.folder_getter = folder_getter  # trả về thư mục HanaMedia hiện tại (đổi được trong cài đặt)
        self.lock = threading.Lock()
        self.runs = {}  # slug -> {"process", "log", "engine", "mode", "started", "code"}
        self.chats = {}  # slug -> cửa sổ trò chuyện đang mở (người dùng tự đóng)
        self.last_sync = []  # báo cáo đồng bộ gần nhất (Skill Center hiển thị)

    # ---- thư mục ----
    @property
    def home(self):
        return Path(self.folder_getter())

    @property
    def root(self):
        return self.home / "workflows"

    def folder(self, slug):
        if not re.fullmatch(r"[a-z0-9-]{1,40}", str(slug or "")):
            raise WorkflowError("Workflow không hợp lệ.")
        path = self.root / slug
        if not (path / "workflow.json").is_file():
            if slug not in BUILTIN:
                raise WorkflowError("Không tìm thấy workflow.")
            self.ensure_default()
        return path

    def ensure_default(self):
        path = self.root / "wildlife"
        if not (path / "workflow.json").is_file():
            (path / "skills").mkdir(parents=True, exist_ok=True)
            self.write_json(path / "workflow.json", {k: v for k, v in DEFAULT.items() if k != "slug"})
        self.ensure_narration()
        self.ensure_universal()
        self.ensure_story()

    @staticmethod
    def _matches_upgrade_hashes(raw_text: str, hashes: tuple[str, ...]) -> bool:
        import hashlib
        stripped = raw_text.split("<!-- HANAMEDIA:", 1)[0].rstrip("\n")
        candidates = {
            hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:16],
            hashlib.sha256(stripped.encode("utf-8")).hexdigest()[:16],
            hashlib.sha256((stripped + "\n").encode("utf-8")).hexdigest()[:16],
        }
        return bool(candidates & set(hashes))

    def ensure_story(self):
        """Workflow "Kịch bản theo sườn": tạo lần đầu kèm 2 kỹ năng gốc + skill.json; file đã có thì KHÔNG ghi đè."""
        from . import story_skills as pack
        from .skillcenter import manifest as mf
        path = self.root / pack.SLUG
        if not (path / "workflow.json").is_file():
            self.write_json(path / "workflow.json", pack.WORKFLOW)
        for rel, text in pack.files().items():
            target = path / "skills" / rel
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="\n")
            elif rel in pack.UPGRADES:  # bản gốc cũ chưa sửa tay → bản mới
                try:
                    if self._matches_upgrade_hashes(target.read_text(encoding="utf-8"), pack.UPGRADES[rel]):
                        target.write_text(text, encoding="utf-8", newline="\n")
                except OSError:
                    pass
        for name, data in pack.manifests().items():
            folder = path / "skills" / name
            if folder.is_dir() and not (folder / mf.MANIFEST).exists():
                mf.write(folder, data)

    def ensure_universal(self):
        """Workflow "Universal" (8 module): tạo lần đầu kèm bộ kỹ năng gốc + file bài học; file đã có thì KHÔNG ghi đè."""
        from . import universal_skills as pack
        path = self.root / pack.SLUG
        if not (path / "workflow.json").is_file():
            self.write_json(path / "workflow.json", pack.WORKFLOW)
        lessons = path / "lessons.md"
        if not lessons.exists():
            lessons.write_text(pack.LESSONS_TEMPLATE, encoding="utf-8", newline="\n")
        for rel, text in pack.files().items():
            target = path / "skills" / rel
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="\n")
            elif rel in pack.UPGRADES:  # bản cũ chưa sửa tay → nâng lên bản mới (bản đã sửa tay giữ nguyên)
                try:
                    if self._matches_upgrade_hashes(target.read_text(encoding="utf-8"), pack.UPGRADES[rel]):
                        target.write_text(text, encoding="utf-8", newline="\n")
                except OSError:
                    pass
        (path / "skills" / ".builtin").write_text("4", encoding="utf-8")

    def lessons(self, slug="universal"):
        """Các bài học lỗi đã rút ra (chung cho mọi dự án của workflow Universal)."""
        text = self.read_tail(self.root / slug / "lessons.md", 20000)
        return [line[2:].strip() for line in text.splitlines() if line.startswith("- [")]

    def ensure_narration(self):
        """Workflow "Thoại phim": tạo lần đầu kèm bộ kỹ năng gốc; file đã có trên máy thì KHÔNG ghi đè (bản máy là bản chính)."""
        from . import narration_skills as pack
        path = self.root / pack.SLUG
        if not (path / "workflow.json").is_file():
            self.write_json(path / "workflow.json", pack.WORKFLOW)
        # Agent 1 dùng lại kỹ năng phân tích của workflow động vật (nếu đã nạp ở đó)
        source = self.root / "wildlife" / "skills" / "phan-tich-video-doi-thu"
        target = path / "skills" / "phan-tich-video-doi-thu"
        if source.is_dir() and not target.exists():
            shutil.copytree(source, target, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
        marker = path / "skills" / ".builtin"
        if marker.is_file():
            return
        for rel, text in pack.files().items():
            target = path / "skills" / rel
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="\n")
        marker.write_text("1", encoding="utf-8")

    @staticmethod
    def write_json(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, path)

    def load(self, slug):
        path = self.folder(slug)
        try:
            data = json.loads((path / "workflow.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {k: v for k, v in DEFAULT.items() if k != "slug"} if slug == "wildlife" else {}
        agents = data.get("agents") if isinstance(data.get("agents"), dict) else {}
        data["agents"] = {s: {"name": clean((agents.get(s) or {}).get("name"), 40) or SLOT_NAMES[s],
                              "role": clean((agents.get(s) or {}).get("role"), 60),
                              "skill": clean((agents.get(s) or {}).get("skill"), 80)} for s in SLOTS}
        data["slug"] = slug
        data["name"] = clean(data.get("name"), 60) or slug
        data["command"] = clean(data.get("command"), 300)
        data["description"] = clean(data.get("description"), 400)
        data["skills"] = self.skills(slug)
        data["requests"] = self.requests(slug)
        data["changelog"] = self.read_tail(path / "CHANGELOG.md", 4000)
        return data

    def list(self):
        self.ensure_default()
        items = []
        for path in sorted(self.root.iterdir()) if self.root.is_dir() else []:
            if (path / "workflow.json").is_file():
                try:
                    items.append(self.load(path.name))
                except WorkflowError:
                    continue
        items.sort(key=lambda w: (w["slug"] != "wildlife", w["name"].lower()))
        return items

    # ---- tạo / sửa ----
    def save(self, data):
        name = clean(data.get("name"), 60)
        if not name:
            raise WorkflowError("Đặt tên workflow.")
        slug = data.get("slug") or slugify(name)
        if not data.get("slug"):
            base, n = slug, 2
            while (self.root / slug).exists():
                slug, n = f"{base}-{n}", n + 1
        path = self.root / slug
        current = {}
        if (path / "workflow.json").is_file():
            current = json.loads((path / "workflow.json").read_text(encoding="utf-8"))
        agents = data.get("agents") if isinstance(data.get("agents"), dict) else current.get("agents", {})
        record = {"name": name, "builtin": bool(current.get("builtin")),
                  "command": clean(data.get("command", current.get("command")), 300),
                  "description": clean(data.get("description", current.get("description")), 400),
                  "agents": {s: {k: clean((agents.get(s) or {}).get(k), 80) for k in ("name", "role", "skill")} for s in SLOTS},
                  "updated": int(time.time())}
        (path / "skills").mkdir(parents=True, exist_ok=True)
        self.write_json(path / "workflow.json", record)
        return self.load(slug)

    def delete(self, slug):
        path = self.folder(slug)
        if slug in BUILTIN:
            raise WorkflowError("Không xóa workflow mặc định.")
        if self.running(slug):
            raise WorkflowError("Workflow đang chạy.")
        trash = self.home / "workflows-deleted" / f"{slug}-{int(time.time())}"
        trash.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(trash))  # không xóa hẳn: chuyển sang workflows-deleted/

    # ---- kỹ năng ----
    def skills(self, slug):
        base = self.root / slug / "skills"
        out = []
        for skill in sorted(base.glob("*/SKILL.md")) if base.is_dir() else []:
            text = skill.read_text(encoding="utf-8", errors="replace")
            match = re.search(r'^description:\s*"?(.*?)"?\s*$', text, re.M)
            out.append({"name": skill.parent.name, "description": (match.group(1) if match else "")[:200],
                        "chars": len(text), "updated": int(skill.stat().st_mtime)})
        return out

    def import_skills(self, slug, source, overwrite=False):
        """Chép kỹ năng từ một thư mục: chính nó có SKILL.md, hoặc các thư mục con có SKILL.md, hoặc file .zip.
        Giải nén / kiểm tra an toàn qua Skill Installer. Kỹ năng trùng tên mà nội dung khác: chỉ thay khi overwrite=True
        (bản cũ được chụp vào skillcenter/versions trước). Cách khuyên dùng: nhập qua AI Skill Center (bản nháp → kiểm thử
        → duyệt → phát hành)."""
        from .skillcenter import installer
        from .skillcenter.registry import Registry, tree_hash
        path = self.folder(slug)
        try:
            temp, found = installer.collect(source)
        except installer.InstallError as error:
            raise WorkflowError(str(error)) from None
        names = []
        try:
            plan = []
            for skill in found:
                name = installer.skill_name(skill, Path(str(source)).stem)
                problems = [p for p in installer.check_folder(skill) if not p.startswith("Tên thư mục kỹ năng")
                            and "frontmatter thiếu description" not in p.lower() and "thiếu description" not in p]
                if problems:
                    raise WorkflowError(f"Kỹ năng «{name}» không hợp lệ: " + "; ".join(problems[:4]))
                target = path / "skills" / name
                if target.exists() and tree_hash(target) != tree_hash(skill) and not overwrite:
                    raise WorkflowError(f"Kỹ năng «{name}» đã có và khác bản nhập. Xác nhận ghi đè (bản cũ được lưu "
                                        "trong Lịch sử phiên bản) hoặc nhập qua AI Skill Center.")
                plan.append((skill, name, target))
            registry = Registry(lambda: self.home)
            for skill, name, target in plan:
                if target.exists():
                    try:
                        from .skillcenter import manifest as mf
                        registry.snapshot(f"{slug}/{name}", mf.read(target, slug)[0]["version"], "Chụp trước khi nhập đè", "import")
                    except Exception as error:
                        raise WorkflowError(f"Không sao lưu được kỹ năng «{name}» trước khi nhập đè: {error}") from error
                staged = target.parent / f".staging_{name}_{os.getpid()}"
                backup_old = target.parent / f".backup_{name}_{os.getpid()}"
                shutil.rmtree(staged, ignore_errors=True)
                shutil.rmtree(backup_old, ignore_errors=True)
                shutil.copytree(skill, staged, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "node_modules"))
                try:
                    if target.exists():
                        os.replace(target, backup_old)
                    os.replace(staged, target)
                except Exception:
                    if backup_old.exists() and not target.exists():
                        try:
                            os.replace(backup_old, target)
                        except OSError:
                            pass
                    shutil.rmtree(staged, ignore_errors=True)
                    raise
                else:
                    if backup_old.exists():
                        shutil.rmtree(backup_old, ignore_errors=True)
                names.append(name)
        finally:
            if temp:
                shutil.rmtree(temp, ignore_errors=True)
        return names

    def remove_skill(self, slug, name):
        target = self.folder(slug) / "skills" / slugify(name)
        if target.is_dir():
            shutil.rmtree(target)

    def apply_managed_rules(self, slug):
        """Workflow Wildlife: ghi khối quy tắc nhận diện hành động vào SKILL.md của Agent Phân tích, Agent Viết prompt và
        Master (đúng các kỹ năng workflow.json gắn cho từng vai). Kỹ năng chưa nạp thì bỏ qua, lần sync sau sẽ ghi.
        Kịch bản theo sườn / Universal / workflow tự tạo: ghi khối viết prompt (kiểu đơn giản + cảnh kịch tính + mẫu Muse) vào
        kỹ năng viết prompt."""
        from . import agent_rules
        if slug in agent_rules.PROMPT_SKILLS:
            target = self.root / slug / "skills" / agent_rules.PROMPT_SKILLS[slug] / "SKILL.md"
            return int(agent_rules.apply_block(target, "prompt"))
        if slug != "wildlife":
            if slug in BUILTIN:
                return 0
            # Workflow tự tạo: kỹ năng ở vai «Agent 2» là kỹ năng viết prompt → cũng nhận khối viết prompt đã nâng cấp.
            name = (self.load(slug).get("agents", {}).get("writer") or {}).get("skill")
            return int(bool(name) and agent_rules.apply_block(self.root / slug / "skills" / slugify(name) / "SKILL.md", "prompt"))
        agents = self.load(slug)["agents"]
        changed = 0
        for role, slot in (("analyst", "analyst"), ("writer", "writer"), ("conductor", "conductor")):
            name = agents[slot]["skill"]
            if name and agent_rules.apply_block(self.root / slug / "skills" / name / "SKILL.md", role):
                changed += 1
        return changed

    def refresh_all(self, stop_event=None):
        """Khi mở app (bản mới): nâng cấp toàn bộ kỹ năng workflow lên V3.0/V4.0 (có sao lưu bản cũ), ghi khối quy tắc
        mới nhất và tự đồng bộ cả kỹ năng workflow lẫn 17 Skill Engine V3 sang Claude Code / Codex trên máy khách."""
        from .skillcenter.v3.workflow_bridge import sync_v3_skills_to_targets, upgrade_workflow_skills

        if stop_event is not None and stop_event.is_set():
            return []
        self.ensure_default()
        changed = []
        for path in sorted(self.root.glob("*/workflow.json")):
            if stop_event is not None and stop_event.is_set():
                return changed
            slug = path.parent.name
            try:
                rules_changed = self.apply_managed_rules(slug)
                v3_changed = upgrade_workflow_skills(self, slug, stop_event=stop_event)
                if rules_changed or v3_changed:
                    if stop_event is None or not stop_event.is_set():
                        self.sync(slug)
                    changed.append(slug)
            except (OSError, WorkflowError, ValueError):
                continue
        if stop_event is None or not stop_event.is_set():
            try:
                sync_v3_skills_to_targets(self.home, self.sync_targets(), stop_event=stop_event)
            except (OSError, ValueError):
                pass
        return changed

    def sync_targets(self):
        """Chỗ Claude Code / Codex / Gemini CLI đọc kỹ năng: <HanaMedia>/.claude/skills, <HanaMedia>/.agents/skills
        (Codex & Gemini CLI chuẩn mở), <HanaMedia>/.gemini/skills (Gemini CLI) và ~/.codex/skills (Codex bản cũ)."""
        return [("claude", self.home / ".claude" / "skills"), ("agents", self.home / ".agents" / "skills"),
                ("gemini", self.home / ".gemini" / "skills"), ("codex", Path.home() / ".codex" / "skills")]

    def sync(self, slug):
        """Chép bản gốc kỹ năng sang chỗ Claude Code / Codex / Gemini CLI đọc, đóng gói zip cho Claude desktop.
        Bản sao người dùng đã sửa tay KHÔNG bị ghi đè (xung đột → chờ duyệt trong AI Skill Center). Kỹ năng Disabled không
        được chép (bản sao cũ do tool tạo được gỡ)."""
        from .skillcenter import installer
        from .skillcenter import manifest as mf
        path = self.folder(slug)
        try:
            self.apply_managed_rules(slug)
        except (OSError, WorkflowError):
            pass
        done = {"claude": 0, "codex": 0, "gemini": 0, "zip": 0}
        dist = path / "dist"
        dist.mkdir(exist_ok=True)
        skills = [s.parent for s in sorted((path / "skills").glob("*/SKILL.md"))]
        report = installer.sync_skills(skills, self.sync_targets(), self.home / "skillcenter" / "sync.json",
                                       self.home / "skillcenter" / "backups", slug)
        self.last_sync = report
        for name in {s.name for s in skills}:
            items = [r for r in report if r["skill"] == name and r["status"] in ("copied", "unchanged")]
            done["claude"] += any(r["target"] == "claude" for r in items)
            done["codex"] += any(r["target"] in ("agents", "codex") for r in items)
            done["gemini"] += any(r["target"] in ("gemini", "agents") for r in items)
        for src in skills:
            if mf.read(src, slug)[0].get("state") == "Disabled":
                (dist / f"{src.name}.zip").unlink(missing_ok=True)
                continue
            with zipfile.ZipFile(dist / f"{src.name}.zip", "w", zipfile.ZIP_DEFLATED) as z:
                for file in src.rglob("*"):
                    if file.is_file():
                        z.write(file, f"{src.name}/{file.relative_to(src).as_posix()}")
            done["zip"] += 1
        return done

    # ---- yêu cầu thay đổi ----
    def requests(self, slug):
        text = self.read_tail(self.root / slug / "requests.md", 20000)
        return [block.strip() for block in re.split(r"\n(?=## )", text) if block.strip().startswith("## ")]

    def add_request(self, slug, text, target=""):
        path = self.folder(slug)
        text = clean(text, MAX_REQUEST)
        if not text:
            raise WorkflowError("Nhập nội dung cần thay đổi.")
        target = clean(target, 80)
        entry = f"## {time.strftime('%Y-%m-%d %H:%M')}" + (f" · kỹ năng: {target}" if target else "") + f"\n{text}\n\n"
        with open(path / "requests.md", "a", encoding="utf-8") as handle:
            handle.write(entry)
        return self.requests(slug)

    def report_error(self, slug, text, context=""):
        """Người dùng báo lỗi video: thành một yêu cầu thay đổi mang nhãn «LỖI VIDEO». Lần chạy "chỉ áp dụng yêu cầu"
        (hoặc lần chạy kế) AI chẩn đoán module gây lỗi, sửa kỹ năng và ghi bài học chung."""
        text = clean(text, MAX_REQUEST - 2000)
        if not text:
            raise WorkflowError("Mô tả lỗi bạn thấy trong video.")
        body = "LỖI VIDEO: " + text + (f"\nBối cảnh: {clean(context, 1800)}" if context else "")
        return self.add_request(slug, body, "adaptive-quality-control" if slug == "universal" else "")

    def clear_requests(self, slug):
        path = self.folder(slug)
        (path / "requests.md").unlink(missing_ok=True)

    @staticmethod
    def read_tail(path, limit):
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return text[-limit:]

    # ---- chạy bằng Claude Code / Codex / Gemini CLI ----
    @staticmethod
    def engines():
        from .agent_cli import find
        return {"claude": bool(find("claude")), "codex": bool(find("codex")), "gemini": bool(find("gemini"))}

    def prompt(self, slug, mode, task=None):
        """task: các dòng việc cụ thể của lần chạy này (vd «Kịch bản theo sườn»: sườn đã chọn trong thư viện + chủ đề) —
        thay cho bước «lấy video ở input/» (workflow không cần video)."""
        data = self.load(slug)
        rel = f"workflows/{slug}"
        roles = "; ".join(f"{SLOT_NAMES[s]} = {a['skill'] or '—'} ({a['role'] or a['name']})" for s, a in data["agents"].items())
        lines = [
            f"Bạn đang làm việc trong thư mục HanaMedia. Workflow: «{data['name']}».",
            f"Bản gốc các kỹ năng của workflow nằm ở {rel}/skills/<tên kỹ năng>/SKILL.md. Vai các agent: {roles}.",
            "",
            f"BƯỚC 1 — YÊU CẦU THAY ĐỔI: đọc {rel}/requests.md (nếu có).",
            f"- Với từng mục: sửa ĐÚNG phần được yêu cầu trong file SKILL.md liên quan ở {rel}/skills/ (không viết lại phần khác,"
            " giữ nguyên định dạng file, giữ khối frontmatter name/description).",
            f"- Ghi tóm tắt đã sửa gì, ở file nào vào cuối {rel}/CHANGELOG.md (kèm ngày giờ).",
            f"- Chuyển các mục đã xử lý từ requests.md sang cuối {rel}/requests-done.md rồi xóa chúng khỏi requests.md.",
            "- Không có requests.md hoặc file trống thì bỏ qua bước này.",
            "",
        ]
        if slug == "universal":
            from . import universal_skills as pack
            lines[7:7] = [
                f"- Mục nào bắt đầu bằng nhãn «LỖI VIDEO» là LỖI NGƯỜI DÙNG BÁO về một video Muse đã tạo. Với từng mục: "
                f"(1) chẩn đoán lỗi do module nào (xem kỹ năng {pack.QC}); (2) sửa ĐÚNG SKILL.md của module đó để lỗi "
                f"không lặp lại; (3) thêm một dòng vào mục «Luật hiện hành» của {pack.LESSONS} theo mẫu trong file "
                "(gộp nếu trùng ý với luật đã có, giữ file ngắn gọn); (4) ghi vào CHANGELOG.md module nào đã sửa và vì sao.",
            ]
        if mode == "apply":
            lines.append("BƯỚC 2 — CHỈ sửa kỹ năng theo yêu cầu, KHÔNG chạy workflow. Trả lời ngắn gọn đã sửa những gì.")
        else:
            source = ["- VIỆC CỦA LẦN CHẠY NÀY (KHÔNG cần video, KHÔNG đọc input/):", *[f"  {t}" for t in task]] if task else [
                "- Video / dữ liệu vào: thư mục input/ ; kết quả: output/ (theo quy ước trong kỹ năng). Chỉ làm dự án đang "
                "có trong input/, KHÔNG đọc kết quả của dự án cũ trong output/ và KHÔNG tạo thêm thư mục thừa bên ngoài output/<ten>/."]
            lines += [
                f"BƯỚC 2 — CHẠY WORKFLOW: {data['command'] or 'chạy kỹ năng điều phối của workflow này'}.",
                f"- Dùng các kỹ năng trong {rel}/skills/ (đọc SKILL.md của kỹ năng tương ứng khi cần gọi nó).",
                *source,
                "- Trong file JSON kết quả cho tool, thêm trường \"character\": tên nhân vật chính (tiếng Việt) để tool đặt "
                "tên thư mục kết quả theo nhân vật.",
                "- MỌI file kết quả (phân tích, prompt, hanamedia_<ten>.json, kịch bản) ghi vào output/<ten>/ — KHÔNG ghi kết quả vào "
                "input/ (input/ chỉ để đọc video và gói _pack của tool). Trong hanamedia_<ten>.json ghi rõ \"aspect\" (tỷ lệ khung hình) "
                "và mỗi cảnh của \"scenes\" phải có \"scene\", \"aspect\", \"duration\" (số giây) và \"prompt\" (tiếng Anh).",
                "- THÔNG SỐ VIDEO TRONG TỪNG PROMPT (bắt buộc): Mỗi prompt trong scenes[].prompt (và file .txt) PHẢI ghi kèm cả thông số "
                "tỷ lệ khung hình và thời lượng ngay ở cuối prompt theo mẫu tiếng Anh tự nhiên: "
                "«Aspect ratio <16:9|9:16|1:1>, duration <số> seconds.» (lấy đúng tỷ lệ từ input/<ten>_pack/video_spec.json hoặc yêu cầu/brief, "
                "mặc định 16:9; thời lượng theo từng cảnh 2–10 giây, mặc định 8 seconds).",
                "- CHỈ TẠO PROMPT — KHÔNG TẠO ẢNH (bắt buộc cho mọi workflow): Chỉ phân tích dữ liệu và xuất prompt văn bản / kịch bản "
                "(.json, .md, .txt, .srt). TUYỆT ĐỐI KHÔNG tự tạo hình ảnh, KHÔNG gọi công cụ tạo ảnh (AI/MCP/API), KHÔNG chạy "
                "Python/Pillow/FFmpeg/ImageMagick vẽ hay cắt xuất file ảnh (.png, .jpg, .webp) và KHÔNG tạo thư mục anh-tham-chieu/ trong output/.",
                f"- Trong lúc chạy, ghi tiến độ vào output/_status/{slug}.json dạng "
                '{"agents": {"<tên kỹ năng>": "working|done|error"}, "item": "<video/việc đang làm>", "percent": 0-100, '
                '"note": "<một câu>"} — cập nhật mỗi khi chuyển bước.',
                "- Không hỏi lại người dùng giữa chừng.",
            ]
            if slug == "wildlife":
                lines.append("- Cảnh khó (hai con áp sát / giao nhau / bị che / chưa rõ chủ thể, hướng, kết quả tiếp xúc): xin xem kỹ theo "
                             "input/<ten>_pack/REVIEW.md (review_request.json → HanaMedia trích ảnh → review_conclusions.json), phân biệt "
                             "«lao về phía» / «chạm» / «bắt giữ», điểm tiếp xúc bị che = «chưa xác định tiếp xúc». Chỉ báo xong bước phân tích "
                             "khi mọi yêu cầu có kết luận; Agent Viết prompt đọc review_handoff.md và giữ đúng mức chắc chắn.")
            if slug == "universal":
                from . import universal_skills as pack
                lines.append(pack.REFERENCE_RULE)
            brief = self.brief(slug)
            if brief:
                lines.append("- THIẾT LẬP LẦN CHẠY NÀY (cũng lưu ở " + f"{rel}/brief.json): "
                             + "; ".join(f"{k} = {v}" for k, v in brief.items() if v) + ".")
        return "\n".join(lines)

    def brief(self, slug):
        try:
            data = json.loads((self.root / slug / "brief.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k)[:30]: clean(v, 600) for k, v in data.items()} if isinstance(data, dict) else {}

    def save_brief(self, slug, data):
        path = self.folder(slug)
        record = {str(k)[:30]: clean(v, 600) for k, v in (data or {}).items()}
        self.write_json(path / "brief.json", record)
        return record

    def open_chat(self, slug, engine, project=""):
        """Mở cửa sổ trò chuyện Claude Code / Codex / Gemini CLI (chế độ tương tác) và gửi sẵn lệnh chạy workflow: người dùng xem
        từng bước, trả lời / trò chuyện tiếp ngay trong cửa sổ đó. Trả về process (Windows) hoặc None (Mac/Linux)."""
        from .agent_cli import ENGINE_NAMES, ENGINES, WINDOWS, find, open_terminal
        if engine not in ENGINES:
            raise WorkflowError("Chọn Claude Code, Codex hoặc Gemini CLI.")
        exe = find(engine)
        if not exe:
            raise WorkflowError(f"Máy chưa có {ENGINE_NAMES[engine]}.")
        self.folder(slug)
        self.sync(slug)
        (self.home / "output" / "_status").mkdir(parents=True, exist_ok=True)
        runs = self.root / slug / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        prompt_file = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-lenh.md"
        prompt_file.write_text(self.prompt(slug, "run"), encoding="utf-8")
        rel = prompt_file.relative_to(self.home).as_posix()
        short = (f"Đây là lệnh tự động từ tool HanaMedia" + (f" cho DỰ ÁN «{project}» (video input/{project}.*; kết quả vào "
                                                                f"output/{project}/)" if project else "") +
                 f". Đọc file {rel} và làm đúng theo hướng dẫn trong đó, chạy liền một mạch tới khi xong rồi báo ngắn gọn.")
        model = model_for(engine, self.home)
        if engine == "claude":
            args = ([exe, "--permission-mode", "acceptEdits", "--allowedTools", CLAUDE_TOOLS, "--add-dir", str(self.home)]
                    + CLAUDE_NO_MCP + (["--model", model] if model else []))
        elif engine == "gemini":
            args = [exe, "--approval-mode", "auto_edit"] + (["-m", model] if model else [])
        else:
            args = [exe, "-s", "workspace-write", "-a", "on-request", "-C", str(self.home)] + (["-m", model] if model else [])
        args.append(short)
        if WINDOWS:
            process = subprocess.Popen(args, cwd=str(self.home), env=run_env(),
                                       creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        else:
            quote = lambda value: "'" + str(value).replace("'", "'\\''") + "'"
            open_terminal(f"cd {quote(self.home)} && ENABLE_CLAUDEAI_MCP_SERVERS=false " + " ".join(quote(a) for a in args),
                          f"HanaMedia - {ENGINE_NAMES[engine]}")
            process = None
        self.chats[slug] = {"process": process, "engine": engine, "started": time.time(), "prompt": str(prompt_file)}
        return process

    def running(self, slug):
        run = self.runs.get(slug)
        return bool(run and run["process"].poll() is None)

    def run(self, slug, engine, mode="run", task=None, after=None, label=""):
        """task: việc cụ thể của lần chạy (xem prompt); after(code): gọi khi chạy xong (vd kiểm kịch bản theo sườn)."""
        from .agent_cli import ENGINE_NAMES, ENGINES, find
        if engine not in ENGINES:
            raise WorkflowError("Chọn Claude Code, Codex hoặc Gemini CLI.")
        if mode not in ("run", "apply"):
            raise WorkflowError("Thao tác không hợp lệ.")
        if mode == "apply" and not self.requests(slug):
            raise WorkflowError("Chưa có yêu cầu nào để áp dụng: nhập yêu cầu vào ô «Yêu cầu thay đổi» rồi bấm «Gửi yêu cầu» "
                                "(hoặc bấm thẳng «Chỉ áp dụng yêu cầu», tool tự gửi nội dung trong ô).")
        exe = find(engine)
        if not exe:
            raise WorkflowError(f"Máy chưa cài {ENGINE_NAMES[engine]} (lệnh {engine}). Dùng nút Chép lệnh để chạy tay.")
        with self.lock:
            if self.running(slug):
                raise WorkflowError("Workflow này đang chạy.")
            path = self.folder(slug)
            self.sync(slug)
            (self.home / "input").mkdir(parents=True, exist_ok=True)
            (self.home / "output" / "_status").mkdir(parents=True, exist_ok=True)
            if mode == "run":  # tiến độ của lần trước: không hiện lại 100% khi lần mới vừa bắt đầu
                try:
                    (self.home / "output" / "_status" / f"{slug}.json").unlink(missing_ok=True)
                except OSError:
                    pass
            prompt = self.prompt(slug, mode, task)
            model = model_for(engine, self.home)
            if engine == "claude":
                # chỉ đọc / ghi file, gọi kỹ năng, chạy python / ffmpeg và vài lệnh xem thư mục — không toàn quyền shell
                # stream-json: thấy từng bước Claude làm trong nhật ký / cửa sổ xem (text thường chỉ in khi xong hẳn)
                args = [exe, "-p", "--permission-mode", "acceptEdits", "--allowedTools", CLAUDE_TOOLS,
                        "--add-dir", str(self.home), *CLAUDE_NO_MCP, "--output-format", "stream-json", "--verbose"]
                if model:
                    args += ["--model", model]
            elif engine == "gemini":
                # Gemini CLI headless mode: -p "" nối với stdin, stream-json xuất từng bước vào nhật ký
                args = [exe, "-p", "", "--output-format", "stream-json", "--approval-mode", "auto_edit"]
                if model:
                    args += ["-m", model]
            else:
                # bản Codex mới bỏ --full-auto: chạy không hỏi, chỉ ghi được trong thư mục HanaMedia
                # --json: từng sự kiện một dòng → app dịch ra tiếng Việt dễ hiểu (không hiện dòng lệnh khó đọc)
                args = [exe, "exec", "--json", "-s", "workspace-write", *codex_safe_args(), "--skip-git-repo-check",
                        "-C", str(self.home)]
                if model:
                    args += ["-m", model]
                args.append("-")
            runs = path / "runs"
            runs.mkdir(exist_ok=True)
            log_path = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-{engine}-{mode}.log"
            log = open(log_path, "w", encoding="utf-8", errors="replace")
            log.write(f"# {ENGINE_NAMES[engine]} · {'chỉ sửa kỹ năng' if mode == 'apply' else 'chạy workflow'}"
                      f" · bắt đầu {time.strftime('%H:%M:%S %d/%m/%Y')}\n\n")
            log.flush()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                process = subprocess.Popen(args, cwd=str(self.home), stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           creationflags=flags, text=True, encoding="utf-8", errors="replace", env=run_env())
            except Exception:
                log.close()
                raise
            try:
                process.stdin.write(prompt)
                process.stdin.close()
            except OSError:
                pass
            reader = threading.Thread(target=pump_stream, args=(process.stdout, log, line_parser_for(engine)),
                                      daemon=True)
            self.runs[slug] = {"process": process, "log": log_path, "engine": engine, "mode": mode,
                               "started": time.time(), "handle": log, "label": clean(label, 200)}
            reader.start()
            threading.Thread(target=self._finish, args=(slug, process, log, mode, after, reader), daemon=True).start()
        return self.status(slug)

    def _finish(self, slug, process, log, mode, after=None, reader=None):
        try:
            process.wait()
            if reader is not None:
                reader.join(timeout=5)
            elif process.stdout is not None:
                time.sleep(.3)  # để luồng đọc stream-json ghi nốt dòng cuối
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
        try:
            self.sync(slug)  # AI vừa sửa kỹ năng gốc → chép lại cho Claude Code / Codex / zip
        except (OSError, WorkflowError):
            pass
        if mode == "run":
            from . import claude_bridge
            try:
                claude_bridge.rescue_results(self.home, settle=0)  # kết quả ghi nhầm vào input/ → output/<ten>/
            except OSError:
                pass
        if after:
            try:
                after(process.returncode)
            except Exception:  # noqa: BLE001 — bước kiểm sau khi chạy không được làm hỏng luồng nền
                pass

    def stop(self, slug):
        run = self.runs.get(slug)
        if run and run["process"].poll() is None:
            kill_tree(run["process"])
        return self.status(slug)

    def status(self, slug):
        run = self.runs.get(slug)
        info = {"running": False, "engine": "", "mode": "", "log": "", "code": None, "started": None}
        if run:
            info.update(running=run["process"].poll() is None, engine=run["engine"], mode=run["mode"], label=run.get("label", ""),
                        code=run["process"].poll(), started=run["started"], log=self.read_tail(run["log"], 6000))
            if info["code"] == 0:
                reason = blocked_reason(self.read_tail(run["log"], 20000))
                if reason:  # thoát mã 0 nhưng không làm được gì: báo lỗi thay vì «Thành công»
                    info.update(code=1, error=reason)
        status_file = self.home / "output" / "_status" / f"{slug}.json"
        try:
            info["progress"] = json.loads(status_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info["progress"] = None
        return info

    def board(self, slug):
        """Tiến độ cho không gian 3D (cùng dạng bảng của workflow động vật): đọc output/_status/<slug>.json."""
        data = self.load(slug)
        progress = self.status(slug).get("progress") or {}
        states = progress.get("agents") if isinstance(progress.get("agents"), dict) else {}
        running = self.running(slug)
        stages = {"tool": "done"}
        for slot in SLOTS:
            skill = data["agents"][slot]["skill"]
            value = str(states.get(skill) or states.get(slot) or "")
            stages[slot] = value if value in ("working", "done", "error") else ("working" if running and slot == "conductor" else "waiting")
        if not progress and not running:
            return []
        percent = progress.get("percent")
        item = {"name": clean(progress.get("item"), 40) or data["name"], "video": clean(progress.get("note"), 120),
                "stages": stages, "studio": {"total": 0, "done": 0, "running": 0, "error": 0, "waiting": 0},
                "percent": int(percent) if isinstance(percent, (int, float)) else
                round(100 * sum(1 for s in SLOTS if stages[s] == "done") / len(SLOTS)), "updated": time.time()}
        return [item]
