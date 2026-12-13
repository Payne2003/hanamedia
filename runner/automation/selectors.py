"""Smart Element Discovery Engine (6 Levels) & Self-Healing Selector System (Sections VIII & IX).

Priority cascade:
  Level 1 — Semantic Locator (role, accessible name, label, placeholder, aria-*)
  Level 2 — Stable Attributes (data-testid, id, name, data-media-id)
  Level 3 — DOM Structure (CSS selector, container context, nearby label, XPath fallback)
  Level 4 — Accessibility Information (modern ARIA / AX computation, no deprecated APIs)
  Level 5 — Visual Recognition (optional OpenCV / AI Vision bounded proposal)
  Level 6 — Manual Intervention (pause safely, zero random clicks, zero unapproved credit clicks)

Self-Healing Contract:
- A fallback locator that finds an element is ONLY recorded as `proposed_locator` initially.
- It is NEVER promoted to the primary verified selector (`selector_version + 1`) merely because
  clicking did not throw an error; the caller MUST pass `verify_postcondition() == True` confirming
  the expected business state actually changed.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from .interfaces import BrowserAutomationEngine, LocatorSpec

DEFAULT_SELECTOR_CATALOG: tuple[dict[str, Any], ...] = (
    # ---------------- MUSE ----------------
    {
        "provider": "muse",
        "element": "prompt_composer",
        "primary_locator": {"type": "role", "role": "textbox", "name": "Nhắn tin"},
        "fallback_locators": [
            {"type": "placeholder", "value": "Nhắn tin"},
            {"type": "aria", "value": "Message"},
            {"type": "css", "value": "textarea, [role='textbox'][contenteditable='true']"},
        ],
        "validation_rules": ["visible", "editable"],
    },
    {
        "provider": "muse",
        "element": "attach_file_input",
        "primary_locator": {"type": "css", "value": "input[type='file'][accept*='image']"},
        "fallback_locators": [
            {"type": "css", "value": "input[type='file'][accept*='.png']"},
            {"type": "css", "value": "input[type='file']"},
        ],
        "validation_rules": ["attached"],
    },
    {
        "provider": "muse",
        "element": "stop_generation_button",
        "primary_locator": {"type": "role", "role": "button", "name": "Dừng"},
        "fallback_locators": [
            {"type": "role", "role": "button", "name": "Stop"},
            {"type": "aria", "value": "Stop"},
        ],
        "validation_rules": ["visible"],
    },
    {
        "provider": "muse",
        "element": "video_card",
        "primary_locator": {"type": "testid", "value": "hatch-chat-attachment-presentation-video"},
        "fallback_locators": [
            {"type": "css", "value": "[role='log'] video"},
            {"type": "css", "value": "main video"},
        ],
        "validation_rules": ["visible"],
    },
    # ---------------- GOOGLE FLOW ----------------
    {
        "provider": "google_flow",
        "element": "new_project_button",
        "primary_locator": {"type": "role", "role": "button", "name": "Dự án mới"},
        "fallback_locators": [
            {"type": "role", "role": "button", "name": "New project"},
            {"type": "text", "value": "Dự án mới"},
            {"type": "text", "value": "New project"},
        ],
        "validation_rules": ["visible", "enabled"],
    },
    {
        "provider": "google_flow",
        "element": "prompt_box",
        "primary_locator": {"type": "aria", "value": "Bạn muốn tạo những gì?"},
        "fallback_locators": [
            {"type": "aria", "value": "What do you want to create?"},
            {"type": "css", "value": "flow-prompt-box [role='textbox'][contenteditable='true']"},
            {"type": "css", "value": ".ProseMirror[contenteditable='true']"},
        ],
        "validation_rules": ["visible", "editable"],
    },
    {
        "provider": "google_flow",
        "element": "settings_trigger",
        "primary_locator": {"type": "aria", "value": "Điều kiện kích hoạt cài đặt"},
        "fallback_locators": [
            {"type": "aria", "value": "Settings trigger"},
            {"type": "css", "value": "button.settings-trigger-button"},
        ],
        "validation_rules": ["visible", "enabled"],
    },
    {
        "provider": "google_flow",
        "element": "model_selector_button",
        "primary_locator": {"type": "aria", "value": "Chọn nhóm mô hình"},
        "fallback_locators": [
            {"type": "aria", "value": "Select model family"},
            {"type": "aria", "value": "Choose model"},
        ],
        "validation_rules": ["visible", "enabled"],
    },
    {
        "provider": "google_flow",
        "element": "generate_button",
        "primary_locator": {"type": "aria", "value": "Bắt đầu tạo"},
        "fallback_locators": [
            {"type": "aria", "value": "Generate"},
            {"type": "aria", "value": "Create"},
            {"type": "css", "value": "flow-generate-icon-button button"},
        ],
        "validation_rules": ["visible", "enabled"],
    },
)


def locator_level(spec: LocatorSpec | dict[str, Any]) -> int:
    t = (spec.type if isinstance(spec, LocatorSpec) else str(spec.get("type") or "css")).lower()
    if t in ("role", "label", "placeholder", "aria", "text"):
        return 1
    if t in ("testid", "id", "name"):
        return 2
    if t in ("css", "xpath"):
        return 3
    if t == "ax":
        return 4
    if t == "visual":
        return 5
    return 6


class SelectorRegistry:
    """SQLite-persisted versioned selector registry with health scoring & postcondition self-healing."""

    def __init__(self, store):
        self.store = store
        self.seed_defaults()

    def seed_defaults(self) -> None:
        now = time.time()
        with self.store.connect() as db:
            for item in DEFAULT_SELECTOR_CATALOG:
                sel_id = f"{item['provider']}::{item['element']}"
                exists = db.execute("SELECT 1 FROM automation_selectors WHERE selector_id=?", (sel_id,)).fetchone()
                if not exists:
                    db.execute(
                        """INSERT INTO automation_selectors
                           (selector_id, provider, element_key, primary_locator_json, fallback_locators_json,
                            validation_rules_json, selector_version, confidence, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, 1, 1.0, ?)""",
                        (
                            sel_id,
                            item["provider"],
                            item["element"],
                            json.dumps(item["primary_locator"], ensure_ascii=False),
                            json.dumps(item["fallback_locators"], ensure_ascii=False),
                            json.dumps(item["validation_rules"], ensure_ascii=False),
                            now,
                        ),
                    )

    def register(
        self,
        provider: str,
        element_key: str,
        primary: dict[str, Any],
        fallbacks: list[dict[str, Any]] | None = None,
        validation_rules: list[str] | None = None,
    ) -> dict[str, Any]:
        sel_id = f"{provider}::{element_key}"
        now = time.time()
        with self.store.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO automation_selectors
                   (selector_id, provider, element_key, primary_locator_json, fallback_locators_json,
                    validation_rules_json, selector_version, confidence, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, 1.0, ?)""",
                (
                    sel_id,
                    provider,
                    element_key,
                    json.dumps(primary, ensure_ascii=False),
                    json.dumps(fallbacks or [], ensure_ascii=False),
                    json.dumps(validation_rules or ["visible"], ensure_ascii=False),
                    now,
                ),
            )
        return self.get(provider, element_key)

    def get(self, provider: str, element_key: str) -> dict[str, Any]:
        sel_id = f"{provider}::{element_key}"
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM automation_selectors WHERE selector_id=?", (sel_id,)).fetchone()
        if not row:
            raise KeyError(f"Selector not registered: {sel_id}")
        primary = json.loads(row["primary_locator_json"] or "{}")
        fallbacks = json.loads(row["fallback_locators_json"] or "[]")
        override = json.loads(row["manual_override_json"]) if row["manual_override_json"] else None
        proposed = json.loads(row["proposed_locator_json"]) if row["proposed_locator_json"] else None
        return {
            "selector_id": row["selector_id"],
            "provider": row["provider"],
            "element": row["element_key"],
            "primary_locator": primary,
            "fallback_locators": fallbacks,
            "manual_override": override,
            "proposed_locator": proposed,
            "validation_rules": json.loads(row["validation_rules_json"] or "[]"),
            "selector_version": int(row["selector_version"]),
            "confidence": row["confidence"],
            "success_count": int(row["success_count"]),
            "failure_count": int(row["failure_count"]),
            "last_verified_at": row["last_verified_at"],
        }

    def set_manual_override(self, provider: str, element_key: str, locator: dict[str, Any] | None) -> dict[str, Any]:
        sel_id = f"{provider}::{element_key}"
        now = time.time()
        with self.store.connect() as db:
            cur = db.execute(
                "UPDATE automation_selectors SET manual_override_json=?, updated_at=? WHERE selector_id=?",
                (json.dumps(locator, ensure_ascii=False) if locator else "", now, sel_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Selector not registered: {sel_id}")
        return self.get(provider, element_key)

    def ordered_candidates(self, provider: str, element_key: str) -> list[LocatorSpec]:
        record = self.get(provider, element_key)
        raw_list: list[dict[str, Any]] = []
        if record["manual_override"]:
            raw_list.append(record["manual_override"])
        raw_list.append(record["primary_locator"])
        # Sort fallbacks strictly by discovery level (Level 1 -> Level 5)
        fbs = sorted(record["fallback_locators"], key=locator_level)
        raw_list.extend(fbs)
        if record["proposed_locator"] and record["proposed_locator"] not in raw_list:
            raw_list.append(record["proposed_locator"])
        return [LocatorSpec.from_dict(item) for item in raw_list if item]

    def record_primary_success(self, provider: str, element_key: str) -> None:
        sel_id = f"{provider}::{element_key}"
        now = time.time()
        with self.store.connect() as db:
            row = db.execute(
                "SELECT success_count, failure_count FROM automation_selectors WHERE selector_id=?",
                (sel_id,),
            ).fetchone()
            if not row:
                return
            succ = int(row["success_count"]) + 1
            fail = int(row["failure_count"])
            conf = round(succ / max(1, succ + fail), 4)
            db.execute(
                "UPDATE automation_selectors SET success_count=?, confidence=?, last_verified_at=?, updated_at=? WHERE selector_id=?",
                (succ, conf, now, now, sel_id),
            )

    def record_failure(self, provider: str, element_key: str) -> None:
        sel_id = f"{provider}::{element_key}"
        now = time.time()
        with self.store.connect() as db:
            row = db.execute(
                "SELECT success_count, failure_count FROM automation_selectors WHERE selector_id=?",
                (sel_id,),
            ).fetchone()
            if not row:
                return
            succ = int(row["success_count"])
            fail = int(row["failure_count"]) + 1
            conf = round(succ / max(1, succ + fail), 4)
            db.execute(
                "UPDATE automation_selectors SET failure_count=?, confidence=?, updated_at=? WHERE selector_id=?",
                (fail, conf, now, sel_id),
            )

    def stage_proposal(self, provider: str, element_key: str, candidate: LocatorSpec | dict[str, Any]) -> None:
        """Stage a self-healing locator proposal BEFORE business postcondition verification."""
        sel_id = f"{provider}::{element_key}"
        raw = candidate.to_dict() if isinstance(candidate, LocatorSpec) else dict(candidate)
        with self.store.connect() as db:
            db.execute(
                "UPDATE automation_selectors SET proposed_locator_json=?, updated_at=? WHERE selector_id=?",
                (json.dumps(raw, ensure_ascii=False), time.time(), sel_id),
            )

    def promote_verified_proposal(self, provider: str, element_key: str, verified_locator: LocatorSpec | dict[str, Any]) -> dict[str, Any]:
        """Promote a fallback/healed locator ONLY AFTER business postcondition succeeded."""
        record = self.get(provider, element_key)
        new_primary = verified_locator.to_dict() if isinstance(verified_locator, LocatorSpec) else dict(verified_locator)
        old_primary = record["primary_locator"]
        fallbacks = [fb for fb in record["fallback_locators"] if fb != new_primary]
        if old_primary and old_primary != new_primary and old_primary not in fallbacks:
            fallbacks.insert(0, old_primary)
        next_ver = int(record["selector_version"]) + 1
        now = time.time()
        sel_id = record["selector_id"]
        succ = int(record["success_count"]) + 1
        fail = int(record["failure_count"])
        conf = round(succ / max(1, succ + fail), 4)
        with self.store.connect() as db:
            db.execute(
                """UPDATE automation_selectors
                   SET primary_locator_json=?, fallback_locators_json=?, proposed_locator_json='',
                       selector_version=?, success_count=?, confidence=?, last_verified_at=?, updated_at=?
                   WHERE selector_id=?""",
                (
                    json.dumps(new_primary, ensure_ascii=False),
                    json.dumps(fallbacks, ensure_ascii=False),
                    next_ver,
                    succ,
                    conf,
                    now,
                    now,
                    sel_id,
                ),
            )
        return self.get(provider, element_key)

    def health_report(self, provider: str = "") -> list[dict[str, Any]]:
        sql = "SELECT provider, element_key, selector_version, confidence, success_count, failure_count, last_verified_at FROM automation_selectors"
        params: tuple[Any, ...] = ()
        if provider:
            sql += " WHERE provider=?"
            params = (provider,)
        sql += " ORDER BY provider ASC, element_key ASC"
        with self.store.connect() as db:
            return [dict(r) for r in db.execute(sql, params).fetchall()]


class SmartElementDiscovery:
    """Executes the 6-level discovery & self-healing flow on any `BrowserAutomationEngine`."""

    # Dynamic Level-4 Accessibility / ARIA synthesis probe (uses standard DOM ARIA properties, zero deprecated APIs)
    JS_AX_DISCOVER = r"""
    const hint = (arguments[0] || '').toLowerCase();
    const wantRole = (arguments[1] || '').toLowerCase();
    const vis = (e) => {
      if (!e) return false;
      const r = e.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
    };
    const candidates = [...document.querySelectorAll('button,input,textarea,select,a,[role],[contenteditable="true"]')].filter(vis);
    for (const el of candidates) {
      const role = (el.getAttribute('role') || (el.tagName === 'BUTTON' ? 'button' : (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT' ? 'textbox' : ''))).toLowerCase();
      if (wantRole && role && role !== wantRole) continue;
      const aria = [
        el.getAttribute('aria-label'),
        el.getAttribute('placeholder'),
        el.getAttribute('title'),
        el.getAttribute('name'),
        el.id ? (document.querySelector(`label[for="${CSS.escape(el.id)}"]`)?.innerText || '') : '',
        (el.innerText || '').slice(0, 80)
      ].filter(Boolean).join(' ').toLowerCase();
      if (hint && aria.includes(hint)) {
        if (el.getAttribute('data-testid')) return {type: 'testid', value: el.getAttribute('data-testid')};
        if (el.id) return {type: 'id', value: el.id};
        if (el.getAttribute('aria-label')) return {type: 'aria', value: el.getAttribute('aria-label')};
        if (el.getAttribute('placeholder')) return {type: 'placeholder', value: el.getAttribute('placeholder')};
      }
    }
    return null;
    """

    def __init__(self, registry: SelectorRegistry, diagnostics=None, vision_service=None):
        self.registry = registry
        self.diagnostics = diagnostics
        self.vision_service = vision_service

    def locate(
        self,
        engine: BrowserAutomationEngine,
        provider: str,
        element_key: str,
        *,
        per_locator_timeout_ms: int = 2500,
        semantic_hint: str = "",
        expected_role: str = "",
    ) -> dict[str, Any]:
        """Run Level 1 -> Level 6 discovery without clicking anything blindly."""
        candidates = self.registry.ordered_candidates(provider, element_key)
        for idx, spec in enumerate(candidates):
            lvl = locator_level(spec)
            res = engine.find_element(spec, timeout_ms=per_locator_timeout_ms)
            if res.get("ok"):
                is_primary = idx == 0 and not self.registry.get(provider, element_key).get("manual_override")
                if is_primary:
                    self.registry.record_primary_success(provider, element_key)
                else:
                    # Fallback matched -> stage as proposal (NOT yet promoted until postcondition passes!)
                    self.registry.stage_proposal(provider, element_key, spec)
                return {
                    "ok": True,
                    "level": lvl,
                    "locator": spec,
                    "healed_candidate": not is_primary,
                    "element_info": res,
                }

        # Primary + static fallbacks failed -> record failure & try Level 4 Accessibility / Semantic DOM probe
        self.registry.record_failure(provider, element_key)
        hint = semantic_hint or element_key.replace("_", " ")
        try:
            ax_hit = engine.evaluate_js(self.JS_AX_DISCOVER, hint, expected_role)
            if isinstance(ax_hit, dict) and ax_hit.get("value"):
                ax_spec = LocatorSpec.from_dict(ax_hit)
                verify = engine.find_element(ax_spec, timeout_ms=per_locator_timeout_ms)
                if verify.get("ok"):
                    self.registry.stage_proposal(provider, element_key, ax_spec)
                    return {
                        "ok": True,
                        "level": 4,
                        "locator": ax_spec,
                        "healed_candidate": True,
                        "element_info": verify,
                    }
        except Exception:  # noqa: BLE001
            pass

        # Level 5: Visual Recognition fallback (only if configured and never for unapproved billing/credit actions)
        if self.vision_service is not None:
            vis_res = self.vision_service.propose_for_element(engine, provider=provider, element_key=element_key)
            if vis_res.get("ok"):
                return {
                    "ok": True,
                    "level": 5,
                    "locator": LocatorSpec(type="visual", value=json.dumps(vis_res["action"])),
                    "healed_candidate": True,
                    "vision_action": vis_res["action"],
                }

        # Level 6: Manual Intervention (pause safely, zero blind clicks)
        if self.diagnostics:
            self.diagnostics.record_event(
                "selector_failed",
                f"{provider}.{element_key}",
                {"reason": "All discovery levels exhausted; requesting manual intervention"},
                severity="error",
                provider=provider,
                engine=engine.engine_id,
            )
        return {
            "ok": False,
            "level": 6,
            "manual_intervention_required": True,
            "provider": provider,
            "element": element_key,
            "reason": f"Không xác định được phần tử '{element_key}' trên '{provider}' một cách an toàn. Tạm dừng chờ kiểm tra.",
        }

    def act_and_heal(
        self,
        engine: BrowserAutomationEngine,
        provider: str,
        element_key: str,
        action_fn: Callable[[LocatorSpec], dict[str, Any]],
        verify_postcondition: Callable[[], bool],
        *,
        per_locator_timeout_ms: int = 2500,
        semantic_hint: str = "",
        expected_role: str = "",
    ) -> dict[str, Any]:
        """Locate element, run `action_fn(locator)`, verify business postcondition, and promote healed selector ONLY if verified."""
        found = self.locate(
            engine,
            provider,
            element_key,
            per_locator_timeout_ms=per_locator_timeout_ms,
            semantic_hint=semantic_hint,
            expected_role=expected_role,
        )
        if not found.get("ok"):
            return found

        locator: LocatorSpec = found["locator"]
        act_res = action_fn(locator)
        if not act_res.get("ok"):
            return {
                "ok": False,
                "level": found["level"],
                "locator": locator.to_dict(),
                "reason": act_res.get("error") or "Action execution failed.",
            }

        post_ok = bool(verify_postcondition())
        if not post_ok:
            # Action did NOT produce the expected business state change -> DO NOT promote selector!
            return {
                "ok": False,
                "level": found["level"],
                "locator": locator.to_dict(),
                "postcondition_failed": True,
                "reason": f"Đã thao tác trên '{element_key}' nhưng trạng thái nghiệp vụ chưa thay đổi như kỳ vọng.",
            }

        promoted = False
        if found.get("healed_candidate") and locator.type != "visual":
            self.registry.promote_verified_proposal(provider, element_key, locator)
            promoted = True

        return {
            "ok": True,
            "level": found["level"],
            "locator": locator.to_dict(),
            "promoted_selector": promoted,
        }
