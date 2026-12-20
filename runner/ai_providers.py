"""AI Model Provider Adapter System — Phase 4.

Integrates directly with HanaMedia's existing `KeyVault` (`runner/ai_api.py`, Windows DPAPI / Fernet)
and official CLI tools (`runner/agent_cli.py`).

Strict rules:
- NEVER hardcodes API keys or logs secrets.
- NEVER scrapes web chat UIs or extracts unauthorized session tokens.
- NEVER assumes all providers have native Computer Use — falls back cleanly to structured visual actions
  + Python executor when a model supports vision only, or local deterministic FFmpeg/PIL analysis when no
  external API key is configured.
- Allows per-agent-group provider routing (`video_analysis`, `planning`, `desktop_control`, `verification`).
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from runner.ai_api import KeyVault

AGENT_GROUPS = ("video_analysis", "planning", "desktop_control", "verification")

DEFAULT_GROUP_ROUTING: dict[str, str] = {
    "video_analysis": "gemini",
    "planning": "openai",
    "desktop_control": "claude",
    "verification": "local_vision",
}

PROVIDER_CAPABILITIES: dict[str, dict[str, Any]] = {
    "openai": {
        "name": "OpenAI API",
        "key_vault_name": "chatgpt",
        "image_understanding": True,
        "video_understanding": False,
        "structured_output": True,
        "tool_calling": True,
        "computer_use_native": True,
        "streaming": True,
        "context_window_hint": 128_000,
    },
    "claude": {
        "name": "Anthropic Claude API",
        "key_vault_name": "claude",
        "image_understanding": True,
        "video_understanding": False,
        "structured_output": True,
        "tool_calling": True,
        "computer_use_native": True,
        "streaming": True,
        "context_window_hint": 200_000,
    },
    "gemini": {
        "name": "Google Gemini API",
        "key_vault_name": "gemini",
        "image_understanding": True,
        "video_understanding": True,
        "structured_output": True,
        "tool_calling": True,
        "computer_use_native": False,  # Uses structured visual action JSON + Python executor
        "streaming": True,
        "context_window_hint": 1_000_000,
    },
    "local_vision": {
        "name": "Local Vision Server (Ollama / OpenAI-compatible localhost)",
        "key_vault_name": "",
        "image_understanding": True,
        "video_understanding": False,
        "structured_output": True,
        "tool_calling": False,
        "computer_use_native": False,
        "streaming": False,
        "context_window_hint": 32_000,
    },
    "cli": {
        "name": "Installed Agent CLI (Claude Code / Codex / Gemini CLI)",
        "key_vault_name": "",
        "image_understanding": True,
        "video_understanding": False,
        "structured_output": True,
        "tool_calling": True,
        "computer_use_native": False,
        "streaming": False,
        "context_window_hint": 128_000,
    },
    "gemini_cli": {
        "name": "Gemini CLI (@google/gemini-cli)",
        "key_vault_name": "",
        "image_understanding": True,
        "video_understanding": False,
        "structured_output": True,
        "tool_calling": True,
        "computer_use_native": False,
        "streaming": False,
        "context_window_hint": 1_000_000,
    },
    "local_deterministic": {
        "name": "Local FFmpeg / PIL Deterministic Engine (No Cloud Key Required)",
        "key_vault_name": "",
        "image_understanding": True,
        "video_understanding": True,
        "structured_output": True,
        "tool_calling": False,
        "computer_use_native": False,
        "streaming": False,
        "context_window_hint": 0,
    },
}


class ProviderAdapterRegistry:
    """Capability-aware multi-provider adapter backed by HanaMedia KeyVault (never logs keys)."""

    def __init__(self, data_dir: str | Path, key_vault: KeyVault | None = None):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.key_vault = key_vault or KeyVault(self.data_dir)
        self._routing_file = self.data_dir / "editor_v2" / "provider_routing.json"
        self.group_routing: dict[str, str] = self._load_group_routing()
        self.local_vision_url = os.environ.get("HANAMEDIA_LOCAL_VISION_URL", "http://127.0.0.1:11434/v1/chat/completions")
        self.local_vision_model = os.environ.get("HANAMEDIA_LOCAL_VISION_MODEL", "")

    def _load_group_routing(self) -> dict[str, str]:
        out = dict(DEFAULT_GROUP_ROUTING)
        try:
            if self._routing_file.is_file():
                saved = json.loads(self._routing_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    for grp, prov in saved.items():
                        if grp in AGENT_GROUPS and prov in PROVIDER_CAPABILITIES:
                            out[grp] = prov
        except (OSError, ValueError):
            pass
        return out

    def set_group_routing(self, routing: dict[str, str]) -> dict[str, str]:
        for grp, prov in (routing or {}).items():
            if grp in AGENT_GROUPS and prov in PROVIDER_CAPABILITIES:
                self.group_routing[grp] = prov
        try:
            self._routing_file.parent.mkdir(parents=True, exist_ok=True)
            self._routing_file.write_text(json.dumps(self.group_routing, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return dict(self.group_routing)

    @staticmethod
    def _parse_json_object(text: str) -> dict[str, Any]:
        raw = str(text or "").strip()
        if not raw:
            return {}
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {}
        except ValueError:
            pass
        start, end = raw.find("{"), raw.rfind("}")
        if 0 <= start < end:
            try:
                obj = json.loads(raw[start:end + 1])
                return obj if isinstance(obj, dict) else {}
            except ValueError:
                return {}
        return {}

    @staticmethod
    def _extract_http_text(provider: str, raw: Any) -> str:
        if not isinstance(raw, dict):
            return ""
        if provider == "openai":
            if isinstance(raw.get("output_text"), str) and raw["output_text"].strip():
                return raw["output_text"].strip()
            chunks: list[str] = []
            for item in raw.get("output") or []:
                if isinstance(item, dict):
                    for part in item.get("content") or []:
                        if isinstance(part, dict) and part.get("text"):
                            chunks.append(str(part["text"]))
            return "\n".join(chunks).strip()
        if provider == "claude":
            chunks = [str(p.get("text")) for p in (raw.get("content") or []) if isinstance(p, dict) and p.get("text")]
            return "\n".join(chunks).strip()
        if provider == "gemini":
            cands = raw.get("candidates") or []
            if cands and isinstance(cands[0], dict):
                parts = (cands[0].get("content") or {}).get("parts") or []
                return "\n".join(str(p.get("text")) for p in parts if isinstance(p, dict) and p.get("text")).strip()
            return ""
        if provider == "local_vision":
            choices = raw.get("choices") or []
            if choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                return str(msg.get("content") or "").strip()
        return ""

    def _provider_configured(self, provider: str) -> tuple[bool, str, str]:
        """Return (available, source, configured_model) WITHOUT ever returning the secret key."""
        from runner import agent_cli
        if provider == "local_deterministic":
            return True, "builtin", "ffmpeg-pil-v2"
        if provider == "gemini_cli":
            exe = agent_cli.find("gemini")
            return (True, "cli:gemini", agent_cli.model_for("gemini", self.data_dir) or "gemini") if exe else (False, "missing_cli", "")
        if provider == "cli":
            for bin_name in ("claude", "codex", "gemini"):
                if agent_cli.find(bin_name):
                    return True, f"cli:{bin_name}", agent_cli.model_for(bin_name, self.data_dir) or bin_name
            return False, "missing_cli", ""
        if provider == "local_vision":
            return bool(self.local_vision_model), "env" if self.local_vision_model else "unconfigured", self.local_vision_model
        spec = PROVIDER_CAPABILITIES.get(provider)
        if not spec or not spec.get("key_vault_name"):
            return False, "unknown", ""
        kv_name = spec["key_vault_name"]
        try:
            key, source = self.key_vault.credential(kv_name)
            opts = self.key_vault.options(kv_name)
            return bool(key), source if key else "missing", str(opts.get("model") or "")
        except Exception:
            return False, "vault_error", ""

    def list_providers(self) -> list[dict[str, Any]]:
        out = []
        for pid, caps in PROVIDER_CAPABILITIES.items():
            avail, src, model = self._provider_configured(pid)
            out.append({
                "provider_id": pid,
                "name": caps["name"],
                "available": avail,
                "source": src,
                "model": model,
                "capabilities": {k: v for k, v in caps.items() if k not in ("name", "key_vault_name")},
            })
        return out

    def resolve_for_group(self, group: str) -> dict[str, Any]:
        """Pick configured provider for an agent group; falls back cleanly to local_deterministic if unconfigured."""
        preferred = self.group_routing.get(group, "local_deterministic")
        avail, src, model = self._provider_configured(preferred)
        if avail:
            return {"provider_id": preferred, "model": model, "source": src, "capabilities": PROVIDER_CAPABILITIES[preferred]}
        # Try any other configured cloud/CLI provider before deterministic local fallback
        for alt in ("gemini", "openai", "claude", "gemini_cli", "cli"):
            ok, a_src, a_mod = self._provider_configured(alt)
            if ok:
                return {"provider_id": alt, "model": a_mod, "source": a_src, "fallback_from": preferred, "capabilities": PROVIDER_CAPABILITIES[alt]}
        return {"provider_id": "local_deterministic", "model": "ffmpeg-pil-v2", "source": "builtin", "fallback_from": preferred, "capabilities": PROVIDER_CAPABILITIES["local_deterministic"]}

    def invoke_structured(
        self,
        group: str,
        *,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        timeout_sec: int = 30,
        allow_network: bool = False,
        provider_override: str | None = None,
    ) -> dict[str, Any]:
        """Invoke resolved provider for structured JSON reasoning; safely supports offline local mode when allow_network=False."""
        t0 = time.time()
        if provider_override in ("claude_cli", "codex_cli"):
            if not allow_network:
                return {"ok": False, "provider": provider_override, "provider_id": provider_override, "model": "", "content": "", "parsed": {}, "error": "Network/CLI disabled.", "tokens_estimated": 0, "tokens_used": 0, "latency_ms": 0.0}
            return self._invoke_cli(system_prompt, user_prompt, timeout_sec=timeout_sec, prefer="claude" if provider_override == "claude_cli" else "codex")
        if provider_override and provider_override in PROVIDER_CAPABILITIES:
            avail, src, model = self._provider_configured(provider_override)
            if not avail and provider_override != "local_deterministic":
                return {
                    "ok": False,
                    "provider": provider_override,
                    "provider_id": provider_override,
                    "model": model,
                    "content": "",
                    "parsed": {},
                    "error": f"Provider '{provider_override}' chưa cấu hình hoặc chưa sẵn sàng ({src}).",
                    "tokens_estimated": 0,
                    "tokens_used": 0,
                    "latency_ms": round((time.time() - t0) * 1000, 2),
                }
            chosen = {"provider_id": provider_override, "model": model, "source": src, "capabilities": PROVIDER_CAPABILITIES[provider_override]}
        else:
            chosen = self.resolve_for_group(group)
        pid = chosen["provider_id"]
        est_tokens = max(1, (len(system_prompt) + len(user_prompt)) // 4)
        img_mime = "image/jpeg" if (image_bytes and image_bytes[:2] == b"\xff\xd8") else "image/png"

        if not allow_network or pid == "local_deterministic":
            return {
                "ok": True,
                "provider": "local_deterministic",
                "provider_id": "local_deterministic",
                "model": "ffmpeg-pil-v2",
                "mode": "local_structured",
                "content": "",
                "parsed": {},
                "tokens_estimated": est_tokens,
                "tokens_used": 0,
                "latency_ms": round((time.time() - t0) * 1000, 2),
            }

        if pid in ("cli", "gemini_cli"):
            return self._invoke_cli(system_prompt, user_prompt, timeout_sec=timeout_sec, prefer="gemini" if pid == "gemini_cli" else "auto")

        if pid == "openai":
            key, _ = self.key_vault.credential("chatgpt")
            model = chosen["model"]
            content_parts: list[dict[str, Any]] = [{"type": "input_text", "text": user_prompt}]
            if image_bytes:
                b64 = base64.b64encode(image_bytes).decode("ascii")
                content_parts.append({"type": "input_image", "image_url": f"data:{img_mime};base64,{b64}"})
            payload = {"model": model, "instructions": system_prompt, "input": [{"role": "user", "content": content_parts}]}
            return self._post_json(
                "https://api.openai.com/v1/responses",
                payload,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                provider="openai",
                model=model,
                timeout_sec=timeout_sec,
                est_tokens=est_tokens,
            )

        if pid == "claude":
            key, _ = self.key_vault.credential("claude")
            model = chosen["model"]
            parts: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            if image_bytes:
                parts.append({"type": "image", "source": {"type": "base64", "media_type": img_mime, "data": base64.b64encode(image_bytes).decode("ascii")}})
            payload = {"model": model, "max_tokens": 2048, "system": system_prompt, "messages": [{"role": "user", "content": parts}]}
            return self._post_json(
                "https://api.anthropic.com/v1/messages",
                payload,
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
                provider="claude",
                model=model,
                timeout_sec=timeout_sec,
                est_tokens=est_tokens,
            )

        if pid == "gemini":
            key, _ = self.key_vault.credential("gemini")
            model = chosen["model"]
            parts = [{"text": f"{system_prompt}\n\n{user_prompt}"}]
            if image_bytes:
                parts.append({"inline_data": {"mime_type": img_mime, "data": base64.b64encode(image_bytes).decode("ascii")}})
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            return self._post_json(
                url,
                {"contents": [{"parts": parts}]},
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                provider="gemini",
                model=model,
                timeout_sec=timeout_sec,
                est_tokens=est_tokens,
            )

        if pid == "local_vision" and self.local_vision_model:
            user_content: Any = user_prompt
            if image_bytes:
                b64 = base64.b64encode(image_bytes).decode("ascii")
                user_content = [
                    {"type": "text", "text": user_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{b64}"}},
                ]
            payload = {
                "model": self.local_vision_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
            }
            return self._post_json(
                self.local_vision_url,
                payload,
                headers={"Content-Type": "application/json"},
                provider="local_vision",
                model=self.local_vision_model,
                timeout_sec=timeout_sec,
                est_tokens=est_tokens,
            )

        return {
            "ok": False,
            "provider": pid,
            "provider_id": pid,
            "model": chosen.get("model", ""),
            "content": "",
            "parsed": {},
            "error": "Provider not configured for direct invocation.",
            "tokens_estimated": 0,
            "tokens_used": 0,
            "latency_ms": round((time.time() - t0) * 1000, 2),
        }

    def _invoke_cli(self, system_prompt: str, user_prompt: str, *, timeout_sec: int = 45, prefer: str = "auto") -> dict[str, Any]:
        from runner import agent_cli
        t0 = time.time()
        order = (prefer,) if prefer in ("claude", "codex", "gemini") else ("claude", "codex", "gemini")
        chosen_name, exe = "", None
        for name in order:
            exe = agent_cli.find(name)
            if exe:
                chosen_name = name
                break
        if not exe:
            pid = "gemini_cli" if prefer == "gemini" else "cli"
            return {"ok": False, "provider": pid, "provider_id": pid, "model": "", "content": "", "parsed": {}, "tokens_estimated": 0, "tokens_used": 0, "error": "No supported CLI binary found on PATH.", "latency_ms": 0.0}
        prompt = f"{system_prompt}\n\n{user_prompt}"
        model = agent_cli.model_for(chosen_name, self.data_dir)
        if chosen_name == "claude":
            cmd = [exe, "-p"] + (["--model", model] if model else [])
        elif chosen_name == "gemini":
            cmd = [exe, "-p", "", "--output-format", "text"] + (["-m", model] if model else [])
        else:
            from .workflows import codex_safe_args
            cmd = [exe, "exec", "--skip-git-repo-check", *codex_safe_args()] + (["-m", model] if model else []) + ["-"]
        pid = "gemini_cli" if chosen_name == "gemini" else "cli"
        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                creationflags=agent_cli.FLAGS,
            )
            content = (proc.stdout or "").strip()
            toks = max(1, (len(prompt) + len(content)) // 4)
            return {
                "ok": proc.returncode == 0,
                "provider": pid,
                "provider_id": pid,
                "model": model or chosen_name,
                "content": content,
                "parsed": self._parse_json_object(content),
                "error": "" if proc.returncode == 0 else (proc.stderr or "CLI error")[:300],
                "tokens_estimated": toks,
                "tokens_used": toks if proc.returncode == 0 else 0,
                "latency_ms": round((time.time() - t0) * 1000, 2),
            }
        except (subprocess.TimeoutExpired, OSError) as exc:
            err = "CLI timeout" if isinstance(exc, subprocess.TimeoutExpired) else f"CLI error: {str(exc)[:240]}"
            return {"ok": False, "provider": pid, "provider_id": pid, "model": model or chosen_name, "content": "", "parsed": {}, "tokens_estimated": 0, "tokens_used": 0, "error": err, "latency_ms": round((time.time() - t0) * 1000, 2)}

    @classmethod
    def _post_json(
        cls,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str],
        provider: str,
        model: str,
        timeout_sec: int,
        est_tokens: int = 0,
    ) -> dict[str, Any]:
        t0 = time.time()
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))
            content = cls._extract_http_text(provider, raw)
            toks = max(est_tokens, max(1, len(content) // 4)) if content else est_tokens
            return {
                "ok": True,
                "provider": provider,
                "provider_id": provider,
                "model": model,
                "content": content,
                "parsed": cls._parse_json_object(content),
                "raw": raw,
                "tokens_estimated": toks,
                "tokens_used": toks,
                "latency_ms": round((time.time() - t0) * 1000, 2),
            }
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            return {
                "ok": False,
                "provider": provider,
                "provider_id": provider,
                "model": model,
                "content": "",
                "parsed": {},
                "tokens_estimated": 0,
                "tokens_used": 0,
                "error": str(exc)[:300],
                "latency_ms": round((time.time() - t0) * 1000, 2),
            }
