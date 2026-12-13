# DYNAMIC MODEL DISCOVERY GUIDE

## 1. Design Principles (`runner/automation/model_discovery.py`)

AI providers frequently roll out or retire models by account tier and region. `DynamicModelDiscovery` enforces five rules:

1. **Live Inspection First**:
   - On `google_flow`, `JS_INSPECT_DOM_MODELS` inspects live `<select>`, `[role="option"]`, `[role="menuitemradio"]`, and `[data-model-id]` elements, along with visible aspect-ratio chips, duration chips, resolution options, and any displayed credit badge (`10 credits`, `50 credits`), without clicking Generate.
   - On `google_veo_api`, `OfficialAPIEngine.discover_live_models()` queries `GET https://generativelanguage.googleapis.com/v1beta/models` and marks each model's `available_on_key` status.
2. **Honest Provider Reporting (Zero Fake Selectors)**:
   - On `muse`, `discover("muse")` returns `model_selector_supported: False`. The PySide6 UI disables the model dropdown and displays an honest auto-model notice, and the backend rejects fake model IDs with `MODEL_SELECTOR_UNSUPPORTED`.
3. **Dependent Capability Refresh After Model Switch**:
   - In `GoogleFlowProviderAdapter.select_model()`, immediately after selecting a model and verifying the active model postcondition, `discover()` runs again to refresh dependent aspect ratios, durations, and resolutions before `configure_generation()` validates settings.
4. **No Silent Substitution (`MODEL_UNAVAILABLE`)**:
   - If a requested model is missing, disabled on the account, or unauthorized on the API key, `validate_requested_model()` returns `{"ok": False, "error_code": "MODEL_UNAVAILABLE"}` and transitions the job to `MODEL_UNAVAILABLE`. It **never** silently substitutes a different or higher-credit model.
5. **SQLite Capability Cache**:
   - Verified model lists are cached per `(provider, account_id)` in `automation_provider_capabilities` for instant UI startup while offline.
