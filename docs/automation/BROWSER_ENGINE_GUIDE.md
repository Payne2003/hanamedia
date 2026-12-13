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
- Bundled out-of-the-box in `requirements.txt` and `packaging/HanaMedia.spec`, and verified during CI packaging via `desktop.py --self-check` (`ensure_playwright_driver()`).
- Runs all Playwright operations inside `_PlaywrightLoopRunner` (a single dedicated background daemon thread with its own `asyncio` event loop) so Playwright `BrowserContext`/`Page`/`Locator` objects never cross OS threads.
- Prioritizes the user's installed Google Chrome (`executable_path=chrome_executable()`) so users do not need to download a separate 300MB Chromium bundle.
- Hooks `console`, `pageerror`, `response`, `requestfailed`, and `crash` events directly into `BrowserDiagnosticsService`.

### 2.3 Profile Isolation (`BrowserSessionManager`)
- Selenium and Playwright **never** open the same Chrome `--user-data-dir` simultaneously:
  - Selenium preserves existing paths (`data/profiles/google-flow/Default`, `data/profiles/<account>`).
  - Playwright uses isolated persistent profile directories (`data/profiles/pw-<provider>-<account>`).
- Attempting to claim a directory already held by another engine raises `ProfileConflictError`.

### 2.4 Loopback-Only CDP & 1-Click MV3 Chrome Extension Installer
- `validate_loopback_cdp_endpoint()` rejects any host outside `127.0.0.1`, `localhost`, and `::1`.
- Clicking **Cài Extension** in `AutomationEnginePanel` calls `POST /api/automation/install-extension`, which exports `extensions/hanamedia_assistant/` into `<data_dir>/chrome_extension/hanamedia_assistant` with a stable per-install `manifest.json` `"key"` (locking the 32-char Extension ID across updates), registers `com.hanamedia.automation_host` in `HKCU\Software\Google\Chrome\NativeMessagingHosts` (or macOS/Linux user NativeMessagingHosts), and connects Chrome's stdio Native Host (`HanaMedia.exe chrome-extension://<id>/`) into `ExtensionEngine` over an authenticated `127.0.0.1` loopback IPC socket.

