# BROWSER ENGINE GUIDE — SELENIUM 4.x, PLAYWRIGHT PYTHON, CDP & EXTENSION

## 1. Unified `BrowserAutomationEngine` Interface

Both `SeleniumEngine` and `PlaywrightEngine` implement `BrowserAutomationEngine` (`runner/automation/interfaces.py`), exposing thread-safe synchronous methods for worker threads AND `async_*` coroutines for `asyncio` callers. The PySide6 GUI thread never invokes browser methods directly.

## 2. Engine Capabilities & Isolation

### 2.1 `PlaywrightEngine` & `PlaywrightChromeDriver` (`runner/automation/playwright_engine.py`, `runner/playwright_driver.py`)
- **Primary Default Engine Across All Machines**: Bundled out-of-the-box in `requirements.txt` and `packaging/HanaMedia.spec`, and verified during CI packaging via `desktop.py --self-check`.
- Powers **both** `Hybrid Automation Engine V2.0` (`MuseProviderAdapter.default_engine = "playwright"`, `GoogleFlowProviderAdapter.default_engine = "playwright"`) **and** main studio browser workflows (`MuseBrowser`, `FlowImageSession`, `FlowVeo`/`VeoBatch`, `GeminiWebSession`, and multi-tab `PlaywrightTabRouter`), preserving existing logged-in Chrome profile directories (`data/profiles/*`).
- Prioritizes the user's installed Google Chrome (`executable_path=chrome_executable()`) so users never need to download a separate 300MB Chromium bundle.
- Hooks `console`, `pageerror`, `response`, `requestfailed`, `download`, and `crash` events cleanly on dedicated background `asyncio` event-loop threads.

### 2.2 `SeleniumEngine` (`runner/automation/selenium_engine.py`)
- Preserved as the **Automatic Fallback & Legacy Stable Engine** if Playwright cannot launch or when explicitly selected in the Engine dropdown.
- Replaces fixed `time.sleep()` waits with `_fluent_poll()` bounded condition polling (`120 ms` interval), automatic `StaleElementReferenceException` recovery, and open Shadow DOM piercing (`#host >>> #inner`).

### 2.3 Profile Isolation (`BrowserSessionManager`)
- Concurrent runs across different engines never open the same Chrome `--user-data-dir` simultaneously; attempting to claim a directory already held by another active engine raises `ProfileConflictError`.

### 2.4 Loopback-Only CDP & 1-Click MV3 Chrome Extension Installer
- `validate_loopback_cdp_endpoint()` rejects any host outside `127.0.0.1`, `localhost`, and `::1`.
- Clicking **Cài Extension** in `AutomationEnginePanel` calls `POST /api/automation/install-extension`, which exports `extensions/hanamedia_assistant/` into `<data_dir>/chrome_extension/hanamedia_assistant` with a stable per-install `manifest.json` `"key"` (locking the 32-char Extension ID across updates), registers `com.hanamedia.automation_host` in `HKCU\Software\Google\Chrome\NativeMessagingHosts` (or macOS/Linux user NativeMessagingHosts), and connects Chrome's stdio Native Host (`HanaMedia.exe chrome-extension://<id>/`) into `ExtensionEngine` over an authenticated `127.0.0.1` loopback IPC socket.

