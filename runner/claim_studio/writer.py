"""Claude viết kịch bản và prompt cho Claim Studio, qua Claude CLI (`claude -p`) trên chính máy chạy tool.

Luồng:
1. propose(sample): Claude đọc kịch bản mẫu, đề xuất 10 ý (mã 01–10). Người dùng duyệt trên tool.
2. draft(sample, idea): Claude viết dự án theo đúng ý đã duyệt, trả về JSON đúng định dạng du_an.json.
   Tool kiểm tra JSON bằng bộ xác thực của Claim Studio; sai thì gửi lại lỗi cho Claude, tối đa 2 lần.
3. create_project(...): ghi du_an.json và Lời thoại.md, xuất prompt vào Prompt/.

Không có khóa API nào được ghi vào code hay log. Claude CLI dùng tài khoản đã đăng nhập trên máy.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Callable

from . import prompts as P
from .project import Project, ProjectError, safe_project_name

MAX_ATTEMPTS = 3
CLI_TIMEOUT_SECONDS = 900


class WriterError(RuntimeError):
    pass


PROPOSE_TEMPLATE = """Bạn là biên kịch video claim. Đọc kịch bản mẫu dưới đây, tóm tắt ngắn (ngôi kể, giọng, nhịp, cấu trúc, cảm xúc cuối), rồi đề xuất ĐÚNG 10 ý mới.

Yêu cầu cho mỗi ý, trình bày theo đúng tiêu đề "## 01" đến "## 10":
- Nội dung: tên ý, câu mở, 2-3 câu thoại mẫu, tình tiết chính.
- Mục đích: dành cho ai, muốn họ cảm thấy gì.
- Giọng kể: ngôi kể, nhịp đọc, cảm xúc, thời lượng dự kiến.
- Style hình: nét vẽ, nhân vật, màu, ánh sáng, một prompt mẫu ngắn bằng tiếng Anh.

10 ý phải khác nhau về tình huống, xung đột và cách kết. Học cấu trúc và nhịp của mẫu, không chép câu, tên riêng hay tình tiết. Viết tiếng Việt. Không viết gì ngoài nội dung đề xuất.

KỊCH BẢN MẪU:
<<<
{sample}
>>>
"""

DRAFT_TEMPLATE = """Bạn là biên kịch video claim. Viết dự án hoàn chỉnh theo ý đã được duyệt dưới đây, dùng đúng giọng và nhịp của kịch bản mẫu.

TRẢ VỀ DUY NHẤT MỘT JSON OBJECT, không kèm chữ nào khác, không dùng khối mã markdown. Cấu trúc bắt buộc:
- "ten": tên dự án, tiếng Việt, ngắn.
- "ngon_ngu": "vi".
- "cong_cu": "veo3".
- "ti_le": "16:9".
- "style": mô tả style hình bằng tiếng Anh (nét vẽ, màu, ánh sáng, tâm trạng).
- "tranh": những thứ cấm trong hình bằng tiếng Anh.
- "nhan_vat": object, khóa là mã nhân vật viết hoa không dấu (ví dụ "CO_GAI"), giá trị là mô tả ngoại hình tiếng Anh.
- "canh": mảng các cảnh. Mỗi cảnh là object có:
  - "loi": lời thoại tiếng Việt của cảnh.
  - "giay": số giây, từ 3 đến 5 (cảnh cho Veo 3 nên dưới 8 giây).
  - "nhan_vat": mảng mã nhân vật có trong cảnh.
  - "bieu_cam": biểu cảm và hành động nhân vật, tiếng Anh.
  - "boi_canh": bối cảnh, tiếng Anh.
  - "goc_may": góc máy, tiếng Anh.
  - "hanh_dong": hành động, tiếng Anh.
  - "may_quay": chuyển động máy quay, tiếng Anh.

Số cảnh khoảng 8 đến 14. Lời thoại mỗi cảnh phải vừa với số giây đã chọn.

Ý ĐÃ DUYỆT:
<<<
{idea}
>>>

KỊCH BẢN MẪU (để học giọng và nhịp):
<<<
{sample}
>>>
{feedback}"""


def claude_cli(prompt: str, *, find=None, run=subprocess.run) -> str:
    """Gửi prompt cho Claude CLI qua stdin, trả về văn bản trả lời."""
    if find is None:
        from ..agent_cli import find as find_cli
        find = find_cli
    exe = find("claude")
    if not exe:
        raise WriterError("Máy chưa cài Claude Code CLI. Cài Claude Code rồi đăng nhập, sau đó thử lại.")
    try:
        done = run([exe, "-p", "Làm theo hướng dẫn trong đầu vào."], input=prompt, capture_output=True,
                   text=True, encoding="utf-8", errors="replace", timeout=CLI_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise WriterError("Claude trả lời quá lâu, đã dừng. Thử lại hoặc rút ngắn kịch bản mẫu.") from error
    if done.returncode != 0:
        tail = (done.stderr or done.stdout or "").strip()[-400:]
        raise WriterError(f"Claude CLI lỗi (mã {done.returncode}). {tail}")
    text = (done.stdout or "").strip()
    if not text:
        raise WriterError("Claude không trả lời gì. Kiểm tra đã đăng nhập Claude Code chưa.")
    return text


def propose(sample: str, *, cli=claude_cli) -> str:
    sample = (sample or "").strip()
    if len(sample) < 40:
        raise WriterError("Kịch bản mẫu quá ngắn. Dán cả kịch bản vào.")
    return cli(PROPOSE_TEMPLATE.format(sample=sample))


def ideas_block(text: str, number: str) -> str:
    """Lấy đoạn của ý có mã `number` (ví dụ '03') từ kết quả đề xuất."""
    if not re.fullmatch(r"\d{1,2}", str(number).strip()):
        raise WriterError("Mã ý phải là số, ví dụ 03.")
    code = f"{int(number):02d}"
    match = re.search(rf"^##\s*{code}\b.*?(?=^##\s*\d{{2}}\b|\Z)", text, re.M | re.S)
    if not match:
        raise WriterError(f"Không thấy ý {code} trong kết quả đề xuất.")
    return match.group(0).strip()


def parse_json_object(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise WriterError("Claude không trả về JSON.")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as error:
        raise WriterError(f"JSON không đọc được: {error}") from error
    if not isinstance(data, dict):
        raise WriterError("JSON phải là một object.")
    return data


def draft(sample: str, idea: str, *, cli=claude_cli) -> dict:
    """Viết dự án theo ý đã duyệt. Kiểm tra bằng bộ xác thực Claim Studio, sai thì gửi lỗi cho Claude sửa."""
    feedback = ""
    last_error = ""
    for _ in range(MAX_ATTEMPTS):
        text = cli(DRAFT_TEMPLATE.format(idea=idea, sample=sample.strip(), feedback=feedback))
        try:
            data = parse_json_object(text)
            P.build_scenes(data)  # ném ProjectError nếu sai cấu trúc
            return data
        except (WriterError, ProjectError) as error:
            last_error = str(error)
            feedback = f"\nLẦN TRƯỚC SAI: {last_error}\nSửa lại và trả về JSON đúng cấu trúc.\n"
    raise WriterError(f"Claude không viết được dự án hợp lệ sau {MAX_ATTEMPTS} lần. Lỗi cuối: {last_error}")


def lines_text(data: dict) -> str:
    lines = [f"# {data.get('ten', '')}", ""]
    for index, scene in enumerate(data.get("canh", []), 1):
        lines.append(f"## Cảnh {index}")
        lines.append(str(scene.get("loi", "")).strip())
        lines.append("")
    return "\n".join(lines)


def create_project(base: Path | str, data: dict) -> Path:
    """Tạo thư mục dự án mang tên kịch bản, ghi du_an.json, Lời thoại.md và xuất prompt vào Prompt/."""
    base = Path(base)
    name = safe_project_name(str(data.get("ten") or "Kịch bản"))
    folder = base / name
    if (folder / "du_an.json").exists():
        raise WriterError(f"Đã có dự án «{name}». Đổi tên kịch bản hoặc mở dự án cũ.")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "du_an.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "Lời thoại.md").write_text(lines_text(data), encoding="utf-8")
    Project.open_or_create(base, name)
    P.export(data, folder / "Prompt")
    return folder


def export_prompts(folder: Path | str) -> Path:
    folder = Path(folder)
    data = json.loads((folder / "du_an.json").read_text(encoding="utf-8-sig"))
    P.export(data, folder / "Prompt")
    return folder / "Prompt"
