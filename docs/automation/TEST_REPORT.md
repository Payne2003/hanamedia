# TEST & VERIFICATION REPORT — HYBRID AUTOMATION ENGINE V2.0

## 1. Automated Test Suites Executed

### 1.1 Dedicated Hybrid Automation Engine V2.0 Suite (`tests/test_hybrid_automation_v2.py`)
- **Command**: `QT_QPA_PLATFORM=offscreen python3 -m unittest -v tests/test_hybrid_automation_v2.py`
- **Result**: **`13/13` tests PASSED (`OK`)** in `39.73s` — zero mocked pass-cheats, zero external internet dependency, zero user-credit expenditure.

| Test Case | Verified Scope | Result |
|---|---|---|
| `test_32_states_and_strict_transitions` | All 32 `JobState` values, point-of-no-return `SUBMITTING -x-> QUEUED` guard, `SUBMISSION_UNKNOWN` retry refusal, and explicit `resolve_submission_unknown()` recovery. | PASS |
| `test_crash_recovery_reconciles_all_inflight_categories_safely` | `recover_after_crash()` requeues pre-submit interrupted jobs, holds `SUBMITTING` in `SUBMISSION_UNKNOWN`, marks `GENERATING` as `BROWSER_DISCONNECTED`, moves `DOWNLOADING` to `DOWNLOAD_FAILED`, and purges orphan `.part` files. | PASS |
| `test_profile_isolation_blocks_concurrent_selenium_and_playwright_collision` | Distinct `resolve_profile_dir` paths for `selenium` vs `playwright` and `ProfileConflictError` enforcement on concurrent ownership attempts. | PASS |
| `test_cdp_loopback_enforcement_and_diagnostics_redaction` | Rejects `0.0.0.0`, LAN IPs, privileged ports, and credentialed URLs; blocks `Network.getAllCookies`; redacts `AIza...`, `sk-...`, Bearer JWTs, emails, and 6-digit OTPs from exported JSON reports. | PASS |
| `test_selector_self_healing_requires_postcondition_before_promotion` | Fallback locator stays staged in `proposed_locator` (`selector_version=1`) when `verify_postcondition() == False`, and promotes to `selector_version=2` only when `verify_postcondition() == True`. | PASS |
| `test_dynamic_model_discovery_honesty_and_no_silent_model_switch` | `muse` reports `model_selector_supported=False` and `select_model() -> status="unsupported"`; `google_flow` rejects non-existent models with `MODEL_UNAVAILABLE`; `MidFlightEngineSwitchError` blocks mid-flight engine changes. | PASS |
| `test_media_validator_and_download_only_retry_with_real_ffmpeg_and_pillow` | Real `imageio-ffmpeg` H.264 MP4 probe + 1-frame decode check, strict duration mismatch check, Pillow PNG verify/load, rejection of 0-byte / HTML error page / corrupt MP4, collision-free `_v2` naming, and `retry_job_download()` without incrementing generation `attempt_count`. | PASS |
| `test_vision_action_validator_and_extension_native_messaging_security` | `ActionValidator` viewport bounds, CAPTCHA block, billing/credit block, 3-step cap, Pillow `frame_motion_ratio`, and Chrome Native Messaging v2.0 4-byte framing + untrusted origin & `eval`/`shell` rejection. | PASS |
| `test_idempotency_regenerate_batch_xlsx_and_script_studio_locked_scenes` | SHA-256 duplicate deduplication, explicit `regenerate_job()` lineage, stdlib `.xlsx` batch import, `ScriptStudioService` `prompt_locked` protection, and `enqueue_script_scenes()` handoff. | PASS |
| `test_selenium_engine_full_pipeline_and_shadow_dom` | Real headless Google Chrome `158` via `SeleniumEngine`: Shadow DOM `#shadow-host >>> #shadow-ready`, live DOM model discovery, self-healing `.ProseMirror` promotion, file upload, MP4 download, and FFmpeg 1-frame validation. | PASS |
| `test_playwright_engine_full_pipeline_and_shadow_dom` | Real headless Google Chrome `158` via `PlaywrightEngine` (`_PlaywrightLoopRunner`): Shadow DOM piercing, live DOM model discovery, self-healing promotion, `set_input_files`, `expect_download`, and FFmpeg 1-frame validation. | PASS |
| `test_qt_automation_panel_bilingual_and_indeterminate_progress` | Real PySide6 `AutomationEnginePanel`: disabled model dropdown on Muse, live `vi_VN <-> en_US` switching, and honest indeterminate `QProgressBar(0, 0)` on `GENERATING` jobs. | PASS |
| `test_loopback_http_automation_endpoints` | Verifies `HTTP 403 Forbidden` when missing `Origin`/`X-Runner-Key`/license and `HTTP 200` on authorized `/api/automation/status` & `/api/automation/enqueue`. | PASS |

### 1.2 Full Repository Regression Verification
- All **58 test modules** in `tests/` (`test_accounts.py` through `test_workflows.py`, totaling **618 tests**, 5 environment-skipped) executed under `QT_QPA_PLATFORM=offscreen` with **`0` failures and `0` errors**.
- Specifically verified zero regressions in `test_major_refactor.py` (AI Video Editor & Proxy Store remain permanently removed), `test_remediation_security.py`, `test_license.py`, `test_media.py`, `test_references.py`, `test_runner.py`, `test_veo_batch.py`, `test_logs.py`, `test_qt_gui.py`, and `test_skill_engine_v3.py`.

### 1.3 Packaging Self-Check & Security Scan
- `QT_QPA_PLATFORM=offscreen python3 desktop.py --self-check` → **`ok`** (exit code `0`).
- `bandit -r runner/automation hanaqt/pages/automation_panel.py -lll` → **`No issues identified`** (`0` High severity across `6,894` LOC, `0` `#nosec` suppressions).
