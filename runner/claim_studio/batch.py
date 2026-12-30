"""Tạo ảnh hàng loạt từ danh sách prompt người dùng dán vào, lưu vào thư mục họ chọn.

Mỗi đợt là một thư mục con đặt tên theo ngày giờ, ảnh nằm thẳng trong đó: `1.jpg`, `2.webp`...
Danh sách prompt lưu ở `danh_sach_prompt.json` để chạy tiếp đúng đợt khi còn thiếu ảnh.
Không ghi đè và không xóa tệp của người dùng.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from .project import IMAGE_EXTS, VIDEO_EXTS, ProjectError, _files, _scene_number, _sha256

BATCH_FILE = "danh_sach_prompt.json"
JOBS_FILE = "claim_jobs.sqlite3"

# "1." / "1)" phải có khoảng trắng phía sau và tối đa 3 chữ số, để không cắt "1.5 m..." hay "1980. ...".
# "Cảnh" có thêm dạng dấu tách rời (NFD) vì văn bản dán từ một số ứng dụng dùng dạng này.
_NUMBERING = re.compile(
    r"^(?:(?:c\u1ea3nh|ca\u0309nh|prompt)\s*\d+\s*(?::|[.)](?!\d))\s*|\d{1,3}[.)](?:\s+|$))", re.IGNORECASE)


def parse_prompts(text: str) -> list[str]:
    """Tách văn bản thành danh sách prompt, mỗi prompt một dòng (xuống dòng trong Flow sẽ gửi prompt sớm).

    Có dòng trống giữa các đoạn: mỗi đoạn là một prompt. Không có: mỗi dòng là một prompt.
    """
    lines = [" ".join(line.split()) for line in str(text or "").replace("\ufeff", "").splitlines()]
    blocks: list[list[str]] = [[]]
    for line in lines:
        if line:
            blocks[-1].append(line)
        elif blocks[-1]:
            blocks.append([])
    blocks = [block for block in blocks if block]
    prompts = [" ".join(block) for block in blocks] if len(blocks) > 1 else (blocks[0] if blocks else [])
    if prompts and all(_NUMBERING.match(p) for p in prompts):
        prompts = [_NUMBERING.sub("", p, count=1) for p in prompts]
    return [p for p in prompts if p]


def read_batch(folder: Path | str) -> dict | None:
    """Đọc tệp danh sách prompt của một đợt. None nếu thư mục không phải là đợt hợp lệ."""
    try:
        data = json.loads((Path(folder) / BATCH_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    prompts = data.get("prompts") if isinstance(data, dict) else None
    if not isinstance(prompts, list) or not prompts or not all(isinstance(p, str) for p in prompts):
        return None
    return data


class BatchFolder:
    """Thư mục của một đợt; cùng giao diện `has_image`, `has_video`, `save` như `Project`."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def _find(self, scene: int, exts: set[str]) -> list[Path]:
        return [f for f in _files(self.path, exts) if _scene_number(f) == scene]

    def has_image(self, scene: int) -> bool:
        return bool(self._find(scene, IMAGE_EXTS))

    def has_video(self, scene: int) -> bool:
        return bool(self._find(scene, VIDEO_EXTS))

    def save(self, scene: int, source: Path | str) -> Path:
        """Lưu tệp vừa tải thành `<scene>.<đuôi>`. Không ghi đè, không lưu một tệp cho hai cảnh."""
        source = Path(source)
        if scene < 1:
            raise ProjectError("Số cảnh phải là số nguyên từ 1.")
        if not source.is_file() or not source.stat().st_size:
            raise ProjectError(f"Không có tệp hoặc tệp rỗng: {source}")
        suffix = source.suffix.lower()
        exts = next((group for group in (IMAGE_EXTS, VIDEO_EXTS) if suffix in group), None)
        if exts is None:
            raise ProjectError(f"Không nhận định dạng {suffix}.")
        existing = self._find(scene, exts)
        if existing:
            raise ProjectError(f"Cảnh {scene} đã có {existing[0].name}, không ghi đè.")
        digest = _sha256(source)
        for f in _files(self.path, exts):
            if _sha256(f) == digest:
                raise ProjectError(f"Tệp này đã lưu cho cảnh {f.stem}, không lưu trùng cho cảnh {scene}.")
        destination = self.path / f"{scene}{suffix}"
        # Chép sang tên tạm rồi mới đổi tên: app tắt giữa chừng không để lại ảnh dở bị coi là đã xong.
        partial = self.path / f".{uuid.uuid4().hex}.part"
        try:
            shutil.copy2(source, partial)
            if destination.exists():
                raise ProjectError(f"Cảnh {scene} đã có {destination.name}, không ghi đè.")
            partial.rename(destination)
        except OSError as error:
            raise ProjectError(f"Không lưu được cảnh {scene} vào {self.path}: {error}") from error
        finally:
            partial.unlink(missing_ok=True)
        return destination


def _latest_match(root: Path, prompts: list[str]) -> Path | None:
    matches = []
    for folder in root.iterdir():
        data = read_batch(folder) if folder.is_dir() else None
        if data and data["prompts"] == prompts:
            created = data.get("created")
            matches.append((created if isinstance(created, (int, float)) else 0, folder.name, folder))
    return max(matches)[2] if matches else None


def open_batch(save_folder: str, prompts: list[str]) -> Path:
    """Trả về thư mục đợt để chạy: đợt mới nhất cùng danh sách nếu còn thiếu ảnh, nếu không thì tạo đợt mới."""
    raw = str(save_folder or "").strip().strip('"').strip()
    if not raw:
        raise ValueError("Chọn thư mục lưu ảnh trước khi chạy.")
    root = Path(raw).expanduser()
    if not root.is_absolute():
        raise ValueError("Thư mục lưu phải là đường dẫn đầy đủ, ví dụ D:\\Anh.")
    try:
        root.mkdir(parents=True, exist_ok=True)
        latest = _latest_match(root, prompts)
    except OSError as error:
        raise ValueError(f"Không tạo hoặc không mở được thư mục lưu: {root} ({error})") from error
    if latest is not None:
        batch = BatchFolder(latest)
        if not all(batch.has_image(n) for n in range(1, len(prompts) + 1)):
            return latest
    try:
        name = time.strftime("%Y-%m-%d %H-%M-%S")
        folder, n = root / name, 1
        while True:
            try:
                folder.mkdir()
                break
            except FileExistsError:
                n += 1
                folder = root / f"{name} ({n})"
        data = {"id": uuid.uuid4().hex, "created": time.time(), "prompts": prompts}
        (folder / BATCH_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as error:
        raise ValueError(f"Không ghi được vào thư mục lưu: {root} ({error})") from error
    return folder


def project_key(folder: Path | str) -> str:
    """Khóa dự án Flow, cố định theo đợt kể cả khi người dùng đổi tên thư mục."""
    data = read_batch(folder) or {}
    return "batch:" + str(data.get("id") or os.path.normcase(os.path.abspath(folder)))
