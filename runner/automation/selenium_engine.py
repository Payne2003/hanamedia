"""Upgraded Selenium 4.x Engine — Legacy Stable Engine (Section V).

Enhancements over legacy inline WebDriver usage:
- Fluent / explicit condition waits (`WebDriverWait` with custom poll frequency) — zero arbitrary fixed `time.sleep()`.
- Automatic `StaleElementReferenceException` recovery across `find_element`, `click`, `fill`, `select_option`, `read_text`.
- Semantic & accessible locators (role, aria-label, placeholder, label, testid, id, name, css, xpath, shadow DOM `>>>`).
- Window/tab handle management, frame switching, alert handling, CDP download directory binding, crash detection, and session recovery.
"""
from __future__ import annotations

import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..chrome_profile import free_profile, short_error
from ..flow import MOD_KEY
from ..gemini_web import GeminiWebError, chrome_executable
from ..muse import validate_proxy
from .cdp_diagnostics import (
    BrowserDiagnosticsService,
    CDPSessionService,
    redact_diagnostic_text,
    validate_loopback_cdp_endpoint,
)
from .interfaces import BrowserAutomationEngine, BrowserLaunchConfig, LocatorSpec


def _resolve_chrome_binary(preferred: str = "") -> str:
    if preferred and Path(preferred).is_file():
        return str(Path(preferred).resolve())
    try:
        return chrome_executable()
    except GeminiWebError:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                return found
    return ""


class SeleniumEngine(BrowserAutomationEngine):
    """Thread-safe upgraded Selenium 4.x BrowserAutomationEngine."""

    engine_id = "selenium"

    JS_SEMANTIC_LOCATE = r"""
    const spec = arguments[0] || {};
    const type = String(spec.type || 'css').toLowerCase();
    const val = String(spec.value || '');
    const wantRole = String(spec.role || '').toLowerCase();
    const wantName = String(spec.name || val || '').trim();
    const exact = Boolean(spec.exact);
    const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
    const matchText = (hay, needle) => {
      if (!needle) return true;
      const h = norm(hay).toLowerCase();
      const n = norm(needle).toLowerCase();
      return exact ? h === n : h.includes(n);
    };
    const root = spec.container_css ? document.querySelector(spec.container_css) : document;
    if (!root) return null;

    // Deep query including open shadow roots
    const queryAllDeep = (selector, node) => {
      const out = [];
      const visit = (n) => {
        if (!n) return;
        if (n.querySelectorAll) {
          try { out.push(...n.querySelectorAll(selector)); } catch (_) {}
          for (const el of n.querySelectorAll('*')) {
            if (el.shadowRoot) visit(el.shadowRoot);
          }
        }
      };
      visit(node);
      return out;
    };

    const implicitRole = (el) => {
      const explicit = (el.getAttribute('role') || '').toLowerCase();
      if (explicit) return explicit;
      const tag = el.tagName.toLowerCase();
      if (tag === 'button' || (tag === 'input' && ['button','submit','reset'].includes((el.type||'').toLowerCase()))) return 'button';
      if (tag === 'textarea' || (tag === 'input' && !['checkbox','radio','file','button','submit','hidden'].includes((el.type||'').toLowerCase()))) return 'textbox';
      if (tag === 'a' && el.hasAttribute('href')) return 'link';
      if (tag === 'select') return 'combobox';
      if (el.getAttribute('contenteditable') === 'true') return 'textbox';
      return '';
    };

    const accName = (el) => {
      const aria = el.getAttribute('aria-label');
      if (aria) return aria;
      const labelledBy = el.getAttribute('aria-labelledby');
      if (labelledBy) {
        const parts = labelledBy.split(/\s+/).map(id => document.getElementById(id)?.innerText || '').filter(Boolean);
        if (parts.length) return parts.join(' ');
      }
      if (el.id) {
        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl && lbl.innerText) return lbl.innerText;
      }
      const parentLbl = el.closest && el.closest('label');
      if (parentLbl && parentLbl.innerText) return parentLbl.innerText;
      return el.getAttribute('placeholder') || el.getAttribute('title') || (el.innerText || el.value || '');
    };

    if (type === 'testid') return queryAllDeep(`[data-testid="${CSS.escape(val)}"]`, root)[0] || null;
    if (type === 'id') return queryAllDeep(`#${CSS.escape(val)}`, root)[0] || null;
    if (type === 'name') return queryAllDeep(`[name="${CSS.escape(val)}"]`, root)[0] || null;
    if (type === 'placeholder') {
      return queryAllDeep('input,textarea,[placeholder]', root).find(e => matchText(e.getAttribute('placeholder'), val)) || null;
    }
    if (type === 'aria') {
      return queryAllDeep('[aria-label]', root).find(e => matchText(e.getAttribute('aria-label'), val)) || null;
    }
    if (type === 'label') {
      const labels = queryAllDeep('label', root).filter(l => matchText(l.innerText, val));
      for (const l of labels) {
        if (l.htmlFor) {
          const t = document.getElementById(l.htmlFor);
          if (t) return t;
        }
        const nested = l.querySelector('input,textarea,select');
        if (nested) return nested;
      }
      return null;
    }
    if (type === 'role') {
      const all = queryAllDeep('button,a,input,textarea,select,[role],[contenteditable="true"]', root);
      return all.find(e => (!wantRole || implicitRole(e) === wantRole) && matchText(accName(e), wantName)) || null;
    }
    if (type === 'text') {
      const all = queryAllDeep('button,a,[role="button"],label,span,div,p,h1,h2,h3', root);
      const hits = all.filter(e => matchText(e.innerText, val));
      hits.sort((a, b) => norm(a.innerText).length - norm(b.innerText).length);
      return hits[0] || null;
    }
    if (type === 'css') {
      if (val.includes('>>>')) {
        const parts = val.split('>>>').map(s => s.trim()).filter(Boolean);
        let cur = root;
        for (let i = 0; i < parts.length; i++) {
          const found = cur.querySelector ? cur.querySelector(parts[i]) : null;
          if (!found) return null;
          cur = (i < parts.length - 1 && found.shadowRoot) ? found.shadowRoot : found;
        }
        return cur;
      }
      return queryAllDeep(val, root)[0] || null;
    }
    return null;
    """

    def __init__(self, diagnostics: BrowserDiagnosticsService | None = None):
        self.diagnostics = diagnostics
        self.driver = None
        self.config: BrowserLaunchConfig | None = None
        self._op_lock = threading.RLock()
        self._initialized = False

    def initialize(self) -> dict[str, Any]:
        try:
            import selenium  # noqa: F401
            self._initialized = True
            return {"ok": True, "engine": self.engine_id, "chrome_path": _resolve_chrome_binary()}
        except ImportError as exc:
            return {"ok": False, "engine": self.engine_id, "error": f"Selenium chưa được cài đặt: {exc}"}

    def _build_options(self, config: BrowserLaunchConfig):
        from selenium import webdriver

        options = webdriver.ChromeOptions()
        binary = _resolve_chrome_binary(config.executable_path)
        if binary:
            options.binary_location = binary

        if config.cdp_endpoint:
            validated = validate_loopback_cdp_endpoint(config.cdp_endpoint)
            parsed = urlsplit(validated)
            host_fmt = f"[{parsed.hostname}]" if parsed.hostname and ":" in parsed.hostname else parsed.hostname
            options.add_experimental_option("debuggerAddress", f"{host_fmt}:{parsed.port}")
            return options

        if config.profile_dir:
            prof = Path(config.profile_dir).expanduser().resolve()
            prof.mkdir(parents=True, exist_ok=True)
            if prof.name == "Default" and prof.parent.name:
                options.add_argument(f"--user-data-dir={prof.parent}")
                options.add_argument(f"--profile-directory={prof.name}")
            else:
                options.add_argument(f"--user-data-dir={prof}")

        if config.proxy_server:
            proxy = validate_proxy(config.proxy_server)
            if proxy:
                options.add_argument(f"--proxy-server={proxy}")

        if config.headless:
            options.add_argument("--headless=new")
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-gpu")

        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--lang=vi-VN")
        options.add_argument(f"--window-size={int(config.window_width)},{int(config.window_height)}")
        for arg in config.extra_args:
            if arg and not arg.startswith("--remote-debugging"):
                options.add_argument(arg)

        prefs: dict[str, Any] = {
            "intl.accept_languages": "vi-VN,vi,en-US,en",
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
        }
        if config.download_dir:
            dl = Path(config.download_dir).expanduser().resolve()
            dl.mkdir(parents=True, exist_ok=True)
            prefs["download.default_directory"] = str(dl)
        options.add_experimental_option("prefs", prefs)
        return options

    def launch_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        from selenium import webdriver
        from selenium.common.exceptions import (
            SessionNotCreatedException,
            WebDriverException,
        )
        from selenium.webdriver.chrome.service import Service

        with self._op_lock:
            self.close()
            self.config = config
            options = self._build_options(config)
            t0 = time.perf_counter()
            try:
                self.driver = webdriver.Chrome(options=options, service=Service(log_output=os.devnull))
            except SessionNotCreatedException:
                # Stale orphan Chrome holding this isolated tool profile -> safely release tool profile & retry once
                if config.profile_dir:
                    free_profile(config.profile_dir)
                options = self._build_options(config)
                try:
                    self.driver = webdriver.Chrome(options=options, service=Service(log_output=os.devnull))
                except WebDriverException as exc:
                    err = redact_diagnostic_text(short_error(exc))
                    self._diag("browser_crash", "launch_failed", {"error": err}, severity="error")
                    return {"ok": False, "engine": self.engine_id, "error": err}
            except WebDriverException as exc:
                err = redact_diagnostic_text(short_error(exc))
                self._diag("browser_crash", "launch_failed", {"error": err}, severity="error")
                return {"ok": False, "engine": self.engine_id, "error": err}

            self.driver.set_page_load_timeout(max(5, int(config.navigation_timeout_ms / 1000)))
            if config.download_dir:
                CDPSessionService.set_download_behavior(self.driver, config.download_dir)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            if self.diagnostics:
                self.diagnostics.update_live(browser_connected=True, active_engine=self.engine_id, current_step="launched")
            self._diag("step", "browser_launched", {"startup_ms": elapsed_ms}, severity="info")
            return {"ok": True, "engine": self.engine_id, "startup_ms": elapsed_ms}

    def connect_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        from selenium import webdriver
        from selenium.common.exceptions import WebDriverException
        from selenium.webdriver.chrome.service import Service

        if not config.cdp_endpoint:
            return {"ok": False, "error": "Thiếu địa chỉ loopback CDP để kết nối Chrome."}
        validate_loopback_cdp_endpoint(config.cdp_endpoint)
        with self._op_lock:
            self.close()
            self.config = config
            options = self._build_options(config)
            try:
                self.driver = webdriver.Chrome(options=options, service=Service(log_output=os.devnull))
                if config.download_dir:
                    CDPSessionService.set_download_behavior(self.driver, config.download_dir)
                if self.diagnostics:
                    self.diagnostics.update_live(browser_connected=True, active_engine=self.engine_id, current_step="connected_cdp")
                return {"ok": True, "engine": self.engine_id}
            except WebDriverException as exc:
                return {"ok": False, "engine": self.engine_id, "error": redact_diagnostic_text(short_error(exc))}

    def _diag(self, category: str, step: str, payload: dict[str, Any] | None = None, *, severity: str = "info") -> None:
        if self.diagnostics:
            prov = self.config.provider if self.config else ""
            self.diagnostics.record_event(category, step, payload, severity=severity, provider=prov, engine=self.engine_id)

    def _ensure_driver(self):
        if self.driver is None:
            raise RuntimeError("Selenium browser session chưa được khởi tạo.")
        return self.driver

    def _fluent_poll(self, fn: Callable[[], Any], *, timeout_ms: int, poll_s: float = 0.12) -> Any:
        from selenium.common.exceptions import StaleElementReferenceException

        deadline = time.perf_counter() + max(0.05, timeout_ms / 1000.0)
        last_err: Exception | None = None
        while True:
            try:
                val = fn()
                if val:
                    return val
            except StaleElementReferenceException as exc:
                last_err = exc
            if time.perf_counter() >= deadline:
                if last_err:
                    raise last_err
                return None
            time.sleep(min(poll_s, max(0.02, deadline - time.perf_counter())))

    def _resolve_web_element(self, locator: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None):
        from selenium.webdriver.common.by import By

        drv = self._ensure_driver()
        spec = locator if isinstance(locator, LocatorSpec) else LocatorSpec.from_dict(locator)
        wait_ms = int(timeout_ms if timeout_ms is not None else (self.config.action_timeout_ms if self.config else 10_000))

        def _probe():
            if spec.type == "xpath":
                els = drv.find_elements(By.XPATH, spec.value)
                return els[0] if els else None
            return drv.execute_script(self.JS_SEMANTIC_LOCATE, spec.to_dict())

        return self._fluent_poll(_probe, timeout_ms=wait_ms)

    def navigate(self, url: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        with self._op_lock:
            drv = self._ensure_driver()
            t0 = time.perf_counter()
            if timeout_ms:
                drv.set_page_load_timeout(max(3, int(timeout_ms / 1000)))
            try:
                drv.get(url)
                self._fluent_poll(
                    lambda: drv.execute_script("return document.readyState") in ("interactive", "complete"),
                    timeout_ms=timeout_ms or 30_000,
                )
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                return {"ok": True, "url": drv.current_url, "elapsed_ms": elapsed_ms}
            except Exception as exc:  # noqa: BLE001
                err = redact_diagnostic_text(short_error(exc))
                self._diag("network", "navigate_failed", {"url": url.split("?", 1)[0], "error": err}, severity="error")
                return {"ok": False, "error": err}

    def find_element(self, locator: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        with self._op_lock:
            t0 = time.perf_counter()
            try:
                el = self._resolve_web_element(locator, timeout_ms=timeout_ms)
                if el is None:
                    return {"ok": False, "error": "Element not found"}
                info = self.driver.execute_script(
                    """
                    const e = arguments[0];
                    const r = e.getBoundingClientRect();
                    return {
                      tag: e.tagName.toLowerCase(),
                      visible: r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden',
                      enabled: !e.disabled && e.getAttribute('aria-disabled') !== 'true',
                      editable: !e.readOnly && !e.disabled,
                      text: (e.innerText || e.value || '').slice(0, 120)
                    };
                    """,
                    el,
                )
                return {"ok": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2), **(info or {})}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": redact_diagnostic_text(short_error(exc))}

    def click(self, target: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        from selenium.common.exceptions import (
            ElementClickInterceptedException,
            StaleElementReferenceException,
        )

        with self._op_lock:
            t0 = time.perf_counter()
            for attempt in range(3):
                try:
                    el = self._resolve_web_element(target, timeout_ms=timeout_ms)
                    if el is None:
                        return {"ok": False, "error": "Click target not found"}
                    self.driver.execute_script("arguments[0].scrollIntoView({block:'center', inline:'nearest'});", el)
                    try:
                        el.click()
                    except ElementClickInterceptedException:
                        self.driver.execute_script("arguments[0].click();", el)
                    return {"ok": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
                except StaleElementReferenceException:
                    if attempt == 2:
                        return {"ok": False, "error": "Stale element persisted after retries"}
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": redact_diagnostic_text(short_error(exc))}
            return {"ok": False, "error": "Click failed"}

    def fill(
        self,
        target: LocatorSpec | dict[str, Any],
        value: str,
        *,
        clear: bool = True,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        from selenium.common.exceptions import StaleElementReferenceException
        from selenium.webdriver.common.keys import Keys

        with self._op_lock:
            t0 = time.perf_counter()
            for attempt in range(3):
                try:
                    el = self._resolve_web_element(target, timeout_ms=timeout_ms)
                    if el is None:
                        return {"ok": False, "error": "Fill target not found"}
                    self.driver.execute_script("arguments[0].scrollIntoView({block:'center'}); arguments[0].focus();", el)
                    is_ce = bool(self.driver.execute_script("return arguments[0].getAttribute('contenteditable') === 'true';", el))
                    if clear:
                        if is_ce:
                            el.send_keys(MOD_KEY, "a")
                            el.send_keys(Keys.BACKSPACE)
                        else:
                            try:
                                el.clear()
                            except Exception:  # noqa: BLE001
                                el.send_keys(MOD_KEY, "a")
                                el.send_keys(Keys.BACKSPACE)
                    # Non-BMP safe JS insertion fallback if send_keys fails on emoji/supplementary chars
                    try:
                        el.send_keys(value)
                    except Exception:  # noqa: BLE001
                        self.driver.execute_script(
                            """
                            const e = arguments[0], v = arguments[1];
                            if (e.getAttribute('contenteditable') === 'true') {
                              e.textContent = v;
                            } else {
                              e.value = v;
                            }
                            e.dispatchEvent(new Event('input', {bubbles: true}));
                            e.dispatchEvent(new Event('change', {bubbles: true}));
                            """,
                            el,
                            value,
                        )
                    return {"ok": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
                except StaleElementReferenceException:
                    if attempt == 2:
                        return {"ok": False, "error": "Stale element during fill"}
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": redact_diagnostic_text(short_error(exc))}
            return {"ok": False, "error": "Fill failed"}

    def upload_files(
        self,
        target: LocatorSpec | dict[str, Any],
        files: list[str | Path],
        *,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        resolved = [str(Path(f).expanduser().resolve()) for f in files]
        missing = [p for p in resolved if not Path(p).is_file()]
        if missing:
            return {"ok": False, "error": f"File upload không tồn tại: {missing[0]}"}
        with self._op_lock:
            t0 = time.perf_counter()
            try:
                el = self._resolve_web_element(target, timeout_ms=timeout_ms)
                if el is None:
                    return {"ok": False, "error": "File input element not found"}
                el.send_keys("\n".join(resolved))
                return {"ok": True, "count": len(resolved), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": redact_diagnostic_text(short_error(exc))}

    def select_option(
        self,
        target: LocatorSpec | dict[str, Any],
        value: str,
        *,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        from selenium.webdriver.support.ui import Select

        with self._op_lock:
            try:
                el = self._resolve_web_element(target, timeout_ms=timeout_ms)
                if el is None:
                    return {"ok": False, "error": "Select element not found"}
                tag = str(self.driver.execute_script("return arguments[0].tagName.toLowerCase();", el))
                if tag == "select":
                    sel = Select(el)
                    try:
                        sel.select_by_value(value)
                    except Exception:  # noqa: BLE001
                        sel.select_by_visible_text(value)
                    return {"ok": True, "selected": value}
                # Custom ARIA combobox/menu trigger -> click trigger then click matching option
                el.click()
                opt = self._resolve_web_element(LocatorSpec(type="role", role="option", name=value), timeout_ms=4000)
                if opt is None:
                    opt = self._resolve_web_element(LocatorSpec(type="text", value=value), timeout_ms=3000)
                if opt is None:
                    return {"ok": False, "error": f"Option '{value}' not found"}
                opt.click()
                return {"ok": True, "selected": value}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": redact_diagnostic_text(short_error(exc))}

    def read_text(self, target: LocatorSpec | dict[str, Any] | None = None) -> str:
        with self._op_lock:
            drv = self._ensure_driver()
            if target is None:
                return str(drv.execute_script("return (document.body && document.body.innerText) || '';") or "")
            el = self._resolve_web_element(target, timeout_ms=4000)
            if el is None:
                return ""
            return str(drv.execute_script("return arguments[0].innerText || arguments[0].value || '';", el) or "")

    def wait_for(self, condition: dict[str, Any], *, timeout_ms: int = 15_000) -> dict[str, Any]:
        """Supported conditions: {'locator': ...}, {'url_contains': ...}, {'js': ...}, {'text_contains': ...}."""
        with self._op_lock:
            drv = self._ensure_driver()
            t0 = time.perf_counter()

            def _check():
                if "locator" in condition:
                    return self._resolve_web_element(condition["locator"], timeout_ms=250) is not None
                if "url_contains" in condition:
                    return str(condition["url_contains"]) in (drv.current_url or "")
                if "text_contains" in condition:
                    body = str(drv.execute_script("return (document.body && document.body.innerText) || '';") or "")
                    return str(condition["text_contains"]).lower() in body.lower()
                if "js" in condition:
                    return bool(drv.execute_script(str(condition["js"])))
                return True

            matched = self._fluent_poll(_check, timeout_ms=timeout_ms)
            return {
                "ok": bool(matched),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                "error": "" if matched else "Timeout waiting for condition",
            }

    def evaluate_js(self, script: str, *args: Any) -> Any:
        with self._op_lock:
            return self._ensure_driver().execute_script(script, *args)

    def screenshot(self, output_path: str | Path | None = None) -> bytes:
        with self._op_lock:
            png = self._ensure_driver().get_screenshot_as_png()
            if output_path:
                out = Path(output_path).expanduser().resolve()
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(png)
            return png

    def download(
        self,
        trigger: LocatorSpec | dict[str, Any],
        output_path: str | Path,
        *,
        timeout_ms: int = 120_000,
    ) -> dict[str, Any]:
        """Trigger browser download via CDP-configured download dir and atomically move finished file to `output_path`."""
        with self._op_lock:
            drv = self._ensure_driver()
            dest = Path(output_path).expanduser().resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dl_dir = Path(self.config.download_dir).resolve() if (self.config and self.config.download_dir) else dest.parent
            dl_dir.mkdir(parents=True, exist_ok=True)
            CDPSessionService.set_download_behavior(drv, dl_dir)

            before = {p.resolve(): p.stat().st_mtime_ns for p in dl_dir.iterdir() if p.is_file()}
            t0 = time.perf_counter()
            click_res = self.click(trigger, timeout_ms=10_000)
            if not click_res.get("ok"):
                return click_res

            def _finished_file() -> Path | None:
                candidates: list[Path] = []
                active_temp = False
                for p in dl_dir.iterdir():
                    if not p.is_file():
                        continue
                    if p.suffix.lower() in (".crdownload", ".tmp", ".part"):
                        active_temp = True
                        continue
                    rp = p.resolve()
                    if rp not in before or p.stat().st_mtime_ns > before[rp]:
                        if p.stat().st_size > 0:
                            candidates.append(rp)
                if candidates and not active_temp:
                    candidates.sort(key=lambda x: x.stat().st_mtime_ns, reverse=True)
                    return candidates[0]
                return None

            completed = self._fluent_poll(_finished_file, timeout_ms=timeout_ms, poll_s=0.2)
            if not completed:
                return {"ok": False, "error": "Download timed out or left incomplete .crdownload file"}

            if completed.resolve() != dest.resolve():
                shutil.move(str(completed), str(dest))
            return {
                "ok": True,
                "path": str(dest),
                "size_bytes": dest.stat().st_size,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }

    # Tab, Frame, Alert & Recovery helpers (Section V)
    def list_tabs(self) -> list[str]:
        with self._op_lock:
            return list(self._ensure_driver().window_handles)

    def open_tab(self, url: str = "about:blank") -> str:
        with self._op_lock:
            drv = self._ensure_driver()
            max_tabs = self.config.max_concurrent_tabs if self.config else 4
            if len(drv.window_handles) >= max_tabs:
                raise RuntimeError(f"Đã đạt giới hạn {max_tabs} tab đồng thời trên phiên trình duyệt này.")
            drv.switch_to.new_window("tab")
            if url and url != "about:blank":
                drv.get(url)
            return drv.current_window_handle

    def switch_tab(self, handle: str) -> None:
        with self._op_lock:
            self._ensure_driver().switch_to.window(handle)

    def switch_to_frame(self, locator: LocatorSpec | dict[str, Any] | None = None) -> dict[str, Any]:
        with self._op_lock:
            drv = self._ensure_driver()
            if locator is None:
                drv.switch_to.default_content()
                return {"ok": True, "frame": "default"}
            el = self._resolve_web_element(locator, timeout_ms=5000)
            if el is None:
                return {"ok": False, "error": "Frame not found"}
            drv.switch_to.frame(el)
            return {"ok": True, "frame": "switched"}

    def dismiss_alert_if_present(self) -> bool:
        with self._op_lock:
            if not self.driver:
                return False
            try:
                alert = self.driver.switch_to.alert
                alert.dismiss()
                return True
            except Exception:  # noqa: BLE001
                return False

    def health_check(self) -> dict[str, Any]:
        with self._op_lock:
            if self.driver is None:
                return {"ok": False, "engine": self.engine_id, "connected": False, "reason": "not_launched"}
            try:
                handles = self.driver.window_handles
                ready = self.driver.execute_script("return document.readyState;")
                return {
                    "ok": True,
                    "engine": self.engine_id,
                    "connected": True,
                    "tabs": len(handles),
                    "ready_state": ready,
                    "url": self.driver.current_url,
                }
            except Exception as exc:  # noqa: BLE001
                err = redact_diagnostic_text(short_error(exc))
                self._diag("browser_crash", "health_check_failed", {"error": err}, severity="critical")
                return {"ok": False, "engine": self.engine_id, "connected": False, "error": err}

    def recover_session(self) -> dict[str, Any]:
        """Re-launch crashed Selenium session cleanly with the same BrowserLaunchConfig."""
        with self._op_lock:
            if not self.config:
                return {"ok": False, "error": "No BrowserLaunchConfig available to recover."}
            self._diag("recovery", "recovering_selenium_session", {}, severity="warn")
            return self.launch_browser(self.config)

    def close(self) -> None:
        with self._op_lock:
            drv, self.driver = self.driver, None
            if drv is not None:
                try:
                    drv.quit()
                except Exception:  # noqa: BLE001
                    pass
                if self.diagnostics:
                    self.diagnostics.update_live(browser_connected=False, current_step="closed")
