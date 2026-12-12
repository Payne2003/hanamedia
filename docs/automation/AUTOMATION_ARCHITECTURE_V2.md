# HANAMEDIA HYBRID AUTOMATION ENGINE V2.0 — ARCHITECTURE

## 1. Architectural Overview

HanaMedia Hybrid Automation Engine V2.0 upgrades the legacy inline WebDriver generation stack into a layered, engine-agnostic automation architecture integrated directly into HanaMedia's existing `Python + PySide6 + SQLite WAL + Loopback HTTP` runtime.

```text
HANAMEDIA DESKTOP (PySide6 — hanaqt/pages/studio.py, image_studio_tab.py, script_studio_tab.py)
   │  (Async HTTP /api/automation/* — zero WebDriver/Playwright calls on Qt GUI thread)
   ▼
BatchGenerationOrchestrator (runner/automation/orchestrator.py)
   ├── IdempotencyGuard (SHA-256 prompt_hash + reference_hash + settings_hash + regenerate lineage)
   ├── JobStateMachine (32 formal states: 19 normal + 13 exception, SQLite WAL transactional events)
   ├── Multi-Tier Concurrency & Hardware Backpressure (global/provider/browser/account/download + RAM/CPU)
   ├── SmartAutomationRouter (auto | official_api | playwright | selenium | extension; post-submit lock)
   └── ProviderRegistry (MuseProviderAdapter, GoogleFlowProviderAdapter, GoogleVeoAPIProviderAdapter)
          │
          ├── DynamicModelDiscovery (live DOM & API model + dependent setting discovery; zero silent fallback)
          ├── SmartElementDiscovery (6-level locator cascade + postcondition-gated SelectorRegistry self-healing)
          └── BrowserAutomationEngine Unified Interface
                 ├── OfficialAPIEngine (Google Veo 3.1 & Gemini Nano Banana REST v1beta)
                 ├── PlaywrightEngine (single-thread asyncio runner + user's installed Google Chrome)
                 ├── SeleniumEngine (Selenium 4.x fluent waits + stale-element recovery + Shadow DOM + CDP)
                 ├── ExtensionEngine (Chrome Extension MV3 over 4-byte Native Messaging v2.0)
                 └── VisionAutomationService (Level-5 bounded fallback with ActionValidator)
                        │
                        ▼
          UnifiedDownloadManager (.part atomic staging -> MediaValidator FFmpeg 1-frame decode / Pillow -> MediaLibrary)
```

## 2. Module Dependency Map (`runner/automation/`)

| Module | Responsibility |
|---|---|
| `runner/automation/schema.py` | Creates 10 `automation_*` SQLite WAL tables in `studio.sqlite3` (schema v6) and extends `script_scenes` with per-scene provider/model/lock columns. |
| `runner/automation/state_machine.py` | 32-state `JobState` enum, `ALLOWED_TRANSITIONS`, and transactional `JobStateMachine` separating pre-submit failures, `SUBMISSION_UNKNOWN`, and `DOWNLOAD_FAILED`. |
| `runner/automation/interfaces.py` | `BrowserLaunchConfig`, `LocatorSpec`, `BrowserAutomationEngine` (sync + `async_*`), `GenerationProvider`, and `unsupported_capability()`. |
| `runner/automation/session_manager.py` | `BrowserSessionManager` & `ProfileConflictError` ensuring Selenium and Playwright never share a `--user-data-dir` concurrently. |
| `runner/automation/cdp_diagnostics.py` | Loopback-only CDP validation (`127.0.0.1` / `::1`), cookie-command blocking, live Playwright/Selenium telemetry, and secret/OTP/email redaction. |
| `runner/automation/selectors.py` | Versioned `SelectorRegistry` and 6-level `SmartElementDiscovery` with postcondition-gated self-healing promotion. |
| `runner/automation/selenium_engine.py` | Upgraded `SeleniumEngine` with fluent condition polling (zero arbitrary `time.sleep`), stale-element retry, Shadow DOM `>>>`, tabs/frames/alerts, and CDP downloads. |
| `runner/automation/playwright_engine.py` | Optional `PlaywrightEngine` running on a dedicated `asyncio` event-loop thread (`_PlaywrightLoopRunner`) preferring user's installed Chrome. |
| `runner/automation/official_api_engine.py` | `OfficialAPIEngine` wrapping `runner/veo_api.py` and `runner/reference_veo.py`. |
| `runner/automation/model_discovery.py` | `DynamicModelDiscovery` reading live models & dependent capabilities and enforcing `MODEL_UNAVAILABLE` (no silent switch to expensive models). |
| `runner/automation/providers.py` | `MuseProviderAdapter`, `GoogleFlowProviderAdapter`, `GoogleVeoAPIProviderAdapter`, and `ProviderRegistry`. |
| `runner/automation/router.py` | `SmartAutomationRouter` with `MidFlightEngineSwitchError` protection and `automation_engine_stats` scoring. |
| `runner/automation/vision_fallback.py` | `ActionValidator`, optional OpenCV/Pillow `VisualStateDetector`, and opt-in `VisionAutomationService`. |
| `runner/automation/media_validator.py` | `MediaValidator` performing FFmpeg container/stream/duration + 1-frame decode verification and Pillow image verification. |
| `runner/automation/download_manager.py` | `UnifiedDownloadManager` with `.part` staging, collision-free naming, `MediaLibrary` registration, and download-only retry. |
| `runner/automation/extension_host.py` | Chrome Native Messaging Host v2.0 + `ExtensionEngine` (`extensions/hanamedia_assistant/`). |
| `runner/automation/orchestrator.py` | `IdempotencyGuard`, `BatchGenerationOrchestrator`, startup `recover_after_crash()`, `.csv`/`.xlsx` batch import, and Script Studio handoff. |

## 3. Non-Duplication & Credit Protection Invariants

1. **Point-of-No-Return (`SUBMITTING`)**: Once a job enters `SUBMITTING`, `ALLOWED_TRANSITIONS` forbids jumping back to `QUEUED`. If the browser crashes or times out at submit, the job enters `SUBMISSION_UNKNOWN` and pauses until the user or history check resolves it.
2. **Download-Only Retry (`DOWNLOAD_FAILED`)**: When generation succeeded on the provider (`OUTPUT_READY`) but file download or FFmpeg validation failed, `retry_job_download()` re-runs only `DOWNLOADING -> VALIDATING_MEDIA -> COMPLETED` without re-submitting the prompt.
3. **Post-Submit Engine Lock**: `SmartAutomationRouter` raises `MidFlightEngineSwitchError` if any caller attempts to switch engines while a job is already in `POST_SUBMIT_ACTIVE_STATES`.
