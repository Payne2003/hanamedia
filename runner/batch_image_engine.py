"""Bộ chạy Tạo ảnh hàng loạt (Batch Image Engine — Muse Network) độc lập hoàn toàn với Engine tạo video.

Nguyên tắc cách ly & an toàn:
- KHÔNG BAO GIỜ động vào `video_engine.enabled` hay đóng cửa sổ Chrome khi tab video còn đang chạy.
- Mượn riêng một tab Đoạn chat phụ (`tab.side_chat = True`) qua `video_engine.root_session` + `router.acquire()`
  và LUÔN chỉ trả lại đúng tab đó qua `video_engine.release_tab(tab)` trong khối `finally`.
- Mọi lỗi trong vòng tạo ảnh đều được bắt & ghi log tại chỗ, KHÔNG làm dừng tiến trình tạo video.
- Ghi `mark_sending` (`send_state='uncertain'`) ngay trước khi gửi; lỗi mơ hồ KHÔNG tự gửi lại prompt.
- Chỉ gọi `mark_done` khi ảnh đã lưu thật xuống đĩa và xác minh mở được bằng Pillow.
- Tải lại / tự động tải tiếp ảnh thiếu khi mở lại app hoàn toàn dùng `source_url` (KHÔNG gửi lại prompt).
"""
from __future__ import annotations

import base64
from contextlib import nullcontext
import copy
import logging
from pathlib import Path
import shutil
import threading
import time
from urllib.parse import urlparse
import uuid

from . import muse_image, muse_network
from .batch_image_store import BatchImageStore, _clamp_tabs
from .muse import MuseBrowser, MuseFailure, prompt_marker

_LOG = logging.getLogger(__name__)

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def _guess_image_ext(source_url: str) -> str:
    text = str(source_url or "").strip()
    lower = text.lower()
    if lower.startswith("data:image/"):
        head = lower[len("data:image/") :].split(";", 1)[0].split(",", 1)[0].split("+")[0]
        if head in ("jpeg", "jpg"):
            return ".jpg"
        if head in ("png", "webp"):
            return f".{head}"
        return ".png"
    parsed_path = urlparse(text).path.lower()
    if parsed_path.endswith(".jpeg"):
        return ".jpg"
    for ext in _IMAGE_EXTS:
        if parsed_path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".png"


def _is_thread_chat_url(url: str) -> bool:
    text = str(url or "").strip()
    if not text:
        return False
    parsed = urlparse(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return False
    parts = [part for part in parsed.path.split("/") if part]
    return len(parts) >= 2 and parts[0].lower() == "thread" and parts[1].lower() != "new"


def _clean_persistable_chat_url(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return ""
    parts = [part for part in parsed.path.split("/") if part]
    if not parts:
        return ""
    if len(parts) >= 2 and parts[0].lower() == "thread" and parts[1].lower() == "new":
        return ""
    return text


def _verify_image_file(file_path: str | Path) -> tuple[bool, str]:
    path = Path(file_path)
    try:
        if not path.is_file():
            return False, "File ảnh không tồn tại trên đĩa."
        if path.stat().st_size <= 0:
            return False, "File ảnh rỗng (0 byte)."
    except OSError as exc:
        return False, f"Không đọc được file ảnh: {exc}"

    ok, reason = muse_network.verify_media_file(path, "image")
    if not ok:
        return False, str(reason or "File ảnh không hợp lệ.")
    return True, ""


def _normalize_media_entry(entry) -> tuple[str, str]:
    if isinstance(entry, dict):
        src = str(
            entry.get("src") or entry.get("source_url") or entry.get("url") or ""
        ).strip()
        worker = str(
            entry.get("worker")
            or entry.get("worker_name")
            or entry.get("agent")
            or ""
        ).strip()
        return src, worker
    if isinstance(entry, str):
        return entry.strip(), ""
    return "", ""


def _account_usable(account: dict) -> bool:
    if not isinstance(account, dict) or not account.get("enabled"):
        return False
    state = str(account.get("state") or "ready").strip().lower()
    return state in ("new", "ready", "busy", "limited")


def _account_priority(account: dict) -> int:
    state = str(account.get("state") or "ready").strip().lower()
    health = str(account.get("health") or "").strip().upper()
    if state == "limited" or health == "QUOTA_LIMITED":
        return 1
    return 0


def _extract_result_fields(res, default_attempts: int = 1) -> tuple[bool, str, str, int, str]:
    if not isinstance(res, dict):
        return False, "", "", max(1, default_attempts), "Kết quả tải ảnh không hợp lệ."
    ok = bool(res.get("ok"))
    file_path = str(res.get("path") or res.get("file_path") or "").strip()
    file_sha = str(res.get("sha256") or res.get("file_sha256") or "").strip()
    raw_attempts = res.get("attempts")
    try:
        attempts = int(raw_attempts) if raw_attempts is not None else default_attempts
    except (TypeError, ValueError):
        attempts = default_attempts
    if attempts <= 0:
        attempts = max(1, default_attempts)
    error = str(res.get("error") or "").strip()
    return ok, file_path, file_sha, attempts, error


class BatchImageEngine:
    """Bộ điều phối chạy từng đợt N ảnh trên Muse Network, hoàn toàn cách ly khỏi video Engine."""

    def __init__(
        self,
        store,
        video_engine,
        data_dir,
        images: BatchImageStore | None = None,
        browser_factory=None,
    ):
        self.store = store
        if images is not None:
            self.images = images
        else:
            existing = getattr(store, "batch_images", None)
            self.images = existing if existing is not None else BatchImageStore(store)
        self.video_engine = video_engine
        self.data_dir = Path(data_dir)
        self.browser_factory = browser_factory

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._running = False
        self._closing = False
        self._lane_waves: dict[int, list[str]] = {}  # lane -> id tác vụ đang chạy trong đợt
        self._claims_paused = False  # một lane gặp đợt tạm dừng → các lane khác ngừng nhận đợt mới
        self._lane_threads: list[threading.Thread] = []
        self._lane_seq = 0
        self._last_error = ""
        self._phase = ""

        self._preferred_account_id = ""
        self._preferred_agent_count: int | None = None
        self._gen = 0
        self._worker: threading.Thread | None = None
        self._worker_exiting = False
        self._restart_pending = False
        self._bg_threads: set[threading.Thread] = set()

    def _set_phase(self, value: str) -> None:
        with self._lock:
            self._phase = str(value or "").strip()[:300]

    # ── Chọn tài khoản & mượn tab Đoạn chat phụ ──────────────────────────────

    def _eligible_accounts(self, exclude_ids: set[str] | None = None) -> list[dict]:
        blocked = {
            str(item or "").strip().lower()
            for item in (exclude_ids or ())
            if str(item or "").strip()
        }
        try:
            snap = self.store.snapshot() or {}
        except Exception as exc:
            _LOG.warning("BatchImageEngine cannot read store snapshot: %s", exc)
            return []
        accounts = snap.get("accounts") or []
        eligible = [
            acc
            for acc in accounts
            if _account_usable(acc)
            and str(acc.get("id") or "").strip().lower() not in blocked
        ]
        eligible.sort(key=_account_priority)
        return eligible

    def _pick_account(
        self,
        preferred_id: str = "",
        *,
        exclude_ids: set[str] | None = None,
    ) -> dict | None:
        """Chọn `preferred_id` nếu đang bật & khả dụng (gồm cả `limited`), ngược lại ưu tiên `ready`/`new`/`busy` trước `limited`."""
        candidates = self._eligible_accounts(exclude_ids=exclude_ids)
        if not candidates:
            return None
        pref = str(preferred_id or "").strip().lower()
        if pref:
            for acc in candidates:
                if str(acc.get("id") or "").strip().lower() == pref:
                    return acc
        return candidates[0]

    def _acquire_side_chat_browser(self, account: dict, on_url_seen=None):
        """Mượn tab Đoạn chat phụ riêng từ `video_engine` mà không ảnh hưởng tab video."""
        if self.browser_factory is not None:
            try:
                browser = self.browser_factory(account)
            except TypeError:
                browser = self.browser_factory()
            if browser is None:
                raise RuntimeError("browser_factory trả về None.")
            return browser

        if self.video_engine is None or not hasattr(self.video_engine, "root_session"):
            raise RuntimeError(
                "Chưa có phiên trình duyệt Muse (video_engine chưa sẵn sàng)."
            )

        url_seen_cb = (
            on_url_seen
            if callable(on_url_seen)
            else getattr(MuseBrowser, "url_seen", lambda _u: None)
        )

        dl_dir = self.data_dir / "batch-image-downloads" / uuid.uuid4().hex
        dl_dir.mkdir(parents=True, exist_ok=True)
        dummy_job = {"id": f"batch-image-{uuid.uuid4().hex[:12]}"}
        headless = bool(getattr(self.video_engine, "headless", False))

        acc_lock = (
            self.video_engine.account_lock(account["id"])
            if hasattr(self.video_engine, "account_lock")
            else nullcontext()
        )

        with acc_lock:
            root = self.video_engine.root_session(dummy_job, account, headless, dl_dir)
            router = getattr(root, "router", None)
            if router is None:
                tab = copy.copy(root)
                tab.root = root
                tab.owns_tab = False
                tab.side_chat = True
                tab.downloads = dl_dir
                tab._batch_dl_dir = dl_dir
                tab.phase = self._set_phase
                tab.url_seen = url_seen_cb
                return tab

            acquired = router.acquire()
            fresh = (
                bool(acquired[1])
                if isinstance(acquired, tuple) and len(acquired) >= 2
                else False
            )

            tab = copy.copy(root)
            tab.phase = self._set_phase
            tab.url_seen = url_seen_cb
            tab.root = root
            tab.owns_tab = True
            tab.side_chat = True
            tab.downloads = dl_dir
            tab._batch_dl_dir = dl_dir
            if hasattr(tab, "set_download_directory"):
                try:
                    tab.set_download_directory(dl_dir)
                except Exception:
                    tab.downloads = dl_dir

            root.just_logged_in = False
            is_pw = (
                getattr(getattr(root, "driver", None), "engine_id", "") == "playwright"
            )
            if not is_pw:
                try:
                    self._prepare_side_chat_tab(tab, account, fresh)
                except Exception:
                    self._release_side_chat_browser(tab)
                    raise
                return tab

        # Playwright: chuẩn bị phiên ngoài acc_lock để không chặn luồng video song song.
        try:
            self._prepare_side_chat_tab(tab, account, fresh, login_lock=acc_lock)
            return tab
        except Exception:
            self._release_side_chat_browser(tab)
            raise

    @staticmethod
    def _prepare_side_chat_tab(
        tab,
        account: dict,
        fresh: bool = False,
        login_lock=None,
    ) -> None:
        """Đảm bảo phiên Muse sẵn sàng mà KHÔNG gọi `tab.new_chat()` (tránh mở 2 side chat mỗi đợt)."""
        ready_fn = getattr(tab, "session_ready", None)
        login_fn = getattr(tab, "login", None)

        def _is_ready() -> bool:
            if not callable(ready_fn):
                return True
            try:
                return bool(ready_fn())
            except Exception:
                return False

        def _do_login() -> None:
            if not callable(login_fn):
                return
            lock_ctx = login_lock if login_lock is not None else nullcontext()
            with lock_ctx:
                login_fn(account)

        if not _is_ready():
            _do_login()

    def _release_side_chat_browser(self, browser) -> None:
        """LUÔN chỉ trả lại đúng tab Đoạn chat phụ; KHÔNG BAO GIỜ đóng Chrome của video."""
        if browser is None:
            return
        if self.browser_factory is not None:
            close_fn = getattr(browser, "release", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            return

        try:
            if self.video_engine is not None and hasattr(self.video_engine, "release_tab"):
                self.video_engine.release_tab(browser)
            else:
                if hasattr(browser, "clear_download_directory"):
                    try:
                        browser.clear_download_directory()
                    except Exception:
                        pass
                if getattr(browser, "owns_tab", False):
                    browser.owns_tab = False
                    router = getattr(browser, "router", None)
                    if router is not None and hasattr(router, "release"):
                        router.release()
        except Exception as exc:
            _LOG.warning("BatchImageEngine release_tab error (ignored): %s", exc)
        finally:
            dl_dir = getattr(browser, "_batch_dl_dir", None)
            if dl_dir is not None:
                try:
                    base = (self.data_dir / "batch-image-downloads").resolve()
                    target = Path(dl_dir).resolve()
                    if target.parent == base:
                        shutil.rmtree(target, ignore_errors=True)
                except OSError:
                    pass

    # ── Tải & xác minh ảnh ───────────────────────────────────────────────────

    def _resolve_save_root(self, job: dict | None = None) -> Path:
        raw_dir = ""
        if isinstance(job, dict):
            raw_dir = str(job.get("save_dir") or "").strip()
        if not raw_dir:
            raw_dir = str(self.images.settings().get("save_dir") or "").strip()
        if not raw_dir:
            raw_dir = str(self.store.setting("output_folder", "") or "").strip()
        if not raw_dir:
            return self.data_dir / "output"
        return Path(raw_dir)

    def _resolve_ref_image(self, token_or_path: str) -> str | None:
        raw = str(token_or_path or "").strip()
        if not raw or "\x00" in raw:
            return None
        image_file_fn = getattr(self.store, "image_file", None)
        if callable(image_file_fn):
            try:
                found = image_file_fn(raw)
            except Exception:
                found = None
            if found:
                candidate = (
                    Path(found[0]) if isinstance(found, (tuple, list)) else Path(found)
                )
                if candidate.is_file():
                    return str(candidate.resolve())
        path = Path(raw)
        try:
            if path.is_file():
                return str(path.resolve())
        except OSError:
            pass
        return None

    def _pick_account_for_browser_download(self, job: dict) -> dict | None:
        """Chọn tài khoản khả dụng (ưu tiên `job['account_id']`) để mượn tab tải lại ảnh."""
        preferred_id = str(job.get("account_id") or "").strip().lower()
        account = self._pick_account(preferred_id)
        if account is not None:
            return account

        # Tải lại ảnh đã tạo không tốn lượt mới: nếu video_engine đang giữ trình duyệt sống,
        # cho phép tận dụng tài khoản đang bật có phiên trình duyệt đó.
        browsers = getattr(self.video_engine, "browsers", None)
        if not isinstance(browsers, dict) or not browsers:
            return None
        try:
            snap = self.store.snapshot() or {}
        except Exception:
            return None
        accounts = snap.get("accounts") or []
        by_id = {
            str(acc.get("id") or "").strip().lower(): acc
            for acc in accounts
            if isinstance(acc, dict) and acc.get("enabled")
        }
        if preferred_id and preferred_id in by_id and preferred_id in browsers:
            return by_id[preferred_id]
        for acc_id in browsers:
            norm = str(acc_id or "").strip().lower()
            if norm in by_id:
                return by_id[norm]
        return None

    @staticmethod
    def _chat_lookup_markers(job: dict) -> list[str]:
        ordinal = int(job.get("ordinal") or 1)
        prompt = str(job.get("prompt") or "").strip()
        aspect = str(job.get("aspect") or "16:9").strip() or "16:9"
        agent_count = int(job.get("agent_count") or 5)
        markers: list[str] = []
        if prompt:
            single = " ".join(prompt.split())
            for raw in (
                f"{ordinal}. {single}",
                muse_network.build_image_batch_prompt(
                    [(ordinal, single)], agent_count, aspect
                ),
                single,
            ):
                marker = prompt_marker(raw)
                if marker and marker not in markers:
                    markers.append(marker)
        if "Muse Network" not in markers:
            markers.append("Muse Network")
        return markers

    def _expected_ordinals_for_chat(self, job: dict, chat_url: str) -> list[int]:
        ordinal = int(job.get("ordinal") or 1)
        clean_url = str(chat_url or "").strip()
        ordinals: list[int] = [ordinal]
        if clean_url:
            try:
                for other in self.images.list_jobs():
                    if str(other.get("chat_url") or "").strip() == clean_url:
                        other_ord = int(other.get("ordinal") or 0)
                        if other_ord > 0 and other_ord not in ordinals:
                            ordinals.append(other_ord)
            except Exception:
                pass
        return sorted(ordinals)

    def _find_image_in_chat(self, browser, job: dict, chat_url: str) -> tuple[str, str]:
        """Mở `chat_url` ở chế độ chỉ đọc (TUYỆT ĐỐI không gửi lại prompt) để tìm `(src, worker)`."""
        parsed_url = urlparse(chat_url)
        if parsed_url.scheme.lower() not in ("http", "https") or not parsed_url.hostname:
            return "", ""

        driver = getattr(browser, "driver", None)
        if driver is not None and callable(getattr(driver, "get", None)):
            cur_url = str(getattr(driver, "current_url", "") or "").strip()
            if cur_url != chat_url:
                driver.get(chat_url)
                composer_fn = getattr(browser, "composer", None)
                if callable(composer_fn):
                    wait_until = time.monotonic() + 15.0
                    while time.monotonic() < wait_until and not self._closing:
                        try:
                            if composer_fn() is not None:
                                break
                        except Exception:
                            break
                        time.sleep(0.25)

        ordinal = int(job.get("ordinal") or 1)
        expected_ordinals = self._expected_ordinals_for_chat(job, chat_url)
        markers = self._chat_lookup_markers(job)

        def _scan_once() -> tuple[bool, list[dict]]:
            for marker in markers:
                state = muse_image.result_images_labeled(browser, marker)
                if state.get("found"):
                    return True, list(state.get("images") or [])
            return False, []

        found, images = _scan_once()
        if not found:
            find_fn = getattr(browser, "find_in_history", None)
            if callable(find_fn) and markers:
                try:
                    if find_fn(markers[0], timeout=15):
                        found, images = _scan_once()
                except Exception:
                    pass

        if found and images and any(not img.get("done", True) for img in images):
            wait_until = time.monotonic() + 5.0
            while time.monotonic() < wait_until and not self._closing:
                time.sleep(0.3)
                found, images = _scan_once()
                if not images or all(img.get("done", True) for img in images):
                    break

        done_images = [
            img for img in images if img.get("src") and img.get("done", True)
        ]
        if not done_images:
            done_images = [img for img in images if img.get("src")]
        if not done_images:
            return "", ""

        parsed = muse_network.parse_labeled_media_results(
            done_images, expected_ordinals, kind="image"
        )
        matched = (parsed or {}).get("matched") or {}
        entry = matched.get(ordinal)
        if not entry:
            return "", ""
        return _normalize_media_entry(entry)

    def _download_item_via_browser(
        self,
        job: dict,
        source_url: str = "",
        chat_url: str = "",
    ) -> dict | None:
        """Dự phòng tải ảnh qua tab Đoạn chat phụ có cookie Muse (KHÔNG BAO GIỜ gửi lại prompt)."""
        if self._closing:
            return None

        has_factory = self.browser_factory is not None
        has_video_engine = self.video_engine is not None and callable(
            getattr(self.video_engine, "root_session", None)
        )
        if not has_factory and not has_video_engine:
            return None

        account = self._pick_account_for_browser_download(job)
        if account is None:
            return None

        src = str(source_url or "").strip()
        url = str(chat_url or job.get("chat_url") or "").strip()
        worker = str(job.get("worker_name") or "").strip()
        save_root = self._resolve_save_root(job)
        dest_dir = muse_network.ensure_media_subdir(save_root, "image")
        existing_path = str(job.get("file_path") or "").strip()
        existing_sha256 = str(job.get("file_sha256") or "").strip()
        ordinal = int(job.get("ordinal") or 1)
        prompt = str(job.get("prompt") or "")

        browser = None
        last_error = ""
        total_attempts = 0
        try:
            browser = self._acquire_side_chat_browser(account)

            if src:
                src_attempts = 1 if (url and src.lower().startswith("blob:")) else 3
                try:
                    res = muse_image.download_image_src(
                        browser,
                        src,
                        dest_dir,
                        ordinal,
                        prompt,
                        max_attempts=src_attempts,
                        existing_path=existing_path,
                        existing_sha256=existing_sha256,
                    )
                    ok, file_path, file_sha, attempts, err = _extract_result_fields(
                        res, default_attempts=1
                    )
                    total_attempts += attempts
                    if ok and file_path:
                        verified, verify_reason = _verify_image_file(file_path)
                        if verified:
                            if not file_sha:
                                try:
                                    file_sha = muse_network.sha256_file(file_path)
                                except OSError:
                                    file_sha = ""
                            return {
                                "ok": True,
                                "path": file_path,
                                "sha256": file_sha,
                                "attempts": max(1, total_attempts),
                                "error": "",
                                "source_url": src,
                                "worker_name": worker,
                            }
                        last_error = verify_reason or "File ảnh tải về không mở được."
                    else:
                        last_error = err or "Không tải được ảnh từ phiên trình duyệt."
                except Exception as exc:
                    total_attempts += 1
                    last_error = str(exc)[:300] or "Lỗi tải ảnh qua phiên trình duyệt."

            if url:
                fresh_src, fresh_worker = self._find_image_in_chat(browser, job, url)
                if fresh_src:
                    effective_worker = fresh_worker or worker
                    try:
                        res = muse_image.download_image_src(
                            browser,
                            fresh_src,
                            dest_dir,
                            ordinal,
                            prompt,
                            max_attempts=3,
                            existing_path=existing_path,
                            existing_sha256=existing_sha256,
                        )
                        ok, file_path, file_sha, attempts, err = _extract_result_fields(
                            res, default_attempts=1
                        )
                        total_attempts += attempts
                        if ok and file_path:
                            verified, verify_reason = _verify_image_file(file_path)
                            if verified:
                                if not file_sha:
                                    try:
                                        file_sha = muse_network.sha256_file(file_path)
                                    except OSError:
                                        file_sha = ""
                                return {
                                    "ok": True,
                                    "path": file_path,
                                    "sha256": file_sha,
                                    "attempts": max(1, total_attempts),
                                    "error": "",
                                    "source_url": fresh_src,
                                    "worker_name": effective_worker,
                                }
                            last_error = (
                                verify_reason or "File ảnh tải về không mở được."
                            )
                        else:
                            last_error = (
                                err or "Không tải được ảnh từ cuộc trò chuyện Muse."
                            )
                    except Exception as exc:
                        total_attempts += 1
                        last_error = (
                            str(exc)[:300] or "Lỗi tải ảnh từ cuộc trò chuyện Muse."
                        )
                elif not last_error:
                    last_error = (
                        "Không tìm thấy ảnh khớp số thứ tự trong cuộc trò chuyện Muse."
                    )

            return {
                "ok": False,
                "path": "",
                "sha256": "",
                "attempts": max(1, total_attempts),
                "error": last_error or "Không tải được ảnh qua trình duyệt Muse.",
                "source_url": src,
                "worker_name": worker,
            }
        except Exception as exc:
            _LOG.warning(
                "BatchImageEngine browser fallback download failed for job %s: %s",
                job.get("id"),
                exc,
            )
            return {
                "ok": False,
                "path": "",
                "sha256": "",
                "attempts": max(1, total_attempts),
                "error": str(exc)[:300] or "Lỗi tải ảnh qua trình duyệt Muse.",
                "source_url": src,
                "worker_name": worker,
            }
        finally:
            if browser is not None:
                self._release_side_chat_browser(browser)

    def _download_item(
        self,
        job: dict,
        source_url: str,
        browser=None,
        worker_name: str = "",
        chat_url: str = "",
    ) -> dict:
        """Tải một ảnh về `<save_root>/Anh/`, xác minh trên đĩa rồi mới gọi `mark_done`."""
        job_id = str(job["id"])
        src = str(source_url or "").strip()
        worker = str(worker_name or job.get("worker_name") or "").strip()
        url = str(chat_url or job.get("chat_url") or "").strip()

        if not src and not url:
            err = "Không có link nguồn ảnh để tải."
            self.images.mark_download_failed(
                job_id,
                err,
                attempts=1,
                source_url="",
                worker_name=worker,
                chat_url="",
            )
            return {"ok": False, "path": "", "sha256": "", "attempts": 1, "error": err}

        save_root = self._resolve_save_root(job)
        dest_dir = muse_network.ensure_media_subdir(save_root, "image")
        self.images.mark_downloading(job_id, src, worker_name=worker, chat_url=url)

        existing_path = str(job.get("file_path") or "").strip()
        existing_sha256 = str(job.get("file_sha256") or "").strip()
        ordinal = int(job.get("ordinal") or 1)
        prompt = str(job.get("prompt") or "")
        prev_attempts = max(1, int(job.get("download_attempts") or 1))

        def _finish_success(
            file_path: str,
            file_sha: str,
            attempts: int,
            final_src: str,
            final_worker: str,
        ) -> dict:
            sha = file_sha
            if not sha:
                try:
                    sha = muse_network.sha256_file(file_path)
                except OSError:
                    sha = ""
            self.images.mark_done(
                job_id,
                file_path,
                file_sha256=sha,
                worker_name=final_worker,
                source_url=final_src,
                attempts=attempts,
            )
            return {
                "ok": True,
                "path": file_path,
                "sha256": sha,
                "attempts": attempts,
                "error": "",
            }

        def _finish_failure(
            err: str,
            attempts: int,
            final_src: str,
            final_worker: str,
        ) -> dict:
            self.images.mark_download_failed(
                job_id,
                err,
                attempts=attempts,
                source_url=final_src,
                worker_name=final_worker,
                chat_url=url,
            )
            return {
                "ok": False,
                "path": "",
                "sha256": "",
                "attempts": attempts,
                "error": err,
            }

        if browser is None and (not src or src.lower().startswith("blob:")):
            fb = self._download_item_via_browser(job, src, url)
            if isinstance(fb, dict) and fb.get("ok") and fb.get("path"):
                return _finish_success(
                    str(fb["path"]),
                    str(fb.get("sha256") or ""),
                    max(1, int(fb.get("attempts") or 1)),
                    str(fb.get("source_url") or src),
                    str(fb.get("worker_name") or worker),
                )
            if isinstance(fb, dict) and fb.get("error"):
                return _finish_failure(
                    str(fb["error"]),
                    max(1, int(fb.get("attempts") or 1)),
                    str(fb.get("source_url") or src),
                    str(fb.get("worker_name") or worker),
                )
            err = (
                "Link ảnh dạng blob: cần phiên trình duyệt Muse để tải lại."
                if src
                else "Chưa có link ảnh trực tiếp; cần phiên trình duyệt Muse để mở cuộc trò chuyện."
            )
            return _finish_failure(err, 1, src, worker)

        res = None
        direct_exc_err = ""
        try:
            if browser is not None:
                effective_src = src
                effective_worker = worker
                if not effective_src and url:
                    found_src, found_worker = self._find_image_in_chat(
                        browser, job, url
                    )
                    effective_src = found_src
                    if found_worker:
                        effective_worker = found_worker
                if not effective_src:
                    return _finish_failure(
                        "Không tìm thấy link ảnh trong cuộc trò chuyện Muse.",
                        1,
                        src,
                        effective_worker,
                    )
                res = muse_image.download_image_src(
                    browser,
                    effective_src,
                    dest_dir,
                    ordinal,
                    prompt,
                    max_attempts=3,
                    existing_path=existing_path,
                    existing_sha256=existing_sha256,
                )
                src = effective_src
                worker = effective_worker
            else:
                ext = _guess_image_ext(src)

                def _fetch_direct(_part_path: Path):
                    if src.lower().startswith("data:image/") and "," in src:
                        return base64.b64decode(src.split(",", 1)[1], validate=False)
                    return muse_network.fetch_url_bytes(src)

                res = muse_network.download_with_retries(
                    fetch_fn=_fetch_direct,
                    dest_dir=dest_dir,
                    number=ordinal,
                    prompt=prompt,
                    ext=ext,
                    kind="image",
                    max_attempts=3,
                    existing_path=existing_path,
                    existing_sha256=existing_sha256,
                )
        except Exception as exc:
            _LOG.exception(
                "BatchImageEngine download exception for job %s: %s", job_id, exc
            )
            direct_exc_err = str(exc)[:300] or "Lỗi khi tải ảnh."

        if res is not None:
            ok, file_path, file_sha, attempts, error_msg = _extract_result_fields(
                res, default_attempts=prev_attempts
            )
            if ok and file_path:
                verified, verify_reason = _verify_image_file(file_path)
                if verified:
                    return _finish_success(file_path, file_sha, attempts, src, worker)
                error_msg = verify_reason or "File ảnh tải về không mở được."
            elif ok and not file_path:
                error_msg = "Không xác định được đường dẫn file ảnh sau khi tải."
        else:
            attempts = 3
            error_msg = direct_exc_err

        # Nếu tải trực tiếp thất bại khi `browser is None` (CDN cần cookie/hết hạn),
        # tự động dự phòng qua phiên trình duyệt Muse (KHÔNG gửi lại prompt).
        if browser is None and ((not src.lower().startswith("data:image/")) or bool(url)):
            fb = self._download_item_via_browser(job, src, url)
            if isinstance(fb, dict) and fb.get("ok") and fb.get("path"):
                return _finish_success(
                    str(fb["path"]),
                    str(fb.get("sha256") or ""),
                    max(1, int(fb.get("attempts") or attempts)),
                    str(fb.get("source_url") or src),
                    str(fb.get("worker_name") or worker),
                )
            if isinstance(fb, dict) and fb.get("error") and not error_msg:
                error_msg = str(fb["error"])

        err = error_msg or "Không tải được ảnh sau nhiều lần thử."
        return _finish_failure(err, attempts, src, worker)

    # ── Điều khiển vòng chạy đợt ─────────────────────────────────────────────

    def start(self, account_id: str = "", agent_count: int | None = None) -> dict:
        """Bắt đầu vòng chạy nền tạo ảnh theo từng đợt N ảnh (tuần tự từng đợt)."""
        current = threading.current_thread()
        for _ in range(2):
            with self._lock:
                if self._closing:
                    return self.snapshot()
                worker_to_join = None
                if (
                    self._worker is not None
                    and self._worker is not current
                    and self._worker.is_alive()
                    and (self._stop.is_set() or self._worker_exiting)
                ):
                    worker_to_join = self._worker
                else:
                    break
            if worker_to_join is not None:
                worker_to_join.join(timeout=0.5)
                with self._lock:
                    if (
                        self._worker is worker_to_join
                        and worker_to_join.is_alive()
                        and not self._worker_exiting
                    ):
                        break

        with self._lock:
            if self._closing:
                return self.snapshot()
            cfg = self.images.settings()
            if account_id:
                self._preferred_account_id = str(account_id).strip().lower()
            elif not self._running:
                self._preferred_account_id = str(
                    cfg.get("account_id") or ""
                ).strip().lower()
            if agent_count is not None:
                self._preferred_agent_count = max(1, min(50, int(agent_count)))
            elif not self._running:
                self._preferred_agent_count = max(
                    1, min(50, int(cfg.get("agent_count") or 5))
                )

            self._stop.clear()
            self._claims_paused = False
            self._last_error = ""
            self._phase = ""
            self._running = True
            self._wake.set()

            if (
                self._worker is not None
                and self._worker.is_alive()
                and not self._worker_exiting
            ):
                self._restart_pending = True
                return self.snapshot()

            self._gen += 1
            my_gen = self._gen
            self._worker_exiting = False
            self._restart_pending = False
            worker = threading.Thread(
                target=self._worker_loop,
                args=(my_gen,),
                name="hana-batch-image-worker",
                daemon=True,
            )
            self._worker = worker
            worker.start()
            self._spawn_lanes(my_gen)
        return self.snapshot()

    def _spawn_lanes(self, my_gen: int) -> None:
        """Mở thêm lane phụ (tab song song) cho cùng thế hệ chạy. Gọi khi đang giữ self._lock."""
        tabs = _clamp_tabs(self.images.settings().get("tabs", 1))
        self._lane_threads = [t for t in self._lane_threads if t.is_alive()]
        for _ in range(tabs - 1 - len(self._lane_threads)):
            self._lane_seq += 1
            lane_id = self._lane_seq
            t = threading.Thread(
                target=self._worker_loop,
                args=(my_gen, lane_id),
                name=f"hana-batch-image-lane-{lane_id}",
                daemon=True,
            )
            self._lane_threads.append(t)
            t.start()

    def _set_lane_wave(self, lane: int, ids: list[str]) -> None:
        with self._lock:
            if ids:
                self._lane_waves[lane] = list(ids)
            else:
                self._lane_waves.pop(lane, None)

    def stop(self) -> dict:
        """Dừng vòng chạy tạo ảnh (KHÔNG ảnh hưởng tiến trình tạo video)."""
        with self._lock:
            self._stop.set()
            self._running = False
            self._restart_pending = False
            self._phase = ""
            self._wake.set()
        return self.snapshot()

    def _worker_loop(self, my_gen: int | None = None, lane: int = 0) -> None:
        """Lane 0 = worker chính (quản lý cờ chạy/thoát). Lane > 0 = tab song song: chỉ nhận đợt và thoát, không đụng cờ chung."""
        is_main = lane == 0
        if my_gen is None:
            with self._lock:
                my_gen = self._gen
        consecutive_unsent = 0
        quota_accounts: set[str] = set()

        def _commit_exit_or_continue() -> bool:
            if not is_main:
                return True
            with self._lock:
                if (
                    self._restart_pending
                    and not self._stop.is_set()
                    and not self._closing
                    and self._gen == my_gen
                ):
                    self._restart_pending = False
                    return False
                if self._gen == my_gen:
                    self._worker_exiting = True
                    self._running = False
                    self._lane_waves.pop(lane, None)
                return True

        try:
            while True:
                if self._claims_paused:
                    # Có đợt tạm dừng ở một tab: không nhận đợt mới ở bất kỳ tab nào.
                    _commit_exit_or_continue()
                    break
                if not is_main and self._gen != my_gen:
                    break
                with self._lock:
                    if self._stop.is_set() or self._closing:
                        if is_main and self._gen == my_gen:
                            self._worker_exiting = True
                            self._running = False
                        self._lane_waves.pop(lane, None)
                        break
                    if is_main:
                        self._restart_pending = False

                cfg = self.images.settings()
                with self._lock:
                    pref_acc = self._preferred_account_id or str(
                        cfg.get("account_id") or ""
                    )
                    agents = self._preferred_agent_count or int(
                        cfg.get("agent_count") or 5
                    )
                agents = max(1, min(50, int(agents or 5)))

                if self._image_provider() == "flow":
                    account = {"id": ""}  # Google Flow không dùng tài khoản Muse
                else:
                    account = self._pick_account(pref_acc, exclude_ids=quota_accounts)
                if account is None:
                    if self.images.stats().get("waiting", 0) > 0:
                        with self._lock:
                            self._last_error = (
                                "Không có tài khoản Muse khả dụng để tạo ảnh hàng loạt."
                            )
                    if _commit_exit_or_continue():
                        break
                    consecutive_unsent = 0
                    quota_accounts.clear()
                    continue

                wave = self.images.claim_wave(agents, account_id=account.get("id", ""))
                if not wave:
                    # Fallback tránh kẹt hàng đợi khi tác vụ ghim sang tài khoản khác hoặc tài khoản ghim đã limited/tắt
                    wave = self.images.claim_wave(agents, account_id="")
                    if wave:
                        pinned_acc_id = str(
                            wave[0].get("account_id") or ""
                        ).strip().lower()
                        matched_account = None
                        if pinned_acc_id:
                            for cand in self._eligible_accounts(
                                exclude_ids=quota_accounts
                            ):
                                if (
                                    str(cand.get("id") or "").strip().lower()
                                    == pinned_acc_id
                                ):
                                    matched_account = cand
                                    break
                        if matched_account is None:
                            matched_account = self._pick_account(
                                pref_acc, exclude_ids=quota_accounts
                            )
                        if matched_account is not None:
                            account = matched_account

                if not wave:
                    if _commit_exit_or_continue():
                        break
                    consecutive_unsent = 0
                    quota_accounts.clear()
                    continue

                with self._lock:
                    self._lane_waves[lane] = [j["id"] for j in wave]

                try:
                    outcome = self._run_wave(wave, account, agents)
                except Exception as exc:
                    _LOG.exception(
                        "BatchImageEngine unexpected wave failure (isolated): %s", exc
                    )
                    with self._lock:
                        self._last_error = str(exc)[:300]
                    outcome = "error"
                finally:
                    with self._lock:
                        self._lane_waves.pop(lane, None)

                if outcome == "main_quota":
                    quota_accounts.add(str(account.get("id") or ""))
                    if (
                        pref_acc
                        and str(account.get("id") or "").lower() == pref_acc.lower()
                    ):
                        if _commit_exit_or_continue():
                            break
                        consecutive_unsent = 0
                        quota_accounts.clear()
                    continue
                if outcome == "requeued":
                    with self._lock:
                        restarted = is_main and (
                            self._restart_pending and not self._stop.is_set()
                        )
                        if restarted:
                            self._restart_pending = False
                    if restarted:
                        consecutive_unsent = 0
                        continue
                    consecutive_unsent += 1
                    if consecutive_unsent >= 2:
                        if _commit_exit_or_continue():
                            break
                        consecutive_unsent = 0
                        quota_accounts.clear()
                        continue
                    self._stop.wait(2.0)
                    continue
                if outcome == "stop_requeued":
                    if _commit_exit_or_continue():
                        break
                    consecutive_unsent = 0
                    quota_accounts.clear()
                    continue
                if outcome in ("incomplete", "error", "uncertain"):
                    with self._lock:
                        self._claims_paused = True
                    pause_note = (
                        "Đợt ảnh hiện tại chưa tải đủ — tạm dừng, chưa chuyển sang đợt mới để bạn kiểm tra."
                    )
                    with self._lock:
                        if outcome == "incomplete" or not self._last_error:
                            self._last_error = pause_note
                    if _commit_exit_or_continue():
                        break
                    consecutive_unsent = 0
                    quota_accounts.clear()
                    continue
                consecutive_unsent = 0
        except Exception as exc:
            _LOG.exception("BatchImageEngine worker loop failure (isolated): %s", exc)
            with self._lock:
                self._last_error = str(exc)[:300]
        finally:
            with self._lock:
                if is_main and self._gen == my_gen:
                    self._worker_exiting = True
                    self._running = False
                self._lane_waves.pop(lane, None)

    def _image_provider(self) -> str:
        return str(self.images.settings().get("provider") or "flow")

    def _run_wave_flow(self, wave: list[dict]) -> str:
        """Chạy một đợt bằng Veo 3 (Google Flow trong Chrome), làm lần lượt từng ảnh."""
        from .batch_flow import run_flow_jobs
        from .flow import FLOW_URL, FlowImageSession, default_chrome_profile

        jobs = []
        for job in wave:
            ref_paths = []
            for raw_ref in job.get("ref_images") or []:
                resolved = self._resolve_ref_image(str(raw_ref or "").strip())
                if resolved:
                    ref_paths.append(resolved)
            jobs.append({
                "id": str(job["id"]),
                "prompt": str(job["prompt"]),
                "aspect": str(job.get("aspect") or "16:9"),
                "ref_paths": ref_paths,
            })
        profile = default_chrome_profile(self.data_dir)

        def open_session(folder):
            return FlowImageSession(profile, folder, FLOW_URL)

        done = run_flow_jobs(
            jobs,
            self.images,
            open_session,
            save_root=lambda: self._resolve_save_root(wave[0]),
            verify=_verify_image_file,
            stop=lambda: self._stop.is_set() or self._closing,
            status=self._set_phase,
        )
        return "done" if len(done) == len(jobs) else "incomplete"

    def _run_wave(self, wave: list[dict], account: dict, agent_count: int) -> str:
        """Chạy một đợt gồm `wave` prompt trên tab Đoạn chat phụ; bắt mọi ngoại lệ tại chỗ."""
        if not wave:
            return "empty"
        if self._image_provider() == "flow":
            return self._run_wave_flow(wave)

        wave_ids = [str(j["id"]) for j in wave]
        by_ordinal: dict[int, dict] = {int(j["ordinal"]): j for j in wave}
        items = [(int(j["ordinal"]), str(j["prompt"])) for j in wave]
        aspect = str(wave[0].get("aspect") or "16:9")

        ref_paths: list[str] = []
        seen_refs: set[str] = set()
        for job in wave:
            for raw_ref in job.get("ref_images") or []:
                tok = str(raw_ref or "").strip()
                if not tok or tok in seen_refs:
                    continue
                seen_refs.add(tok)
                resolved = self._resolve_ref_image(tok)
                if resolved:
                    ref_paths.append(resolved)

        dl_lock = threading.Lock()
        handled_ids: set[str] = set()
        submit_called = False
        sent_marked = False
        latest_chat_url = ""
        last_recorded_chat_url = ""
        browser = None
        prev_url_seen = None
        wrapped_url_seen = False

        def _pending_ids() -> list[str]:
            with dl_lock:
                return [jid for jid in wave_ids if jid not in handled_ids]

        # Chế độ xếp hàng theo đệ (mặc định tắt): đệ nào xong và tải xong thì giao ngay tác vụ kế tiếp
        # cùng tỉ lệ & ảnh tham chiếu, gửi vào cùng đoạn chat. Đợt vẫn kết thúc khi đủ mọi ảnh.
        queue_on = bool(self.images.settings().get("queue_per_worker"))
        follow_idx: dict[str, int] = {}

        def _next_item(_entry):
            if not wave_ids:
                return None
            job = self.images.claim_follow(wave_ids[0], account_id=str(account.get("id") or ""))
            if not job:
                return None
            try:
                self.images.mark_sending([str(job["id"])])
            except Exception as exc:
                _LOG.warning("BatchImageEngine follow mark_sending warning: %s", exc)
            idx = max(int(j["ordinal"]) for j in wave) + 1 if wave else 1
            idx = max(idx, max(by_ordinal, default=0) + 1)
            by_ordinal[idx] = job
            wave.append(job)
            wave_ids.append(str(job["id"]))
            follow_idx[str(job["id"])] = idx
            return idx, str(job.get("prompt") or "")

        def _on_follow_result(idx, status, err=""):
            job = by_ordinal.get(int(idx))
            if job is None:
                return
            jid = str(job["id"])
            if status == "sent":
                try:
                    self.images.mark_sent([jid], chat_url=latest_chat_url)
                except Exception as exc:
                    _LOG.warning("BatchImageEngine follow mark_sent warning: %s", exc)
                return
            if status == "unsent":
                # Chưa gửi: trả về hàng đợi, không tính là tác vụ của đợt này.
                try:
                    self.images.mark_unsent_requeue([jid], err or "Chưa gửi được, sẽ xếp lại.")
                except Exception:
                    pass
                by_ordinal.pop(int(idx), None)
                if jid in wave_ids:
                    wave_ids.remove(jid)
                if job in wave:
                    wave.remove(job)
                return
            try:
                self.images.mark_uncertain([jid], err or "Chưa rõ tin nhắn đã gửi tới Muse Network chưa — không tự gửi lại.")
            except Exception:
                pass

        def _record_thread_url(raw_url: str) -> None:
            nonlocal latest_chat_url, last_recorded_chat_url
            clean_url = str(raw_url or "").strip()
            if not clean_url or not _is_thread_chat_url(clean_url):
                return
            latest_chat_url = clean_url
            if clean_url != last_recorded_chat_url:
                last_recorded_chat_url = clean_url
                try:
                    self.images.set_chat_url(wave_ids, clean_url)
                except Exception as exc:
                    _LOG.warning("BatchImageEngine set_chat_url warning: %s", exc)

        def _on_url_seen(raw_url: str) -> None:
            if callable(prev_url_seen):
                try:
                    prev_url_seen(raw_url)
                except Exception:
                    pass
            _record_thread_url(raw_url)

        def _before_submit() -> None:
            nonlocal submit_called
            submit_called = True
            self.images.mark_sending(wave_ids)

        def _on_sent(chat_url: str = "") -> None:
            nonlocal sent_marked, latest_chat_url, last_recorded_chat_url
            persistable = _clean_persistable_chat_url(chat_url)
            if persistable:
                latest_chat_url = persistable
                if _is_thread_chat_url(persistable):
                    last_recorded_chat_url = persistable
            sent_marked = True
            try:
                self.images.mark_sent(wave_ids, chat_url=persistable)
            except Exception as exc:
                _LOG.warning("BatchImageEngine mark_sent warning: %s", exc)

        def _on_image_ready(idx, entry, chat_url: str = "") -> None:
            nonlocal sent_marked
            try:
                ordinal = int(idx)
            except (TypeError, ValueError):
                return
            job = by_ordinal.get(ordinal)
            if job is None:
                return
            src, worker_name = _normalize_media_entry(entry)
            if not src:
                return
            with dl_lock:
                if job["id"] in handled_ids:
                    return
                handled_ids.add(job["id"])

            _record_thread_url(str(chat_url or ""))
            effective_chat_url = (
                _clean_persistable_chat_url(str(chat_url or "")) or latest_chat_url
            )

            if not sent_marked:
                sent_marked = True
                try:
                    self.images.mark_sent(wave_ids, chat_url=effective_chat_url)
                except Exception as exc:
                    _LOG.warning("BatchImageEngine mark_sent warning: %s", exc)

            try:
                self._download_item(
                    job,
                    src,
                    browser=browser,
                    worker_name=worker_name,
                    chat_url=effective_chat_url,
                )
            except Exception as exc:
                _LOG.exception(
                    "BatchImageEngine on_image_ready error for job %s: %s",
                    job["id"],
                    exc,
                )
                try:
                    self.images.mark_download_failed(
                        job["id"],
                        str(exc)[:300],
                        attempts=1,
                        source_url=src,
                        worker_name=worker_name,
                        chat_url=effective_chat_url,
                    )
                except Exception:
                    pass

        try:
            browser = self._acquire_side_chat_browser(
                account, on_url_seen=_on_url_seen
            )
            if self.browser_factory is not None:
                prev_url_seen = getattr(browser, "url_seen", None)
                try:
                    browser.url_seen = _on_url_seen
                    wrapped_url_seen = True
                except Exception:
                    wrapped_url_seen = False

            result = muse_image.generate_image_batch(
                browser,
                items=items,
                agent_count=agent_count,
                aspect=aspect,
                before_submit=_before_submit,
                on_image_ready=_on_image_ready,
                on_sent=_on_sent,
                images=ref_paths,
                stop_event=self._stop,
                next_item=_next_item if queue_on else None,
                on_follow_result=_on_follow_result if queue_on else None,
            )
            if not isinstance(result, dict):
                result = {}

            raw_res_url = str(
                result.get("chat_url") or result.get("url") or ""
            ).strip()
            chat_url = (
                _clean_persistable_chat_url(raw_res_url)
                or latest_chat_url
                or raw_res_url
            )
            if _is_thread_chat_url(chat_url):
                _record_thread_url(chat_url)
            error_text = str(result.get("error") or "").strip()
            quota_error = str(result.get("quota_error") or error_text).strip()

            if result.get("send_uncertain"):
                pending = _pending_ids()
                if pending:
                    if _clean_persistable_chat_url(chat_url):
                        self.images.set_chat_url(
                            pending, _clean_persistable_chat_url(chat_url)
                        )
                    self.images.mark_uncertain(
                        pending,
                        error_text
                        or "Chưa rõ tin nhắn đã gửi tới Muse Network chưa — không tự gửi lại.",
                    )
                with self._lock:
                    self._last_error = (
                        error_text
                        or "Chưa rõ trạng thái gửi — đã chuyển Cần kiểm tra."
                    )
                return "uncertain"

            if not sent_marked and (
                submit_called or result.get("matched") or chat_url
            ):
                sent_marked = True
                self.images.mark_sent(
                    wave_ids, chat_url=_clean_persistable_chat_url(chat_url)
                )

            # Tải các ảnh matched chưa được tải trong callback on_image_ready
            matched = result.get("matched") or {}
            matched_pairs: list[tuple[int, object]] = []
            if isinstance(matched, dict):
                for key, entry in matched.items():
                    try:
                        matched_pairs.append((int(key), entry))
                    except (TypeError, ValueError):
                        continue
            elif isinstance(matched, list):
                for entry in matched:
                    if isinstance(entry, dict):
                        raw_ord = entry.get("ordinal") or entry.get("index")
                        try:
                            matched_pairs.append((int(raw_ord), entry))
                        except (TypeError, ValueError):
                            continue

            for ordinal, entry in matched_pairs:
                job = by_ordinal.get(ordinal)
                if job is None:
                    continue
                src, worker_name = _normalize_media_entry(entry)
                if not src:
                    continue
                with dl_lock:
                    if job["id"] in handled_ids:
                        continue
                    handled_ids.add(job["id"])
                self._download_item(
                    job,
                    src,
                    browser=browser,
                    worker_name=worker_name,
                    chat_url=chat_url,
                )

            # Xử lý các mục còn thiếu (missing) và ảnh không khớp nhãn (unmatched)
            missing_jobs: list[dict] = []
            seen_missing: set[str] = set()
            for raw_item in result.get("missing") or []:
                raw_ord = (
                    raw_item.get("ordinal")
                    if isinstance(raw_item, dict)
                    else raw_item
                )
                try:
                    ord_val = int(raw_ord)
                except (TypeError, ValueError):
                    continue
                job = by_ordinal.get(ord_val)
                if (
                    job is not None
                    and job["id"] not in handled_ids
                    and job["id"] not in seen_missing
                ):
                    seen_missing.add(job["id"])
                    missing_jobs.append(job)

            for job in wave:
                if job["id"] not in handled_ids and job["id"] not in seen_missing:
                    seen_missing.add(job["id"])
                    missing_jobs.append(job)

            unmatched = result.get("unmatched") or []
            main_quota = bool(result.get("main_quota"))

            if missing_jobs:
                if unmatched:
                    for job in missing_jobs:
                        self.images.mark_needs_review(
                            job["id"],
                            "Không rõ Ảnh số mấy — cần kiểm tra",
                            chat_url=chat_url,
                        )
                elif main_quota:
                    missing_ids = [j["id"] for j in missing_jobs]
                    quota_msg = (
                        quota_error or "Tài khoản Muse đã hết hạn mức tạo ảnh."
                    )
                    self.images.mark_unsent_requeue(missing_ids, quota_msg)
                    with self._lock:
                        self._last_error = quota_msg
                    return "main_quota"
                else:
                    for job in missing_jobs:
                        self.images.mark_needs_review(
                            job["id"],
                            "Muse không trả đủ ảnh cho dòng này — cần kiểm tra",
                            chat_url=chat_url,
                        )

            done_count = 0
            for jid in wave_ids:
                row = self.images.get_job(jid)
                if isinstance(row, dict) and row.get("status") == "done":
                    done_count += 1
            if done_count < len(wave):
                return "incomplete"

            return "ok"

        except MuseFailure as exc:
            _LOG.warning("BatchImageEngine MuseFailure (isolated): %s", exc)
            msg = str(exc)[:300] or "Lỗi Muse Network."
            with self._lock:
                self._last_error = msg
            pending = _pending_ids()
            if pending:
                if getattr(exc, "unsent", False):
                    self.images.mark_unsent_requeue(pending, msg)
                    if getattr(exc, "state", "") == "attention":
                        return "stop_requeued"
                    return "requeued"
                if submit_called or getattr(exc, "pending", False):
                    self.images.mark_uncertain(pending, msg)
                else:
                    for jid in pending:
                        self.images.mark_error(jid, msg, send_state="unsent")
            return "error"

        except Exception as exc:
            _LOG.exception("BatchImageEngine wave exception (isolated): %s", exc)
            msg = str(exc)[:300] or "Lỗi không xác định khi tạo ảnh."
            with self._lock:
                self._last_error = msg
            pending = _pending_ids()
            if pending:
                if submit_called:
                    self.images.mark_uncertain(pending, msg)
                else:
                    for jid in pending:
                        self.images.mark_error(jid, msg, send_state="unsent")
            return "error"

        finally:
            if browser is not None:
                if wrapped_url_seen:
                    try:
                        browser.url_seen = prev_url_seen
                    except Exception:
                        pass
                self._release_side_chat_browser(browser)

    # ── Tải lại / khôi phục tải thiếu (KHÔNG gửi lại prompt) ─────────────────

    def _spawn_bg(self, target, name: str) -> threading.Thread:
        def _runner():
            try:
                target()
            except Exception as exc:
                _LOG.exception(
                    "BatchImageEngine background task %s error: %s", name, exc
                )
            finally:
                with self._lock:
                    self._bg_threads.discard(threading.current_thread())

        thread = threading.Thread(target=_runner, name=name, daemon=True)
        with self._lock:
            self._bg_threads.add(thread)
        thread.start()
        return thread

    def redownload_one(self, job_id: str, sync: bool = False) -> dict:
        """Tải lại một ảnh đã có `source_url` hoặc `chat_url` mà KHÔNG gửi lại prompt."""
        job = self.images.redownload_prepare(job_id)

        def _execute() -> dict:
            src = str(job.get("source_url") or "").strip()
            chat_url = str(job.get("chat_url") or "").strip()
            if not src and not chat_url:
                err = "Chưa có link ảnh hoặc cuộc trò chuyện Muse để tải lại."
                self.images.mark_download_failed(
                    job["id"],
                    err,
                    attempts=1,
                    source_url="",
                    worker_name=str(job.get("worker_name") or ""),
                    chat_url="",
                )
                return {
                    "ok": False,
                    "path": "",
                    "sha256": "",
                    "attempts": 1,
                    "error": err,
                }
            return self._download_item(
                job,
                src,
                browser=None,
                worker_name=str(job.get("worker_name") or ""),
                chat_url=chat_url,
            )

        if sync:
            res = _execute()
            updated = self.images.get_job(job["id"]) or job
            return {"ok": bool(res.get("ok")), "job": updated, "result": res}

        self._spawn_bg(_execute, f"hana-batch-redownload-{job['id'][:8]}")
        return {"ok": True, "started": True, "job": job}

    def resume_missing_downloads(self, background: bool = True) -> dict:
        """Quét các ảnh chưa tải xong hoặc mất file trên đĩa và tải lại từ `source_url`/`chat_url`."""
        missing = self.images.missing_download_jobs()
        if not missing:
            return {
                "found": 0,
                "started": False,
                "done": 0,
                "failed": 0,
                "job_ids": [],
            }

        job_ids = [str(j["id"]) for j in missing]

        def _run_all() -> dict:
            done_count = 0
            failed_count = 0
            for job in missing:
                if self._closing:
                    break
                src = str(job.get("source_url") or "").strip()
                chat_url = str(job.get("chat_url") or "").strip()
                if not src and not chat_url:
                    continue
                try:
                    res = self._download_item(
                        job,
                        src,
                        browser=None,
                        worker_name=str(job.get("worker_name") or ""),
                        chat_url=chat_url,
                    )
                    if res.get("ok"):
                        done_count += 1
                    else:
                        failed_count += 1
                except Exception as exc:
                    _LOG.exception(
                        "BatchImageEngine resume download error for %s: %s",
                        job["id"],
                        exc,
                    )
                    failed_count += 1
            return {
                "found": len(missing),
                "started": True,
                "done": done_count,
                "failed": failed_count,
                "job_ids": job_ids,
            }

        if background:
            self._spawn_bg(_run_all, "hana-batch-image-resume-dl")
            return {"found": len(missing), "started": True, "job_ids": job_ids}

        return _run_all()

    # ── Tiện ích thư mục / tắt / snapshot ────────────────────────────────────

    def open_image_folder(self) -> str:
        """Đảm bảo thư mục `<save_dir>/Anh/` tồn tại và trả về đường dẫn tuyệt đối."""
        save_root = self._resolve_save_root()
        target = muse_network.ensure_media_subdir(save_root, "image")
        return str(target.resolve())

    def shutdown(self) -> None:
        """Dừng sạch mọi luồng tạo ảnh/tải ảnh nền; KHÔNG đóng Chrome của video Engine."""
        with self._lock:
            self._closing = True
            self._stop.set()
            self._running = False
            self._wake.set()
            worker = self._worker
            bg = list(self._bg_threads)

        current = threading.current_thread()
        if worker is not None and worker is not current and worker.is_alive():
            worker.join(timeout=5)
        for thread in bg:
            if thread is not current and thread.is_alive():
                thread.join(timeout=5)

    def snapshot(self) -> dict:
        """Trả ảnh chụp đầy đủ (store + trạng thái engine) cho UI/API."""
        snap = self.images.snapshot()
        with self._lock:
            snap["running"] = self._running
            snap["closing"] = self._closing
            snap["active_wave"] = [i for lane in sorted(self._lane_waves) for i in self._lane_waves[lane]]
            snap["last_error"] = self._last_error
            snap["phase"] = self._phase
        return snap
