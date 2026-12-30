"""Agent QC ảnh chạy bằng Claude Code / Codex CLI trên máy (đăng nhập của chính CLI, không cần khóa API).

Mỗi lượt QC: một thư mục tạm chứa ảnh (1.jpg = ảnh cần soát, 2.jpg… = Master) và SKILL.md (kỹ năng kiểm duyệt ảnh).
- Codex: `codex exec` chỉ đọc (-s read-only), ảnh đính kèm bằng --image, câu trả lời cuối ghi ra file.
- Claude Code: `claude -p` chỉ được dùng công cụ Read (đọc ảnh trong thư mục tạm), kết quả JSON.
CLI lỗi / hết giờ → ValueError (QC ghi lỗi, KHÔNG tự gọi lại).
"""
import json
import subprocess
from pathlib import Path

from .agent_cli import FLAGS, find, model_for

ENGINES = ("claude", "codex", "gemini")
NAMES = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}
TIMEOUT = 600
SKILL_NAME = "reference-image-qc"


def skill_text(role, checklist, output):
    return f"""---
name: {SKILL_NAME}
description: Kiểm duyệt ảnh tham chiếu (ảnh Master nhân vật nhiều góc, ảnh storyboard cảnh) như một QC chuyên nghiệp và trả về báo cáo JSON.
---

# Kỹ năng: QC ảnh tham chiếu

{role}

## Quy trình
1. Mở và xem kỹ từng ảnh được giao (1.jpg là ảnh cần kiểm duyệt; 2.jpg, 3.jpg… là ảnh Master đúng của nhân vật).
2. Xác định số khung / số góc trong ảnh 1, đánh số khung trái→phải, trên→dưới.
3. Soát từng khung theo danh mục bên dưới; so từng nhân vật với ảnh Master tương ứng.
4. Chỉ báo lỗi có thật, ghi rõ khung và vị trí. Không sửa, không tạo file, không chạy lệnh nào khác.
5. Trả lời đúng định dạng JSON ở cuối.

## Danh mục
{checklist}

## Định dạng trả lời
{output}
"""


def pick(engine, finder=find):
    """'cli' = Claude Code → Codex → Gemini CLI. Trả (engine, đường dẫn) hoặc ValueError."""
    order = ENGINES if engine == "cli" else (engine,)
    for name in order:
        exe = finder(name)
        if exe:
            return name, exe
    if engine == "cli":
        raise ValueError("Máy chưa cài Claude Code, Codex hoặc Gemini CLI. Vào Không gian Agent › Kiểm tra máy để cài và đăng nhập, "
                         "hoặc chọn AI dùng khóa API cho Agent QC.")
    raise ValueError(f"Máy chưa cài {NAMES[engine]}. Vào Không gian Agent › Kiểm tra máy để cài và đăng nhập.")


def command(engine, exe, images, answer_file, model=""):
    if engine == "codex":
        from .workflows import codex_safe_args
        args = [exe, "exec", "--skip-git-repo-check", "-s", "read-only", *codex_safe_args(), "-C", ".",
                "--image", ",".join(images), "--output-last-message", str(answer_file)]
        return args + (["-m", model] if model else []) + ["-"]
    if engine == "gemini":
        args = [exe, "-p", "", "--output-format", "json", "--approval-mode", "plan"]
        return args + (["-m", model] if model else [])
    args = [exe, "-p", "--output-format", "json", "--allowedTools", "Read", "--permission-mode", "default",
            "--strict-mcp-config"]  # QC chỉ xem ảnh: không dùng MCP / connector của tài khoản
    return args + (["--model", model] if model else [])


def instruction(question, images):
    listing = ", ".join(images)
    return (f"Dùng kỹ năng {SKILL_NAME} trong file SKILL.md ở thư mục hiện tại để kiểm duyệt ảnh. Các file ảnh: {listing} "
            f"(ẢNH 1 = {images[0]}). Mở và xem từng ảnh trước khi kết luận.\n\n{question}")


def answer_of(engine, result, answer_file):
    output = (result.stdout or "") + (result.stderr or "")
    if engine == "codex":
        text = answer_file.read_text(encoding="utf-8", errors="replace").strip() if answer_file.is_file() else ""
        if result.returncode != 0 or not text:
            raise ValueError(f"Codex QC lỗi (mã {result.returncode}): {tail(output)}")
        return text
    if engine == "gemini":
        raw = (result.stdout or "").strip()
        if result.returncode != 0:
            raise ValueError(f"Gemini CLI QC lỗi (mã {result.returncode}): {tail(output)}")
        if not raw:
            raise ValueError(f"Gemini CLI QC không trả về kết quả: {tail(output)}")
        try:
            data = json.loads(raw)
        except ValueError:
            try:
                data = json.loads(raw.splitlines()[-1])
            except (ValueError, IndexError):
                return raw
        if isinstance(data, dict):
            if data.get("error"):
                raise ValueError(f"Gemini CLI QC lỗi: {tail(str(data.get('error')))}")
            resp = data.get("response") or data.get("result")
            if resp:
                return str(resp)
        return raw
    try:
        data = json.loads((result.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise ValueError(f"Claude Code QC lỗi (mã {result.returncode}): {tail(output)}") from None
    if result.returncode != 0 or data.get("is_error") or not data.get("result"):
        raise ValueError(f"Claude Code QC lỗi: {tail(str(data.get('result') or output))}")
    return str(data["result"])


def tail(text, limit=300):
    text = " ".join(str(text or "").split())
    if any(word in text.lower() for word in ("login", "log in", "logged", "auth", "unauthorized", "401")):
        return "CLI chưa đăng nhập. Vào Không gian Agent › Kiểm tra máy để đăng nhập. " + text[-160:]
    return text[-limit:] or "không có thông báo lỗi."


def run_tree(args, *, input, timeout, capture_output=True, **kw):
    """subprocess.run nhưng hết giờ thì dừng cả cây tiến trình: claude / codex / gemini trên Windows là file .cmd, chỉ tắt
    cmd.exe thì AI vẫn chạy, giữ ống dữ liệu và lệnh chờ mãi không trả về."""
    from .workflows import kill_tree
    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    try:
        out, err = process.communicate(input, timeout=timeout)
    except BaseException:
        kill_tree(process)
        try:
            process.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise
    return subprocess.CompletedProcess(args, process.returncode, out, err)


def run(engine, question, folder, images, skill, finder=find, runner=run_tree, home=None, env=None, timeout=TIMEOUT):
    """Chạy QC trong `folder` (đã chứa ảnh). Trả {"answer", "model"}."""
    engine, exe = pick(engine, finder)
    folder = Path(folder)
    (folder / "SKILL.md").write_text(skill, encoding="utf-8", newline="\n")
    answer_file = folder / "answer.txt"
    args = command(engine, exe, images, answer_file, model_for(engine, home) if home else "")
    if env is None:
        from .workflows import run_env
        env = run_env()
    try:
        result = runner(args, cwd=str(folder), input=instruction(question, images), capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=timeout, creationflags=FLAGS, env=env)
    except subprocess.TimeoutExpired:
        raise ValueError(f"{NAMES[engine]} QC quá {timeout // 60} phút, đã dừng.") from None
    except OSError as error:
        raise ValueError(f"Không chạy được {NAMES[engine]}: {error}") from None
    return {"answer": answer_of(engine, result, answer_file), "model": NAMES[engine] + " CLI"}
