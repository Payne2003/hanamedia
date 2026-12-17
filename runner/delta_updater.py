"""Signed lightweight Delta Hot-Patch Engine for HanaMedia 2.0.

Allows pure-Python (`runner/`, `hanaqt/`) & asset updates (~1-3 MB zip) to verify SHA-256 + binary ABI compatibility
and optional Ed25519 signature before staging atomically, falling back to full Inno Setup `.exe` when compiled deps change.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

CORE_BINARY_PACKAGES = (
    "PySide6",
    "playwright",
    "httpx",
    "av",
    "pydantic",
    "cryptography",
    "selenium",
    "pillow",
    "yt-dlp",
    "imageio-ffmpeg",
    "openpyxl",
)

SAFE_PATCH_PREFIXES = ("runner/", "hanaqt/", "app.py", "desktop.py")


def runtime_compat_hash(packages: tuple[str, ...] = CORE_BINARY_PACKAGES) -> str:
    """Compute ABI/dependency fingerprint so a delta patch is applied only against matching compiled libraries."""
    items: list[str] = [f"py:{sys.version_info.major}.{sys.version_info.minor}", f"plat:{sys.platform}"]
    for pkg in sorted(packages):
        try:
            ver = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            ver = "none"
        items.append(f"{pkg.lower()}=={ver}")
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()[:24]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _is_safe_relpath(rel: str) -> bool:
    clean = str(rel or "").replace("\\", "/")
    if not clean or clean.startswith("/") or ".." in clean.split("/"):
        return False
    return clean.startswith(SAFE_PATCH_PREFIXES)


def create_delta_package(source_root: str | Path, out_zip: str | Path, version: str, *, signing_private_key: bytes | None = None) -> dict[str, Any]:
    """Bundle Python modules + UI assets into a delta zip with `delta_manifest.json` (and optional Ed25519 signature)."""
    root = Path(source_root).resolve()
    target = Path(out_zip).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}

    tmp_zip = target.with_suffix(".tmp.zip")
    with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        candidates: list[Path] = []
        for entry in ("app.py", "desktop.py"):
            p = root / entry
            if p.is_file():
                candidates.append(p)
        for sub in ("runner", "hanaqt"):
            sub_dir = root / sub
            if sub_dir.is_dir():
                for file in sorted(sub_dir.rglob("*")):
                    if not file.is_file() or "__pycache__" in file.parts or file.suffix in (".pyc", ".pyo"):
                        continue
                    candidates.append(file)
        for file in candidates:
            rel = file.relative_to(root).as_posix()
            if not _is_safe_relpath(rel):
                continue
            files[rel] = _sha256_file(file)
            zf.write(file, rel)
        manifest = {
            "version": str(version),
            "compat_hash": runtime_compat_hash(),
            "file_count": len(files),
            "files": files,
        }
        zf.writestr("delta_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    os.replace(tmp_zip, target)
    zip_sha = _sha256_file(target)
    result: dict[str, Any] = {
        "zip_path": str(target),
        "version": str(version),
        "compat_hash": manifest["compat_hash"],
        "file_count": len(files),
        "sha256": zip_sha,
    }
    if signing_private_key:
        from . import license as licensing

        kid = licensing.key_id(licensing.public_from_private(signing_private_key))
        sig = licensing.sign(
            signing_private_key,
            {
                "kid": kid,
                "id": f"delta-{version}",
                "expires": "2099-12-31",
                "asset": target.name,
                "sha256": zip_sha,
                "version": str(version),
                "compat_hash": manifest["compat_hash"],
            },
        )
        result["signature"] = sig
    return result


def verify_delta_package(
    zip_path: str | Path,
    *,
    expected_sha256: str = "",
    signature_token: str = "",
    trusted_keys: dict[str, bytes] | None = None,
    require_compat: bool = True,
) -> dict[str, Any]:
    """Verify SHA-256, optional Ed25519 signature, compat_hash, and safe paths before applying a delta patch."""
    zp = Path(zip_path)
    if not zp.is_file():
        raise ValueError("Không tìm thấy gói cập nhật delta.")
    actual_sha = _sha256_file(zp)
    if expected_sha256 and actual_sha != expected_sha256.lower():
        raise ValueError("Gói cập nhật delta không khớp SHA-256.")

    if signature_token:
        from . import license as licensing

        keys = trusted_keys
        if keys is None:
            from . import license_trust

            keys = {licensing.key_id(licensing.unb64(k)): licensing.unb64(k) for k in license_trust.TRUSTED_KEYS}
        if not keys:
            raise ValueError("Không có khóa tin cậy để xác minh chữ ký gói delta.")
        signed_meta = licensing.verify(signature_token, keys)
        if str(signed_meta.get("sha256") or "").lower() != actual_sha:
            raise ValueError("Chữ ký Ed25519 không khớp SHA-256 của gói delta.")

    with zipfile.ZipFile(zp, "r") as zf:
        if "delta_manifest.json" not in zf.namelist():
            raise ValueError("Gói delta thiếu delta_manifest.json.")
        manifest = json.loads(zf.read("delta_manifest.json").decode("utf-8"))
        if require_compat and manifest.get("compat_hash") != runtime_compat_hash():
            raise ValueError("Phiên bản thư viện nền đã thay đổi; cần tải bộ cài đầy đủ.")
        files = manifest.get("files") or {}
        if not isinstance(files, dict) or not files:
            raise ValueError("Danh sách tệp delta rỗng hoặc hỏng.")
        for rel, expected_file_sha in files.items():
            if not _is_safe_relpath(rel):
                raise ValueError(f"Đường dẫn delta không hợp lệ: {rel}")
            if rel not in zf.namelist():
                raise ValueError(f"Gói delta thiếu tệp khai báo: {rel}")
            actual_member_sha = hashlib.sha256(zf.read(rel)).hexdigest().lower()
            if actual_member_sha != str(expected_file_sha).lower():
                raise ValueError(f"Tệp delta bị hỏng: {rel}")
    return {"ok": True, "manifest": manifest, "sha256": actual_sha}


def apply_delta_patch(
    zip_path: str | Path,
    target_root: str | Path,
    *,
    expected_sha256: str = "",
    signature_token: str = "",
    trusted_keys: dict[str, bytes] | None = None,
    require_compat: bool = True,
) -> dict[str, Any]:
    """Verify, stage, backup old files, and apply delta files atomically with full rollback on error."""
    info = verify_delta_package(
        zip_path,
        expected_sha256=expected_sha256,
        signature_token=signature_token,
        trusted_keys=trusted_keys,
        require_compat=require_compat,
    )
    manifest = info["manifest"]
    root = Path(target_root).resolve()
    stage = root / ".delta_stage"
    backup = root / ".delta_backup"
    shutil.rmtree(stage, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    applied: list[str] = []
    try:
        stage.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            for rel in manifest["files"]:
                dest_stage = stage / rel
                dest_stage.parent.mkdir(parents=True, exist_ok=True)
                dest_stage.write_bytes(zf.read(rel))

        for rel in manifest["files"]:
            live_file = root / rel
            if live_file.exists():
                bak_file = backup / rel
                bak_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(live_file, bak_file)
            live_file.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage / rel, live_file)
            applied.append(rel)
    except Exception:
        # Roll back already replaced files from backup
        for rel in applied:
            bak_file = backup / rel
            live_file = root / rel
            if bak_file.exists():
                shutil.copy2(bak_file, live_file)
            else:
                live_file.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)

    return {"ok": True, "version": manifest.get("version"), "applied": len(applied)}
