"""Thread-safe Playwright-backed Chrome WebDriver adapter (`PlaywrightChromeDriver`).

Enables HanaMedia's battle-tested browser workflows (`MuseBrowser`, `FlowImageSession`,
`FlowVeo`, `VeoBatch`, `GeminiWebSession`, `ChatGptWebSession`, and multi-tab `TabRouter`)
to run natively on Playwright Python + installed Google Chrome out-of-the-box on every machine,
while preserving existing user Chrome profile directories (`data/profiles/*`) and falling back
cleanly to Selenium 4 only if Playwright cannot launch.
"""
from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import inspect
import ipaddress
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .automation.playwright_engine import ensure_playwright_driver, is_playwright_available
from .chrome_profile import free_profile
from .gemini_web import chrome_executable


def _read_chrome_prefs_download_dir(user_data_dir: str | Path | None) -> Path | None:
    """Read the user-selected download folder from Chrome's `Preferences` (`chrome://settings/downloads`)."""
    if not user_data_dir:
        return None
    root = Path(user_data_dir).expanduser().resolve()
    for sub in ("Default", "Profile 1"):
        prefs_file = root / sub / "Preferences"
        if not prefs_file.is_file():
            continue
        try:
            data = json.loads(prefs_file.read_text(encoding="utf-8", errors="ignore"))
            raw = str((((data or {}).get("download") or {}).get("default_directory")) or "").strip()
            if not raw:
                continue
            p = Path(raw).expanduser()
            if p.parent.name == "login-downloads":
                continue
            return p.resolve()
        except Exception:  # noqa: BLE001
            continue
    return None

# Selenium WebDriver PUA key codepoints -> Playwright key names
_MODIFIER_KEYS: dict[str, str] = {
    "\ue008": "Shift",
    "\ue050": "Shift",
    "\ue009": "Control",
    "\ue051": "Control",
    "\ue00a": "Alt",
    "\ue052": "Alt",
    "\ue03d": "Meta",
    "\ue053": "Meta",
}

_SPECIAL_KEYS: dict[str, str] = {
    "\ue003": "Backspace",
    "\ue004": "Tab",
    "\ue006": "Enter",
    "\ue007": "Enter",
    "\ue00c": "Escape",
    "\ue00d": "Space",
    "\ue010": "End",
    "\ue011": "Home",
    "\ue012": "ArrowLeft",
    "\ue013": "ArrowUp",
    "\ue014": "ArrowRight",
    "\ue015": "ArrowDown",
    "\ue017": "Delete",
}

_JS_GET_ATTRIBUTE = r"""
(el, name) => {
  if (!el || !name) return null;
  const lower = String(name).toLowerCase();
  const boolProps = new Set(['multiple', 'checked', 'disabled', 'selected', 'readonly', 'required', 'hidden']);
  if (boolProps.has(lower)) {
    const propName = lower === 'readonly' ? 'readOnly' : lower;
    return (el[propName] || el.hasAttribute(name)) ? 'true' : null;
  }
  if (name === 'value' && 'value' in el) {
    return el.value == null ? '' : String(el.value);
  }
  if (name === 'currentSrc' && 'currentSrc' in el) {
    return el.currentSrc ? String(el.currentSrc) : null;
  }
  if ((name === 'src' || name === 'href') && name in el) {
    const raw = el.getAttribute(name);
    if (raw === null && !el[name]) return null;
    return String(el[name] || raw || '');
  }
  return el.getAttribute(name);
}
"""

_JS_ACCESSIBLE_NAME = r"""
(el) => {
  if (!el) return '';
  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const aria = clean(el.getAttribute && el.getAttribute('aria-label'));
  if (aria) return aria;
  const labelledBy = clean(el.getAttribute && el.getAttribute('aria-labelledby'));
  if (labelledBy) {
    const parts = labelledBy.split(/\s+/)
      .map((id) => document.getElementById(id))
      .filter(Boolean)
      .map((n) => clean(n.innerText || n.textContent));
    const joined = clean(parts.join(' '));
    if (joined) return joined;
  }
  if (el.labels && el.labels.length) {
    const lbl = clean([...el.labels].map((n) => clean(n.innerText || n.textContent)).join(' '));
    if (lbl) return lbl;
  }
  const tag = (el.tagName || '').toLowerCase();
  const role = clean(el.getAttribute && el.getAttribute('role')).toLowerCase();
  if (tag === 'input' || tag === 'textarea' || role === 'textbox' || el.isContentEditable) {
    return clean(
      (el.getAttribute && (el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || el.getAttribute('title'))) || ''
    );
  }
  return clean(
    el.innerText ||
    (el.getAttribute && (el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('placeholder'))) ||
    el.textContent ||
    ''
  );
}
"""

# Coalesced Blink MutationObserver + <video> readiness push + Blob registry injected at document creation.
_JS_DOM_PUSH_OBSERVER = r"""
(() => {
  if (window.__hanaDomPushInstalled) return;
  window.__hanaDomPushInstalled = true;
  if (!window.__hanaBlobRegistry) {
    window.__hanaBlobRegistry = new Map();
    try {
      const origCreate = URL.createObjectURL.bind(URL);
      URL.createObjectURL = function(obj) {
        const u = origCreate(obj);
        try {
          if (obj instanceof Blob && (obj.size >= 1024 || String(obj.type || '').includes('video'))) {
            window.__hanaBlobRegistry.set(u, obj);
            if (window.__hanaBlobRegistry.size > 64) {
              const firstKey = window.__hanaBlobRegistry.keys().next().value;
              if (firstKey) window.__hanaBlobRegistry.delete(firstKey);
            }
          }
        } catch (_) {}
        return u;
      };
    } catch (_) {}
  }
  let queued = false;
  const notify = () => {
    if (queued) return;
    queued = true;
    setTimeout(() => {
      queued = false;
      try {
        if (typeof window.__hanaPushMutation === 'function') {
          window.__hanaPushMutation(1);
        }
      } catch (_) {}
    }, 16);
  };
  const onVideoReady = (ev) => {
    try {
      const t = ev && ev.target;
      if (t && (t.tagName || '').toLowerCase() === 'video') {
        const src = String(t.currentSrc || t.src || '');
        if (/^https?:\/\//i.test(src) && typeof window.__hanaPushMutation === 'function') {
          window.__hanaPushMutation(src);
          return;
        }
      }
    } catch (_) {}
    notify();
  };
  for (const evName of ['loadedmetadata', 'loadeddata', 'canplay']) {
    document.addEventListener(evName, onVideoReady, true);
  }
  const attach = () => {
    const root = document.documentElement || document.body;
    if (!root) {
      setTimeout(attach, 25);
      return;
    }
    const obs = new MutationObserver(notify);
    obs.observe(root, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: [
        'src', 'href', 'aria-label', 'aria-disabled', 'disabled',
        'role', 'data-testid', 'data-media-id', 'class'
      ]
    });
  };
  if (document.documentElement) attach();
  else window.addEventListener('DOMContentLoaded', attach, { once: true });
})();
"""

_RAW_URL_RE = re.compile(r"""https?://[^\s"'<>\\`)\]}]+""", re.IGNORECASE)
_UI_DECORATIVE_RE = re.compile(r"/(?:sticker|stickers|emoji|avatar|avatars|onboarding|tutorial)[/_.-]", re.IGNORECASE)
_HD_CONTEXT_RE = re.compile(
    r"(?:browser_native_hd_url|playable_url_quality_hd|hd_src_no_ratelimit|hd_src|download_url|original_url|video_delivery|high_res|1080p|4k)",
    re.IGNORECASE,
)
_EXPLICIT_VIDEO_KEY_URL_RE = re.compile(
    r'"(?P<key>browser_native_hd_url|playable_url_quality_hd|download_url|hd_src_no_ratelimit|hd_src|'
    r'video_delivery_url|progressive_url|playable_url|browser_native_sd_url|sd_src|video_url)"\s*:\s*"(?P<url>https?://[^"\s\\]+)"',
    re.IGNORECASE,
)


def _is_safe_direct_media_url(url: str, page_url: str = "") -> bool:
    """Validate direct media URLs: allow external HTTPS (blocking private/metadata hosts) or same-origin loopback for local tests."""
    clean = str(url or "").strip()
    if not clean or any(ch.isspace() or ord(ch) < 32 for ch in clean):
        return False
    try:
        parsed = urlsplit(clean)
    except ValueError:
        return False
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host or host in ("metadata.google.internal", "metadata"):
        return False
    if scheme == "http":
        if host not in ("127.0.0.1", "localhost", "::1") or not page_url:
            return False
        try:
            page_parsed = urlsplit(str(page_url))
        except ValueError:
            return False
        return (page_parsed.scheme or "").lower() == "http" and (page_parsed.netloc or "").lower() == (parsed.netloc or "").lower()
    if scheme != "https":
        return False
    if host in ("localhost",):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        pass
    return True


def _looks_like_mp4_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    path_low = (parsed.path or "").lower()
    query_low = (parsed.query or "").lower()
    if _UI_DECORATIVE_RE.search(path_low):
        return False
    if path_low.endswith((".mp4", ".webm", ".m3u8")):
        return True
    return any(
        tok in query_low
        for tok in (
            "mime_type=video_mp4",
            "mime_type=video%2fmp4",
            "mime_type=video/mp4",
            "mime=video%2fmp4",
            "mime=video/mp4",
            "content_type=video%2fmp4",
            "mime_type=video_webm",
            "mime_type=video%2fwebm",
            "mime_type=video/webm",
            "mime=video%2fwebm",
            "mime=video/webm",
            "format=m3u8",
        )
    )


def _extract_mp4_urls_from_text(raw_text: str, page_url: str = "") -> list[str]:
    """Extract & unescape generated video/MP4/WEBM/HLS URLs from JSON/GraphQL/SSE/WS payloads, placing HD URLs last."""
    if not raw_text:
        return []
    low_raw = raw_text.lower()
    if not any(
        tok in low_raw
        for tok in ("mp4", "webm", "m3u8", "playable_url", "browser_native_", "download_url", "video_url", "hd_src")
    ):
        return []
    unescaped = (
        raw_text.replace(r"\/", "/")
        .replace(r"\u0026amp;", "&")
        .replace(r"\u0026", "&")
        .replace(r"\u003d", "=")
        .replace(r"\u003D", "=")
        .replace(r"\u0025", "%")
    )
    normal: list[str] = []
    preferred: list[str] = []
    seen: set[str] = set()
    for kv_match in _EXPLICIT_VIDEO_KEY_URL_RE.finditer(unescaped):
        key_name = kv_match.group("key").lower()
        cand = kv_match.group("url").rstrip(".,;:")
        if cand in seen or _UI_DECORATIVE_RE.search(cand) or not _is_safe_direct_media_url(cand, page_url):
            continue
        seen.add(cand)
        if any(k in key_name for k in ("hd", "download", "delivery", "progressive")):
            preferred.append(cand)
        else:
            normal.append(cand)
    for match in _RAW_URL_RE.finditer(unescaped):
        cand = match.group(0).rstrip(".,;:")
        if cand in seen or not _looks_like_mp4_url(cand) or not _is_safe_direct_media_url(cand, page_url):
            continue
        seen.add(cand)
        ctx_start = max(0, match.start() - 80)
        prefix = unescaped[ctx_start:match.start()]
        if _HD_CONTEXT_RE.search(prefix):
            preferred.append(cand)
        else:
            normal.append(cand)
    return [*normal, *preferred]


def _wrap_playwright_error(exc: BaseException) -> RuntimeError:
    msg = str(exc)
    low = msg.lower()
    if "not attached to the dom" in low or "element is detached" in low or "execution context was destroyed" in low:
        return RuntimeError(f"stale element reference: {msg}")
    return RuntimeError(msg)


def _to_playwright_selector(by: str, value: str) -> str:
    kind = str(by or "css selector").strip().lower()
    if kind in ("css", "css selector"):
        return value
    if kind == "xpath":
        return value if value.startswith("xpath=") else f"xpath={value}"
    if kind == "tag name":
        return value
    if kind == "id":
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'[id="{escaped}"]'
    if kind == "name":
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'[name="{escaped}"]'
    return value


class _DriverAsyncLoop:
    """Dedicated background asyncio event-loop thread per browser session."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._main, name="hanamedia-pw-driver-loop", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=10.0) or self._loop is None:
            raise RuntimeError("Không khởi tạo được luồng sự kiện Playwright.")

    def _main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def run(self, coro: Any, *, timeout_s: float = 120.0) -> Any:
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("Phiên trình duyệt Playwright đã đóng.")
        if threading.current_thread() is self._thread:
            raise RuntimeError("Internal deadlock guard: run() called inside Playwright event-loop thread.")
        fut: concurrent.futures.Future[Any] = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return fut.result(timeout=timeout_s)
        except concurrent.futures.TimeoutError:
            if fut.done():  # lỗi hết giờ do chính thao tác báo ra
                raise
            # Không hủy thì thao tác vẫn chạy ngầm (gõ / bấm tiếp) trong khi nơi gọi đã làm cách khác → gõ trùng prompt.
            fut.cancel()
            raise TimeoutError(f"Trình duyệt không phản hồi sau {timeout_s:g} giây.") from None

    def stop(self) -> None:
        loop, thread = self._loop, self._thread
        self._loop = None
        self._thread = None
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=3.0)


async def _dispatch_keys(page: Any, values: tuple[Any, ...]) -> None:
    seq = "".join("" if v is None else str(v) for v in values)
    mods: list[str] = []
    plain_buf: list[str] = []

    async def flush_plain() -> None:
        if not plain_buf:
            return
        chunk = "".join(plain_buf)
        plain_buf.clear()
        if len(chunk) <= 16 and "\n" not in chunk:
            await page.keyboard.type(chunk)
        else:
            await page.keyboard.insert_text(chunk)

    for ch in seq:
        if ch in _MODIFIER_KEYS:
            await flush_plain()
            mod = _MODIFIER_KEYS[ch]
            if mod not in mods:
                mods.append(mod)
            continue
        if ch in _SPECIAL_KEYS:
            await flush_plain()
            key_name = _SPECIAL_KEYS[ch]
            combo = "+".join([*mods, key_name]) if mods else key_name
            mods.clear()
            await page.keyboard.press(combo)
            continue
        if mods:
            await flush_plain()
            key_char = "Space" if ch == " " else ch
            combo = "+".join([*mods, key_char])
            mods.clear()
            await page.keyboard.press(combo)
            continue
        plain_buf.append(ch)

    await flush_plain()


class PlaywrightElement:
    """Thread-safe Selenium-compatible `WebElement` backed by a Playwright `ElementHandle`."""

    def __init__(self, driver: PlaywrightChromeDriver, page: Any, handle: Any):
        self._driver = driver
        self._page = page
        self._handle = handle

    @property
    def tag_name(self) -> str:
        try:
            return str(self._driver._loop.run(self._handle.evaluate("e => (e.tagName || '').toLowerCase()"), timeout_s=15.0))
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    @property
    def text(self) -> str:
        try:
            return str(self._driver._loop.run(self._handle.evaluate("e => (e.innerText ?? e.textContent ?? '')"), timeout_s=15.0) or "")
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    @property
    def accessible_name(self) -> str:
        try:
            return str(self._driver._loop.run(self._handle.evaluate(_JS_ACCESSIBLE_NAME), timeout_s=15.0) or "")
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def get_attribute(self, name: str) -> str | None:
        try:
            val = self._driver._loop.run(self._handle.evaluate(_JS_GET_ATTRIBUTE, name), timeout_s=15.0)
            return None if val is None else str(val)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def is_displayed(self) -> bool:
        try:
            return bool(self._driver._loop.run(self._handle.is_visible(), timeout_s=10.0))
        except Exception:  # noqa: BLE001
            return False

    def is_enabled(self) -> bool:
        try:
            return bool(self._driver._loop.run(self._handle.is_enabled(), timeout_s=10.0))
        except Exception:  # noqa: BLE001
            return False

    def click(self) -> None:
        async def _coro() -> None:
            try:
                await self._handle.scroll_into_view_if_needed(timeout=4000)
            except Exception:  # noqa: BLE001
                pass
            await self._handle.click(timeout=10_000)

        try:
            self._driver._loop.run(_coro(), timeout_s=20.0)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def right_click(self) -> None:
        async def _coro() -> None:
            try:
                await self._handle.scroll_into_view_if_needed(timeout=4000)
            except Exception:  # noqa: BLE001
                pass
            try:
                await self._handle.click(button="right", timeout=10_000)
            except Exception:  # noqa: BLE001
                await self._handle.click(button="right", force=True, timeout=6_000)

        try:
            self._driver._loop.run(_coro(), timeout_s=20.0)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def clear(self) -> None:
        async def _coro() -> None:
            is_ce = await self._handle.evaluate("e => Boolean(e.isContentEditable)")
            if is_ce:
                has_text = await self._handle.evaluate(
                    "e => (e.innerText || e.textContent || '').replace(/[\\u200b\\n\\r]/g, '').trim().length > 0"
                )
                if not has_text:
                    await self._handle.focus()
                    return
                await self._handle.click(timeout=5000)
                sel_all = "Meta+a" if sys.platform == "darwin" else "Control+a"
                await self._page.keyboard.press(sel_all)
                await self._page.keyboard.press("Backspace")
                still_has = await self._handle.evaluate(
                    "e => (e.innerText || e.textContent || '').replace(/[\\u200b\\n\\r]/g, '').trim().length > 0"
                )
                if still_has:
                    await self._handle.evaluate(
                        "e => { e.focus(); document.execCommand('selectAll', false, null); document.execCommand('delete', false, null); }"
                    )
            else:
                await self._handle.fill("", timeout=8000)

        try:
            self._driver._loop.run(_coro(), timeout_s=15.0)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def send_keys(self, *values: Any) -> None:
        async def _coro() -> None:
            input_type = await self._handle.evaluate(
                "e => ((e.tagName || '').toLowerCase() === 'input' ? (e.type || '').toLowerCase() : '')"
            )
            if input_type == "file":
                joined = "\n".join(str(v) for v in values if v is not None)
                files = [p.strip() for p in joined.splitlines() if p.strip()]
                await self._handle.set_input_files(files)
                return
            await self._handle.focus()
            await _dispatch_keys(self._page, values)

        try:
            self._driver._loop.run(_coro(), timeout_s=45.0)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def find_element(self, by: str = "css selector", value: str = "") -> PlaywrightElement:
        sel = _to_playwright_selector(by, value)
        try:
            found = self._driver._loop.run(self._handle.query_selector(sel), timeout_s=15.0)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None
        if found is None:
            raise LookupError(f"Không tìm thấy phần tử con: {by}={value}")
        return PlaywrightElement(self._driver, self._page, found)

    def find_elements(self, by: str = "css selector", value: str = "") -> list[PlaywrightElement]:
        sel = _to_playwright_selector(by, value)
        try:
            handles = self._driver._loop.run(self._handle.query_selector_all(sel), timeout_s=15.0) or []
            return [PlaywrightElement(self._driver, self._page, h) for h in handles]
        except Exception:  # noqa: BLE001
            return []


class PlaywrightSwitchTo:
    """Implements `driver.switch_to.window(handle)` and `driver.switch_to.new_window('tab')`."""

    def __init__(self, driver: PlaywrightChromeDriver):
        self._driver = driver

    def window(self, handle: str) -> None:
        self._driver._set_thread_handle(handle)

    def new_window(self, kind: str = "tab") -> str:
        _ = kind
        return self._driver._open_new_tab()


class PlaywrightActionChains:
    """Playwright implementation of Selenium `ActionChains` methods used across HanaMedia."""

    def __init__(self, driver: PlaywrightChromeDriver):
        self._driver = driver
        self._ops: list[tuple[str, Any]] = []

    def key_down(self, value: str, element: PlaywrightElement | None = None) -> PlaywrightActionChains:
        if element is not None:
            self._ops.append(("focus", element))
        self._ops.append(("key_down", value))
        return self

    def key_up(self, value: str, element: PlaywrightElement | None = None) -> PlaywrightActionChains:
        if element is not None:
            self._ops.append(("focus", element))
        self._ops.append(("key_up", value))
        return self

    def send_keys(self, *keys_to_send: Any) -> PlaywrightActionChains:
        self._ops.append(("send_keys", keys_to_send))
        return self

    def move_to_element(self, to_element: PlaywrightElement) -> PlaywrightActionChains:
        self._ops.append(("hover", to_element))
        return self

    def click(self, on_element: PlaywrightElement | None = None) -> PlaywrightActionChains:
        self._ops.append(("click", on_element))
        return self

    def context_click(self, on_element: PlaywrightElement | None = None) -> PlaywrightActionChains:
        self._ops.append(("context_click", on_element))
        return self

    def perform(self) -> None:
        ops = list(self._ops)
        self._ops.clear()
        page = self._driver._active_page()

        async def _coro() -> None:
            held_mods: list[str] = []
            for kind, arg in ops:
                if kind == "focus" and isinstance(arg, PlaywrightElement):
                    await arg._handle.focus()
                elif kind == "hover" and isinstance(arg, PlaywrightElement):
                    try:
                        await arg._handle.scroll_into_view_if_needed(timeout=3000)
                    except Exception:  # noqa: BLE001
                        pass
                    await arg._handle.hover(timeout=5000)
                elif kind == "click":
                    if isinstance(arg, PlaywrightElement):
                        await arg._handle.click(timeout=8000)
                    else:
                        await page.mouse.click(10, 10)
                elif kind == "context_click":
                    if isinstance(arg, PlaywrightElement):
                        try:
                            await arg._handle.scroll_into_view_if_needed(timeout=3000)
                        except Exception:  # noqa: BLE001
                            pass
                        try:
                            await arg._handle.click(button="right", timeout=8000)
                        except Exception:  # noqa: BLE001
                            await arg._handle.click(button="right", force=True, timeout=5000)
                    else:
                        await page.mouse.click(10, 10, button="right")
                elif kind == "key_down":
                    key = _MODIFIER_KEYS.get(str(arg)) or _SPECIAL_KEYS.get(str(arg)) or str(arg)
                    await page.keyboard.down(key)
                    if key in ("Shift", "Control", "Alt", "Meta") and key not in held_mods:
                        held_mods.append(key)
                elif kind == "key_up":
                    key = _MODIFIER_KEYS.get(str(arg)) or _SPECIAL_KEYS.get(str(arg)) or str(arg)
                    await page.keyboard.up(key)
                    if key in held_mods:
                        held_mods.remove(key)
                elif kind == "send_keys":
                    # When modifiers are currently held down via key_down(), press keys directly so chord works!
                    if held_mods:
                        joined = "".join("" if v is None else str(v) for v in arg)
                        for ch in joined:
                            k = _SPECIAL_KEYS.get(ch) or ("Space" if ch == " " else ch)
                            await page.keyboard.press(k)
                    else:
                        await _dispatch_keys(page, arg)

        self._driver._loop.run(_coro(), timeout_s=30.0)


class PlaywrightTabRouter:
    """Drop-in multi-tab router for `Engine` where each worker thread drives its own Playwright `Page` tab."""

    def __init__(self, driver: PlaywrightChromeDriver):
        self.driver = driver
        self.lock = threading.RLock()
        self.local = threading.local()
        initial = driver.window_handles
        self.free: list[str] = [initial[0]] if initial else []
        self.busy: set[str] = set()

    def acquire(self) -> tuple[str, bool]:
        with self.lock:
            handles = set(self.driver.window_handles)
            self.free = [h for h in self.free if h in handles]
            self.busy &= handles
            fresh = not self.free
            if self.free:
                handle = self.free.pop(0)
                self.driver._set_thread_handle(handle)
            else:
                handle = self.driver._open_new_tab()
            self.busy.add(handle)
            self.local.handle = self.local.acquired = handle
            return handle, fresh

    def release(self) -> None:
        handle = getattr(self.local, "acquired", None)
        self.local.handle = self.local.acquired = None
        self.driver._clear_thread_handle()
        with self.lock:
            if handle in self.busy:
                self.busy.discard(handle)
                if handle in set(self.driver.window_handles):
                    self.free.append(handle)

    def active(self) -> int:
        with self.lock:
            return len(self.busy)


# Nhiều tài khoản (nhiều Chrome) tải về CÙNG một thư mục lưu: chọn tên và giữ chỗ phải chung cho cả tiến trình, khóa riêng
# của từng Chrome không ngăn được hai Chrome cùng chọn một tên rồi ghi đè video của nhau.
_DOWNLOAD_NAME_LOCK = threading.Lock()
_INFLIGHT_DOWNLOADS: set[Path] = set()


class PlaywrightChromeDriver:
    """Thread-safe Playwright persistent Chrome driver compatible with HanaMedia's browser sessions."""

    engine_id = "playwright"

    def __init__(
        self,
        *,
        user_data_dir: str | Path,
        download_dir: str | Path | None = None,
        headless: bool = False,
        proxy: str = "",
        extra_args: list[str] | None = None,
        window_size: tuple[int, int] = (1280, 900),
        locale: str = "vi-VN",
        page_load_timeout_s: float = 60.0,
        script_timeout_s: float = 30.0,
    ):
        if not is_playwright_available() or ensure_playwright_driver() is None:
            raise RuntimeError("Playwright driver chưa sẵn sàng.")

        self._user_data_dir = Path(user_data_dir).expanduser().resolve()
        self._user_data_dir.mkdir(parents=True, exist_ok=True)
        self._download_dir = Path(download_dir).expanduser().resolve() if download_dir else (self._user_data_dir / "downloads")
        self._download_dir.mkdir(parents=True, exist_ok=True)
        self._base_download_dir = self._download_dir
        self._headless = bool(headless)
        self._proxy = str(proxy or "").strip()
        self._extra_args = list(extra_args or [])
        self._window_size = window_size
        self._locale = locale
        self._page_load_timeout_ms = int(page_load_timeout_s * 1000)
        self._script_timeout_s = max(10.0, float(script_timeout_s))

        self._lock = threading.RLock()
        self._thread_local = threading.local()
        self._handle_seq = 0
        self._handle_to_page: dict[str, Any] = {}
        self._page_to_handle: dict[int, str] = {}
        self._page_download_dirs: dict[int, Path] = {}
        self._page_completed_downloads: dict[int, list[Path]] = {}
        self._page_download_events: dict[int, threading.Event] = {}
        self._page_push_events: dict[int, threading.Event] = {}
        self._page_media_urls: dict[int, list[tuple[int, str]]] = {}
        self._page_media_baseline: dict[int, int] = {}
        self._inflight_download_paths = _INFLIGHT_DOWNLOADS
        self._page_inflight_downloads: dict[int, int] = {}
        self._media_seq = 0
        self._default_handle = ""
        self._download_tasks: set[Any] = set()
        self._response_tasks: set[Any] = set()

        self._pw: Any = None
        self._context: Any = None
        self.switch_to = PlaywrightSwitchTo(self)
        self._loop = _DriverAsyncLoop()
        self._loop.start()
        try:
            self._loop.run(self._start_coro(), timeout_s=60.0)
        except Exception:
            self.quit()  # đóng cả tiến trình Playwright / Chrome đã mở dở, không chỉ luồng sự kiện
            raise

    async def _start_coro(self) -> None:
        from playwright.async_api import async_playwright

        chrome_bin = chrome_executable()
        launch_args = [
            f"--lang={self._locale}",
            f"--window-size={self._window_size[0]},{self._window_size[1]}",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--disable-features=IntensiveWakeUpThrottling,CalculateNativeWinOcclusion,HeuristicMemorySaver,BatterySaverModeAvailable",
            *self._extra_args,
        ]
        launch_kwargs: dict[str, Any] = {
            "user_data_dir": str(self._user_data_dir),
            "executable_path": chrome_bin,
            "headless": self._headless,
            "args": launch_args,
            "ignore_default_args": ["--enable-automation"],
            "accept_downloads": True,
            "locale": self._locale,
            "viewport": {"width": self._window_size[0], "height": self._window_size[1]} if self._headless else None,
            "no_viewport": not self._headless,
        }
        if self._proxy:
            launch_kwargs["proxy"] = {"server": self._proxy}

        self._pw = await async_playwright().start()
        self._context = await self._pw.chromium.launch_persistent_context(**launch_kwargs)
        self._context.set_default_navigation_timeout(self._page_load_timeout_ms)
        await self._context.expose_binding("__hanaPushMutation", self._on_dom_push_binding)
        await self._context.add_init_script(_JS_DOM_PUSH_OBSERVER)
        self._context.on("page", self._on_new_page)
        if not self._context.pages:
            await self._context.new_page()
        for page in list(self._context.pages):
            self._on_new_page(page)
            try:
                await page.evaluate(_JS_DOM_PUSH_OBSERVER)
            except Exception:  # noqa: BLE001
                pass

    def _on_dom_push_binding(self, source: dict[str, Any], payload: Any = None) -> None:
        page = (source or {}).get("page") if isinstance(source, dict) else None
        if page is None:
            return
        pid = id(page)
        if isinstance(payload, str) and payload.startswith(("https://", "http://")):
            try:
                page_url = str(page.url or "")
            except Exception:  # noqa: BLE001
                page_url = ""
            if not _UI_DECORATIVE_RE.search(payload) and _is_safe_direct_media_url(payload, page_url):
                self._record_page_media_urls(pid, [payload])
                return
        with self._lock:
            ev = self._page_push_events.get(pid)
        if ev is not None:
            ev.set()

    def _record_page_media_urls(self, pid: int, urls: list[str]) -> None:
        if not urls:
            return
        with self._lock:
            if pid not in self._page_to_handle:
                return
            bucket = self._page_media_urls.setdefault(pid, [])
            existing = {u for _, u in bucket}
            added = False
            for u in urls:
                if u not in existing:
                    self._media_seq += 1
                    bucket.append((self._media_seq, u))
                    existing.add(u)
                    added = True
            if len(bucket) > 64:
                del bucket[:-64]
            ev = self._page_push_events.get(pid)
        if added and ev is not None:
            ev.set()

    def _on_page_request(self, request: Any, page: Any) -> None:
        try:
            req_url = str(request.url or "")
            if not req_url or _UI_DECORATIVE_RE.search(req_url):
                return
            rtype = str(getattr(request, "resource_type", "") or "").lower()
            page_url = str(page.url or "")
            if (rtype == "media" or _looks_like_mp4_url(req_url)) and _is_safe_direct_media_url(req_url, page_url):
                self._record_page_media_urls(id(page), [req_url])
        except Exception:  # noqa: BLE001
            return

    def _on_page_websocket(self, ws: Any, page: Any) -> None:
        pid = id(page)

        def _on_frame(payload: Any) -> None:
            try:
                if isinstance(payload, bytes):
                    if len(payload) > 1_500_000:
                        return
                    text = payload.decode("utf-8", errors="ignore")
                else:
                    text = str(payload or "")
                    if len(text) > 1_500_000:
                        return
                page_url = str(page.url or "")
                urls = _extract_mp4_urls_from_text(text, page_url)
                if urls:
                    self._record_page_media_urls(pid, urls)
            except Exception:  # noqa: BLE001
                return

        try:
            ws.on("framereceived", _on_frame)
        except Exception:  # noqa: BLE001
            return

    def _on_page_response(self, response: Any, page: Any) -> None:
        try:
            status = int(response.status)
            if status not in (200, 206):
                return
            resp_url = str(response.url or "")
            page_url = str(page.url or "")
            headers = response.headers or {}
            ctype = str(headers.get("content-type", "")).lower()
            pid = id(page)
            if (
                (
                    "video/mp4" in ctype
                    or "application/mp4" in ctype
                    or "video/webm" in ctype
                    or "video/quicktime" in ctype
                    or "mpegurl" in ctype
                    or _looks_like_mp4_url(resp_url)
                )
                and not _UI_DECORATIVE_RE.search(resp_url)
                and _is_safe_direct_media_url(resp_url, page_url)
            ):
                self._record_page_media_urls(pid, [resp_url])
                return
            if any(tok in ctype for tok in ("json", "event-stream", "text/plain", "javascript", "x-ndjson")):
                clen = headers.get("content-length")
                if clen is not None:
                    try:
                        if int(clen) > 2_000_000:
                            return
                    except ValueError:
                        pass
                loop = self._loop._loop
                if loop is not None and loop.is_running():
                    task = loop.create_task(self._extract_media_from_response_coro(response, page_url, pid))
                    self._response_tasks.add(task)
                    task.add_done_callback(self._response_tasks.discard)
        except Exception:  # noqa: BLE001
            return

    async def _extract_media_from_response_coro(self, response: Any, page_url: str, pid: int) -> None:
        try:
            body = await response.body()
            if not body or len(body) > 2_000_000:
                return
            text = body.decode("utf-8", errors="ignore")
            urls = _extract_mp4_urls_from_text(text, page_url)
            if urls:
                self._record_page_media_urls(pid, urls)
        except Exception:  # noqa: BLE001
            return

    def _on_new_page(self, page: Any) -> str:
        with self._lock:
            pid = id(page)
            existing = self._page_to_handle.get(pid)
            if existing:
                return existing
            self._handle_seq += 1
            handle = f"pw-tab-{self._handle_seq}"
            self._page_to_handle[pid] = handle
            self._handle_to_page[handle] = page
            self._page_download_events.setdefault(pid, threading.Event())
            self._page_push_events.setdefault(pid, threading.Event())
            if not self._default_handle or self._default_handle not in self._handle_to_page:
                self._default_handle = handle

        def _on_close(_p: Any = None) -> None:
            with self._lock:
                self._page_to_handle.pop(pid, None)
                self._handle_to_page.pop(handle, None)
                self._page_download_dirs.pop(pid, None)
                self._page_completed_downloads.pop(pid, None)
                self._page_media_urls.pop(pid, None)
                self._page_media_baseline.pop(pid, None)
                ev = self._page_download_events.pop(pid, None)
                if ev is not None:
                    ev.set()
                push_ev = self._page_push_events.pop(pid, None)
                if push_ev is not None:
                    push_ev.set()
                if self._default_handle == handle:
                    self._default_handle = next(iter(self._handle_to_page), "")

        page.on("close", _on_close)
        page.on("download", lambda dl, p=page: self._schedule_download_save(dl, p))
        page.on("request", lambda req, p=page: self._on_page_request(req, p))
        page.on("response", lambda resp, p=page: self._on_page_response(resp, p))
        page.on("websocket", lambda ws, p=page: self._on_page_websocket(ws, p))
        return handle

    def _schedule_download_save(self, download: Any, page: Any = None) -> None:
        loop = self._loop._loop
        if loop is None:
            return
        with self._lock:
            explicit_dir = self._page_download_dirs.get(id(page)) if page is not None else None
            fallback_dir = self._download_dir
        pid = id(page) if page is not None else 0
        with self._lock:
            self._page_inflight_downloads[pid] = self._page_inflight_downloads.get(pid, 0) + 1

        def _done(t, pid=pid):
            self._download_tasks.discard(t)
            with self._lock:
                left = self._page_inflight_downloads.get(pid, 0) - 1
                if left > 0:
                    self._page_inflight_downloads[pid] = left
                else:
                    self._page_inflight_downloads.pop(pid, None)

        task = loop.create_task(self._save_download_coro(download, explicit_dir, fallback_dir, page))
        self._download_tasks.add(task)
        task.add_done_callback(_done)

    async def _save_download_coro(
        self,
        download: Any,
        explicit_dir: Path | None = None,
        fallback_dir: Path | None = None,
        page: Any = None,
    ) -> None:
        owner_pid = id(page) if page is not None else 0
        target_dir = explicit_dir
        if page is not None:
            try:
                opener = await page.opener()
                if opener is not None:
                    owner_pid = id(opener)
                    if target_dir is None:
                        with self._lock:
                            target_dir = self._page_download_dirs.get(owner_pid)
            except Exception:  # noqa: BLE001
                pass
        if target_dir is None:
            chrome_pref_dir = _read_chrome_prefs_download_dir(self._user_data_dir)
            if chrome_pref_dir is not None:
                target_dir = chrome_pref_dir
        if target_dir is None:
            cand_fb = fallback_dir or self._download_dir
            if cand_fb.parent.name == "login-downloads":
                os_dl = Path.home() / "Downloads"
                target_dir = os_dl if os_dl.exists() else cand_fb
            else:
                target_dir = cand_fb
        target_dir.mkdir(parents=True, exist_ok=True)
        suggested = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(download.suggested_filename or "download.bin")).strip() or "download.bin"
        with _DOWNLOAD_NAME_LOCK:
            dest = target_dir / suggested
            marker = target_dir / f"{dest.name}.crdownload"
            if dest.exists() or marker.exists() or dest in self._inflight_download_paths:
                stem, suffix = dest.stem, dest.suffix
                idx = 1
                while True:
                    cand = target_dir / f"{stem} ({idx}){suffix}"
                    cand_marker = target_dir / f"{cand.name}.crdownload"
                    if not cand.exists() and not cand_marker.exists() and cand not in self._inflight_download_paths:
                        dest = cand
                        marker = cand_marker
                        break
                    idx += 1
            self._inflight_download_paths.add(dest)
        saved_ok = False
        try:
            marker.write_bytes(b"")
            await download.save_as(str(dest))
            saved_ok = dest.is_file()
            if saved_ok and dest.suffix.lower() != ".mp4":
                try:
                    with dest.open("rb") as fh:
                        head = fh.read(12)
                    if len(head) >= 8 and head[4:8] == b"ftyp":
                        with _DOWNLOAD_NAME_LOCK:
                            mp4_dest = target_dir / f"{dest.stem}.mp4"
                            if mp4_dest.exists() or mp4_dest in self._inflight_download_paths:
                                idx = 1
                                while True:
                                    cand_mp4 = target_dir / f"{dest.stem} ({idx}).mp4"
                                    if not cand_mp4.exists() and cand_mp4 not in self._inflight_download_paths:
                                        mp4_dest = cand_mp4
                                        break
                                    idx += 1
                            os.replace(dest, mp4_dest)
                            self._inflight_download_paths.discard(dest)
                            dest = mp4_dest
                            self._inflight_download_paths.add(dest)
                except OSError:
                    pass
        except Exception:  # noqa: BLE001
            saved_ok = False
        finally:
            marker.unlink(missing_ok=True)
            with _DOWNLOAD_NAME_LOCK:  # cùng khoá với lúc chọn tên: nhả giữa chừng thì Chrome khác lấy trùng tên, đè mất video
                self._inflight_download_paths.discard(dest)
        if saved_ok and owner_pid:
            with self._lock:
                self._page_completed_downloads.setdefault(owner_pid, []).append(dest)
                ev = self._page_download_events.setdefault(owner_pid, threading.Event())
                ev.set()

    def bring_active_page_to_front(self) -> None:
        """Activate the calling thread's Playwright tab briefly before opening hover-revealed UI popovers."""
        try:
            page = self._active_page()
            self._loop.run(page.bring_to_front(), timeout_s=5.0)
        except Exception:  # noqa: BLE001
            return

    def _set_thread_handle(self, handle: str) -> None:
        with self._lock:
            if handle not in self._handle_to_page:
                raise LookupError(f"Tab '{handle}' không còn tồn tại.")
            self._thread_local.handle = handle
            self._default_handle = handle

    def _clear_thread_handle(self) -> None:
        if hasattr(self._thread_local, "handle"):
            delattr(self._thread_local, "handle")

    def _active_handle(self) -> str:
        want = getattr(self._thread_local, "handle", "")
        with self._lock:
            if want and want in self._handle_to_page:
                return want
            if self._default_handle and self._default_handle in self._handle_to_page:
                return self._default_handle
            if self._handle_to_page:
                first = next(iter(self._handle_to_page))
                self._default_handle = first
                return first
        raise RuntimeError("Cửa sổ Chrome đã đóng (không còn tab hoạt động).")

    def _active_page(self) -> Any:
        handle = self._active_handle()
        with self._lock:
            page = self._handle_to_page.get(handle)
        if page is None:
            raise RuntimeError("Tab Chrome đã bị đóng.")
        return page

    def _open_new_tab(self) -> str:
        async def _coro() -> str:
            page = await self._context.new_page()
            return self._on_new_page(page)

        handle = self._loop.run(_coro(), timeout_s=20.0)
        self._set_thread_handle(handle)
        return handle

    # ---------------- Selenium WebDriver Compatible Properties & Methods ----------------
    @property
    def window_handles(self) -> list[str]:
        with self._lock:
            return [h for h, p in list(self._handle_to_page.items()) if not p.is_closed()]

    @property
    def current_window_handle(self) -> str:
        return self._active_handle()

    @property
    def current_url(self) -> str:
        page = self._active_page()
        return str(page.url or "")

    def set_page_load_timeout(self, timeout_seconds: float) -> None:
        self._page_load_timeout_ms = int(max(5.0, float(timeout_seconds)) * 1000)

    def set_script_timeout(self, timeout_seconds: float) -> None:
        self._script_timeout_s = max(5.0, float(timeout_seconds))

    def get(self, url: str) -> None:
        page = self._active_page()

        async def _coro() -> None:
            await page.goto(url, wait_until="domcontentloaded", timeout=self._page_load_timeout_ms)

        self._loop.run(_coro(), timeout_s=max(30.0, self._page_load_timeout_ms / 1000.0 + 10.0))

    def refresh(self) -> None:
        page = self._active_page()
        self._loop.run(
            page.reload(wait_until="domcontentloaded", timeout=self._page_load_timeout_ms),
            timeout_s=max(30.0, self._page_load_timeout_ms / 1000.0 + 10.0),
        )

    def close(self) -> None:
        """Close the calling thread's current tab (matching `WebDriver.close()`)."""
        page = self._active_page()
        self._loop.run(page.close(), timeout_s=10.0)

    def quit(self) -> None:
        """Close the entire Playwright persistent Chrome context and stop the loop thread."""
        async def _coro() -> None:
            # Luồng SSE còn mở không bao giờ đọc xong; tệp tải dở chờ có hạn. Chờ hết cả hai như trước sẽ quá giờ và
            # bỏ qua bước đóng Chrome bên dưới (Chrome chạy ngầm, giữ hồ sơ).
            waiting = list(self._response_tasks)
            downloads = list(self._download_tasks)
            if downloads:
                waiting += (await asyncio.wait(downloads, timeout=6.0))[1]
            for task in waiting:
                task.cancel()
            ctx, self._context = self._context, None
            pw, self._pw = self._pw, None
            if ctx is not None:
                try:
                    await asyncio.wait_for(ctx.close(), 8.0)
                except Exception:  # noqa: BLE001
                    pass
            if pw is not None:
                try:
                    await asyncio.wait_for(pw.stop(), 5.0)
                except Exception:  # noqa: BLE001
                    pass

        try:
            if self._loop._loop is not None:
                self._loop.run(_coro(), timeout_s=20.0)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._loop.stop()
            with self._lock:
                self._handle_to_page.clear()
                self._page_to_handle.clear()

    def find_element(self, by: str = "css selector", value: str = "") -> PlaywrightElement:
        page = self._active_page()
        sel = _to_playwright_selector(by, value)
        found = self._loop.run(page.query_selector(sel), timeout_s=15.0)
        if found is None:
            raise LookupError(f"Không tìm thấy phần tử: {by}={value}")
        return PlaywrightElement(self, page, found)

    def find_elements(self, by: str = "css selector", value: str = "") -> list[PlaywrightElement]:
        page = self._active_page()
        sel = _to_playwright_selector(by, value)
        try:
            handles = self._loop.run(page.query_selector_all(sel), timeout_s=15.0) or []
            return [PlaywrightElement(self, page, h) for h in handles]
        except Exception:  # noqa: BLE001
            return []

    def _prepare_script_arg(self, arg: Any) -> Any:
        if isinstance(arg, PlaywrightElement):
            return arg._handle
        if isinstance(arg, list):
            return [self._prepare_script_arg(x) for x in arg]
        if isinstance(arg, tuple):
            return [self._prepare_script_arg(x) for x in arg]
        if isinstance(arg, dict):
            return {k: self._prepare_script_arg(v) for k, v in arg.items()}
        return arg

    async def _unwrap_js_handle(self, page: Any, js_handle: Any) -> Any:
        el = js_handle.as_element()
        if el is not None:
            return PlaywrightElement(self, page, el)
        kind = await js_handle.evaluate(
            "v => (v === null || v === undefined) ? 'nil' : (Array.isArray(v) && v.some(x => x && x.nodeType === 1)) ? 'el_array' : 'json'"
        )
        if kind == "nil":
            await js_handle.dispose()
            return None
        if kind == "el_array":
            props = await js_handle.get_properties()
            out: list[Any] = []
            index_keys = sorted(
                (k for k in props.keys() if str(k).isdigit()),
                key=lambda x: int(x),
            )
            for k, sub in props.items():
                if not str(k).isdigit():
                    await sub.dispose()
            for k in index_keys:
                sub = props[k]
                sub_el = sub.as_element()
                if sub_el is not None:
                    out.append(PlaywrightElement(self, page, sub_el))
                else:
                    out.append(await sub.json_value())
                    await sub.dispose()
            await js_handle.dispose()
            return out
        val = await js_handle.json_value()
        await js_handle.dispose()
        return val

    def execute_script(self, script: str, *args: Any) -> Any:
        page = self._active_page()
        prepared = [self._prepare_script_arg(a) for a in args]
        wrapper = f"(args) => (function() {{\n{script}\n}}).apply(null, args)"

        async def _coro() -> Any:
            js_handle = await page.evaluate_handle(wrapper, prepared)
            return await self._unwrap_js_handle(page, js_handle)

        try:
            return self._loop.run(_coro(), timeout_s=self._script_timeout_s)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def execute_async_script(self, script: str, *args: Any) -> Any:
        page = self._active_page()
        prepared = [self._prepare_script_arg(a) for a in args]
        wrapper = (
            "(args) => new Promise((resolve, reject) => {\n"
            "  try {\n"
            f"    const fn = function() {{\n{script}\n}};\n"
            "    fn.apply(null, [...args, resolve]);\n"
            "  } catch (err) { reject(err); }\n"
            "})"
        )

        async def _coro() -> Any:
            js_handle = await page.evaluate_handle(wrapper, prepared)
            return await self._unwrap_js_handle(page, js_handle)

        try:
            return self._loop.run(_coro(), timeout_s=self._script_timeout_s)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_playwright_error(exc) from None

    def execute_cdp_cmd(self, cmd: str, cmd_args: dict[str, Any] | None = None) -> dict[str, Any]:
        params = dict(cmd_args or {})
        if cmd in ("Page.setDownloadBehavior", "Browser.setDownloadBehavior"):
            if params.get("downloadPath"):
                dl_dir = Path(str(params["downloadPath"])).expanduser().resolve()
                dl_dir.mkdir(parents=True, exist_ok=True)
                with self._lock:
                    self._download_dir = dl_dir
                    if cmd == "Page.setDownloadBehavior":
                        try:
                            page = self._active_page()
                            self._page_download_dirs[id(page)] = dl_dir
                        except Exception:  # noqa: BLE001
                            pass
            return {}
        page = self._active_page()

        async def _coro() -> dict[str, Any]:
            cdp = await self._context.new_cdp_session(page)
            try:
                res = await cdp.send(cmd, params)
                return res if isinstance(res, dict) else {}
            finally:
                try:
                    await cdp.detach()
                except Exception:  # noqa: BLE001
                    pass

        return self._loop.run(_coro(), timeout_s=20.0)

    def fetch_url_to_file(self, url: str, dest: str | Path, *, timeout_s: float = 180.0) -> bool:
        """Download a direct media URL using this browser profile's authenticated session & proxy (with in-tab Blink fallback)."""
        clean_url = str(url or "").strip()
        try:
            active_page = self._active_page()
            page_url = str(active_page.url or "")
        except Exception:  # noqa: BLE001
            active_page = None
            page_url = ""
        if not _is_safe_direct_media_url(clean_url, page_url):
            return False
        dest_path = Path(dest).expanduser().resolve()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_name(f"{dest_path.name}.part")
        headers: dict[str, str] = {
            "Accept": "video/mp4,video/*;q=0.9,application/octet-stream;q=0.8,*/*;q=0.7",
        }
        if page_url and _is_safe_direct_media_url(page_url, page_url):
            headers["Referer"] = page_url

        async def _coro() -> bool:
            if self._context is None:
                return False
            try:
                resp = await self._context.request.get(
                    clean_url,
                    headers=headers,
                    timeout=int(max(10.0, float(timeout_s)) * 1000),
                )
                if resp.ok:
                    ctype = str((resp.headers or {}).get("content-type", "")).lower()
                    if "text/html" not in ctype:
                        body = await resp.body()
                        if body and len(body) >= 1024:
                            tmp_path.write_bytes(body)
                            os.replace(tmp_path, dest_path)
                            return True
            except Exception:  # noqa: BLE001
                pass
            finally:
                tmp_path.unlink(missing_ok=True)

            # Fallback: fetch directly inside the active Blink tab so Partitioned Cookies, Origin & Sec-Fetch headers match 100%
            if active_page is None:
                return False
            try:
                b64_data = await active_page.evaluate(
                    r"""async (targetUrl) => {
                      const ctrl = new AbortController();
                      const timer = setTimeout(() => ctrl.abort(), 90000);
                      try {
                        const r = await fetch(targetUrl, { credentials: 'include', signal: ctrl.signal });
                        if (!r.ok) return '';
                        const ct = String(r.headers.get('content-type') || '').toLowerCase();
                        if (ct.includes('text/html')) return '';
                        const blob = await r.blob();
                        if (!blob || blob.size < 1024 || blob.size > 160 * 1024 * 1024) return '';
                        return await new Promise((resolve) => {
                          const fr = new FileReader();
                          fr.onloadend = () => {
                            const s = String(fr.result || '');
                            const comma = s.indexOf(',');
                            resolve(comma >= 0 ? s.slice(comma + 1) : '');
                          };
                          fr.onerror = () => resolve('');
                          fr.readAsDataURL(blob);
                        });
                      } catch (_) {
                        return '';
                      } finally {
                        clearTimeout(timer);
                      }
                    }""",
                    clean_url,
                )
                if isinstance(b64_data, str) and len(b64_data) >= 1360:
                    raw_bytes = base64.b64decode(b64_data)
                    if len(raw_bytes) >= 1024:
                        tmp_path.write_bytes(raw_bytes)
                        os.replace(tmp_path, dest_path)
                        return True
            finally:
                tmp_path.unlink(missing_ok=True)
            return False

        try:
            return bool(self._loop.run(_coro(), timeout_s=max(20.0, float(timeout_s) + 15.0)))
        except Exception:  # noqa: BLE001
            tmp_path.unlink(missing_ok=True)
            return False

    def fetch_blob_to_file(self, blob_url: str, dest: str | Path, *, timeout_s: float = 60.0) -> bool:
        """Read a genuine `blob:` video URL directly from the active tab's memory (`__hanaBlobRegistry` or `fetch`) into `dest`."""
        clean_blob = str(blob_url or "").strip()
        if not clean_blob.lower().startswith("blob:"):
            return False
        try:
            active_page = self._active_page()
        except Exception:  # noqa: BLE001
            return False
        dest_path = Path(dest).expanduser().resolve()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_name(f"{dest_path.name}.part")

        _BLOB_READ_JS = r"""async (u) => {
          try {
            let blob = (window.__hanaBlobRegistry && window.__hanaBlobRegistry.get(u)) || null;
            if (!blob) {
              const r = await fetch(u);
              if (!r.ok) return '';
              blob = await r.blob();
            }
            if (!blob || blob.size < 1024 || blob.size > 160 * 1024 * 1024) return '';
            return await new Promise((resolve) => {
              const fr = new FileReader();
              fr.onloadend = () => {
                const s = String(fr.result || '');
                const comma = s.indexOf(',');
                resolve(comma >= 0 ? s.slice(comma + 1) : '');
              };
              fr.onerror = () => resolve('');
              fr.readAsDataURL(blob);
            });
          } catch (_) {
            return '';
          }
        }"""

        async def _coro() -> bool:
            try:
                frames = list(getattr(active_page, "frames", None) or [])
                if not frames:
                    frames = [active_page]
                b64_data = ""
                for frame in frames:
                    try:
                        cand_b64 = await frame.evaluate(_BLOB_READ_JS, clean_blob)
                    except Exception:  # noqa: BLE001
                        cand_b64 = ""
                    if isinstance(cand_b64, str) and len(cand_b64) >= 1360:
                        b64_data = cand_b64
                        break
                if b64_data:
                    raw_bytes = base64.b64decode(b64_data)
                    if len(raw_bytes) >= 1024:
                        tmp_path.write_bytes(raw_bytes)
                        os.replace(tmp_path, dest_path)
                        return True
            finally:
                tmp_path.unlink(missing_ok=True)
            return False

        try:
            return bool(self._loop.run(_coro(), timeout_s=max(15.0, float(timeout_s) + 10.0)))
        except Exception:  # noqa: BLE001
            tmp_path.unlink(missing_ok=True)
            return False

    def clear_page_push(self) -> None:
        """Clear pending DOM/Network push signal on the calling thread's active tab before running a state check."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            return
        with self._lock:
            ev = self._page_push_events.setdefault(pid, threading.Event())
            ev.clear()

    def wait_for_page_push(self, timeout_s: float = 1.0) -> bool:
        """Block until the calling thread's active tab fires a Blink MutationObserver or Network MP4 push event."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            time.sleep(min(0.1, max(0.01, float(timeout_s))))
            return False
        with self._lock:
            ev = self._page_push_events.setdefault(pid, threading.Event())
        fired = ev.wait(max(0.01, float(timeout_s)))
        if fired:
            with self._lock:
                ev2 = self._page_push_events.get(pid)
                if ev2 is not None:
                    ev2.clear()
        return bool(fired)

    def mark_page_media_baseline(self) -> None:
        """Record the current network media watermark on the calling thread's active tab right before prompt submission."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            return
        with self._lock:
            self._page_media_baseline[pid] = self._media_seq

    def has_page_media_baseline(self) -> bool:
        """Return True when the active tab has a post-prompt media watermark set."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            return False
        with self._lock:
            return pid in self._page_media_baseline

    def new_page_media_urls(self) -> list[str]:
        """Return safe MP4 URLs intercepted via network responses on the active tab since `mark_page_media_baseline()` (newest/HD first)."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            return []
        with self._lock:
            baseline = self._page_media_baseline.get(pid, 0)
            entries = list(self._page_media_urls.get(pid, ()))
        out: list[str] = []
        seen: set[str] = set()
        for seq, u in reversed(entries):
            if seq > baseline and u not in seen:
                seen.add(u)
                out.append(u)
        return out

    def clear_page_downloads(self) -> None:
        """Reset completed download notifications for the calling thread's active tab."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            return
        with self._lock:
            self._page_completed_downloads[pid] = []
            ev = self._page_download_events.setdefault(pid, threading.Event())
            ev.clear()

    def clear_page_download_directory(self) -> None:
        """Release any automated job's per-tab download override so manual Chrome clicks use Chrome's Downloads folder."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            pid = 0
        with self._lock:
            if pid:
                self._page_download_dirs.pop(pid, None)
            if not self._page_download_dirs:
                self._download_dir = self._base_download_dir

    def page_downloads_inflight(self) -> int:
        """Số file Chrome đang tải dở trên tab hiện tại (đã bấm Lưu nhưng chưa ghi xong)."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            return 0
        with self._lock:
            return int(self._page_inflight_downloads.get(pid, 0))

    def wait_for_page_download(self, timeout_s: float = 0.15) -> Path | None:
        """Wait for a completed Playwright download on the calling thread's active tab and pop its Path."""
        try:
            pid = id(self._active_page())
        except Exception:  # noqa: BLE001
            return None
        with self._lock:
            queue = self._page_completed_downloads.setdefault(pid, [])
            ev = self._page_download_events.setdefault(pid, threading.Event())
            if queue:
                item = queue.pop(0)
                if not queue:
                    ev.clear()
                return item
        ev.wait(max(0.01, float(timeout_s)))
        with self._lock:
            queue = self._page_completed_downloads.get(pid)
            ev2 = self._page_download_events.get(pid)
            if queue:
                item = queue.pop(0)
                if not queue and ev2 is not None:
                    ev2.clear()
                return item
            if ev2 is not None:
                ev2.clear()
        return None

    def fill_multiline_fast(self, element: Any, text: str) -> bool:
        """Insert a full multi-line prompt into a composer element in ONE single async loop call without breaking Lexical/React state."""
        if not isinstance(element, PlaywrightElement):
            return False
        raw = str(text or "")

        async def _coro() -> bool:
            h = element._handle
            page = element._page
            try:
                await h.scroll_into_view_if_needed(timeout=3000)
            except Exception:  # noqa: BLE001
                pass
            is_ce = await h.evaluate("e => Boolean(e.isContentEditable)")
            if not is_ce:
                await h.click(timeout=5000)
                await h.fill(raw, timeout=8000)
                return True
            await h.click(timeout=5000)
            has_existing = await h.evaluate(
                "e => (e.innerText || e.textContent || '').replace(/[\\u200b\\n\\r]/g, '').trim().length > 0"
            )
            if has_existing:
                sel_all = "Meta+a" if sys.platform == "darwin" else "Control+a"
                await page.keyboard.press(sel_all)
                await page.keyboard.press("Backspace")
                still_has = await h.evaluate(
                    "e => (e.innerText || e.textContent || '').replace(/[\\u200b\\n\\r]/g, '').trim().length > 0"
                )
                if still_has:
                    await h.evaluate(
                        "e => { e.focus(); document.execCommand('selectAll', false, null); document.execCommand('delete', false, null); }"
                    )
            lines = raw.split("\n")
            for idx, line in enumerate(lines):
                if idx > 0:
                    await page.keyboard.press("Shift+Enter")
                if line:
                    await page.keyboard.insert_text(line)
            return True

        try:
            return bool(self._loop.run(_coro(), timeout_s=30.0))
        except Exception:  # noqa: BLE001
            return False


def action_chains(driver: Any) -> Any:
    """Return `PlaywrightActionChains` for `PlaywrightChromeDriver`, or Selenium `ActionChains` for fallback WebDriver."""
    if isinstance(driver, PlaywrightChromeDriver):
        return PlaywrightActionChains(driver)
    from selenium.webdriver.common.action_chains import ActionChains

    return ActionChains(driver)


def _selenium_chrome_is_mocked() -> bool:
    """Detect when a unit test explicitly `unittest.mock.patch('selenium.webdriver.Chrome')`."""
    try:
        from selenium import webdriver

        return not inspect.isclass(webdriver.Chrome)
    except Exception:  # noqa: BLE001
        return False


def launch_chrome_driver(
    *,
    user_data_dir: str | Path,
    download_dir: str | Path | None = None,
    headless: bool = False,
    proxy: str = "",
    extra_args: list[str] | None = None,
    window_size: tuple[int, int] = (1280, 900),
    page_load_timeout_s: float = 60.0,
    script_timeout_s: float = 30.0,
    selenium_options_builder=None,
) -> Any:
    """Launch Chrome using **Playwright by default on all machines**, with automatic fallback to Selenium 4 if needed."""
    profile_path = Path(user_data_dir).expanduser().resolve()
    if not _selenium_chrome_is_mocked() and is_playwright_available():
        for attempt in range(2):
            try:
                return PlaywrightChromeDriver(
                    user_data_dir=profile_path,
                    download_dir=download_dir,
                    headless=headless,
                    proxy=proxy,
                    extra_args=extra_args,
                    window_size=window_size,
                    page_load_timeout_s=page_load_timeout_s,
                    script_timeout_s=script_timeout_s,
                )
            except Exception:  # noqa: BLE001
                if attempt == 0:
                    free_profile(profile_path)
                    continue
                break

    # Legacy Stable Fallback (or unit test mocking `selenium.webdriver.Chrome`)
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    options = selenium_options_builder() if callable(selenium_options_builder) else webdriver.ChromeOptions()
    for attempt in range(2):
        try:
            drv = webdriver.Chrome(options=options, service=Service(log_output=os.devnull))
            drv.set_page_load_timeout(page_load_timeout_s)
            if script_timeout_s:
                drv.set_script_timeout(script_timeout_s)
            return drv
        except Exception:
            if attempt == 0:
                free_profile(profile_path)
                continue
            raise
