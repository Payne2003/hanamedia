"""Unified Download Manager across Selenium, Playwright, CDP, Extension & Official API (Section XVIII).

Guarantees:
1. Atomic `.part` download -> `MediaValidator` verification -> atomic rename (`os.replace`) to a unique final path.
2. NEVER overwrites an existing completed media file (allocates collision-free `-v2`, `-v3`, ... suffix).
3. Registers verified media into SQLite `automation_downloads`, `automation_outputs`, and HanaMedia's `MediaLibrary` (`media` table).
4. Supports Download-Only Retry (`retry_download`): retries fetching/validating a failed download WITHOUT re-running AI generation!
"""
from __future__ import annotations

import os
import re
import shutil
import time
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..ai_api import NoRedirect
from .cdp_diagnostics import BrowserDiagnosticsService, redact_diagnostic_text
from .interfaces import BrowserAutomationEngine, LocatorSpec
from .media_validator import MediaValidator


def safe_output_filename(stem: str, ext: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]+", "_", str(stem or "output")).strip(" ._")
    cleaned = cleaned[:110] or "output"
    suffix = ext if ext.startswith(".") else f".{ext}"
    return cleaned + suffix.lower()


def unique_destination_path(directory: Path, filename: str) -> Path:
    """Guarantee existing completed files are NEVER overwritten."""
    directory.mkdir(parents=True, exist_ok=True)
    candidate = (directory / filename).resolve()
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 2
    while True:
        nxt = (directory / f"{stem}_v{counter}{suffix}").resolve()
        if not nxt.exists():
            return nxt
        counter += 1


class UnifiedDownloadManager:
    """Coordinates atomic downloads, media validation, library registration, and download-only retries."""

    def __init__(
        self,
        store,
        data_dir: str | Path,
        *,
        validator: MediaValidator | None = None,
        diagnostics: BrowserDiagnosticsService | None = None,
    ):
        self.store = store
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.outputs_root = self.data_dir / "outputs" / "automation"
        self.validator = validator or MediaValidator(store)
        self.diagnostics = diagnostics

    def _create_download_record(
        self,
        *,
        job_id: str,
        source_url: str,
        temp_path: Path,
        final_path: Path,
    ) -> str:
        dl_id = "dl_" + uuid.uuid4().hex[:14]
        now = time.time()
        safe_url = redact_diagnostic_text(source_url.split("?", 1)[0])[:500]
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO automation_downloads
                   (download_id, job_id, source_url, temp_path, final_path, status, retry_count, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'downloading', 0, ?, ?)""",
                (dl_id, job_id, safe_url, str(temp_path), str(final_path), now, now),
            )
        return dl_id

    def _update_download_record(
        self,
        download_id: str,
        *,
        status: str,
        bytes_received: int = 0,
        sha256: str = "",
        final_path: str = "",
        error: str = "",
        increment_retry: bool = False,
    ) -> None:
        now = time.time()
        with self.store.connect() as db:
            retry_sql = ", retry_count = retry_count + 1" if increment_retry else ""
            path_sql = ", final_path = ?" if final_path else ""
            params: list[Any] = [status, int(bytes_received), sha256, redact_diagnostic_text(error)[:400], now]
            if final_path:
                params.append(final_path)
            params.append(download_id)
            db.execute(
                f"""UPDATE automation_downloads
                    SET status=?, bytes_received=?, sha256=?, error=?{retry_sql}, updated_at=?{path_sql}
                    WHERE download_id=?""",
                params,
            )

    def register_in_media_library(
        self,
        *,
        final_path: Path,
        media_type: str,
        meta: dict[str, Any],
        job_id: str = "",
        scene_id: str = "",
        display_name: str = "",
    ) -> str:
        """Register validated file in HanaMedia's central `media` table without moving or duplicating bytes."""
        media_id = uuid.uuid4().hex
        now = time.time()
        mime = (
            "video/mp4"
            if media_type == "video"
            else {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}.get(
                str(meta.get("format") or "PNG").upper(), "image/png"
            )
        )
        name = (display_name or final_path.stem)[:150]
        try:
            with self.store.connect() as db:
                # For images, reuse existing media_id if identical SHA-256 is already registered
                if media_type == "image" and meta.get("sha256"):
                    existing = db.execute(
                        "SELECT media_id FROM media WHERE media_type='image' AND sha256=?",
                        (meta["sha256"],),
                    ).fetchone()
                    if existing:
                        return str(existing["media_id"])
                db.execute(
                    """INSERT OR IGNORE INTO media
                       (media_id, media_type, source_type, display_name, original_filename,
                        storage_root, relative_path, mime_type, file_size, width, height, sha256,
                        category, created_at, updated_at, linked_job_id, linked_scene_id, hidden)
                       VALUES (?, ?, 'generated', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'other', ?, ?, ?, ?, 0)""",
                    (
                        media_id,
                        media_type,
                        name,
                        final_path.name,
                        str(final_path.parent),
                        final_path.name,
                        mime,
                        int(meta.get("file_size") or final_path.stat().st_size),
                        int(meta.get("width") or 0),
                        int(meta.get("height") or 0),
                        str(meta.get("sha256") or ""),
                        now,
                        now,
                        job_id or None,
                        scene_id or None,
                    ),
                )
        except Exception:  # noqa: BLE001
            return ""
        return media_id

    def finalize_from_temp(
        self,
        temp_file: Path,
        destination_dir: Path,
        desired_filename: str,
        *,
        media_type: str,
        job_id: str = "",
        scene_id: str = "",
        requested_duration: float = 0.0,
        download_id: str = "",
    ) -> dict[str, Any]:
        """Validate `temp_file`, move atomically to unique path in `destination_dir`, and record output."""
        final_path = unique_destination_path(destination_dir, desired_filename)
        staged = final_path.with_name(final_path.stem + ".validating" + final_path.suffix)
        try:
            if temp_file.resolve() != staged.resolve():
                shutil.move(str(temp_file), str(staged))

            output_id = "out_" + uuid.uuid4().hex[:14]
            if media_type == "video":
                meta = self.validator.validate_video(
                    staged,
                    requested_duration=requested_duration,
                    job_id=job_id,
                    output_id=output_id,
                )
            else:
                meta = self.validator.validate_image(staged, job_id=job_id, output_id=output_id)

            if not meta.get("ok"):
                staged.unlink(missing_ok=True)
                if download_id:
                    self._update_download_record(download_id, status="validation_failed", error=meta.get("error") or "Invalid media")
                return {"ok": False, "download_id": download_id, **meta}

            os.replace(staged, final_path)
            media_id = self.register_in_media_library(
                final_path=final_path,
                media_type=media_type,
                meta=meta,
                job_id=job_id,
                scene_id=scene_id,
            )
            now = time.time()
            with self.store.connect() as db:
                db.execute(
                    """INSERT INTO automation_outputs
                       (output_id, job_id, media_id, media_type, file_path, sha256, file_size,
                        width, height, duration_sec, validated, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                    (
                        output_id,
                        job_id,
                        media_id,
                        media_type,
                        str(final_path),
                        meta["sha256"],
                        int(meta["file_size"]),
                        int(meta["width"]),
                        int(meta["height"]),
                        float(meta.get("duration") or 0.0),
                        now,
                    ),
                )
            if download_id:
                self._update_download_record(
                    download_id,
                    status="completed",
                    bytes_received=int(meta["file_size"]),
                    sha256=meta["sha256"],
                    final_path=str(final_path),
                )
            if self.diagnostics:
                self.diagnostics.update_live(download_status="completed")
            return {
                "ok": True,
                "output_id": output_id,
                "download_id": download_id,
                "media_id": media_id,
                "path": str(final_path),
                "metadata": meta,
            }
        except Exception as exc:  # noqa: BLE001
            staged.unlink(missing_ok=True)
            temp_file.unlink(missing_ok=True)
            err = redact_diagnostic_text(str(exc))
            if download_id:
                self._update_download_record(download_id, status="failed", error=err)
            return {"ok": False, "download_id": download_id, "error": err}

    def download_via_engine(
        self,
        engine: BrowserAutomationEngine,
        trigger: LocatorSpec | dict[str, Any],
        *,
        job_id: str,
        media_type: str = "video",
        output_dir: str | Path | None = None,
        filename_stem: str = "",
        scene_id: str = "",
        requested_duration: float = 0.0,
        timeout_ms: int = 120_000,
    ) -> dict[str, Any]:
        ext = ".mp4" if media_type == "video" else ".png"
        dest_dir = Path(output_dir).expanduser().resolve() if output_dir else (self.outputs_root / media_type)
        dest_dir.mkdir(parents=True, exist_ok=True)
        desired = safe_output_filename(filename_stem or f"{media_type}_{job_id}", ext)
        temp_part = dest_dir / f".{uuid.uuid4().hex[:12]}.part"
        dl_id = self._create_download_record(
            job_id=job_id,
            source_url=f"browser://{engine.engine_id}",
            temp_path=temp_part,
            final_path=dest_dir / desired,
        )
        if self.diagnostics:
            self.diagnostics.update_live(download_status="downloading")

        dl_res = engine.download(trigger, temp_part, timeout_ms=timeout_ms)
        if not dl_res.get("ok"):
            temp_part.unlink(missing_ok=True)
            self._update_download_record(dl_id, status="failed", error=dl_res.get("error") or "Browser download failed")
            if self.diagnostics:
                self.diagnostics.update_live(download_status="failed")
            return {"ok": False, "download_id": dl_id, "download_failed": True, "error": dl_res.get("error")}

        return self.finalize_from_temp(
            temp_part,
            dest_dir,
            desired,
            media_type=media_type,
            job_id=job_id,
            scene_id=scene_id,
            requested_duration=requested_duration,
            download_id=dl_id,
        )

    def download_via_url(
        self,
        url: str,
        *,
        job_id: str,
        media_type: str = "video",
        output_dir: str | Path | None = None,
        filename_stem: str = "",
        scene_id: str = "",
        requested_duration: float = 0.0,
        headers: dict[str, str] | None = None,
        allow_loopback_fixture: bool = False,
    ) -> dict[str, Any]:
        parsed = urlsplit(url)
        is_https = parsed.scheme == "https" and bool(parsed.hostname)
        is_fixture = allow_loopback_fixture and parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")
        if not (is_https or is_fixture) or parsed.username or parsed.password:
            return {"ok": False, "download_failed": True, "error": "URL tải media không an toàn hoặc không hợp lệ."}

        ext = ".mp4" if media_type == "video" else ".png"
        dest_dir = Path(output_dir).expanduser().resolve() if output_dir else (self.outputs_root / media_type)
        dest_dir.mkdir(parents=True, exist_ok=True)
        desired = safe_output_filename(filename_stem or f"{media_type}_{job_id}", ext)
        temp_part = dest_dir / f".{uuid.uuid4().hex[:12]}.part"
        dl_id = self._create_download_record(
            job_id=job_id,
            source_url=url,
            temp_path=temp_part,
            final_path=dest_dir / desired,
        )
        smart_done = False
        if media_type == "video":
            smart_dir = dest_dir / f".smart_{uuid.uuid4().hex[:8]}"
            try:
                from runner.smart_download import (
                    DetectedMediaCandidate,
                    SmartDownloadRequest,
                    get_smart_download_engine,
                )

                cand = DetectedMediaCandidate(
                    url=url,
                    mime_type="video/mp4",
                    source="unified_download_manager",
                    task_id=job_id,
                    quality_score=200,
                )
                sreq = SmartDownloadRequest(
                    candidates=[cand],
                    destination_dir=smart_dir,
                    filename_stem=temp_part.stem.lstrip(".") or "video",
                    task_id=job_id,
                    provider="generic",
                    page_url=url if is_fixture else "",
                    headers=dict(headers or {}),
                    require_mp4_output=False,
                    timeout_s=90.0,
                )
                sres = get_smart_download_engine().download_sync(sreq)
                if sres.ok and sres.path and sres.path.is_file() and sres.path.stat().st_size > 0:
                    sres.path.replace(temp_part)
                    smart_done = True
            except Exception:  # noqa: BLE001
                smart_done = False
            finally:
                for item in smart_dir.glob("*"):
                    item.unlink(missing_ok=True)
                try:
                    smart_dir.rmdir()
                except OSError:
                    pass

        if not smart_done:
            req = urllib.request.Request(url, headers=headers or {}, method="GET")
            try:
                opener = urllib.request.build_opener() if is_fixture else urllib.request.build_opener(NoRedirect())
                with opener.open(req, timeout=90) as resp, open(temp_part, "wb") as out_fh:
                    total = 0
                    while True:
                        chunk = resp.read(512 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > 350 * 1024 * 1024:
                            raise ValueError("File tải vượt quá giới hạn an toàn 350MB.")
                        out_fh.write(chunk)
            except Exception as exc:  # noqa: BLE001
                temp_part.unlink(missing_ok=True)
                err = redact_diagnostic_text(str(exc))
                self._update_download_record(dl_id, status="failed", error=err)
                return {"ok": False, "download_id": dl_id, "download_failed": True, "error": err}

        return self.finalize_from_temp(
            temp_part,
            dest_dir,
            desired,
            media_type=media_type,
            job_id=job_id,
            scene_id=scene_id,
            requested_duration=requested_duration,
            download_id=dl_id,
        )

    def ingest_bytes(
        self,
        payload: bytes,
        *,
        job_id: str,
        media_type: str = "image",
        output_dir: str | Path | None = None,
        filename_stem: str = "",
        scene_id: str = "",
        requested_duration: float = 0.0,
        source_label: str = "api://inline",
    ) -> dict[str, Any]:
        ext = ".mp4" if media_type == "video" else ".png"
        dest_dir = Path(output_dir).expanduser().resolve() if output_dir else (self.outputs_root / media_type)
        dest_dir.mkdir(parents=True, exist_ok=True)
        desired = safe_output_filename(filename_stem or f"{media_type}_{job_id}", ext)
        temp_part = dest_dir / f".{uuid.uuid4().hex[:12]}.part"
        dl_id = self._create_download_record(
            job_id=job_id,
            source_url=source_label,
            temp_path=temp_part,
            final_path=dest_dir / desired,
        )
        temp_part.write_bytes(payload)
        return self.finalize_from_temp(
            temp_part,
            dest_dir,
            desired,
            media_type=media_type,
            job_id=job_id,
            scene_id=scene_id,
            requested_duration=requested_duration,
            download_id=dl_id,
        )

    def retry_download(
        self,
        download_id: str,
        *,
        fetcher: Callable[[Path], dict[str, Any]] | None = None,
        media_type: str = "video",
        requested_duration: float = 0.0,
        allow_loopback_fixture: bool = False,
    ) -> dict[str, Any]:
        """Re-run ONLY the download + validation phase without re-triggering AI prompt generation."""
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM automation_downloads WHERE download_id=?", (download_id,)).fetchone()
        if not row:
            return {"ok": False, "error": f"Không tìm thấy bản ghi download '{download_id}'."}
        if row["status"] == "completed" and Path(row["final_path"]).is_file():
            return {"ok": True, "download_id": download_id, "path": row["final_path"], "already_completed": True}

        self._update_download_record(download_id, status="retrying", increment_retry=True)
        final_target = Path(row["final_path"]).resolve()
        dest_dir = final_target.parent
        dest_dir.mkdir(parents=True, exist_ok=True)
        temp_part = dest_dir / f".retry_{uuid.uuid4().hex[:10]}.part"

        if fetcher is not None:
            res = fetcher(temp_part)
            if not res.get("ok"):
                temp_part.unlink(missing_ok=True)
                self._update_download_record(download_id, status="failed", error=res.get("error") or "Retry fetch failed")
                return {"ok": False, "download_id": download_id, "error": res.get("error")}
            return self.finalize_from_temp(
                temp_part,
                dest_dir,
                final_target.name,
                media_type=media_type,
                job_id=row["job_id"],
                requested_duration=requested_duration,
                download_id=download_id,
            )

        src_url = str(row["source_url"] or "")
        if src_url.startswith(("https://", "http://")):
            return self.download_via_url(
                src_url,
                job_id=row["job_id"],
                media_type=media_type,
                output_dir=dest_dir,
                filename_stem=final_target.stem,
                requested_duration=requested_duration,
                allow_loopback_fixture=allow_loopback_fixture,
            )
        self._update_download_record(download_id, status="failed", error="Cần phiên trình duyệt gốc để tải lại nguồn blob/DOM.")
        return {"ok": False, "download_id": download_id, "error": "Nguồn tải là DOM/blob; hãy mở phiên trình duyệt để tải lại."}
