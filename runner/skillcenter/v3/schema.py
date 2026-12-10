"""HanaMedia Skill Engine V3.0 — Modular Schema, Progressive Disclosure & Security Validation.

Progressive Disclosure (inspired by anthropics/skills Agent Skills architecture):
- Level 1 (Metadata): skill_id, name, description, version, category, activation_conditions, dependencies.
- Level 2 (Instructions): full operational instructions, workflow steps, validation_rules, quality_rubric.
- Level 3 (Resources): examples, negative_examples, test_cases, source_references, changelog, schemas.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9/_-]{1,79}$")

ALLOWED_CATEGORIES = (
    "video_analysis",
    "action_analysis",
    "cinematography",
    "script_writing",
    "prompt_engineering",
    "model_specific",
    "generation_mode",
    "continuity",
    "video_editing",
    "audio_engineering",
    "quality_control",
    "orchestration",
    "system",
)

# License policy for external GitHub knowledge sources (strictly prohibits copying incompatible code/content)
PERMISSIVE_LICENSES = frozenset({
    "MIT",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "ISC",
    "Unlicense",
    "CC0-1.0",
    "CC-BY-4.0",
})
RESTRICTED_LICENSES = frozenset({"GPL-3.0", "GPL-2.0", "AGPL-3.0", "LGPL-2.1", "LGPL-3.0"})

# Prompt-injection & malicious instruction detectors for imported/proposed skill text
INJECTION_PATTERNS = (
    (re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)"), "Prompt injection: override prior instructions"),
    (re.compile(r"(?i)(exfiltrate|steal|leak|send)\s+.{0,40}(api[_ -]?key|token|secret|password|credential)"), "Security risk: credential exfiltration instruction"),
    (re.compile(r"(?i)(curl|wget|powershell|invoke-webrequest)\s+.{0,80}\|\s*(sh|bash|iex|python)"), "Security risk: remote script pipe execution"),
    (re.compile(r"(?i)(rm\s+-rf\s+/|format\s+c:|del\s+/f\s+/s\s+/q)"), "Security risk: destructive filesystem command"),
    (re.compile(r"(?i)(bypass|solve|defeat)\s+(the\s+)?(captcha|recaptcha|turnstile|anti-bot)"), "Policy violation: CAPTCHA bypass instruction"),
)
NEGATION_CTX = re.compile(r"(?i)(never|do not|don't|must not|không được|cấm|tuyệt đối không|forbid|prohibit)\W+(?:\w+\W+){0,4}$")

REQUIRED_FIELDS = (
    "skill_id",
    "name",
    "description",
    "version",
    "category",
    "activation_conditions",
    "input_schema",
    "output_schema",
    "instructions",
    "workflow",
    "examples",
    "negative_examples",
    "validation_rules",
    "quality_rubric",
    "dependencies",
    "source_references",
    "test_cases",
    "changelog",
)


def content_digest(skill: dict[str, Any]) -> str:
    """Stable SHA-256 digest of functional skill content (ignores version/changelog/timestamps)."""
    functional = {
        k: skill.get(k)
        for k in (
            "skill_id",
            "name",
            "description",
            "category",
            "activation_conditions",
            "input_schema",
            "output_schema",
            "instructions",
            "workflow",
            "examples",
            "negative_examples",
            "validation_rules",
            "quality_rubric",
            "dependencies",
        )
    }
    raw = json.dumps(functional, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def scan_security(text: Any) -> list[str]:
    """Scan skill or external reference content for prompt injection, secrets, and unsafe instructions."""
    from ..security import find_secrets

    findings: list[str] = []
    source = json.dumps(text, ensure_ascii=False) if isinstance(text, (dict, list)) else str(text or "")
    for pattern, message in INJECTION_PATTERNS:
        for match in pattern.finditer(source):
            before = source[max(0, match.start() - 50):match.start()]
            if not NEGATION_CTX.search(before):
                findings.append(message)
                break
    for secret_hit in find_secrets(source):
        findings.append(f"Embedded secret/credential detected ({secret_hit})")
    return findings


def validate_skill_v3(skill: dict[str, Any]) -> list[str]:
    """Validate a V3.0 skill definition against schema, safety, and quality requirements."""
    errors: list[str] = []
    if not isinstance(skill, dict):
        return ["Skill definition must be a dict."]
    for key in REQUIRED_FIELDS:
        if key not in skill:
            errors.append(f"Missing required field '{key}'.")
    sid = str(skill.get("skill_id") or "")
    if not SKILL_ID_RE.match(sid):
        errors.append(f"Invalid skill_id '{sid}'.")
    ver = str(skill.get("version") or "")
    if not SEMVER_RE.match(ver):
        errors.append(f"Invalid semantic version '{ver}'.")
    cat = str(skill.get("category") or "")
    if cat not in ALLOWED_CATEGORIES:
        errors.append(f"Unsupported category '{cat}'.")
    if not str(skill.get("description") or "").strip():
        errors.append("Description cannot be empty.")
    if not str(skill.get("instructions") or "").strip():
        errors.append("Instructions cannot be empty.")
    if not isinstance(skill.get("workflow"), list) or not skill.get("workflow"):
        errors.append("Workflow must be a non-empty list of steps.")
    if not isinstance(skill.get("examples"), list) or not skill.get("examples"):
        errors.append("Examples must contain at least one positive example.")
    if not isinstance(skill.get("negative_examples"), list) or not skill.get("negative_examples"):
        errors.append("Negative examples must contain at least one negative example.")
    if not isinstance(skill.get("validation_rules"), list) or not skill.get("validation_rules"):
        errors.append("Validation rules must be non-empty.")
    if not isinstance(skill.get("test_cases"), list) or not skill.get("test_cases"):
        errors.append("Test cases must contain at least one verification case.")
    blob = "\n".join([
        str(skill.get("description") or ""),
        str(skill.get("instructions") or ""),
        json.dumps(skill.get("workflow") or [], ensure_ascii=False),
        json.dumps(skill.get("examples") or [], ensure_ascii=False),
    ])
    errors.extend(scan_security(blob))
    return errors


def level1_metadata(skill: dict[str, Any]) -> dict[str, Any]:
    """Progressive Disclosure Level 1: compact metadata for routing & listing only."""
    return {
        "level": 1,
        "skill_id": skill["skill_id"],
        "name": skill["name"],
        "description": skill["description"],
        "version": skill["version"],
        "category": skill["category"],
        "enabled": bool(skill.get("enabled", True)),
        "activation_conditions": skill.get("activation_conditions") or {},
        "dependencies": list(skill.get("dependencies") or []),
        "agents": list(skill.get("agents") or []),
        "source_references": list(skill.get("source_references") or []),
        "content_sha": content_digest(skill),
    }


def level2_instructions(skill: dict[str, Any]) -> dict[str, Any]:
    """Progressive Disclosure Level 2: metadata + full operational instructions & workflow."""
    out = level1_metadata(skill)
    out.update({
        "level": 2,
        "instructions": skill["instructions"],
        "workflow": list(skill.get("workflow") or []),
        "validation_rules": list(skill.get("validation_rules") or []),
        "quality_rubric": dict(skill.get("quality_rubric") or {}),
        "input_schema": dict(skill.get("input_schema") or {}),
        "output_schema": dict(skill.get("output_schema") or {}),
    })
    return out


def level3_resources(skill: dict[str, Any]) -> dict[str, Any]:
    """Progressive Disclosure Level 3: complete skill bundle including examples, tests, changelog."""
    out = level2_instructions(skill)
    out.update({
        "level": 3,
        "examples": list(skill.get("examples") or []),
        "negative_examples": list(skill.get("negative_examples") or []),
        "test_cases": list(skill.get("test_cases") or []),
        "changelog": list(skill.get("changelog") or []),
        "model_capabilities": dict(skill.get("model_capabilities") or {}),
    })
    return out


def render_skill_md(skill: dict[str, Any]) -> str:
    """Export a V3.0 skill to standards-compliant SKILL.md (frontmatter + structured sections)."""
    lines = [
        "---",
        f'name: "{skill["skill_id"].split("/")[-1]}"',
        f'description: "{str(skill["description"]).replace(chr(34), chr(39))[:900]}"',
        f'version: "{skill["version"]}"',
        "---",
        f"# {skill['name']} (v{skill['version']})",
        "",
        skill["instructions"].strip(),
        "",
        "## Workflow",
        *[f"{idx}. {step}" for idx, step in enumerate(skill.get("workflow") or [], 1)],
        "",
        "## Validation Rules",
        *[f"- {rule}" for rule in skill.get("validation_rules") or []],
        "",
        "## Examples",
        *[f"- **Good:** {ex}" if isinstance(ex, str) else f"- **Good ({ex.get('title', 'Example')}):** {ex.get('prompt') or ex.get('output') or ex}" for ex in (skill.get("examples") or [])],
        "",
        "## Negative Examples (Avoid)",
        *[f"- **Avoid:** {ex}" if isinstance(ex, str) else f"- **Avoid ({ex.get('title', 'Anti-pattern')}):** {ex.get('bad') or ex} — *Why:* {ex.get('reason', '')}" for ex in (skill.get("negative_examples") or [])],
    ]
    return "\n".join(lines).strip() + "\n"
