"""Official API Engine wrapping authorized Google Veo & Gemini Image REST endpoints (Sections IV & XI).

Uses official `generativelanguage.googleapis.com/v1beta` endpoints via `runner/veo_api.py` and
`runner/reference_veo.py` — zero private internal API scraping, zero cookie extraction, and full key redaction.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .. import reference_veo, veo_api
from ..ai_api import NoRedirect
from .cdp_diagnostics import BrowserDiagnosticsService, redact_diagnostic_text


class OfficialAPIEngine:
    """Official REST API execution engine for providers with public APIs (Google Veo 3.1 / Gemini Image)."""

    engine_id = "official_api"

    def __init__(self, store, diagnostics: BrowserDiagnosticsService | None = None):
        self.store = store
        self.diagnostics = diagnostics

    def _resolve_google_api_key(self, explicit_key: str = "") -> str:
        if explicit_key and explicit_key.strip():
            return explicit_key.strip()
        try:
            cfg = self.store.get_setting("veo_config")
            if isinstance(cfg, str) and cfg.strip():
                parsed = json.loads(cfg)
                if isinstance(parsed, dict) and parsed.get("api_key"):
                    return str(parsed["api_key"]).strip()
        except Exception:  # noqa: BLE001
            pass
        try:
            raw_key = self.store.get_setting("google_api_key")
            if raw_key:
                return str(raw_key).strip()
        except Exception:  # noqa: BLE001
            pass
        return ""

    def health_check(self, api_key: str = "") -> dict[str, Any]:
        key = self._resolve_google_api_key(api_key)
        return {
            "ok": bool(key),
            "engine": self.engine_id,
            "configured": bool(key),
            "endpoint": veo_api.BASE,
            "reason": "" if key else "Chưa cấu hình Google API Key.",
        }

    def discover_live_models(self, api_key: str = "") -> dict[str, Any]:
        """Query official `/v1beta/models` when an API key is configured, plus verified Veo / Nano Banana registry."""
        key = self._resolve_google_api_key(api_key)
        verified_video = [
            {
                "id": label,
                "api_model": api_id,
                "media_type": "video",
                "aspect_ratios": ["16:9", "9:16"],
                "durations": [5, 8],
                "resolutions": ["720p", "1080p"],
                "max_outputs": 1,
                "reference_images_supported": False,
                "source": "verified_catalog",
            }
            for label, api_id in veo_api.MODELS.items()
        ]
        verified_image = [
            {
                "id": slug,
                "label": label,
                "api_model": api_id,
                "media_type": "image",
                "aspect_ratios": list(reference_veo.API_ASPECTS),
                "durations": [],
                "resolutions": ["1K", "2K"],
                "max_outputs": 1,
                "reference_images_supported": True,
                "source": "verified_catalog",
            }
            for slug, (label, api_id) in reference_veo.IMAGE_MODELS.items()
        ]
        if not key:
            return {
                "ok": True,
                "live_queried": False,
                "models": verified_video + verified_image,
            }

        req = urllib.request.Request(
            veo_api.BASE + "models?pageSize=100",
            headers={"x-goog-api-key": key},
            method="GET",
        )
        remote_ids: set[str] = set()
        try:
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as resp:
                payload = json.loads(resp.read(4_000_000) or b"{}")
                for m in payload.get("models") or []:
                    name = str(m.get("name") or "")
                    if name.startswith("models/"):
                        remote_ids.add(name.split("/", 1)[1])
        except (urllib.error.URLError, ValueError, TimeoutError):
            remote_ids = set()

        combined = []
        for item in verified_video + verified_image:
            entry = dict(item)
            if remote_ids:
                entry["available_on_key"] = entry["api_model"] in remote_ids
                entry["source"] = "live_api_verified"
            combined.append(entry)
        return {
            "ok": True,
            "live_queried": bool(remote_ids),
            "models": combined,
        }

    def start_video(self, *, prompt: str, model: str, aspect: str = "16:9", api_key: str = "") -> dict[str, Any]:
        key = self._resolve_google_api_key(api_key)
        if not key:
            return {"ok": False, "error_code": "AUTH_REQUIRED", "error": "Chưa cấu hình Google API Key."}
        if model not in veo_api.MODELS:
            return {
                "ok": False,
                "error_code": "MODEL_UNAVAILABLE",
                "error": f"Model '{model}' không có trên Google Veo API. Không tự động đổi sang model khác.",
            }
        try:
            op_name = veo_api.start(key, model, aspect, prompt)
            return {"ok": True, "operation_name": op_name, "model": model}
        except ValueError as exc:
            return {"ok": False, "error": redact_diagnostic_text(str(exc))}

    def poll_video(self, operation_name: str, *, api_key: str = "") -> dict[str, Any]:
        key = self._resolve_google_api_key(api_key)
        if not key:
            return {"ok": False, "error_code": "AUTH_REQUIRED", "error": "Chưa cấu hình Google API Key."}
        try:
            raw = veo_api.poll(key, operation_name)
            done = bool(raw.get("done"))
            err_obj = raw.get("error")
            if err_obj:
                return {"ok": False, "done": True, "error": redact_diagnostic_text(err_obj.get("message") or str(err_obj))}
            return {"ok": True, "done": done, "result": raw}
        except ValueError as exc:
            return {"ok": False, "done": False, "error": redact_diagnostic_text(str(exc))}

    def download_video(self, operation_result: dict[str, Any], output_path: str | Path, *, api_key: str = "") -> dict[str, Any]:
        key = self._resolve_google_api_key(api_key)
        if not key:
            return {"ok": False, "error_code": "AUTH_REQUIRED", "error": "Chưa cấu hình Google API Key."}
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            veo_api.download(key, operation_result, out)
            return {"ok": True, "path": str(out), "size_bytes": out.stat().st_size}
        except ValueError as exc:
            return {"ok": False, "error": redact_diagnostic_text(str(exc))}

    def generate_image(
        self,
        *,
        prompt: str,
        output_path: str | Path,
        model: str = "nano-banana",
        aspect: str = "16:9",
        references: list[str | Path] | None = None,
        api_key: str = "",
    ) -> dict[str, Any]:
        key = self._resolve_google_api_key(api_key)
        if not key:
            return {"ok": False, "error_code": "AUTH_REQUIRED", "error": "Chưa cấu hình Google API Key."}
        if model not in reference_veo.IMAGE_MODELS:
            return {
                "ok": False,
                "error_code": "MODEL_UNAVAILABLE",
                "error": f"Model ảnh '{model}' không hỗ trợ trên Google API. Không tự động đổi model.",
            }
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_suffix(out.suffix + ".part")
        try:
            img_bytes = reference_veo.generate_api(
                key,
                prompt,
                input_files=[Path(p) for p in (references or [])],
                aspect=aspect,
                model=model,
            )
            part.write_bytes(img_bytes)
            part.replace(out)
            return {"ok": True, "path": str(out), "size_bytes": out.stat().st_size}
        except reference_veo.Unknown as exc:
            part.unlink(missing_ok=True)
            return {"ok": False, "submission_unknown": True, "error": redact_diagnostic_text(str(exc))}
        except Exception as exc:  # noqa: BLE001
            part.unlink(missing_ok=True)
            return {"ok": False, "error": redact_diagnostic_text(str(exc))}
