# MIGRATION REPORT — HYBRID AUTOMATION ENGINE V2.0

## 1. Backward Compatibility & Zero Data Loss

1. **Rollback Checkpoint**: Git tag `checkpoint/pre-hybrid-automation-v2` created at commit `f81e5d7` prior to all V2.0 changes.
2. **Database Schema Migration (Studio Schema v5 → v6)**:
   - Executed idempotently on startup via `ensure_automation_v2_tables(db)` inside `Store.__init__` (`runner/store.py`).
   - Preserves all existing tables (`jobs`, `accounts`, `media`, `characters`, `character_assets`, `scene_refs`, `reference_tasks`, `script_projects`, `script_scenes`, `settings`, etc.) without dropping or altering existing user rows.
   - Adds 10 `automation_*` tables and idempotently appends 6 columns (`selected_provider`, `selected_model`, `generation_settings_json`, `generated_images_json`, `generated_videos_json`, `prompt_locked`) to `script_scenes` with safe defaults.
3. **Existing Chrome Profiles Preserved**:
   - Existing logged-in Selenium profiles (`data/profiles/<account_id>`, `data/profiles/google-flow/Default`, `data/profiles/google-shared`) remain at their exact paths so users do **not** need to re-login.
   - Playwright persistent contexts allocate separate `data/profiles/pw-<provider>-<account>` directories to prevent Chromium SingletonLock corruption or DevTools pipe collisions.
4. **Legacy Battle-Tested Flows Intact**:
   - `MuseBrowser` (`runner/muse.py`), `Engine` (`runner/engine.py`), `FlowImageSession` (`runner/flow.py`), and `VeoBatch` (`runner/veo_batch.py`) remain 100% operational alongside the V2.0 Hybrid Automation Engine.
   - Permanently removed features (`AI Video Editor` and `Proxy Store`) were **not** recreated.

## 2. Optional Dependency & Packaging Strategy

- Base installations and Windows `.exe` builds (`packaging/HanaMedia.spec`) continue to work out-of-the-box with zero extra installation steps using `SeleniumEngine` + `OfficialAPIEngine`.
- Installing `pip install -r requirements-automation.txt` enables `PlaywrightEngine` automatically using the user's installed Google Chrome (`is_playwright_available() == True`).
