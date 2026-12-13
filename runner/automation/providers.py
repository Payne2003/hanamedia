"""Provider Adapters & Provider Registry (Section XI).

Implements unified `GenerationProvider` adapters for:
1. `MuseProviderAdapter` (`muse` — browser automation via Selenium or Playwright; honestly reports `select_model` as `unsupported`).
2. `GoogleFlowProviderAdapter` (`google_flow` — browser automation via Selenium or Playwright with live DOM model selection & postcondition verification).
3. `GoogleVeoAPIProviderAdapter` (`google_veo_api` — Official REST API via `OfficialAPIEngine`).

Security & Compliance:
- NEVER bypasses authentication, CAPTCHA, rate limits, or quota gates; returns structured error codes
  (`AUTH_REQUIRED`, `CAPTCHA_REQUIRED`, `QUOTA_EXCEEDED`, `MODEL_UNAVAILABLE`) so the State Machine pauses safely.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .interfaces import (
    BrowserAutomationEngine,
    GenerationProvider,
    LocatorSpec,
    unsupported_capability,
)
from .model_discovery import MUSE_CAPABILITY, DynamicModelDiscovery
from .official_api_engine import OfficialAPIEngine
from .selectors import SmartElementDiscovery

JS_PAGE_GATES = r"""
const text = ((document.body && document.body.innerText) || '').slice(0, 3500);
const host = (location.hostname || '').toLowerCase();
const url = (location.href || '').toLowerCase();
const hasCaptcha = Boolean(
  document.querySelector('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],iframe[src*="turnstile"],.g-recaptcha,.cf-turnstile')
) || /\b(verify you are human|xác minh bạn là con người|captcha)\b/i.test(text);
const needsAuth = /accounts\.google\.|login|signin|auth/.test(host + ' ' + url) ||
  /\b(sign in to continue|đăng nhập để tiếp tục|nhập mã để đăng nhập)\b/i.test(text);
const quotaExceeded = /\b(out of credits|hết tín dụng|quota exceeded|đã hết hạn mức|daily limit reached)\b/i.test(text);
return {captcha: hasCaptcha, auth_required: needsAuth, quota_exceeded: quotaExceeded, host, url};
"""


class MuseProviderAdapter(GenerationProvider):
    """Muse (`https://www.muse.ai`) browser provider adapter."""

    provider_id = "muse"
    provider_name = "Muse AI"
    official_url = "https://www.muse.ai"
    supported_engines = ("playwright", "selenium", "extension")
    default_engine = "playwright"
    max_concurrency = 3

    def __init__(self, discovery: SmartElementDiscovery, model_discovery: DynamicModelDiscovery):
        self.discovery = discovery
        self.model_discovery = model_discovery

    def health_check(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": True, "provider": self.provider_id, "mode": "standby", "supported_engines": list(self.supported_engines)}
        hc = engine.health_check()
        return {"ok": bool(hc.get("ok")), "provider": self.provider_id, "engine_health": hc}

    def check_authentication(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error_code": "ENGINE_REQUIRED", "error": "Cần phiên trình duyệt để kiểm tra đăng nhập Muse."}
        gates = engine.evaluate_js(JS_PAGE_GATES) or {}
        if gates.get("captcha"):
            return {"ok": False, "error_code": "CAPTCHA_REQUIRED", "error": "Muse yêu cầu người dùng xác minh CAPTCHA trực tiếp trên trình duyệt."}
        if gates.get("auth_required"):
            return {"ok": False, "error_code": "AUTH_REQUIRED", "error": "Tài khoản Muse chưa đăng nhập hoặc phiên đã hết hạn."}
        if gates.get("quota_exceeded"):
            return {"ok": False, "error_code": "QUOTA_EXCEEDED", "error": "Tài khoản Muse đã hết hạn mức."}
        return {"ok": True, "authenticated": True, "host": gates.get("host", "")}

    def discover_models(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return self.model_discovery.discover(self.provider_id, engine=engine)

    def get_capabilities(self, model: str = "") -> dict[str, Any]:
        return dict(MUSE_CAPABILITY)

    def select_model(self, model: str, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        # Muse does not expose a model selector in its web composer -> honestly return status="unsupported"
        if not model or model in ("default", "muse-default", "auto"):
            return unsupported_capability("select_model", self.provider_id, "Muse tự chọn model nội bộ; không có menu đổi model.")
        return {
            **unsupported_capability("select_model", self.provider_id, f"Muse không hỗ trợ chọn model '{model}'."),
            "error_code": "MODEL_SELECTOR_UNSUPPORTED",
        }

    def configure_generation(self, settings: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        caps = self.get_capabilities()
        aspect = str(settings.get("aspect_ratio") or "16:9")
        if aspect and aspect not in caps["aspect_ratios"]:
            return {"ok": False, "error": f"Tỷ lệ khung '{aspect}' không hợp lệ cho Muse."}
        return {"ok": True, "applied": {"aspect_ratio": aspect, "duration": settings.get("duration", 5)}}

    def upload_references(self, references: list[str | Path], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if not references:
            return {"ok": True, "uploaded": 0}
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine để tải ảnh tham chiếu."}
        found = self.discovery.locate(engine, self.provider_id, "attach_file_input", per_locator_timeout_ms=3000)
        if not found.get("ok"):
            return found
        up = engine.upload_files(found["locator"], references)
        return {"ok": bool(up.get("ok")), "uploaded": len(references) if up.get("ok") else 0, **up}

    def submit_prompt(self, prompt: str, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        text = str(prompt or "").strip()
        if not text:
            return {"ok": False, "error": "Prompt không được để trống."}
        return self.discovery.act_and_heal(
            engine,
            self.provider_id,
            "prompt_composer",
            action_fn=lambda loc: engine.fill(loc, text, clear=True),
            verify_postcondition=lambda: len(engine.read_text(LocatorSpec(type="css", value="textarea, [role='textbox']")) or "") > 0,
            semantic_hint="Nhắn tin",
            expected_role="textbox",
        )

    def start_generation(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        auth = self.check_authentication(engine)
        if not auth.get("ok"):
            return auth
        refs = job.get("references") or []
        if refs:
            up_res = self.upload_references(refs, engine=engine)
            if not up_res.get("ok"):
                return up_res
        fill_res = self.submit_prompt(str(job.get("prompt") or ""), engine=engine)
        if not fill_res.get("ok"):
            return fill_res
        submit_loc = job.get("submit_locator") or LocatorSpec(type="css", value="button[type='submit'], [data-testid='send-button'], button[aria-label*='Send'], button[aria-label*='Gửi']")
        click_res = engine.click(submit_loc, timeout_ms=5000)
        if not click_res.get("ok"):
            return {"ok": False, "unsent": True, "error": click_res.get("error") or "Không bấm được nút gửi trên Muse."}
        return {"ok": True, "submitted": True}

    def get_generation_status(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        gates = engine.evaluate_js(JS_PAGE_GATES) or {}
        if gates.get("quota_exceeded"):
            return {"ok": False, "status": "failed", "error_code": "QUOTA_EXCEEDED", "error": "Muse báo hết hạn mức."}
        state = engine.evaluate_js(
            """
            const videos = [...document.querySelectorAll('video[src], a[download][href*=".mp4"], [data-output-ready="true"]')];
            const busy = Boolean(document.querySelector('[aria-busy="true"], [data-generating="true"], button[aria-label="Stop"], button[aria-label="Dừng"]'));
            return {ready_count: videos.length, busy};
            """
        ) or {}
        if state.get("ready_count", 0) > int(job.get("baseline_outputs") or 0) and not state.get("busy"):
            return {"ok": True, "status": "output_ready", "indeterminate": False}
        return {"ok": True, "status": "generating", "indeterminate": True}

    def discover_outputs(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        items = engine.evaluate_js(
            """
            const out = [];
            for (const v of document.querySelectorAll('video[src], source[src]')) {
              if (v.src) out.push({type: 'video', url: v.src});
            }
            for (const a of document.querySelectorAll('a[download][href]')) {
              out.push({type: 'download_link', url: a.href});
            }
            return out;
            """
        ) or []
        return {"ok": True, "outputs": items}

    def download_outputs(self, job: dict[str, Any], output_path: str | Path, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        dl_loc = job.get("download_locator") or LocatorSpec(type="css", value="a[download], button[aria-label*='Download'], button[aria-label*='Tải xuống']")
        return engine.download(dl_loc, output_path, timeout_ms=int(job.get("download_timeout_ms") or 120_000))


class GoogleFlowProviderAdapter(GenerationProvider):
    """Google Flow (`https://flow.google.com`) browser provider adapter."""

    provider_id = "google_flow"
    provider_name = "Google Flow (Veo / Imagen)"
    official_url = "https://flow.google.com"
    supported_engines = ("playwright", "selenium", "extension")
    default_engine = "playwright"
    max_concurrency = 2

    def __init__(self, discovery: SmartElementDiscovery, model_discovery: DynamicModelDiscovery):
        self.discovery = discovery
        self.model_discovery = model_discovery

    def health_check(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": True, "provider": self.provider_id, "mode": "standby", "supported_engines": list(self.supported_engines)}
        hc = engine.health_check()
        return {"ok": bool(hc.get("ok")), "provider": self.provider_id, "engine_health": hc}

    def check_authentication(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error_code": "ENGINE_REQUIRED", "error": "Cần phiên trình duyệt để kiểm tra Google Flow."}
        gates = engine.evaluate_js(JS_PAGE_GATES) or {}
        if gates.get("captcha"):
            return {"ok": False, "error_code": "CAPTCHA_REQUIRED", "error": "Google Flow yêu cầu xác minh CAPTCHA trên trình duyệt."}
        if gates.get("auth_required"):
            return {"ok": False, "error_code": "AUTH_REQUIRED", "error": "Chưa đăng nhập Google Flow."}
        if gates.get("quota_exceeded"):
            return {"ok": False, "error_code": "QUOTA_EXCEEDED", "error": "Google Flow báo hết tín dụng AI."}
        return {"ok": True, "authenticated": True, "host": gates.get("host", "")}

    def discover_models(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return self.model_discovery.discover(self.provider_id, engine=engine)

    def get_capabilities(self, model: str = "") -> dict[str, Any]:
        res = self.model_discovery.validate_requested_model(self.provider_id, model)
        if res.get("ok"):
            return res["capabilities"]
        return {"ok": False, **res}

    def select_model(self, model: str, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        check = self.model_discovery.validate_requested_model(self.provider_id, model, engine=engine)
        if not check.get("ok"):
            return check
        target_model = check["model"]

        def _do_select(loc: LocatorSpec) -> dict[str, Any]:
            return engine.select_option(loc, target_model)

        def _verify_selected() -> bool:
            refreshed = self.model_discovery.discover(self.provider_id, engine=engine)
            active = str(refreshed.get("active_model") or "").strip().lower()
            if active and target_model.lower() in active:
                return True
            return any(
                m.get("selected") and target_model.lower() in (str(m.get("id", "")).lower(), str(m.get("label", "")).lower())
                for m in (refreshed.get("models") or [])
            )

        res = self.discovery.act_and_heal(
            engine,
            self.provider_id,
            "model_selector_button",
            action_fn=_do_select,
            verify_postcondition=_verify_selected,
            semantic_hint="model",
        )
        if not res.get("ok"):
            return {"ok": False, "error_code": "MODEL_UNAVAILABLE", "error": res.get("reason") or f"Không chọn được model '{target_model}'."}
        # Re-read dependent settings right after model switch (Section X mandatory rule!)
        updated_caps = self.model_discovery.discover(self.provider_id, engine=engine)
        return {"ok": True, "selected_model": target_model, "updated_capabilities": updated_caps}

    def configure_generation(self, settings: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        model = str(settings.get("model") or "")
        caps = self.get_capabilities(model)
        if caps.get("ok") is False:
            return caps
        aspect = str(settings.get("aspect_ratio") or "16:9")
        allowed_aspects = caps.get("aspect_ratios") or []
        if allowed_aspects and aspect not in allowed_aspects:
            return {"ok": False, "error": f"Model '{model or 'hiện tại'}' không hỗ trợ tỷ lệ '{aspect}' (chỉ hỗ trợ {allowed_aspects})."}
        duration = settings.get("duration")
        allowed_durations = caps.get("durations") or []
        if duration and allowed_durations and int(duration) not in allowed_durations:
            return {"ok": False, "error": f"Model '{model or 'hiện tại'}' không hỗ trợ thời lượng {duration}s."}
        return {"ok": True, "applied": settings}

    def upload_references(self, references: list[str | Path], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if not references:
            return {"ok": True, "uploaded": 0}
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        up = engine.upload_files(LocatorSpec(type="css", value="input[type='file']"), references)
        return {"ok": bool(up.get("ok")), "uploaded": len(references) if up.get("ok") else 0, **up}

    def submit_prompt(self, prompt: str, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        text = str(prompt or "").strip()
        if not text:
            return {"ok": False, "error": "Prompt không được để trống."}
        return self.discovery.act_and_heal(
            engine,
            self.provider_id,
            "prompt_box",
            action_fn=lambda loc: engine.fill(loc, text, clear=True),
            verify_postcondition=lambda: len(text[:12]) > 0 and text[:12].lower() in (engine.read_text() or "").lower(),
            semantic_hint="Bạn muốn tạo những gì",
            expected_role="textbox",
        )

    def start_generation(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        auth = self.check_authentication(engine)
        if not auth.get("ok"):
            return auth
        req_model = str(job.get("model") or "").strip()
        if req_model and req_model != "auto":
            sel = self.select_model(req_model, engine=engine)
            if not sel.get("ok"):
                return sel
        cfg_res = self.configure_generation(job.get("settings") or {}, engine=engine)
        if not cfg_res.get("ok"):
            return cfg_res
        refs = job.get("references") or []
        if refs:
            up_res = self.upload_references(refs, engine=engine)
            if not up_res.get("ok"):
                return up_res
        prompt_res = self.submit_prompt(str(job.get("prompt") or ""), engine=engine)
        if not prompt_res.get("ok"):
            return prompt_res
        gen_found = self.discovery.locate(engine, self.provider_id, "generate_button", per_locator_timeout_ms=3500)
        if not gen_found.get("ok"):
            return {**gen_found, "unsent": True}
        click_res = engine.click(gen_found["locator"], timeout_ms=5000)
        if not click_res.get("ok"):
            return {"ok": False, "unsent": True, "error": click_res.get("error") or "Không bấm được nút Tạo trên Google Flow."}
        return {"ok": True, "submitted": True}

    def get_generation_status(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        gates = engine.evaluate_js(JS_PAGE_GATES) or {}
        if gates.get("quota_exceeded"):
            return {"ok": False, "status": "failed", "error_code": "QUOTA_EXCEEDED", "error": "Google Flow hết tín dụng."}
        info = engine.evaluate_js(
            """
            const outputs = document.querySelectorAll('video[src], img[data-generated="true"], a[download]').length;
            const generating = Boolean(document.querySelector('[role="progressbar"], [aria-busy="true"], [data-generating="true"]'));
            return {outputs, generating};
            """
        ) or {}
        if info.get("outputs", 0) > int(job.get("baseline_outputs") or 0) and not info.get("generating"):
            return {"ok": True, "status": "output_ready", "indeterminate": False}
        return {"ok": True, "status": "generating", "indeterminate": True}

    def discover_outputs(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        items = engine.evaluate_js(
            """
            const out = [];
            for (const v of document.querySelectorAll('video[src]')) out.push({type: 'video', url: v.src});
            for (const i of document.querySelectorAll('img[data-generated="true"], main img[src^="blob:"], main img[src^="https:"]')) {
              out.push({type: 'image', url: i.src});
            }
            return out;
            """
        ) or []
        return {"ok": True, "outputs": items}

    def download_outputs(self, job: dict[str, Any], output_path: str | Path, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if engine is None:
            return {"ok": False, "error": "Thiếu BrowserAutomationEngine."}
        dl_loc = job.get("download_locator") or LocatorSpec(type="css", value="a[download], button[aria-label*='Tải xuống'], button[aria-label*='Download']")
        return engine.download(dl_loc, output_path, timeout_ms=int(job.get("download_timeout_ms") or 120_000))


class GoogleVeoAPIProviderAdapter(GenerationProvider):
    """Google Official Veo 3.1 & Gemini Nano Banana REST API provider adapter."""

    provider_id = "google_veo_api"
    provider_name = "Google Official API (Veo 3.1 / Imagen)"
    official_url = "https://generativelanguage.googleapis.com"
    supported_engines = ("official_api",)
    default_engine = "official_api"
    max_concurrency = 4

    def __init__(self, api_engine: OfficialAPIEngine, model_discovery: DynamicModelDiscovery):
        self.api_engine = api_engine
        self.model_discovery = model_discovery

    def health_check(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return self.api_engine.health_check()

    def check_authentication(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        hc = self.api_engine.health_check()
        if not hc.get("configured"):
            return {"ok": False, "error_code": "AUTH_REQUIRED", "error": hc.get("reason") or "Thiếu Google API Key."}
        return {"ok": True, "authenticated": True}

    def discover_models(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return self.model_discovery.discover(self.provider_id)

    def get_capabilities(self, model: str = "") -> dict[str, Any]:
        res = self.model_discovery.validate_requested_model(self.provider_id, model)
        return res.get("capabilities") if res.get("ok") else res

    def select_model(self, model: str, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return self.model_discovery.validate_requested_model(self.provider_id, model)

    def start_generation(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        media_type = str(job.get("media_type") or "video").lower()
        model = str(job.get("model") or ("nano-banana" if media_type == "image" else "Veo 3.1 - Fast"))
        settings = job.get("settings") or {}
        aspect = str(settings.get("aspect_ratio") or "16:9")
        if media_type == "image":
            out_path = job.get("output_path")
            if not out_path:
                return {"ok": False, "error": "Thiếu output_path cho tác vụ tạo ảnh API."}
            return self.api_engine.generate_image(
                prompt=str(job.get("prompt") or ""),
                output_path=out_path,
                model=model,
                aspect=aspect,
                references=job.get("references") or [],
            )
        return self.api_engine.start_video(prompt=str(job.get("prompt") or ""), model=model, aspect=aspect)

    def get_generation_status(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        op_name = str(job.get("operation_name") or "")
        if not op_name:
            return {"ok": True, "status": "output_ready"} if job.get("path") else {"ok": False, "error": "Thiếu operation_name."}
        polled = self.api_engine.poll_video(op_name)
        if not polled.get("ok"):
            return {"ok": False, "status": "failed", "error": polled.get("error")}
        if polled.get("done"):
            return {"ok": True, "status": "output_ready", "operation_result": polled.get("result"), "indeterminate": False}
        return {"ok": True, "status": "generating", "indeterminate": True}

    def download_outputs(self, job: dict[str, Any], output_path: str | Path, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        if job.get("path") and Path(job["path"]).is_file():
            return {"ok": True, "path": str(job["path"]), "size_bytes": Path(job["path"]).stat().st_size}
        op_result = job.get("operation_result") or {}
        return self.api_engine.download_video(op_result, output_path)


class ProviderRegistry:
    """Central registry of all `GenerationProvider` adapters."""

    def __init__(self, store, discovery: SmartElementDiscovery, model_discovery: DynamicModelDiscovery, api_engine: OfficialAPIEngine):
        self._providers: dict[str, GenerationProvider] = {}
        self.register(MuseProviderAdapter(discovery, model_discovery))
        self.register(GoogleFlowProviderAdapter(discovery, model_discovery))
        self.register(GoogleVeoAPIProviderAdapter(api_engine, model_discovery))

    def register(self, provider: GenerationProvider) -> None:
        self._providers[provider.provider_id] = provider

    def get(self, provider_id: str) -> GenerationProvider:
        key = str(provider_id or "").strip().lower()
        aliases = {"flow": "google_flow", "veo_api": "google_veo_api", "google_api": "google_veo_api"}
        key = aliases.get(key, key)
        if key not in self._providers:
            raise KeyError(f"Provider không tồn tại: {provider_id}")
        return self._providers[key]

    def list_all(self) -> list[dict[str, Any]]:
        return [p.configuration() for p in self._providers.values()]
