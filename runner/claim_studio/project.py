"""Quản lý dự án Claim Studio: mỗi kịch bản là một thư mục riêng.

Port từ plugin claim-studio (scripts/du_an.py). Cảnh 1 lưu là `Ảnh/1.png` hoặc `Video/1.mp4`.
Không lưu trùng số cảnh, không dùng một tệp cho hai cảnh. Bản cũ khi thay thế được chuyển
sang `Bản cũ/`, không xóa.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm"}
IMAGE_DIR = "Ảnh"
VIDEO_DIR = "Video"
PROMPT_DIR = "Prompt"
OLD_DIR = "Bản cũ"
_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)")


class ProjectError(ValueError):
    """Lỗi người dùng cần biết; thông báo bằng tiếng Việt."""


def safe_project_name(name: str) -> str:
    """Bỏ ký tự Windows không cho phép, giữ dấu tiếng Việt."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(name or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        raise ProjectError("Tên kịch bản trống.")
    if _RESERVED.fullmatch(cleaned):
        cleaned += " (kịch bản)"
    return cleaned[:100].rstrip(" .")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _scene_number(path: Path) -> int | None:
    return int(path.stem) if re.fullmatch(r"[0-9]+", path.stem) else None


def _files(folder: Path, exts: set[str]) -> list[Path]:
    if not folder.is_dir():
        return []
    return [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in exts]


@dataclass
class ProjectCheck:
    scenes_image: dict[int, Path] = field(default_factory=dict)
    scenes_video: dict[int, Path] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


class Project:
    """Một dự án trên đĩa: `<goc>/<ten>/{Ảnh,Video,Prompt,Bản cũ}`."""

    def __init__(self, root: Path | str, name: str):
        self.name = safe_project_name(name)
        self.root = Path(root)
        self.path = self.root / self.name

    @classmethod
    def open_or_create(cls, root: Path | str, name: str) -> "Project":
        project = cls(root, name)
        for sub in (IMAGE_DIR, VIDEO_DIR, PROMPT_DIR):
            (project.path / sub).mkdir(parents=True, exist_ok=True)
        return project

    def image_path(self, scene: int) -> Path:
        return self.path / IMAGE_DIR / f"{scene}.png"

    def video_path(self, scene: int) -> Path:
        return self.path / VIDEO_DIR / f"{scene}.mp4"

    def has_image(self, scene: int) -> bool:
        return any(_scene_number(f) == scene for f in _files(self.path / IMAGE_DIR, IMAGE_EXTS))

    def has_video(self, scene: int) -> bool:
        return any(_scene_number(f) == scene for f in _files(self.path / VIDEO_DIR, VIDEO_EXTS))

    def check(self, total: int | None = None) -> ProjectCheck:
        """Kiểm tra trùng số cảnh, tệp trùng nội dung và số cảnh vượt quá tổng."""
        result = ProjectCheck()
        for kind, folder, exts, bucket in (
            ("Ảnh", self.path / IMAGE_DIR, IMAGE_EXTS, result.scenes_image),
            ("Video", self.path / VIDEO_DIR, VIDEO_EXTS, result.scenes_video),
        ):
            seen: dict[int, list[str]] = {}
            digests: dict[str, list[str]] = {}
            for f in _files(folder, exts):
                n = _scene_number(f)
                if n is None or f.stem != str(n):
                    result.errors.append(f"{kind}/{f.name}: tên phải là số cảnh")
                    continue
                seen.setdefault(n, []).append(f.name)
                digests.setdefault(_sha256(f), []).append(f.name)
                bucket[n] = f
            for n, names in seen.items():
                if len(names) > 1:
                    result.errors.append(f"{kind}: trùng cảnh {n}: {', '.join(names)}")
            for names in digests.values():
                if len(names) > 1:
                    result.errors.append(f"{kind}: cùng một tệp ở nhiều cảnh: {', '.join(names)}")
            if total is not None:
                too_big = [str(n) for n in sorted(seen) if n > total]
                if too_big:
                    result.errors.append(f"{kind}: số cảnh vượt quá {total}: {', '.join(too_big)}")
        return result

    def missing_scenes(self, total: int, kind: str = "image") -> list[int]:
        """Các cảnh 1..total chưa có tệp; dùng để chỉ tạo những cảnh còn thiếu."""
        has = self.has_image if kind == "image" else self.has_video
        return [n for n in range(1, total + 1) if not has(n)]

    def save(self, scene: int, source: Path | str, *, replace: bool = False) -> Path:
        """Lưu tệp vừa tải thành cảnh `scene`. Không ghi đè khi chưa có `replace`."""
        source = Path(source)
        if scene < 1:
            raise ProjectError("Số cảnh phải là số nguyên từ 1.")
        if not source.is_file() or not source.stat().st_size:
            raise ProjectError(f"Không có tệp hoặc tệp rỗng: {source}")
        suffix = source.suffix.lower()
        if suffix in IMAGE_EXTS:
            kind, exts, target_dir = "Ảnh", IMAGE_EXTS, self.path / IMAGE_DIR
        elif suffix in VIDEO_EXTS:
            kind, exts, target_dir = "Video", VIDEO_EXTS, self.path / VIDEO_DIR
        else:
            raise ProjectError(f"Không nhận định dạng {suffix}.")
        target_dir.mkdir(parents=True, exist_ok=True)
        digest = _sha256(source)
        old: list[Path] = []
        for f in _files(target_dir, exts):
            if _scene_number(f) == scene:
                old.append(f)
            elif _sha256(f) == digest:
                raise ProjectError(f"Tệp này đã lưu cho cảnh {f.stem}, không lưu trùng cho cảnh {scene}.")
        if old and not replace:
            raise ProjectError(f"Cảnh {scene} đã có {old[0].name}. Chỉ thay khi người dùng muốn.")
        for f in old:
            archive = self.path / OLD_DIR / kind
            archive.mkdir(parents=True, exist_ok=True)
            n = 1
            while (archive / f"{scene} ({n}){f.suffix}").exists():
                n += 1
            f.rename(archive / f"{scene} ({n}){f.suffix}")
        destination = target_dir / f"{scene}{suffix}"
        shutil.copy2(source, destination)
        return destination
