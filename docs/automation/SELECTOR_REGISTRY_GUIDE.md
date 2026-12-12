# SELECTOR REGISTRY & 6-LEVEL SMART DISCOVERY GUIDE

## 1. 6-Level Element Discovery Cascade (`runner/automation/selectors.py`)

`SmartElementDiscovery` locates elements in strict priority order:

1. **Level 1 — Semantic Locators**: `role` + accessible name, `label`, `placeholder`, `aria-label`, visible `text`.
2. **Level 2 — Stable Attributes**: `data-testid`, `id`, `name`.
3. **Level 3 — DOM Structure**: scoped `container_css`, CSS selector (including Shadow DOM `>>>`), `xpath` fallback.
4. **Level 4 — Dynamic Accessibility / ARIA Synthesis**: `JS_AX_DISCOVER` inspects live DOM ARIA labels, `<label for=...>`, and implicit roles using standard web APIs (zero deprecated browser APIs).
5. **Level 5 — Bounded Visual Recognition**: `VisionAutomationService` + `ActionValidator` (never used for credit-spending `generate`/`submit` buttons without user confirmation).
6. **Level 6 — Manual Intervention**: transitions job cleanly to `MANUAL_INTERVENTION` / `SELECTOR_FAILED` with diagnostics — zero blind or random coordinate clicks.

## 2. Postcondition-Gated Self-Healing

Unlike naive self-healing systems that overwrite selectors whenever a fallback click doesn't throw an exception, HanaMedia enforces a two-phase commit:

1. **Stage Proposal (`stage_proposal`)**: When the primary locator fails and a fallback/Level-4 locator succeeds in finding an element, it is stored ONLY in `proposed_locator_json` (`selector_version` remains unchanged).
2. **Business Postcondition Verification (`act_and_heal`)**: `promote_verified_proposal()` increments `selector_version` and promotes the healed locator to `primary_locator_json` (moving the old primary to `fallback_locators_json`) **only if** `verify_postcondition()` returns `True` (e.g., prompt text actually appeared in composer, or active model badge updated to the requested model).

## 3. Manual Override API

Administrators or support workflows can pin a manual override without losing version history via `POST /api/automation/selector-override`:

```json
{
  "provider": "google_flow",
  "element": "prompt_box",
  "locator": {"type": "css", "value": "flow-prompt-box [contenteditable='true']"}
}
```
