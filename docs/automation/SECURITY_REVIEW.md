# SECURITY REVIEW — HYBRID AUTOMATION ENGINE V2.0

## 1. Threat Model & Implemented Controls

| Security Domain | Threat / Risk | Implemented Mitigation |
|---|---|---|
| **Loopback API & RBAC** | Unauthorized local process calling `/api/automation/*` | Loopback `127.0.0.1` binding + `Origin` & `X-Runner-Key` HMAC verification + centralized `runner/authz.py` `create_jobs` license enforcement (`HTTP 403` on unauthorized requests). |
| **CDP Debugging Endpoint** | Remote DevTools port exposure (`0.0.0.0:9222`) | `validate_loopback_cdp_endpoint()` strictly allows only `127.0.0.1`, `localhost`, and `::1` on unprivileged ports (`1024..65535`) with zero embedded credentials. |
| **Cookie & Token Isolation** | Extraction of user session cookies via CDP or Extension | `CDPSessionService.FORBIDDEN_CDP_COMMANDS` blocks `Network.getCookies`, `Network.getAllCookies`, `Storage.getCookies`, `Network.setCookie*`. MV3 Extension omits `cookies` permission and `ExtensionEngine.evaluate_js()` raises `NativeMessagingSecurityError`. |
| **Diagnostics & Log Redaction** | Accidental leak of API keys, Bearer tokens, emails, or 6-digit OTPs in exported logs | `redact_diagnostic_text()` & `redact_structure()` automatically scrub `AIza...`, `sk-...`, `Bearer ...`, query tokens (`?key=`, `?token=`), emails, proxy credentials, and 6-digit codes before memory ring storage, SQLite persistence, or JSON export. |
| **AI Vision Guardrails** | Runaway AI clicks, billing/credit spend, or CAPTCHA interaction | `ActionValidator` enforces viewport bounds, action allowlist, confidence `>= 0.80`, max 3 steps/job, blocks financial/credit keywords (`upgrade`, `billing`, `purchase`, `pay`), blocks CAPTCHA keywords, and requires explicit user consent (`automation_allow_cloud_vision`) + top-bar account badge masking. |
| **Anti-Bot / CAPTCHA Compliance** | Automated CAPTCHA bypass or stealth spoofing | Zero stealth/fingerprint spoofing flags; `JS_PAGE_GATES` detects CAPTCHA/auth gates and immediately pauses in `MANUAL_INTERVENTION` / `AUTH_REQUIRED` for the user to complete directly. |
| **Chrome Extension MV3** | Malicious web page sending Native Messaging commands | `manifest.json` restricts `host_permissions` & `content_scripts` strictly to `https://www.muse.ai/*`, `https://muse.ai/*`, `https://flow.google.com/*`. `NativeMessagingProtocol` enforces 1 MiB frame cap, protocol `"hanamedia.ext.v2"`, origin check, command allowlist, and blocks `shell`/`cmd`/`exec`/`eval`/`cookies` fields. |

## 2. Static Security Scan

Verified with `bandit -r runner/automation hanaqt/pages/automation_panel.py -lll` (0 High-severity issues).
