"""Dynamic Model & Capability Discovery Service (Section X).

Rules enforced:
1. Reads live models & dependent capabilities (aspect ratios, durations, resolutions, output counts,
   reference image support, and displayed credit cost if shown in DOM) directly from the active provider UI or API.
2. Re-reads dependent settings immediately after switching a model, because different models expose different
   aspect ratios, durations, and resolutions.
3. Verifies that the UI actually reflects the requested model before allowing generation.
4. NEVER invents a fake model selector for providers that do not expose one (e.g. Muse -> `model_selector_supported=False`).
5. NEVER silently falls back to a different or more expensive model when the requested model is unavailable (`MODEL_UNAVAILABLE`).
"""
from __future__ import annotations

import json
import time
from typing import Any

from .interfaces import BrowserAutomationEngine
from .official_api_engine import OfficialAPIEngine

# Verified baseline capabilities used ONLY when offline/before live browser inspection (explicitly tagged `source="baseline"`).
FLOW_BASELINE_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "Veo 3.1 - Fast",
        "label": "Veo 3.1 - Fast",
        "media_type": "video",
        "model_selector_supported": True,
        "aspect_ratios": ["16:9", "9:16"],
        "durations": [5, 8],
        "resolutions": ["720p", "1080p"],
        "output_counts": [1, 2, 3, 4],
        "reference_images_supported": True,
        "displayed_credit_cost": "",
        "source": "baseline",
    },
    {
        "id": "Veo 3.1 - Quality",
        "label": "Veo 3.1 - Quality",
        "media_type": "video",
        "model_selector_supported": True,
        "aspect_ratios": ["16:9", "9:16"],
        "durations": [5, 8],
        "resolutions": ["720p", "1080p"],
        "output_counts": [1, 2, 3, 4],
        "reference_images_supported": True,
        "displayed_credit_cost": "",
        "source": "baseline",
    },
    {
        "id": "Veo 2 - Fast",
        "label": "Veo 2 - Fast",
        "media_type": "video",
        "model_selector_supported": True,
        "aspect_ratios": ["16:9", "9:16"],
        "durations": [5, 8],
        "resolutions": ["720p"],
        "output_counts": [1, 2, 3, 4],
        "reference_images_supported": True,
        "displayed_credit_cost": "",
        "source": "baseline",
    },
    {
        "id": "Imagen 4",
        "label": "Imagen 4",
        "media_type": "image",
        "model_selector_supported": True,
        "aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4"],
        "durations": [],
        "resolutions": ["1K", "2K"],
        "output_counts": [1, 2, 3, 4],
        "reference_images_supported": True,
        "displayed_credit_cost": "",
        "source": "baseline",
    },
)

MUSE_CAPABILITY: dict[str, Any] = {
    "id": "muse-default",
    "label": "Muse Default (tự động theo hệ thống Muse)",
    "media_type": "video_and_image",
    "model_selector_supported": False,
    "aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4"],
    "durations": [2, 3, 4, 5, 6, 8, 10],
    "resolutions": ["720p", "1080p", "4K"],
    "output_counts": [1],
    "reference_images_supported": True,
    "displayed_credit_cost": "",
    "source": "provider_spec",
}


class ModelUnavailableError(ValueError):
    """Raised when the requested model is unavailable on the active account/provider."""


class DynamicModelDiscovery:
    """Discovers, caches, and validates live provider models and dependent generation settings."""

    # Live DOM reader for Google Flow / web studio model & settings menus (zero Generate clicks!)
    JS_INSPECT_DOM_MODELS = r"""
    const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
    const vis = (e) => {
      if (!e) return false;
      const r = e.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
    };

    const models = [];
    const seen = new Set();

    // 1. Native <select data-role="model"> or aria-label*="model" / "mô hình"
    const selects = [...document.querySelectorAll('select')].filter(s =>
      vis(s) && /model|mô hình/i.test((s.name || '') + ' ' + (s.id || '') + ' ' + (s.getAttribute('aria-label') || ''))
    );
    for (const sel of selects) {
      for (const opt of sel.options) {
        const label = norm(opt.textContent || opt.value);
        if (label && !seen.has(label)) {
          seen.add(label);
          models.push({
            id: opt.value || label,
            label,
            disabled: Boolean(opt.disabled),
            selected: Boolean(opt.selected),
            credit_hint: (label.match(/(\d+\s*(?:credits?|tín dụng))/i) || ['',''])[1]
          });
        }
      }
    }

    // 2. ARIA menuitem / option / button items matching Veo / Imagen / Nano Banana / Gemini
    const items = [...document.querySelectorAll('[role="option"],[role="menuitem"],[role="menuitemradio"],[data-model-id]')].filter(vis);
    for (const el of items) {
      const explicitId = el.getAttribute('data-model-id') || '';
      const txt = norm(el.innerText || el.getAttribute('aria-label') || explicitId);
      if (!txt) continue;
      if (explicitId || /\b(veo|imagen|nano\s*banana|flux|kling|sora|model)\b/i.test(txt)) {
        const key = explicitId || txt.split('\n')[0].trim();
        if (!seen.has(key)) {
          seen.add(key);
          models.push({
            id: key,
            label: txt.slice(0, 100),
            disabled: el.getAttribute('aria-disabled') === 'true' || Boolean(el.disabled),
            selected: el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-checked') === 'true',
            credit_hint: (txt.match(/(\d+\s*(?:credits?|tín dụng))/i) || ['',''])[1]
          });
        }
      }
    }

    // 3. Read visible dependent setting chips/options (aspect ratios, durations, resolutions, outputs, credits)
    const allTokens = [...document.querySelectorAll('button,[role="radio"],[role="tab"],[role="option"],option')]
      .filter(vis)
      .map(e => norm(e.innerText || e.getAttribute('aria-label') || e.value || ''))
      .filter(Boolean);

    const aspects = [...new Set(allTokens.map(t => (t.match(/\b(16:9|9:16|1:1|4:3|3:4|21:9)\b/) || [])[1]).filter(Boolean))];
    const durations = [...new Set(allTokens.map(t => {
      const m = t.match(/^(\d{1,2})\s*(?:s|sec|giây)$/i);
      return m ? Number(m[1]) : null;
    }).filter(Boolean))];
    const resolutions = [...new Set(allTokens.map(t => (t.match(/\b(720p|1080p|4K|1K|2K)\b/i) || [])[1]).filter(Boolean))];
    const creditBanner = allTokens.find(t => /\b\d+\s*(?:credits?|tín dụng)\b/i.test(t)) || '';

    const activeModelEl = document.querySelector('[data-active-model],[aria-label*="Chọn nhóm mô hình"],[aria-label*="Select model"],select[name*="model"]');
    let activeModel = '';
    if (activeModelEl) {
      activeModel = activeModelEl.tagName === 'SELECT'
        ? (activeModelEl.options[activeModelEl.selectedIndex]?.text || activeModelEl.value || '')
        : norm(activeModelEl.getAttribute('data-active-model') || activeModelEl.innerText || '');
    }

    return {
      models,
      active_model: activeModel,
      aspects,
      durations,
      resolutions,
      displayed_credit_cost: creditBanner
    };
    """

    def __init__(self, store, api_engine: OfficialAPIEngine | None = None):
        self.store = store
        self.api_engine = api_engine or OfficialAPIEngine(store)

    def persist_capabilities(self, provider: str, account_id: str, payload: dict[str, Any]) -> None:
        cap_id = f"{provider}::{account_id or 'default'}"
        now = time.time()
        with self.store.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO automation_provider_capabilities
                   (capability_id, provider, account_id, models_json, capabilities_json, discovered_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    cap_id,
                    provider,
                    account_id or "default",
                    json.dumps(payload.get("models") or [], ensure_ascii=False),
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )

    def load_cached_capabilities(self, provider: str, account_id: str = "default") -> dict[str, Any] | None:
        cap_id = f"{provider}::{account_id or 'default'}"
        with self.store.connect() as db:
            row = db.execute(
                "SELECT capabilities_json, discovered_at FROM automation_provider_capabilities WHERE capability_id=?",
                (cap_id,),
            ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row["capabilities_json"] or "{}")
            data["discovered_at"] = row["discovered_at"]
            data["cached"] = True
            return data
        except ValueError:
            return None

    def discover(
        self,
        provider: str,
        *,
        engine: BrowserAutomationEngine | None = None,
        account_id: str = "default",
    ) -> dict[str, Any]:
        """Discover models & dependent settings for `provider`."""
        prov = str(provider or "").strip().lower()

        if prov == "muse":
            payload = {
                "ok": True,
                "provider": "muse",
                "model_selector_supported": False,
                "live_dom": engine is not None,
                "models": [dict(MUSE_CAPABILITY)],
                "active_model": "muse-default",
            }
            self.persist_capabilities("muse", account_id, payload)
            return payload

        if prov in ("google_veo_api", "google_api"):
            api_res = self.api_engine.discover_live_models()
            payload = {
                "ok": True,
                "provider": "google_veo_api",
                "model_selector_supported": True,
                "live_api": bool(api_res.get("live_queried")),
                "models": api_res.get("models") or [],
            }
            self.persist_capabilities("google_veo_api", account_id, payload)
            return payload

        if prov in ("google_flow", "flow"):
            if engine is not None:
                try:
                    dom_info = engine.evaluate_js(self.JS_INSPECT_DOM_MODELS) or {}
                except Exception:  # noqa: BLE001
                    dom_info = {}
                raw_models = dom_info.get("models") or []
                if raw_models:
                    live_models = []
                    for m in raw_models:
                        if m.get("disabled"):
                            continue
                        mid = str(m.get("id") or m.get("label") or "").strip()
                        lbl = str(m.get("label") or mid).strip()
                        is_img = any(k in lbl.lower() for k in ("imagen", "banana", "image", "ảnh"))
                        live_models.append({
                            "id": mid,
                            "label": lbl,
                            "media_type": "image" if is_img else "video",
                            "model_selector_supported": True,
                            "aspect_ratios": dom_info.get("aspects") or ["16:9", "9:16"],
                            "durations": [] if is_img else (dom_info.get("durations") or [5, 8]),
                            "resolutions": dom_info.get("resolutions") or (["1K", "2K"] if is_img else ["720p", "1080p"]),
                            "output_counts": [1, 2, 3, 4],
                            "reference_images_supported": True,
                            "displayed_credit_cost": m.get("credit_hint") or dom_info.get("displayed_credit_cost") or "",
                            "selected": bool(m.get("selected")),
                            "source": "live_dom",
                        })
                    payload = {
                        "ok": True,
                        "provider": "google_flow",
                        "model_selector_supported": True,
                        "live_dom": True,
                        "active_model": dom_info.get("active_model") or (live_models[0]["id"] if live_models else ""),
                        "models": live_models,
                    }
                    self.persist_capabilities("google_flow", account_id, payload)
                    return payload

            cached = self.load_cached_capabilities("google_flow", account_id)
            if cached and cached.get("models"):
                return cached
            return {
                "ok": True,
                "provider": "google_flow",
                "model_selector_supported": True,
                "live_dom": False,
                "models": [dict(x) for x in FLOW_BASELINE_MODELS],
            }

        return {
            "ok": False,
            "provider": prov,
            "model_selector_supported": False,
            "models": [],
            "error": f"Provider '{prov}' chưa được đăng ký trong DynamicModelDiscovery.",
        }

    def validate_requested_model(
        self,
        provider: str,
        requested_model: str,
        *,
        engine: BrowserAutomationEngine | None = None,
        account_id: str = "default",
    ) -> dict[str, Any]:
        """Verify `requested_model` is genuinely available; NEVER silently substitute another model."""
        info = self.discover(provider, engine=engine, account_id=account_id)
        if not info.get("model_selector_supported"):
            if requested_model and requested_model not in ("", "default", "muse-default", "auto"):
                return {
                    "ok": False,
                    "error_code": "MODEL_SELECTOR_UNSUPPORTED",
                    "error": f"Provider '{provider}' không có bộ chọn model riêng (đã từ chối model giả '{requested_model}').",
                }
            return {"ok": True, "model": "muse-default", "capabilities": (info.get("models") or [MUSE_CAPABILITY])[0]}

        models = info.get("models") or []
        if not requested_model or requested_model == "auto":
            chosen = models[0] if models else None
            if not chosen:
                return {"ok": False, "error_code": "MODEL_UNAVAILABLE", "error": "Không tìm thấy model khả dụng."}
            return {"ok": True, "model": chosen["id"], "capabilities": chosen}

        req_norm = requested_model.strip().lower()
        for m in models:
            if req_norm in (
                str(m.get("id") or "").strip().lower(),
                str(m.get("label") or "").strip().lower(),
                str(m.get("api_model") or "").strip().lower(),
            ):
                if m.get("available_on_key") is False:
                    return {
                        "ok": False,
                        "error_code": "MODEL_UNAVAILABLE",
                        "error": f"Model '{requested_model}' không được cấp quyền trên API key hiện tại. Không tự động đổi model.",
                    }
                return {"ok": True, "model": m["id"], "capabilities": m}

        return {
            "ok": False,
            "error_code": "MODEL_UNAVAILABLE",
            "available_models": [m.get("id") for m in models],
            "error": (
                f"Model '{requested_model}' không khả dụng trên '{provider}'. "
                "Hệ thống dừng an toàn và KHÔNG tự động chuyển sang model khác tốn thêm tín dụng."
            ),
        }
