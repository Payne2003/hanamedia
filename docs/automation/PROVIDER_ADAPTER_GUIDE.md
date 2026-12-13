# PROVIDER ADAPTER GUIDE — HYBRID AUTOMATION ENGINE V2.0

## 1. `GenerationProvider` Contract

Every AI media provider in HanaMedia implements `GenerationProvider` (`runner/automation/interfaces.py`):

- `provider_id`, `provider_name`, `official_url`
- `supported_engines`: tuple of permitted engines (`"selenium"`, `"playwright"`, `"official_api"`, `"extension"`)
- `default_engine`, `max_concurrency`
- Lifecycle methods:
  - `health_check(engine)`
  - `check_authentication(engine)` -> returns `AUTH_REQUIRED`, `CAPTCHA_REQUIRED`, or `QUOTA_EXCEEDED` without attempting bypasses
  - `discover_models(engine)`
  - `get_capabilities(model)`
  - `select_model(model, engine)`
  - `configure_generation(settings, engine)`
  - `upload_references(references, engine)`
  - `submit_prompt(prompt, engine)`
  - `start_generation(job, engine)`
  - `get_generation_status(job, engine)`
  - `discover_outputs(job, engine)`
  - `download_outputs(job, output_path, engine)`

## 2. Built-in Provider Adapters (`runner/automation/providers.py`)

| Provider ID | Adapter Class | Supported Engines | Model Selection Policy |
|---|---|---|---|
| `muse` | `MuseProviderAdapter` | `selenium`, `playwright`, `extension` | Honestly returns `status="unsupported"` (`model_selector_supported=False`); rejects fake model names. |
| `google_flow` | `GoogleFlowProviderAdapter` | `selenium`, `playwright`, `extension` | Live DOM discovery + postcondition verification + immediate dependent-setting re-read after model switch. |
| `google_veo_api` | `GoogleVeoAPIProviderAdapter` | `official_api` | Queries `/v1beta/models` + verified Veo 3.1 / Gemini Nano Banana catalog; enforces `MODEL_UNAVAILABLE`. |

## 3. Adding a New Provider Adapter

1. Subclass `GenerationProvider` in `runner/automation/providers.py` (or a dedicated module).
2. Seed semantic Level-1/Level-2/Level-3 locators in `DEFAULT_SELECTOR_CATALOG` (`runner/automation/selectors.py`).
3. Use `unsupported_capability(capability, self.provider_id)` for any feature the provider does not genuinely support (never mock or return fake success).
4. Register the adapter on `ProviderRegistry`.
