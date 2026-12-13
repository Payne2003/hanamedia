"""Official Playwright Python Automation Engine (Section VI).

Key Architecture & Safety Guarantees:
- Lazy optional dependency (`is_playwright_available()`): HanaMedia boots cleanly even when `playwright` is absent.
- Single-thread `asyncio` loop affinity (`_PlaywrightLoopRunner`): Playwright `BrowserContext`, `Page`, and `Locator`
  objects NEVER cross OS threads, eliminating greenlet thread-switching crashes under multi-threaded PySide6 / HTTP workers.
- Prefers the user's installed Google Chrome (`executable_path=chrome_executable()`) so zero huge Chromium downloads
  are forced onto end-user machines; supports Playwright's bundled Chromium as fallback if present.
- Persistent isolated profile contexts (`data/profiles/pw-<provider>-<account>`), auto-waiting semantic/role/label/text/CSS/XPath/Shadow DOM locators,
  native `expect_download`, `BrowserDiagnosticsService` event hooks, screenshots, and tracing.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import importlib.util
import shutil
import threading
import time
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

from ..chrome_profile import free_profile
from ..gemini_web import GeminiWebError, chrome_executable
from ..muse import validate_proxy
from .cdp_diagnostics import (
    BrowserDiagnosticsService,
    redact_diagnostic_text,
    validate_loopback_cdp_endpoint,
)
from .interfaces import BrowserAutomationEngine, BrowserLaunchConfig, LocatorSpec


def ensure_playwright_driver() -> tuple[str, str] | None:
    """Resolve `(node_bin, cli_js)` for Playwright, handling frozen PyInstaller `_MEIPASS` bundles and POSIX `+x` mode."""
    try:
        if importlib.util.find_spec("playwright.async_api") is None:
            return None
        import os
        import sys
        from playwright._impl._driver import compute_driver_executable

        try:
            node_bin, cli_js = compute_driver_executable()
        except Exception:  # noqa: BLE001
            meipass = getattr(sys, "_MEIPASS", "")
            if not meipass:
                return None
            drv_dir = Path(meipass) / "playwright" / "driver"
            cand_node = drv_dir / ("node.exe" if sys.platform == "win32" else "node")
            cand_cli = drv_dir / "package" / "cli.js"
            if not (cand_node.is_file() and cand_cli.is_file()):
                return None
            os.environ["PLAYWRIGHT_NODEJS_PATH"] = str(cand_node)
            node_bin, cli_js = str(cand_node), str(cand_cli)

        if not (os.path.isfile(node_bin) and os.path.isfile(cli_js)):
            return None
        if os.name != "nt" and not os.access(node_bin, os.X_OK):
            try:
                os.chmod(node_bin, 0o755)
            except OSError:
                pass
        return (node_bin, cli_js)
    except Exception:  # noqa: BLE001
        return None


def is_playwright_available() -> bool:
    """Return True if `playwright` Python package and its bundled Node CLI driver are ready."""
    return ensure_playwright_driver() is not None


def _resolve_chrome_executable(preferred: str = "") -> str:
    if preferred and Path(preferred).is_file():
        return str(Path(preferred).resolve())
    try:
        return chrome_executable()
    except GeminiWebError:
        for candidate in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(candidate)
            if found:
                return found
    return ""


class _PlaywrightLoopRunner:
    """Dedicated background event-loop thread owning a single Playwright runtime."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._lock = threading.Lock()

    def ensure_started(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None and self._thread is not None and self._thread.is_alive():
                return self._loop
            self._ready.clear()
            self._thread = threading.Thread(target=self._run_loop, name="hanamedia-playwright-loop", daemon=True)
            self._thread.start()
            self._ready.wait(timeout=10.0)
            if self._loop is None:
                raise RuntimeError("Failed to start Playwright asyncio loop thread.")
            return self._loop

    def _run_loop(self) -> None:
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

    def submit(self, coro: Coroutine[Any, Any, Any], *, timeout_s: float = 180.0) -> Any:
        loop = self.ensure_started()
        if threading.current_thread() is self._thread:
            raise RuntimeError("Deadlock guard: synchronous submit() called from inside Playwright loop thread.")
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        return fut.result(timeout=timeout_s)

    async def submit_async(self, coro: Coroutine[Any, Any, Any]) -> Any:
        loop = self.ensure_started()
        cfut: concurrent.futures.Future[Any] = asyncio.run_coroutine_threadsafe(coro, loop)
        return await asyncio.wrap_future(cfut)

    def stop(self) -> None:
        with self._lock:
            loop, thread = self._loop, self._thread
            self._loop = None
            self._thread = None
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=5.0)


class PlaywrightEngine(BrowserAutomationEngine):
    """Official Playwright Python engine implementing `BrowserAutomationEngine`."""

    engine_id = "playwright"

    def __init__(self, diagnostics: BrowserDiagnosticsService | None = None):
        self.diagnostics = diagnostics
        self.config: BrowserLaunchConfig | None = None
        self._runner = _PlaywrightLoopRunner()
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._tracing_active = False

    def initialize(self) -> dict[str, Any]:
        if not is_playwright_available():
            return {
                "ok": False,
                "engine": self.engine_id,
                "available": False,
                "error": "Gói 'playwright' chưa được cài đặt (pip install -r requirements-automation.txt).",
            }
        return {
            "ok": True,
            "engine": self.engine_id,
            "available": True,
            "chrome_path": _resolve_chrome_executable(),
        }

    def _diag(self, category: str, step: str, payload: dict[str, Any] | None = None, *, severity: str = "info") -> None:
        if self.diagnostics:
            prov = self.config.provider if self.config else ""
            self.diagnostics.record_event(category, step, payload, severity=severity, provider=prov, engine=self.engine_id)

    async def _close_coro(self) -> None:
        if self._tracing_active and self._context is not None:
            try:
                await self._context.tracing.stop()
            except Exception:  # noqa: BLE001
                pass
            self._tracing_active = False
        ctx, self._context = self._context, None
        brw, self._browser = self._browser, None
        pw, self._pw = self._pw, None
        self._page = None
        if ctx is not None:
            try:
                await ctx.close()
            except Exception:  # noqa: BLE001
                pass
        if brw is not None:
            try:
                await brw.close()
            except Exception:  # noqa: BLE001
                pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.diagnostics:
            self.diagnostics.update_live(browser_connected=False, current_step="closed")

    async def _launch_coro(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        if not is_playwright_available():
            return {"ok": False, "engine": self.engine_id, "error": "Playwright chưa được cài đặt."}
        from playwright.async_api import async_playwright

        await self._close_coro()
        self.config = config
        t0 = time.perf_counter()
        pw = await async_playwright().start()
        self._pw = pw

        exe = _resolve_chrome_executable(config.executable_path)
        args = [
            "--disable-dev-shm-usage",
            "--lang=vi-VN",
        ]
        if config.headless:
            args.extend(["--no-sandbox", "--disable-gpu"])
        for extra in config.extra_args:
            if extra and not extra.startswith("--remote-debugging"):
                args.append(extra)

        proxy_cfg = None
        if config.proxy_server:
            validated_proxy = validate_proxy(config.proxy_server)
            if validated_proxy:
                proxy_cfg = {"server": validated_proxy}

        downloads_path = str(Path(config.download_dir).expanduser().resolve()) if config.download_dir else None
        if downloads_path:
            Path(downloads_path).mkdir(parents=True, exist_ok=True)

        viewport = {"width": int(config.window_width), "height": int(config.window_height)}
        launch_kwargs: dict[str, Any] = {
            "headless": bool(config.headless),
            "args": args,
            "viewport": viewport,
            "locale": "vi-VN",
            "accept_downloads": True,
        }
        if exe:
            launch_kwargs["executable_path"] = exe
        if proxy_cfg:
            launch_kwargs["proxy"] = proxy_cfg
        if downloads_path:
            launch_kwargs["downloads_path"] = downloads_path

        try:
            if config.profile_dir:
                user_data = Path(config.profile_dir).expanduser().resolve()
                user_data.mkdir(parents=True, exist_ok=True)
                try:
                    self._context = await pw.chromium.launch_persistent_context(str(user_data), **launch_kwargs)
                except Exception:
                    # Stale orphan process holding isolated pw-* profile -> clean lock & retry once
                    free_profile(user_data)
                    self._context = await pw.chromium.launch_persistent_context(str(user_data), **launch_kwargs)
            else:
                browser_kwargs = {k: v for k, v in launch_kwargs.items() if k not in ("viewport", "locale", "accept_downloads")}
                self._browser = await pw.chromium.launch(**browser_kwargs)
                self._context = await self._browser.new_context(
                    viewport=viewport,
                    locale="vi-VN",
                    accept_downloads=True,
                )

            self._context.set_default_navigation_timeout(float(config.navigation_timeout_ms))
            self._context.set_default_timeout(float(config.action_timeout_ms))
            pages = self._context.pages
            self._page = pages[0] if pages else await self._context.new_page()
            if self.diagnostics:
                self.diagnostics.attach_playwright_page(self._page, provider=config.provider)

            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            self._diag("step", "browser_launched", {"startup_ms": elapsed_ms, "executable": exe or "playwright-chromium"})
            return {"ok": True, "engine": self.engine_id, "startup_ms": elapsed_ms}
        except Exception as exc:  # noqa: BLE001
            err = redact_diagnostic_text(str(exc))[:300]
            await self._close_coro()
            self._diag("browser_crash", "launch_failed", {"error": err}, severity="error")
            return {"ok": False, "engine": self.engine_id, "error": err}

    async def _connect_coro(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        if not is_playwright_available():
            return {"ok": False, "engine": self.engine_id, "error": "Playwright chưa được cài đặt."}
        if not config.cdp_endpoint:
            return {"ok": False, "engine": self.engine_id, "error": "Thiếu địa chỉ loopback CDP."}
        endpoint = validate_loopback_cdp_endpoint(config.cdp_endpoint)
        from playwright.async_api import async_playwright

        await self._close_coro()
        self.config = config
        try:
            pw = await async_playwright().start()
            self._pw = pw
            self._browser = await pw.chromium.connect_over_cdp(endpoint)
            contexts = self._browser.contexts
            self._context = contexts[0] if contexts else await self._browser.new_context(accept_downloads=True)
            pages = self._context.pages
            self._page = pages[0] if pages else await self._context.new_page()
            if self.diagnostics:
                self.diagnostics.attach_playwright_page(self._page, provider=config.provider)
            return {"ok": True, "engine": self.engine_id}
        except Exception as exc:  # noqa: BLE001
            err = redact_diagnostic_text(str(exc))[:300]
            await self._close_coro()
            return {"ok": False, "engine": self.engine_id, "error": err}

    def _require_page(self):
        if self._page is None:
            raise RuntimeError("Playwright page chưa được khởi tạo.")
        return self._page

    def _build_pw_locator(self, page, locator: LocatorSpec | dict[str, Any]):
        spec = locator if isinstance(locator, LocatorSpec) else LocatorSpec.from_dict(locator)
        scope = page.locator(spec.container_css) if spec.container_css else page
        t = spec.type.lower()
        val = spec.value
        if t == "role":
            role_name = spec.role or "button"
            target_name = spec.name or val
            if target_name:
                return scope.get_by_role(role_name, name=target_name, exact=spec.exact).first
            return scope.get_by_role(role_name).first
        if t == "label":
            return scope.get_by_label(val, exact=spec.exact).first
        if t == "placeholder":
            return scope.get_by_placeholder(val, exact=spec.exact).first
        if t == "text":
            return scope.get_by_text(val, exact=spec.exact).first
        if t == "testid":
            return scope.locator(f'[data-testid="{val}"]').first
        if t == "id":
            return scope.locator(f'[id="{val}"]').first
        if t == "name":
            return scope.locator(f'[name="{val}"]').first
        if t == "aria":
            if spec.exact:
                return scope.locator(f'[aria-label="{val}"]').first
            return scope.locator(f'[aria-label*="{val}"]').first
        if t == "xpath":
            return scope.locator(f"xpath={val}").first
        # Default CSS (Playwright CSS natively pierces open Shadow DOM; translate `>>>` to space)
        css_expr = val.replace(">>>", " ")
        return scope.locator(css_expr).first

    async def _navigate_coro(self, url: str, timeout_ms: int | None) -> dict[str, Any]:
        page = self._require_page()
        t0 = time.perf_counter()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=float(timeout_ms or 60_000))
            return {
                "ok": True,
                "url": page.url,
                "status": resp.status if resp else 0,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        except Exception as exc:  # noqa: BLE001
            err = redact_diagnostic_text(str(exc))[:300]
            return {"ok": False, "error": err}

    async def _find_coro(self, locator: LocatorSpec | dict[str, Any], timeout_ms: int | None) -> dict[str, Any]:
        page = self._require_page()
        t0 = time.perf_counter()
        wait_ms = float(timeout_ms if timeout_ms is not None else (self.config.action_timeout_ms if self.config else 10_000))
        spec = locator if isinstance(locator, LocatorSpec) else LocatorSpec.from_dict(locator)
        try:
            loc = self._build_pw_locator(page, spec)
            # File inputs can be hidden (`display:none`); allow `attached` state for file inputs
            want_state = "attached" if "type='file'" in spec.value or 'type="file"' in spec.value else "visible"
            await loc.wait_for(state=want_state, timeout=wait_ms)
            visible = await loc.is_visible()
            try:
                enabled = await loc.is_enabled()
            except Exception:  # noqa: BLE001
                enabled = True
            try:
                editable = await loc.is_editable()
            except Exception:  # noqa: BLE001 — non-input elements (span/button/div/video) throw in Playwright is_editable()
                editable = False
            txt = ""
            try:
                txt = (await loc.inner_text(timeout=1000))[:120]
            except Exception:  # noqa: BLE001
                try:
                    txt = (await loc.input_value(timeout=1000))[:120]
                except Exception:  # noqa: BLE001
                    txt = ""
            return {
                "ok": True,
                "visible": visible,
                "enabled": enabled,
                "editable": editable,
                "text": txt,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact_diagnostic_text(str(exc))[:240]}

    async def _click_coro(self, target: LocatorSpec | dict[str, Any], timeout_ms: int | None) -> dict[str, Any]:
        page = self._require_page()
        t0 = time.perf_counter()
        wait_ms = float(timeout_ms if timeout_ms is not None else 10_000)
        try:
            loc = self._build_pw_locator(page, target)
            await loc.click(timeout=wait_ms)
            return {"ok": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact_diagnostic_text(str(exc))[:240]}

    async def _fill_coro(self, target: LocatorSpec | dict[str, Any], value: str, clear: bool, timeout_ms: int | None) -> dict[str, Any]:
        page = self._require_page()
        t0 = time.perf_counter()
        wait_ms = float(timeout_ms if timeout_ms is not None else 10_000)
        try:
            loc = self._build_pw_locator(page, target)
            if clear:
                try:
                    await loc.fill(value, timeout=wait_ms)
                except Exception:
                    await loc.click(timeout=wait_ms)
                    await page.keyboard.press("ControlOrMeta+A")
                    await page.keyboard.press("Backspace")
                    await page.keyboard.insert_text(value)
            else:
                await loc.click(timeout=wait_ms)
                await page.keyboard.insert_text(value)
            return {"ok": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact_diagnostic_text(str(exc))[:240]}

    async def _upload_coro(self, target: LocatorSpec | dict[str, Any], files: list[str | Path], timeout_ms: int | None) -> dict[str, Any]:
        resolved = [str(Path(f).expanduser().resolve()) for f in files]
        missing = [p for p in resolved if not Path(p).is_file()]
        if missing:
            return {"ok": False, "error": f"File upload không tồn tại: {missing[0]}"}
        page = self._require_page()
        t0 = time.perf_counter()
        wait_ms = float(timeout_ms if timeout_ms is not None else 10_000)
        try:
            loc = self._build_pw_locator(page, target)
            await loc.set_input_files(resolved, timeout=wait_ms)
            return {"ok": True, "count": len(resolved), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact_diagnostic_text(str(exc))[:240]}

    async def _select_coro(self, target: LocatorSpec | dict[str, Any], value: str, timeout_ms: int | None) -> dict[str, Any]:
        page = self._require_page()
        wait_ms = float(timeout_ms if timeout_ms is not None else 10_000)
        try:
            loc = self._build_pw_locator(page, target)
            tag = await loc.evaluate("el => el.tagName.toLowerCase()", timeout=wait_ms)
            if tag == "select":
                try:
                    await loc.select_option(value=value, timeout=wait_ms)
                except Exception:
                    await loc.select_option(label=value, timeout=wait_ms)
                return {"ok": True, "selected": value}
            await loc.click(timeout=wait_ms)
            opt = page.get_by_role("option", name=value).first
            if await opt.count() == 0:
                opt = page.get_by_text(value).first
            await opt.click(timeout=wait_ms)
            return {"ok": True, "selected": value}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact_diagnostic_text(str(exc))[:240]}

    async def _read_text_coro(self, target: LocatorSpec | dict[str, Any] | None) -> str:
        page = self._require_page()
        if target is None:
            return str(await page.evaluate("() => (document.body && document.body.innerText) || ''") or "")
        loc = self._build_pw_locator(page, target)
        try:
            return str(await loc.inner_text(timeout=3000) or "")
        except Exception:  # noqa: BLE001
            try:
                return str(await loc.input_value(timeout=2000) or "")
            except Exception:  # noqa: BLE001
                return ""

    async def _wait_for_coro(self, condition: dict[str, Any], timeout_ms: int) -> dict[str, Any]:
        page = self._require_page()
        t0 = time.perf_counter()
        try:
            if "locator" in condition:
                loc = self._build_pw_locator(page, condition["locator"])
                await loc.wait_for(state=str(condition.get("state") or "visible"), timeout=float(timeout_ms))
            elif "url_contains" in condition:
                sub = str(condition["url_contains"])
                await page.wait_for_url(lambda u: sub in u, timeout=float(timeout_ms))
            elif "text_contains" in condition:
                await page.get_by_text(str(condition["text_contains"])).first.wait_for(state="visible", timeout=float(timeout_ms))
            elif "js" in condition:
                await page.wait_for_function(f"() => Boolean({condition['js']})", timeout=float(timeout_ms))
            return {"ok": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact_diagnostic_text(str(exc))[:240], "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

    async def _eval_coro(self, script: str, args: tuple[Any, ...]) -> Any:
        page = self._require_page()
        stripped = script.strip()
        if stripped.startswith(("(", "async ", "function")):
            arg = args[0] if len(args) == 1 else (list(args) if args else None)
            return await page.evaluate(stripped, arg)
        wrapped = "(args) => (function() {\n" + script + "\n}).apply(null, args || [])"
        return await page.evaluate(wrapped, list(args))

    async def _screenshot_coro(self, output_path: str | Path | None) -> bytes:
        page = self._require_page()
        png = await page.screenshot(type="png")
        if output_path:
            out = Path(output_path).expanduser().resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(png)
        return png

    async def _download_coro(self, trigger: LocatorSpec | dict[str, Any], output_path: str | Path, timeout_ms: int) -> dict[str, Any]:
        page = self._require_page()
        dest = Path(output_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(dest.suffix + ".part")
        t0 = time.perf_counter()
        try:
            loc = self._build_pw_locator(page, trigger)
            async with page.expect_download(timeout=float(timeout_ms)) as dl_info:
                await loc.click(timeout=10_000)
            download = await dl_info.value
            failure = await download.failure()
            if failure:
                return {"ok": False, "error": f"Playwright download failed: {redact_diagnostic_text(failure)}"}
            await download.save_as(str(part))
            part.replace(dest)
            return {
                "ok": True,
                "path": str(dest),
                "suggested_filename": download.suggested_filename,
                "size_bytes": dest.stat().st_size,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        except Exception as exc:  # noqa: BLE001
            part.unlink(missing_ok=True)
            return {"ok": False, "error": redact_diagnostic_text(str(exc))[:260]}

    async def _open_tab_coro(self, url: str) -> int:
        if self._context is None:
            raise RuntimeError("Playwright context chưa khởi tạo.")
        max_tabs = self.config.max_concurrent_tabs if self.config else 4
        if len(self._context.pages) >= max_tabs:
            raise RuntimeError(f"Đã đạt giới hạn {max_tabs} tab đồng thời.")
        new_page = await self._context.new_page()
        if self.diagnostics:
            self.diagnostics.attach_playwright_page(new_page, provider=self.config.provider if self.config else "")
        if url and url != "about:blank":
            await new_page.goto(url, wait_until="domcontentloaded")
        self._page = new_page
        return len(self._context.pages) - 1

    async def _health_coro(self) -> dict[str, Any]:
        if self._context is None or self._page is None:
            return {"ok": False, "engine": self.engine_id, "connected": False, "reason": "not_launched"}
        try:
            if self._page.is_closed():
                return {"ok": False, "engine": self.engine_id, "connected": False, "reason": "page_closed"}
            ready = await self._page.evaluate("() => document.readyState")
            return {
                "ok": True,
                "engine": self.engine_id,
                "connected": True,
                "tabs": len(self._context.pages),
                "ready_state": ready,
                "url": self._page.url,
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "engine": self.engine_id, "connected": False, "error": redact_diagnostic_text(str(exc))[:200]}

    async def _start_tracing_coro(self) -> bool:
        if self._context is None:
            return False
        await self._context.tracing.start(screenshots=True, snapshots=True)
        self._tracing_active = True
        return True

    async def _stop_tracing_coro(self, path: str | Path) -> str:
        if self._context is None or not self._tracing_active:
            return ""
        out = Path(path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        await self._context.tracing.stop(path=str(out))
        self._tracing_active = False
        return str(out)

    # ---- Thread-safe synchronous API (runs on dedicated Playwright loop thread) ----
    def launch_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        return self._runner.submit(self._launch_coro(config), timeout_s=120.0)

    def connect_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        return self._runner.submit(self._connect_coro(config), timeout_s=60.0)

    def navigate(self, url: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        return self._runner.submit(self._navigate_coro(url, timeout_ms), timeout_s=120.0)

    def find_element(self, locator: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        return self._runner.submit(self._find_coro(locator, timeout_ms), timeout_s=60.0)

    def click(self, target: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        return self._runner.submit(self._click_coro(target, timeout_ms), timeout_s=60.0)

    def fill(self, target: LocatorSpec | dict[str, Any], value: str, *, clear: bool = True, timeout_ms: int | None = None) -> dict[str, Any]:
        return self._runner.submit(self._fill_coro(target, value, clear, timeout_ms), timeout_s=60.0)

    def upload_files(self, target: LocatorSpec | dict[str, Any], files: list[str | Path], *, timeout_ms: int | None = None) -> dict[str, Any]:
        return self._runner.submit(self._upload_coro(target, files, timeout_ms), timeout_s=60.0)

    def select_option(self, target: LocatorSpec | dict[str, Any], value: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        return self._runner.submit(self._select_coro(target, value, timeout_ms), timeout_s=60.0)

    def read_text(self, target: LocatorSpec | dict[str, Any] | None = None) -> str:
        return self._runner.submit(self._read_text_coro(target), timeout_s=30.0)

    def wait_for(self, condition: dict[str, Any], *, timeout_ms: int = 15_000) -> dict[str, Any]:
        return self._runner.submit(self._wait_for_coro(condition, timeout_ms), timeout_s=max(30.0, timeout_ms / 1000.0 + 10.0))

    def evaluate_js(self, script: str, *args: Any) -> Any:
        return self._runner.submit(self._eval_coro(script, args), timeout_s=30.0)

    def screenshot(self, output_path: str | Path | None = None) -> bytes:
        return self._runner.submit(self._screenshot_coro(output_path), timeout_s=30.0)

    def download(self, trigger: LocatorSpec | dict[str, Any], output_path: str | Path, *, timeout_ms: int = 120_000) -> dict[str, Any]:
        return self._runner.submit(self._download_coro(trigger, output_path, timeout_ms), timeout_s=max(60.0, timeout_ms / 1000.0 + 15.0))

    def open_tab(self, url: str = "about:blank") -> int:
        return self._runner.submit(self._open_tab_coro(url), timeout_s=60.0)

    def start_tracing(self) -> bool:
        return self._runner.submit(self._start_tracing_coro(), timeout_s=15.0)

    def stop_tracing(self, path: str | Path) -> str:
        return self._runner.submit(self._stop_tracing_coro(path), timeout_s=30.0)

    def health_check(self) -> dict[str, Any]:
        if self._context is None:
            return {"ok": False, "engine": self.engine_id, "connected": False, "reason": "not_launched"}
        return self._runner.submit(self._health_coro(), timeout_s=15.0)

    def close(self) -> None:
        if self._pw is not None or self._context is not None or self._browser is not None:
            try:
                self._runner.submit(self._close_coro(), timeout_s=20.0)
            except Exception:  # noqa: BLE001
                pass
        self._runner.stop()

    # ---- Native async overrides (dispatch directly onto the Playwright loop without extra thread hop) ----
    async def async_launch_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        return await self._runner.submit_async(self._launch_coro(config))

    async def async_navigate(self, url: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        return await self._runner.submit_async(self._navigate_coro(url, timeout_ms))

    async def async_find_element(self, locator: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        return await self._runner.submit_async(self._find_coro(locator, timeout_ms))

    async def async_click(self, target: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        return await self._runner.submit_async(self._click_coro(target, timeout_ms))

    async def async_fill(self, target: LocatorSpec | dict[str, Any], value: str, *, clear: bool = True, timeout_ms: int | None = None) -> dict[str, Any]:
        return await self._runner.submit_async(self._fill_coro(target, value, clear, timeout_ms))

    async def async_close(self) -> None:
        if self._pw is not None or self._context is not None or self._browser is not None:
            await self._runner.submit_async(self._close_coro())
        self._runner.stop()
