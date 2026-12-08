# HANAMEDIA — BASELINE AUDIT REPORT (PHASE 0)

- **Repository**: `Payne2003/hanamedia`
- **Reference Commit**: `a6fe0c4` (`Merge pull request #208 from Payne2003/claude/outline-skills-1796649017`)
- **Remediation Branch**: `fix/full-system-remediation`
- **Audit Environment**: Ubuntu 24.04 Linux (remote devbox), Python 3.12.16, PySide6 6.12.1 (offscreen Qt), Ruff, Mypy, Bandit, Vulture, Coverage.py
- **Note**: Windows/macOS native installer builds (`PyInstaller` on Windows/macOS, `ISCC.exe`, `hdiutil`, `codesign`) cannot execute natively on Linux and are marked `BLOCKED` locally; corresponding GitHub Actions CI jobs in `.github/workflows/windows-app.yml` are audited and updated.

---

## 1. Repository File Inventory (Commit `a6fe0c4`)

- **Tracked files**: 248 (excluding `.git/`, `__pycache__/`, `.ruff_cache/`)
- **Python files**: 179 files, 58,084 LOC
  - Root entrypoints & helpers: `app.py` (2,039 LOC), `desktop.py` (138 LOC), `folder_picker.py`
  - Desktop GUI (`hanaqt/`): 20 Python files, 11 pages in `hanaqt/pages/` (`accounts.py`, `agents.py`, `license.py`, `media.py`, `narration.py`, `proxy.py`, `references.py`, `settings.py`, `skills.py` [2,346 LOC], `studio.py` [1,695 LOC], `voice.py`)
  - Backend / Core (`runner/`): 52+ Python files including `runner/skillcenter/` (12 files) and `runner/hana_short/` (5 files)
  - Proxy Store Server (`proxy_store_server/`): 7 Python files (`__init__.py`, `__main__.py`, `auth.py`, `db.py`, `gateway.py`, `http.py`, `service.py`)
  - Packaging & Deployment: `packaging/` (6 files), `deploy/gateway/` (`Caddyfile`, `hanamedia-gateway.service`), `.github/workflows/windows-app.yml`, Windows scripts (`CAI_DAT_WINDOWS.cmd`, `CHAY_WINDOWS.cmd`, `DONG_GOI_WINDOWS.cmd`, `KIEM_TRA.cmd`)
  - Tests (`tests/`): 63 Python files
  - Documentation (`docs/`, `README.md`): 10 Markdown files + 2 txt/prompt docs + 31 screenshots

---

## 2. Dependency & Module Import Graph

### Runtime Dependencies (`requirements.txt` & `requirements-app.txt`)
- `requirements.txt`: `selenium>=4.27,<5`, `imageio-ffmpeg>=0.5,<1`, `cryptography>=42`, `openpyxl>=3.1,<4`, `yt-dlp>=2025.1.1`
  - **Missing direct dependencies**: `certifi` (directly imported in `runner/net.py` and `desktop.py --self-check`), `PySide6` (required for desktop GUI when running from source via `CHAY_WINDOWS.cmd` / `desktop.py`).
- `requirements-app.txt`: adds `PySide6>=6.6,<7`, `pyinstaller>=6.10,<7`, `pillow>=10`.
- **Missing dev/test dependencies**: `playwright` (browser integration tests), `ruff`, `bandit`, `coverage`, `pytest`.

### Architectural Module Layers (Observed at Baseline)
```
desktop.py (PySide6 Desktop Entrypoint)
 ├── app.py (Local ThreadingHTTPServer + AppServer + Handler — 2,039 LOC monolith)
 │    ├── runner/store.py (SQLite studio.sqlite3 + accounts/jobs/settings/media/characters/references/training/video_review)
 │    ├── runner/engine.py (Muse/Flow/Reference orchestration + browser cache)
 │    ├── runner/license.py + runner/license_trust.py + runner/beacon.py
 │    ├── runner/skillcenter/ (center.py, registry.py, security.py, installer.py, workflow.py, outlines.py, script_review.py, learning.py, agents.py, engine_runner.py, manifest.py)
 │    ├── runner/workflows.py + runner/claude_bridge.py + runner/autorun.py + runner/agent_cli.py
 │    ├── runner/voice.py + runner/narration.py + runner/production_sounds.py
 │    ├── runner/veo_batch.py + runner/veo_api.py + runner/reference_veo.py + runner/hana_short/veo.py
 │    ├── runner/gemini_web.py + runner/chatgpt_web.py + runner/claude_web.py (UNUSED) + runner/gemini_api.py + runner/openai_api.py + runner/ai_api.py
 │    ├── runner/proxy_profiles.py + runner/proxy_bridge.py + runner/proxy_store_client.py
 │    ├── runner/support_chat.py + runner/updater.py + runner/net.py
 │    └── runner/reverse_engineer.py -> runner/production_media.py (partial)
 └── hanaqt/app.py (MainWindow + 11 Pages + ApiClient + SupportDialog)

proxy_store_server/ (Standalone HTTP Server behind Caddy)
 ├── __main__.py -> http.py -> service.py -> db.py + auth.py + gateway.py
 └── imports runner.license.verify (cross-package dependency)
```

### Orphaned / Unreferenced / Partially Dead Modules & Artifacts
1. `deploy/gateway/hanamedia-gateway.service` → references `runner.ai_gateway`, which does **not exist**.
2. `app.py`: `self.character_jobs`, `self.claude_web` (`runner/claude_web.py`), whitelist routes `/api/content/web-settings` and `/api/content/web-stop`.
3. `runner/production_media.py`: `run` and `Stopped` are actively imported by `runner/reverse_engineer.py`; `inspect_clip`, `sample_source`, `validate_timeline`, `validate_sound`, `render_timeline` have zero callers.
4. `runner/reverse_engineer.py`: `quick_shots`, `frame_differences`, `motion_plan`, `cut_clip`, `contact_sheets`, `clock`, `scene_frames` are ACTIVE; `verify_source`, `shot_frames`, `quality_check`, `editing_stats`, `shot_row`, `write_workbook` have zero callers.
5. `runner/characters.py`: `image_tasks` table and `queue_image()` are legacy (superseded by `reference_tasks` in `runner/references.py`), plus legacy check for `production_runs` table.
6. `runner/hana_short/`: `veo.py` is ACTIVE (imported by `veo_batch.py` and `reference_veo.py`); `config.py`, `jobs.py`, `flow.py` are standalone/tested in `test_hana_short.py` with no `app.py` integration.
7. `hanaqt/pages/settings.py`: Gemini API and ChatGPT cards are hidden via `_retired(box)` but still constructed and updated on state refreshes.
8. `tests/hana_fake_agent.py`: test helper CLI script; verify callers before disposition.

---

## 3. API Route Map Summary

### Local Desktop Backend (`app.py`, 127.0.0.1:8765+) — 152 route references
- **Core / State / Logs**: `GET /api/state`, `GET /api/logs`, `POST /api/logs/open-folder`, `POST /api/features`, `POST /api/open-folder`, `POST /api/folder`
- **Accounts & Jobs**: `POST /api/accounts{,/delete,/unblock,/check,/check-all,/update}`, `POST /api/login`, `GET /api/job/<id>`, `POST /api/jobs{,/update,/apply-settings,/rerun,/delete,/fetch}`, `POST /api/start`, `POST /api/pause`, `POST /api/retry`
- **Media Library**: `GET /api/media`, `GET/PATCH/DELETE /api/media/item/<id>[/thumbnail|/file|/download]`, `POST /api/media/{upload,delete-batch,open-folder}`, `GET /api/library`, `GET /api/library/image/<id>`, `POST /api/image-upload`, `GET /api/{video,media}/<id>`, `GET /api/{video,veo/file}/<id>/poster`
- **Reference Studio**: `GET /api/references/{projects,project/<id>}`, `POST /api/references/{start,queue-start,stop-all,resume-all,queue-cancel,pause,resume,enabled,estimate,qc-settings,qc,accounts,engine,auto,map-apply,generate,retry,cancel,fetch,scene-image,scene-approve,scene-prompt,master-approve}`
- **Veo Batch**: `GET /api/veo`, `GET /api/veo/file/<id>`, `POST /api/veo/{enqueue,start,settings,login,pause,retry,delete}`
- **Voice & Narration**: `GET /api/voice/{file,ref,export}/<id>`, `POST /api/voice/{upload,status,install,config,warm,restart,delete-profile,create,batch,start-group,presets,save-preset,delete-preset,edit,normalize,retry,cancel,delete,delete-group,delete-old,save,open}`, `POST /api/narration/{status,auto,brief,genre,sample,open-genre,to-voice,mux,reveal}`
- **Claude Bridge & Workflows**: `POST /api/claude/{status,board,settings,folder,send,notice-seen,open-chat,machine,install,login,unqueue,read,characters,mark}`, `POST /api/workflows/{list,save,delete,import,remove-skill,request,report-error,clear-requests,outlines,outline-run,run,stop,status,prompt,sync,open}`
- **Skill Center**: `POST /api/skills/<action>` (52 actions dispatched via `SkillCenter.handle`)
- **Proxy Profiles & Proxy Store Client**: `GET /api/proxies`, `POST /api/proxies/{save,delete,check,apply,system}`, `GET/POST /api/proxy-store/*`
- **License & Updater & Settings & Support**: `GET /api/license`, `POST /api/license/{activate,deactivate,init-signing,accounts,renew,lock,delete,publisher,publish,clients,beacon,beacon-status,check}`, `POST /api/update/{check,install}`, `POST /api/settings/{theme,muse-proxy,gpu}`, `POST /api/video-review/settings`, `POST /api/support/{chat,zalo}`, `POST /api/muse-training/{start,retry,cancel}`, `POST /api/{gemini,chatgpt}-api/{settings,key-page,models,test}`, `POST /api/content/{chatgpt-settings,web-login}`

### Proxy Store Server (`proxy_store_server/http.py`) — 21 routes
- Public: `GET /v1/health`, `GET /v1/catalog`, `POST /v1/auth/license`, `POST /v1/auth/seller`, `POST /v1/payments/webhook`
- Sandbox (when `HANA_STORE_ENV=sandbox` & not live): `GET /sandbox/pay/<ref>`, `POST /sandbox/pay/<ref>/{confirm,fail}`
- Customer (`Bearer` scope `customer`): `GET /v1/me/orders`, `POST /v1/me/orders`, `GET /v1/me/orders/<id>`, `POST /v1/me/orders/<id>/{pay,cancel}`, `GET /v1/me/entitlements`, `POST /v1/me/entitlements/<id>/credentials`
- Seller (`Bearer` scope `seller`): `GET /v1/admin/{report,orders,stock,audit}`, `POST /v1/admin/{products,stock/import,stock/status}`, `POST /v1/admin/orders/<id>/{retry,refund}`

---

## 4. Database Schema Map (SQLite)

| Database File | Module(s) | Tables | Schema Versioning |
|---|---|---|---|
| `data/studio.sqlite3` | `store.py`, `characters.py`, `references.py`, `reference_qc.py`, `media.py`, `license.py`, `muse_training.py`, `production_sounds.py`, `veo_batch.py`, `video_review.py` | `accounts`, `jobs`, `settings`, `image_library`, `batch_options`, `projects`, `scenes`, `characters`, `scene_characters`, `character_assets`, `image_tasks`, `scene_refs`, `reference_tasks`, `reference_runs`, `reference_qc`, `media`, `licenses`, `license_events`, `license_revoked`, `muse_training`, `muse_training_runs`, `production_sounds`, `veo_jobs`, `video_review` (24 tables) | Ad-hoc `PRAGMA table_info` migrations only; **no formal `schema_version` table** |
| `<workflows_home>/skillcenter/registry.sqlite3` | `runner/skillcenter/registry.py` | `skills`, `versions`, `candidates`, `tests`, `audit` (5 tables) | None |
| `<workflows_home>/skillcenter/workflow.sqlite3` | `runner/skillcenter/workflow.py` | `items`, `events` (2 tables) | None |
| `<proxy_store_dir>/store.sqlite3` | `proxy_store_server/db.py` | `meta`, `products`, `stock_items`, `customers`, `orders`, `order_items`, `order_events`, `payments`, `payment_events`, `entitlements`, `audit_events` (11 tables) | `meta.schema_version = 1` |

---

## 5. Baseline Static Analysis & Security Snapshot

- **Ruff (`ruff check . --statistics`)**: 743 diagnostics (including 61 `S110` try-except-pass, 17 `F401` unused imports, 7 `B023` loop-variable closures, 7 `F841` unused variables, 11 `B008` mutable/call defaults, 17 `PLW1510`).
- **Bandit (`bandit -r ...`)**: 184 findings (9 HIGH, 32 MEDIUM). Notable HIGH: `runner/agent_cli.py:167` (`B602` `subprocess` with `shell=True`), plus 8 `B324` MD5/SHA1 calls missing `usedforsecurity=False`.
- **Entrypoints & Packaging**:
  - `CHAY_WINDOWS.cmd` runs `app.py` (which calls `webbrowser.open()` to a removed Web UI returning 404 JSON) instead of `desktop.py`.
  - `CAI_DAT_WINDOWS.cmd` installs `requirements.txt` only (missing `PySide6` and `certifi`).
  - `.github/workflows/windows-app.yml`: tag release step omits `dist/HanaMedia-Setup-*.exe.sha256`; embeds `SUPPORT_GEMINI_API_KEY` into `runner/support_key.py` via XOR obfuscation.
- **Test Baseline**: Running `QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests` (see `REMEDIATION_TRACKER.md` for live updates upon completion).
