# BROWSER ENGINE GUIDE — SELENIUM 4.x, PLAYWRIGHT PYTHON, CDP & EXTENSION

## 1. Unified `BrowserAutomationEngine` Interface

Both `SeleniumEngine` and `PlaywrightEngine` implement `BrowserAutomationEngine` (`runner/automation/interfaces.py`), exposing thread-safe synchronous methods for worker threads AND `async_*` coroutines for `asyncio` callers. The PySide6 GUI thread never invokes browser methods directly.

## 2. Engine Capabilities & Isolation

### 2.1 `SeleniumEngine` (`runner/automation/selenium_engine.py`)
- Preserved as the **Legacy Stable Engine** (bundled by default in Windows `.exe` via `selenium-manager`).
- Replaces fixed `time.sleep()` waits with `_fluent_poll()` bounded condition polling (`120 ms` interval).
- Automatic 3-attempt `StaleElementReferenceException` recovery and `ElementClickInterceptedException` scroll/click fallback.
- Supports semantic locators (`role`, `aria`, `label`, `placeholder`, `text`, `testid`, `id`, `name`, `css`, `xpath`) and open Shadow DOM piercing (`#host >>> #inner`).
- Configures download directory dynamically via `CDPSessionService.set_download_behavior()` and waits until all `.crdownload`/`.part` files settle.

### 2.2 `PlaywrightEngine` (`runner/automation/playwright_engine.py`)
- Optional official `playwright` Python integration (`pip install -r requirements-automation.txt`), detected lazily via `is_playwright_available()`.
- Runs all Playwright operations inside `_PlaywrightLoopRunner` (a single dedicated background daemon thread with its own `asyncio` event loop) so Playwright `BrowserContext`/`Page`/`Locator` objects never cross OS threads.
- Prioritizes the user's installed Google Chrome (`executable_path=chrome_executable()`) so users do not need to download a separate 300MB Chromium bundle.
- Hooks `console`, `pageerror`, `response`, `requestfailed`, and `crash` events directly into `BrowserDiagnosticsService`.

### 2.3 Profile Isolation (`BrowserSessionManager`)
- Selenium and Playwright **never** open the same Chrome `--user-data-dir` simultaneously:
  - Selenium preserves existing paths (`data/profiles/google-flow/Default`, `data/profiles/<account>`).
  - Playwright uses isolated persistent profile directories (`data/profiles/pw-<provider>-<account>`).
- Attempting to claim a directory already held by another engine raises `ProfileConflictError`.

### 2.4 Loopback-Only CDP & Optional MV3 Extension
- `validate_loopback_cdp_endpoint()` rejects any host outside `127.0.0.1`, `localhost`, and `::1`.
- `extensions/hanamedia_assistant/` communicates exclusively with `runner/automation/extension_host.py` over 4-byte length-prefixed Native Messaging (`hanamedia.ext.v2`), scoped strictly to `https://muse.ai/*` and `https://flow.google.com/*`.
