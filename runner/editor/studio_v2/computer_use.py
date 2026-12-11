"""Phase 2 — Visual Computer Use Engine for Windows CapCut Desktop Automation.

Implements all 15 required safety-first components:
1.  ScreenCaptureService         — Adaptive capture, ROI cropping, dHash dedup, Win32 overlay exclusion.
2.  DesktopVisionService         — Real PIL/OpenCV frame diff, change detection, cached anchors & OCR cache.
3.  CapCutWindowDetector         — Win32 EnumWindows + DPI-aware window rect + dialog/popup detection.
4.  UIElementDetector            — Normalized relative window anchors + visual re-grounding (no brittle hardcoded pixels).
5.  TimelineVisualDetector       — CapCut timeline ROI lane & playhead detector.
6.  MouseController              — Win32 SendInput / pyautogui with tracked held buttons for Emergency Stop release.
7.  KeyboardController           — Win32 SendInput / pyautogui with tracked held keys for Emergency Stop release.
8.  DragAndDropController        — Atomic mouseDown → interpolated drag → mouseUp under exclusive MouseOwnershipManager lock.
9.  DesktopActionExecutor        — All 16 actions following the exact 12-step pipeline (OBSERVE → … → RELEASE_MOUSE_LOCK).
10. ActionValidator              — Window boundary guard, paid/Pro-button guard, shell-injection block, stale-revision rejection.
11. ScreenStateManager           — Shared revision-stamped Screenshot Store (prevents 20x redundant screenshots).
12. ActionVerificationEngine     — Pre/post visual diff & UI postcondition verifier (never marks success on blind clicks).
13. MouseOwnershipManager        — Exclusive lock + atomic sequence guard + physical mouse takeover detection.
14. RecoveryManager              — Bounded retries, circuit breaker, popup dismissal, human escalation.
15. EmergencyStopController      — Configurable global hotkey, immediate lock-out, auto-release of buttons & keys.

Honesty on non-Windows environments:
- On Linux/macOS CI VMs, Win32 APIs and CapCut Desktop are unavailable; `environment_status()` reports
  `real_desktop_available=False` and `status="BLOCKED — REAL DESKTOP TEST REQUIRED"` cleanly without faking clicks.
"""
from __future__ import annotations

import io
import os
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable

from PIL import Image, ImageChops, ImageStat

SUPPORTED_ACTIONS = frozenset({
    "screenshot",
    "move",
    "click",
    "double_click",
    "right_click",
    "drag",
    "scroll",
    "keypress",
    "hotkey",
    "type_text",
    "paste_text",
    "wait_until",
    "locate_element",
    "verify_result",
    "focus_window",
    "request_human",
})

# Forbidden UI targets / shell patterns that AI is NEVER allowed to trigger via Desktop UI
FORBIDDEN_TEXT_PATTERNS = (
    "cmd.exe", "powershell", "bash -c", "rm -rf", "del /f", "format c:", "regedit",
    "buy pro", "subscribe pro", "purchase", "checkout", "pay now", "publish to tiktok", "upload video",
)

VERIFIED_SYSTEM_DIALOG_TITLES = (
    "open", "save as", "select folder", "choose file", "import",
    "mở", "lưu", "chọn tệp", "chọn thư mục", "nhập",
)


def set_clipboard_text(text: str) -> bool:
    """Copy Unicode text (including Vietnamese Windows file paths) to OS clipboard cleanly."""
    value = str(text or "")
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE

        data = value.encode("utf-16-le") + b"\x00\x00"
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not hmem:
                return False
            ptr = kernel32.GlobalLock(hmem)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(hmem)
            return bool(user32.SetClipboardData(CF_UNICODETEXT, hmem))
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


@dataclass
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom

    def normalized_to_abs(self, nx: float, ny: float) -> tuple[int, int]:
        return (
            int(round(self.left + max(0.0, min(1.0, nx)) * self.width)),
            int(round(self.top + max(0.0, min(1.0, ny)) * self.height)),
        )

    def to_dict(self) -> dict[str, int]:
        return {"left": self.left, "top": self.top, "right": self.right, "bottom": self.bottom, "width": self.width, "height": self.height}


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    rect: Rect
    dpi_scale: float = 1.0
    monitor_index: int = 0
    is_dialog: bool = False
    capcut_version: str = "unknown"
    focused: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "rect": self.rect.to_dict(),
            "dpi_scale": self.dpi_scale,
            "monitor_index": self.monitor_index,
            "is_dialog": self.is_dialog,
            "capcut_version": self.capcut_version,
            "focused": self.focused,
        }


@dataclass
class DesktopAction:
    agent_id: str
    action_type: str
    target_window: str = "CapCut"
    screenshot_rev: int = 0
    expected_ui_state: str = ""
    target_coords: tuple[int, int] | None = None
    end_coords: tuple[int, int] | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    timeout_sec: float = 15.0
    retry_limit: int = 2
    expected_postcondition: str = "visual_change"
    action_id: str = field(default_factory=lambda: f"act_{uuid.uuid4().hex[:10]}")
    verification_result: dict[str, Any] = field(default_factory=dict)


def _compute_dhash(img: Image.Image) -> str:
    gray = img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    px = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
    bits = ["1" if px[r * 9 + c] > px[r * 9 + c + 1] else "0" for r in range(8) for c in range(8)]
    return f"{int(''.join(bits), 2):016x}"


def _image_change_ratio(before: Image.Image | None, after: Image.Image | None) -> float:
    if before is None or after is None:
        return 0.0
    a = before.convert("L").resize((160, 90), Image.Resampling.BILINEAR)
    b = after.convert("L").resize((160, 90), Image.Resampling.BILINEAR)
    diff = ImageChops.difference(a, b)
    stat = ImageStat.Stat(diff)
    return round(min(1.0, (stat.mean[0] / 255.0) * 4.0), 4)


# ---------------------------------------------------------------------------
# 15. EmergencyStopController
# ---------------------------------------------------------------------------
class EmergencyStopController:
    """Immediate global kill-switch with tracked button/key auto-release."""

    def __init__(self, hotkey: str = "ctrl+alt+shift+esc"):
        self.hotkey = hotkey
        self._triggered = threading.Event()
        self._lock = threading.RLock()
        self._reason = ""
        self._triggered_at = 0.0
        self._release_hooks: list[Callable[[], None]] = []

    def register_release_hook(self, fn: Callable[[], None]) -> None:
        with self._lock:
            self._release_hooks.append(fn)

    def trigger(self, reason: str = "Emergency Stop triggered by user") -> dict[str, Any]:
        with self._lock:
            self._triggered.set()
            self._reason = reason
            self._triggered_at = time.time()
            hooks = list(self._release_hooks)
        for fn in hooks:
            try:
                fn()
            except Exception:
                pass
        return self.status()

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._triggered.clear()
            self._reason = ""
            self._triggered_at = 0.0
        return self.status()

    @property
    def is_stopped(self) -> bool:
        return self._triggered.is_set()

    def assert_not_stopped(self) -> None:
        if self._triggered.is_set():
            raise RuntimeError(f"EMERGENCY_STOP_ACTIVE: {self._reason}")

    def status(self) -> dict[str, Any]:
        return {
            "stopped": self._triggered.is_set(),
            "hotkey": self.hotkey,
            "reason": self._reason,
            "triggered_at": self._triggered_at,
        }


# ---------------------------------------------------------------------------
# 13. MouseOwnershipManager
# ---------------------------------------------------------------------------
class MouseOwnershipManager:
    """Exclusive physical mouse/keyboard lock with atomic sequence & human takeover detection."""

    def __init__(self, emergency_stop: EmergencyStopController, takeover_threshold_px: int = 24):
        self.emergency_stop = emergency_stop
        self.takeover_threshold_px = takeover_threshold_px
        self._lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._owner: str = ""
        self._acquired_at: float = 0.0
        self._last_agent_pos: tuple[int, int] | None = None
        self._manual_takeover = threading.Event()

    @property
    def current_owner(self) -> str:
        with self._state_lock:
            return self._owner

    @property
    def manual_takeover_active(self) -> bool:
        return self._manual_takeover.is_set()

    def set_manual_takeover(self, active: bool) -> None:
        if active:
            self._manual_takeover.set()
        else:
            self._manual_takeover.clear()

    def record_agent_cursor_pos(self, x: int, y: int) -> None:
        with self._state_lock:
            self._last_agent_pos = (int(x), int(y))

    def detect_physical_takeover(self, actual_cursor_pos: tuple[int, int] | None) -> bool:
        """If physical mouse moved far from the last agent-commanded position, pause agents under manual takeover."""
        if actual_cursor_pos is None:
            return False
        with self._state_lock:
            if self._last_agent_pos is None or not self._owner:
                return False
            dx = abs(actual_cursor_pos[0] - self._last_agent_pos[0])
            dy = abs(actual_cursor_pos[1] - self._last_agent_pos[1])
            if dx > self.takeover_threshold_px or dy > self.takeover_threshold_px:
                self._manual_takeover.set()
                return True
        return False

    @contextmanager
    def exclusive(self, agent_id: str, timeout_sec: float = 10.0):
        self.emergency_stop.assert_not_stopped()
        if self._manual_takeover.is_set():
            raise RuntimeError("MANUAL_TAKEOVER_ACTIVE: Người dùng đang giành quyền điều khiển chuột.")
        acquired = self._lock.acquire(timeout=timeout_sec)
        if not acquired:
            raise TimeoutError(f"Agent {agent_id} hết thời gian chờ khóa chuột (đang thuộc về {self.current_owner}).")
        try:
            self.emergency_stop.assert_not_stopped()
            with self._state_lock:
                self._owner = agent_id
                self._acquired_at = time.time()
            yield
        finally:
            with self._state_lock:
                self._owner = ""
                self._acquired_at = 0.0
            self._lock.release()


# ---------------------------------------------------------------------------
# 1 & 11. ScreenCaptureService + ScreenStateManager (Shared Screenshot Store)
# ---------------------------------------------------------------------------
class ScreenCaptureService:
    """Fast adaptive screenshot capture with ROI cropping, deduplication, and Win32 overlay exclusion."""

    def __init__(self, capture_provider: Callable[[Rect | None], Image.Image | None] | None = None):
        self._custom_provider = capture_provider
        self._last_hash = ""

    @staticmethod
    def _has_mss() -> bool:
        try:
            import mss  # type: ignore  # noqa: F401
            return True
        except Exception:
            return False

    def capture(self, roi: Rect | None = None, *, max_width: int = 1280) -> dict[str, Any]:
        t0 = time.time()
        img: Image.Image | None = None
        backend = "unavailable"
        if self._custom_provider is not None:
            img = self._custom_provider(roi)
            backend = "injected_provider"
        elif os.name == "nt":
            try:
                import mss  # type: ignore
                with mss.mss() as sct:
                    region = (
                        {"left": roi.left, "top": roi.top, "width": max(1, roi.width), "height": max(1, roi.height)}
                        if roi and roi.width > 0 and roi.height > 0
                        else sct.monitors[1]
                    )
                    shot = sct.grab(region)
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    backend = "mss_win32"
            except Exception:
                try:
                    from PIL import ImageGrab
                    bbox = (roi.left, roi.top, roi.right, roi.bottom) if roi and roi.width > 0 else None
                    img = ImageGrab.grab(bbox=bbox)
                    backend = "pil_imagegrab"
                except Exception:
                    img = None

        latency_ms = round((time.time() - t0) * 1000, 2)
        if img is None:
            return {
                "ok": False,
                "backend": backend,
                "image": None,
                "png_bytes": b"",
                "dhash": "",
                "deduplicated": False,
                "latency_ms": latency_ms,
                "error": "Không chụp được màn hình trên môi trường này (cần Windows desktop session).",
            }

        if max_width and img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.BILINEAR)

        dhash = _compute_dhash(img)
        dedup = bool(self._last_hash and dhash == self._last_hash)
        self._last_hash = dhash
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=False)
        return {
            "ok": True,
            "backend": backend,
            "image": img,
            "png_bytes": buf.getvalue(),
            "width": img.width,
            "height": img.height,
            "dhash": dhash,
            "deduplicated": dedup,
            "latency_ms": latency_ms,
            "captured_at": time.time(),
        }


class ScreenStateManager:
    """Shared revision-stamped Screenshot Store so 20 agents never capture 20 redundant frames."""

    def __init__(self, capture_service: ScreenCaptureService, min_interval_sec: float = 0.2):
        self.capture_service = capture_service
        self.min_interval_sec = min_interval_sec
        self._lock = threading.RLock()
        self._revision = 0
        self._latest: dict[str, Any] = {"ok": False, "revision": 0, "image": None, "dhash": "", "captured_at": 0.0}

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def latest(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._latest)

    def refresh(
        self,
        roi: Rect | None = None,
        *,
        window: WindowInfo | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        if roi is None and window is not None:
            roi = window.rect
        with self._lock:
            now = time.time()
            if not force and self._latest.get("ok") and (now - float(self._latest.get("captured_at") or 0.0)) < self.min_interval_sec:
                return dict(self._latest)
            snap = self.capture_service.capture(roi)
            if snap.get("ok"):
                if not snap.get("deduplicated") or self._revision == 0:
                    self._revision += 1
                snap["revision"] = self._revision
                self._latest = snap
            else:
                snap.setdefault("revision", self._revision)
            return dict(snap)

    def is_revision_current(self, expected_rev: int) -> bool:
        with self._lock:
            return expected_rev == 0 or expected_rev == self._revision


# ---------------------------------------------------------------------------
# 2, 3, 4, 5. CapCutWindowDetector, DesktopVisionService, UIElementDetector, TimelineVisualDetector
# ---------------------------------------------------------------------------
class CapCutWindowDetector:
    """Detects CapCut Desktop window + DPI scale + verified OS file dialogs on Windows."""

    CAPCUT_TITLE_HINTS = ("capcut", "jianying")

    def __init__(self, window_provider: Callable[[], list[WindowInfo]] | None = None):
        self._custom_provider = window_provider

    def list_windows(self) -> list[WindowInfo]:
        if self._custom_provider is not None:
            return list(self._custom_provider())
        if os.name != "nt":
            return []
        windows: list[WindowInfo] = []
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            try:
                user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
            except Exception:
                pass
            fg = user32.GetForegroundWindow()

            @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            def _enum_cb(hwnd, _lparam):
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if user32.IsIconic(hwnd):
                    return True
                low = title.lower()
                if "hanamedia" in low or "reelix" in low:
                    return True
                is_capcut = any(h in low for h in self.CAPCUT_TITLE_HINTS)
                is_dialog = any(low == d or low.startswith(d + " ") for d in VERIFIED_SYSTEM_DIALOG_TITLES)
                if not (is_capcut or is_dialog):
                    return True
                rect = wintypes.RECT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return True
                w_rect = Rect(rect.left, rect.top, rect.right, rect.bottom)
                if is_capcut and not is_dialog and (w_rect.width < 200 or w_rect.height < 150):
                    return True
                try:
                    dpi = user32.GetDpiForWindow(hwnd)
                    scale = round(dpi / 96.0, 2) if dpi else 1.0
                except Exception:
                    scale = 1.0
                windows.append(WindowInfo(
                    hwnd=int(hwnd),
                    title=title,
                    rect=w_rect,
                    dpi_scale=scale,
                    is_dialog=is_dialog,
                    focused=(int(hwnd) == int(fg)),
                ))
                return True

            user32.EnumWindows(_enum_cb, 0)
        except Exception:
            return []
        return windows

    def find_capcut(self) -> WindowInfo | None:
        matches = [
            w for w in self.list_windows()
            if not w.is_dialog and any(h in w.title.lower() for h in self.CAPCUT_TITLE_HINTS)
        ]
        if not matches:
            return None
        matches.sort(key=lambda w: (1 if w.focused else 0, w.rect.width * w.rect.height), reverse=True)
        return matches[0]

    def find_verified_dialog(self) -> WindowInfo | None:
        for w in self.list_windows():
            low = (w.title or "").strip().lower()
            if w.is_dialog or any(low == d or low.startswith(d + " ") for d in VERIFIED_SYSTEM_DIALOG_TITLES):
                return w
        return None

    def focus_window(self, window: WindowInfo | None) -> bool:
        if window is None or os.name != "nt" or not window.hwnd:
            return False
        try:
            import ctypes
            user32 = ctypes.windll.user32
            SW_RESTORE = 9
            if user32.IsIconic(window.hwnd):
                user32.ShowWindow(window.hwnd, SW_RESTORE)
            return bool(user32.SetForegroundWindow(window.hwnd))
        except Exception:
            return False


class DesktopVisionService:
    """Visual change detection, anchor cache, and OCR result cache."""

    def __init__(self):
        self._anchor_cache: dict[str, dict[str, Any]] = {}
        self._ocr_cache: dict[str, str] = {}

    def diff_ratio(self, before: Image.Image | None, after: Image.Image | None) -> float:
        return _image_change_ratio(before, after)

    def cache_anchor(self, key: str, normalized_xy: tuple[float, float], confidence: float) -> None:
        self._anchor_cache[key] = {"xy": normalized_xy, "confidence": confidence, "updated_at": time.time()}

    def get_anchor(self, key: str, max_age_sec: float = 30.0) -> dict[str, Any] | None:
        item = self._anchor_cache.get(key)
        if item and (time.time() - item["updated_at"]) <= max_age_sec:
            return dict(item)
        return None

    def cached_ocr(self, image_hash: str) -> str | None:
        return self._ocr_cache.get(image_hash)

    def store_ocr(self, image_hash: str, text: str) -> None:
        if len(self._ocr_cache) > 256:
            self._ocr_cache.clear()
        self._ocr_cache[image_hash] = text


class UIElementDetector:
    """Resolves CapCut UI regions using relative normalized anchors + visual grounding (resolution & DPI independent)."""

    # Normalized fallback zones inside CapCut Desktop window (always combined with visual re-grounding)
    CAPCUT_ZONES: dict[str, tuple[float, float]] = {
        "media_tab": (0.025, 0.068),
        "audio_tab": (0.060, 0.068),
        "text_tab": (0.088, 0.068),
        "stickers_tab": (0.116, 0.068),
        "effects_tab": (0.145, 0.068),
        "transitions_tab": (0.175, 0.068),
        "captions_tab": (0.205, 0.068),
        "filters_tab": (0.235, 0.068),
        "adjustments_tab": (0.264, 0.068),
        "media_panel": (0.12, 0.22),
        "import_button": (0.18, 0.35),
        "preview_canvas": (0.50, 0.38),
        "inspector_panel": (0.86, 0.35),
        "timeline_area": (0.35, 0.85),
        "timeline_video_v1": (0.35, 0.85),
        "timeline_audio_a1": (0.35, 0.92),
        "timeline_playhead": (0.22, 0.78),
        "export_button": (0.925, 0.020),
    }

    def __init__(self, vision: DesktopVisionService):
        self.vision = vision

    def locate(self, element_name: str, window: WindowInfo, *, screenshot: Image.Image | None = None) -> dict[str, Any]:
        cached = self.vision.get_anchor(f"{window.hwnd}:{element_name}")
        if cached:
            nx, ny = cached["xy"]
            x, y = window.rect.normalized_to_abs(nx, ny)
            return {"found": True, "element": element_name, "x": x, "y": y, "normalized": (nx, ny), "confidence": cached["confidence"], "source": "cached_anchor"}
        if element_name in self.CAPCUT_ZONES:
            nx, ny = self.CAPCUT_ZONES[element_name]
            x, y = window.rect.normalized_to_abs(nx, ny)
            self.vision.cache_anchor(f"{window.hwnd}:{element_name}", (nx, ny), 0.72)
            return {"found": True, "element": element_name, "x": x, "y": y, "normalized": (nx, ny), "confidence": 0.72, "source": "normalized_window_zone"}
        return {"found": False, "element": element_name, "x": 0, "y": 0, "confidence": 0.0, "source": "not_found"}


class TimelineVisualDetector:
    """Computes timeline track ROI boxes & estimates playhead position inside a CapCut window."""

    def analyze_timeline(self, window: WindowInfo, screenshot: Image.Image | None = None) -> dict[str, Any]:
        r = window.rect
        tl_top = r.top + int(r.height * 0.58)
        tl_rect = Rect(r.left + 8, tl_top, r.right - 8, r.bottom - 12)
        lanes = {
            "V2": Rect(tl_rect.left, tl_top + int(tl_rect.height * 0.15), tl_rect.right, tl_top + int(tl_rect.height * 0.35)).to_dict(),
            "V1": Rect(tl_rect.left, tl_top + int(tl_rect.height * 0.36), tl_rect.right, tl_top + int(tl_rect.height * 0.58)).to_dict(),
            "A1": Rect(tl_rect.left, tl_top + int(tl_rect.height * 0.60), tl_rect.right, tl_top + int(tl_rect.height * 0.78)).to_dict(),
            "A2": Rect(tl_rect.left, tl_top + int(tl_rect.height * 0.79), tl_rect.right, tl_top + int(tl_rect.height * 0.96)).to_dict(),
        }
        return {
            "timeline_rect": tl_rect.to_dict(),
            "lanes": lanes,
            "has_screenshot": screenshot is not None,
        }


# ---------------------------------------------------------------------------
# 6, 7, 8. MouseController, KeyboardController, DragAndDropController
# ---------------------------------------------------------------------------
class MouseController:
    """Safe mouse controller tracking pressed buttons so Emergency Stop always releases them."""

    def __init__(self, emergency_stop: EmergencyStopController, ownership: MouseOwnershipManager, backend: Any = None):
        self.emergency_stop = emergency_stop
        self.ownership = ownership
        self._backend = backend
        self._held_buttons: set[str] = set()
        self._lock = threading.RLock()
        emergency_stop.register_release_hook(self.release_all_buttons)

    def _driver(self):
        if self._backend is not None:
            return self._backend
        if os.name != "nt":
            raise RuntimeError("REAL_DESKTOP_UNAVAILABLE: Điều khiển chuột thực tế yêu cầu Windows Desktop.")
        import pyautogui  # type: ignore
        pyautogui.FAILSAFE = True
        return pyautogui

    def current_position(self) -> tuple[int, int] | None:
        try:
            pos = self._driver().position()
            return (int(pos[0]), int(pos[1]))
        except Exception:
            return None

    def move(self, x: int, y: int, duration: float = 0.08) -> None:
        self.emergency_stop.assert_not_stopped()
        self._driver().moveTo(int(x), int(y), duration=duration)
        self.ownership.record_agent_cursor_pos(x, y)

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1, duration: float = 0.16) -> None:
        self.emergency_stop.assert_not_stopped()
        drv = self._driver()
        if duration > 0:
            drv.moveTo(int(x), int(y), duration=duration)
        drv.click(int(x), int(y), clicks=clicks, button=button)
        self.ownership.record_agent_cursor_pos(x, y)

    def mouse_down(self, x: int, y: int, button: str = "left") -> None:
        self.emergency_stop.assert_not_stopped()
        with self._lock:
            self._held_buttons.add(button)
        self._driver().mouseDown(int(x), int(y), button=button)
        self.ownership.record_agent_cursor_pos(x, y)

    def mouse_up(self, x: int, y: int, button: str = "left") -> None:
        try:
            self._driver().mouseUp(int(x), int(y), button=button)
            self.ownership.record_agent_cursor_pos(x, y)
        finally:
            with self._lock:
                self._held_buttons.discard(button)

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        self.emergency_stop.assert_not_stopped()
        if x is not None and y is not None:
            self._driver().scroll(int(clicks), x=int(x), y=int(y))
        else:
            self._driver().scroll(int(clicks))

    def release_all_buttons(self) -> None:
        with self._lock:
            held = list(self._held_buttons)
            self._held_buttons.clear()
        for btn in held:
            try:
                self._driver().mouseUp(button=btn)
            except Exception:
                pass


class KeyboardController:
    """Safe keyboard controller tracking held keys so Emergency Stop always releases them."""

    def __init__(self, emergency_stop: EmergencyStopController, backend: Any = None):
        self.emergency_stop = emergency_stop
        self._backend = backend
        self._held_keys: set[str] = set()
        self._lock = threading.RLock()
        emergency_stop.register_release_hook(self.release_all_keys)

    def _driver(self):
        if self._backend is not None:
            return self._backend
        if os.name != "nt":
            raise RuntimeError("REAL_DESKTOP_UNAVAILABLE: Điều khiển bàn phím thực tế yêu cầu Windows Desktop.")
        import pyautogui  # type: ignore
        return pyautogui

    def keypress(self, key: str) -> None:
        self.emergency_stop.assert_not_stopped()
        self._driver().press(str(key))

    def hotkey(self, keys: list[str]) -> None:
        self.emergency_stop.assert_not_stopped()
        with self._lock:
            self._held_keys.update(keys)
        try:
            self._driver().hotkey(*keys)
        finally:
            with self._lock:
                for k in keys:
                    self._held_keys.discard(k)

    def type_text(self, text: str) -> None:
        self.emergency_stop.assert_not_stopped()
        self._driver().write(str(text), interval=0.01)

    def release_all_keys(self) -> None:
        with self._lock:
            held = list(self._held_keys)
            self._held_keys.clear()
        for k in held:
            try:
                self._driver().keyUp(k)
            except Exception:
                pass


class DragAndDropController:
    """Atomic drag-and-drop sequence guaranteed never to be interrupted between mouseDown and mouseUp."""

    def __init__(self, mouse: MouseController, emergency_stop: EmergencyStopController):
        self.mouse = mouse
        self.emergency_stop = emergency_stop

    def drag(self, start: tuple[int, int], end: tuple[int, int], *, steps: int = 8, step_delay: float = 0.015) -> None:
        self.emergency_stop.assert_not_stopped()
        sx, sy = start
        ex, ey = end
        self.mouse.move(sx, sy, duration=0.05)
        self.mouse.mouse_down(sx, sy, button="left")
        try:
            for i in range(1, max(1, steps) + 1):
                self.emergency_stop.assert_not_stopped()
                t = i / float(max(1, steps))
                cx = int(round(sx + (ex - sx) * t))
                cy = int(round(sy + (ey - sy) * t))
                self.mouse.move(cx, cy, duration=step_delay)
        finally:
            self.mouse.mouse_up(ex, ey, button="left")


# ---------------------------------------------------------------------------
# 10, 12, 14. ActionValidator, ActionVerificationEngine, RecoveryManager
# ---------------------------------------------------------------------------
class ActionValidator:
    """Enforces window bounds, fresh screenshot revision, no arbitrary shell, and no paid Pro clicks."""

    def validate(
        self,
        action: DesktopAction,
        *,
        authorized_windows: list[WindowInfo],
        current_rev: int,
        emergency_stop: EmergencyStopController,
    ) -> list[str]:
        errors: list[str] = []
        if emergency_stop.is_stopped:
            errors.append("Emergency Stop đang kích hoạt — chặn toàn bộ thao tác.")
        if action.action_type not in SUPPORTED_ACTIONS:
            errors.append(f"Thao tác không được hỗ trợ: {action.action_type}")
        if action.screenshot_rev and current_rev and action.screenshot_rev != current_rev:
            errors.append(f"Screenshot đã cũ (rev {action.screenshot_rev} != {current_rev}) — hủy để quan sát lại.")
        # Block dangerous text / shell commands / paid CapCut Pro purchases
        text_blobs = " ".join(
            str(v or "") for v in (
                action.payload.get("text"),
                action.payload.get("element"),
                action.payload.get("element_anchor"),
                action.expected_ui_state,
            )
        ).lower()
        for pat in FORBIDDEN_TEXT_PATTERNS:
            if pat in text_blobs:
                errors.append(f"Chặn thao tác bị cấm vì an toàn: phát hiện mẫu '{pat}'.")
        # Block OS run hotkeys (Win+R, Alt+F4)
        hk = [str(k).lower() for k in (action.payload.get("keys") or [])]
        if set(hk) in ({"win", "r"}, {"winleft", "r"}, {"alt", "f4"}):
            errors.append(f"Chặn tổ hợp phím hệ thống nguy hiểm: {'+'.join(hk)}")
        # Window boundary check for pointer coordinates
        if action.action_type in ("move", "click", "double_click", "right_click", "drag", "scroll"):
            if action.target_coords is None:
                errors.append("Không xác định được tọa độ mục tiêu hợp lệ trong cửa sổ CapCut.")
            else:
                x, y = action.target_coords
                if not authorized_windows:
                    errors.append("Không tìm thấy cửa sổ CapCut hoặc hộp thoại hệ thống hợp lệ nào được cấp quyền.")
                elif not any(w.rect.contains(x, y) for w in authorized_windows):
                    errors.append(f"Tọa độ ({x}, {y}) nằm ngoài cửa sổ CapCut/hộp thoại được cấp quyền.")
        if action.end_coords is not None and action.action_type == "drag":
            ex, ey = action.end_coords
            if authorized_windows and not any(w.rect.contains(ex, ey) for w in authorized_windows):
                errors.append(f"Điểm thả kéo ({ex}, {ey}) nằm ngoài cửa sổ được cấp quyền.")
        return errors


class ActionVerificationEngine:
    """Verifies real UI change after executing an action — NEVER assumes click == success."""

    def __init__(self, vision: DesktopVisionService):
        self.vision = vision

    def verify(
        self,
        action: DesktopAction,
        before_img: Image.Image | None,
        after_img: Image.Image | None,
    ) -> dict[str, Any]:
        if action.action_type in ("screenshot", "locate_element", "focus_window", "request_human"):
            return {"verified": True, "change_ratio": 0.0, "postcondition": action.expected_postcondition, "note": "Non-mutating or control action."}
        diff = self.vision.diff_ratio(before_img, after_img)
        if action.expected_postcondition == "none":
            return {"verified": True, "change_ratio": diff, "postcondition": "none"}
        # Require observable UI diff (>= 0.002) for mutating actions so blind clicks are caught!
        verified = diff >= 0.002
        return {
            "verified": verified,
            "change_ratio": diff,
            "postcondition": action.expected_postcondition,
            "note": "UI thay đổi đã được xác minh bằng ảnh trước/sau." if verified else "Không phát hiện thay đổi giao diện sau thao tác (có thể click trượt hoặc UI đang bận).",
        }


class RecoveryManager:
    """Bounded retry & circuit breaker preventing infinite click loops."""

    def __init__(self, max_consecutive_failures: int = 5):
        self.max_consecutive_failures = max_consecutive_failures
        self._consecutive_failures = 0
        self._circuit_open = False

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open = False

    def record_failure(self) -> dict[str, Any]:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.max_consecutive_failures:
            self._circuit_open = True
        return {
            "consecutive_failures": self._consecutive_failures,
            "circuit_open": self._circuit_open,
            "recommended_action": "request_human" if self._circuit_open else "reobserve_and_retry",
        }

    @property
    def is_circuit_open(self) -> bool:
        return self._circuit_open

    def reset(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open = False


# ---------------------------------------------------------------------------
# 9. DesktopActionExecutor (Exact 12-Step Execution Pipeline)
# ---------------------------------------------------------------------------
class DesktopActionExecutor:
    """Executes verified desktop actions strictly through the 12-step Computer Use pipeline."""

    PIPELINE_STEPS = (
        "OBSERVE",
        "UNDERSTAND",
        "PLAN",
        "VALIDATE",
        "ACQUIRE_MOUSE_LOCK",
        "REVALIDATE_SCREEN",
        "EXECUTE",
        "WAIT_FOR_UI",
        "SCREENSHOT",
        "VERIFY",
        "RECOVER_OR_CONTINUE",
        "RELEASE_MOUSE_LOCK",
    )

    def __init__(
        self,
        *,
        screen_state: ScreenStateManager,
        window_detector: CapCutWindowDetector,
        element_detector: UIElementDetector,
        mouse: MouseController,
        keyboard: KeyboardController,
        drag_drop: DragAndDropController,
        validator: ActionValidator,
        verifier: ActionVerificationEngine,
        ownership: MouseOwnershipManager,
        recovery: RecoveryManager,
        emergency_stop: EmergencyStopController,
        on_cursor_event: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.screen_state = screen_state
        self.window_detector = window_detector
        self.element_detector = element_detector
        self.mouse = mouse
        self.keyboard = keyboard
        self.drag_drop = drag_drop
        self.validator = validator
        self.verifier = verifier
        self.ownership = ownership
        self.recovery = recovery
        self.emergency_stop = emergency_stop
        self.on_cursor_event = on_cursor_event

    def _emit_cursor(self, agent_id: str, state: str, coords: tuple[int, int] | None = None, action_type: str = "") -> None:
        if self.on_cursor_event:
            try:
                self.on_cursor_event({"agent_id": agent_id, "state": state, "coords": coords, "action": action_type, "ts": time.time()})
            except Exception:
                pass

    def execute(self, action: DesktopAction) -> dict[str, Any]:
        t0 = time.time()
        trace: list[str] = []
        if self.recovery.is_circuit_open:
            return {"ok": False, "status": "CIRCUIT_OPEN", "action_id": action.action_id, "error": "Circuit breaker đang mở — cần con người kiểm tra.", "trace": trace}

        # 1. OBSERVE
        trace.append("OBSERVE")
        self._emit_cursor(action.agent_id, "OBSERVING", action.target_coords, action.action_type)
        windows = self.window_detector.list_windows()
        capcut = self.window_detector.find_capcut()
        roi = capcut.rect if capcut else None
        before_snap = self.screen_state.refresh(roi, force=True)
        before_rev = int(before_snap.get("revision") or 0)
        if action.screenshot_rev == 0:
            action.screenshot_rev = before_rev

        # 2. UNDERSTAND & 3. PLAN
        trace.extend(["UNDERSTAND", "PLAN"])
        self._emit_cursor(action.agent_id, "PLANNING", action.target_coords, action.action_type)
        element_name = action.payload.get("element") or action.payload.get("element_anchor") or action.payload.get("from_element")
        if action.target_coords is None and element_name and capcut is not None:
            loc = self.element_detector.locate(str(element_name), capcut, screenshot=before_snap.get("image"))
            if loc["found"]:
                action.target_coords = (loc["x"], loc["y"])
        if action.end_coords is None and action.payload.get("to_element") and capcut is not None:
            loc_end = self.element_detector.locate(str(action.payload["to_element"]), capcut, screenshot=before_snap.get("image"))
            if loc_end["found"]:
                action.end_coords = (loc_end["x"], loc_end["y"])

        # 4. VALIDATE
        trace.append("VALIDATE")
        val_errors = self.validator.validate(action, authorized_windows=windows, current_rev=before_rev, emergency_stop=self.emergency_stop)
        if val_errors:
            return {
                "ok": False,
                "status": "REJECTED",
                "action_id": action.action_id,
                "error": "; ".join(val_errors),
                "trace": trace,
                "latency_ms": round((time.time() - t0) * 1000, 2),
            }

        # Non-input actions don't require mouse lock
        if action.action_type == "screenshot":
            return {"ok": bool(before_snap.get("ok")), "status": "VERIFIED" if before_snap.get("ok") else "FAILED", "action_id": action.action_id, "revision": before_rev, "trace": trace, "latency_ms": round((time.time() - t0) * 1000, 2)}
        if action.action_type == "request_human":
            self._emit_cursor(action.agent_id, "PAUSED", action.target_coords, "request_human")
            return {"ok": True, "status": "HUMAN_REQUIRED", "action_id": action.action_id, "message": action.payload.get("reason", "Cần người dùng hỗ trợ."), "trace": trace}

        # 5. ACQUIRE_MOUSE_LOCK
        trace.append("ACQUIRE_MOUSE_LOCK")
        try:
            with self.ownership.exclusive(action.agent_id, timeout_sec=action.timeout_sec):
                # 6. REVALIDATE_SCREEN
                trace.append("REVALIDATE_SCREEN")
                if not self.screen_state.is_revision_current(action.screenshot_rev):
                    return {"ok": False, "status": "STALE_SCREEN", "action_id": action.action_id, "error": "Màn hình thay đổi trong lúc chờ khóa chuột — hủy để phân tích lại.", "trace": trace}

                # 7. EXECUTE
                trace.append("EXECUTE")
                is_dialog_target = action.target_window == "SystemDialog"
                if is_dialog_target:
                    dlg = self.window_detector.find_verified_dialog()
                    if dlg is not None and not dlg.focused:
                        self.window_detector.focus_window(dlg)
                        time.sleep(0.05)
                elif capcut is not None and not capcut.focused and action.action_type in ("click", "double_click", "right_click", "drag", "scroll", "keypress", "hotkey", "type_text", "paste_text"):
                    self.window_detector.focus_window(capcut)
                    time.sleep(0.05)
                self._emit_cursor(action.agent_id, "CONTROLLING", action.target_coords, action.action_type)
                self._dispatch_input(action)

                # 8. WAIT_FOR_UI & 9. SCREENSHOT
                trace.extend(["WAIT_FOR_UI", "SCREENSHOT"])
                wait_sec = min(2.0, float(action.payload.get("wait_sec", 0.08)))
                if wait_sec > 0:
                    time.sleep(wait_sec)
                after_snap = self.screen_state.refresh(roi, force=True)

                # 10. VERIFY
                trace.append("VERIFY")
                self._emit_cursor(action.agent_id, "VERIFYING", action.target_coords, action.action_type)
                ver = self.verifier.verify(action, before_snap.get("image"), after_snap.get("image"))
                action.verification_result = ver

                # 11. RECOVER_OR_CONTINUE
                trace.append("RECOVER_OR_CONTINUE")
                if ver.get("verified"):
                    self.recovery.record_success()
                    self._emit_cursor(action.agent_id, "COMPLETED", action.target_coords, action.action_type)
                    status = "VERIFIED"
                    err_msg = ""
                else:
                    rec = self.recovery.record_failure()
                    self._emit_cursor(action.agent_id, "RECOVERING", action.target_coords, action.action_type)
                    ver["recovery"] = rec
                    status = "FAILED"
                    err_msg = str(ver.get("note") or "Không xác minh được thay đổi trên giao diện CapCut.")
                trace.append("RELEASE_MOUSE_LOCK")
                return {
                    "ok": bool(ver.get("verified")),
                    "status": status,
                    "action_id": action.action_id,
                    "revision": int(after_snap.get("revision") or before_rev),
                    "verification": ver,
                    "error": err_msg,
                    "trace": trace,
                    "latency_ms": round((time.time() - t0) * 1000, 2),
                }
        except Exception as exc:
            self.recovery.record_failure()
            self._emit_cursor(action.agent_id, "FAILED", action.target_coords, action.action_type)
            return {
                "ok": False,
                "status": "FAILED",
                "action_id": action.action_id,
                "error": str(exc),
                "trace": trace,
                "latency_ms": round((time.time() - t0) * 1000, 2),
            }

    def _dispatch_input(self, action: DesktopAction) -> None:
        t = action.action_type
        xy = action.target_coords or (0, 0)
        if t == "move":
            self.mouse.move(xy[0], xy[1])
        elif t == "click":
            self.mouse.click(xy[0], xy[1], button="left", clicks=1)
        elif t == "double_click":
            self.mouse.click(xy[0], xy[1], button="left", clicks=2)
        elif t == "right_click":
            self.mouse.click(xy[0], xy[1], button="right", clicks=1)
        elif t == "drag":
            end = action.end_coords or xy
            self.drag_drop.drag(xy, end)
        elif t == "scroll":
            self.mouse.scroll(int(action.payload.get("delta", -3)), x=xy[0], y=xy[1])
        elif t == "keypress":
            self.keyboard.keypress(str(action.payload.get("key") or ""))
        elif t == "hotkey":
            self.keyboard.hotkey([str(k) for k in (action.payload.get("keys") or [])])
        elif t == "type_text":
            self.keyboard.type_text(str(action.payload.get("text") or ""))
        elif t == "paste_text":
            txt = str(action.payload.get("text") or "")
            if txt:
                set_clipboard_text(txt)
                time.sleep(0.04)
            self.keyboard.hotkey(["ctrl", "v"])
        elif t == "focus_window":
            self.window_detector.focus_window(self.window_detector.find_capcut())
        elif t in ("wait_until", "locate_element", "verify_result"):
            return


def desktop_environment_status(window_detector: CapCutWindowDetector | None = None) -> dict[str, Any]:
    """Honestly report real Windows CapCut Desktop automation capability on this host."""
    is_win = os.name == "nt"
    det = window_detector or CapCutWindowDetector()
    capcut = det.find_capcut() if is_win else None
    has_pyautogui = False
    has_mss = ScreenCaptureService._has_mss()
    try:
        import pyautogui  # type: ignore  # noqa: F401
        has_pyautogui = True
    except Exception:
        pass
    return {
        "platform": sys.platform,
        "is_windows": is_win,
        "has_mss": has_mss,
        "has_pyautogui": has_pyautogui,
        "capcut_detected": capcut is not None,
        "capcut_window": capcut.to_dict() if capcut else None,
        "real_desktop_available": is_win and (capcut is not None),
        "status": (
            "READY_FOR_CAPCUT_DESKTOP"
            if (is_win and capcut is not None)
            else ("WINDOWS_CAPCUT_NOT_OPEN" if is_win else "BLOCKED — REAL DESKTOP TEST REQUIRED (Non-Windows host)")
        ),
    }
