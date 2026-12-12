"""HanaMedia Skill Engine V3.0 — Registry, Resolver, Router, Dependency, Conflict, Versioning & Evaluation.

Provides all 10 core subsystems without duplicating existing skill workflows:
1. SkillRegistryV3      5. SkillVersionManager      9. SkillRollbackManager
2. SkillResolver        6. SkillActivationEngine   10. SkillSourceRegistry (linked to github_updater)
3. SkillRouter          7. SkillConflictDetector
4. SkillDependencyManager  8. SkillEvaluationEngine
"""
from __future__ import annotations

import copy
import difflib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from .schema import (
    SEMVER_RE,
    content_digest,
    level1_metadata,
    level2_instructions,
    level3_resources,
    render_skill_md,
    scan_security,
    validate_skill_v3,
)
from .skills_catalog import builtin_skills_v3


class SkillV3Error(ValueError):
    pass


def _bump_semver(version: str, part: str = "minor") -> str:
    match = SEMVER_RE.match(str(version or "1.0.0"))
    major, minor, patch = (int(x) for x in version.split(".")) if match else (1, 0, 0)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


class SkillDependencyManager:
    """Resolves topological dependency order and detects circular dependencies."""

    @staticmethod
    def resolve_order(skills_by_id: dict[str, dict[str, Any]], requested_ids: list[str]) -> list[str]:
        order: list[str] = []
        visited: set[str] = set()
        visiting: set[str] = set()

        def visit(sid: str) -> None:
            if sid in visited:
                return
            if sid in visiting:
                raise SkillV3Error(f"Circular skill dependency detected at '{sid}'.")
            skill = skills_by_id.get(sid)
            if not skill:
                raise SkillV3Error(f"Missing dependency skill '{sid}'.")
            visiting.add(sid)
            for dep in skill.get("dependencies") or []:
                visit(dep)
            visiting.remove(sid)
            visited.add(sid)
            order.append(sid)

        for sid in requested_ids:
            visit(sid)
        return order


class SkillConflictDetector:
    """Detects contradictory rules across an active set of skills."""

    @staticmethod
    def detect(skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
        conflicts: list[dict[str, Any]] = []
        models = [s["skill_id"] for s in skills if s.get("category") == "model_specific"]
        if len(models) > 1:
            conflicts.append({
                "kind": "multiple_target_models",
                "skills": models,
                "message": f"Multiple model-specific skills active simultaneously: {', '.join(models)}. Select one target model per prompt.",
            })
        modes = [s["skill_id"] for s in skills if s.get("category") == "generation_mode"]
        if len(modes) > 1:
            conflicts.append({
                "kind": "multiple_generation_modes",
                "skills": modes,
                "message": f"Multiple generation mode skills active simultaneously: {', '.join(modes)}.",
            })
        for s in skills:
            blob = str(s.get("instructions") or "")
            if re.search(r"(?i)always\s+include\s+SCENE\s+\d+\s*\|", blob) and any(
                x["skill_id"] == "model-muse" for x in skills
            ):
                conflicts.append({
                    "kind": "label_policy_conflict",
                    "skills": [s["skill_id"], "model-muse"],
                    "message": "Skill requires labeled SCENE headers while model-muse forbids technical labels.",
                })
        return conflicts


class SkillEvaluationEngine:
    """Runs static schema, security, and embedded test_cases verification for a V3.0 skill."""

    @staticmethod
    def evaluate(skill: dict[str, Any]) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []
        schema_errors = validate_skill_v3(skill)
        checks.append({"name": "V3.0 Schema & Security", "ok": not schema_errors, "detail": "; ".join(schema_errors)})
        blob = "\n".join([
            str(skill.get("description") or ""),
            str(skill.get("instructions") or ""),
            json.dumps(skill.get("workflow") or [], ensure_ascii=False),
            json.dumps(skill.get("validation_rules") or [], ensure_ascii=False),
            json.dumps(skill.get("examples") or [], ensure_ascii=False),
        ])
        sec = scan_security(blob)
        checks.append({"name": "Prompt Injection & Safety Scan", "ok": not sec, "detail": "; ".join(sec)})
        for idx, tc in enumerate(skill.get("test_cases") or [], 1):
            if not isinstance(tc, dict):
                continue
            must = [m for m in tc.get("must_contain") or [] if m not in blob]
            forbid = [f for f in tc.get("must_not_contain") or [] if f in blob]
            ok = not must and not forbid
            detail = "; ".join(filter(None, [
                f"missing: {', '.join(must)}" if must else "",
                f"forbidden: {', '.join(forbid)}" if forbid else "",
            ]))
            checks.append({"name": str(tc.get("name") or f"test-{idx}"), "ok": ok, "detail": detail})
        passed = sum(1 for c in checks if c["ok"])
        score = round(100 * passed / max(1, len(checks)), 1)
        return {
            "skill_id": skill.get("skill_id"),
            "version": skill.get("version"),
            "ok": all(c["ok"] for c in checks),
            "score": score,
            "passed": passed,
            "total": len(checks),
            "checks": checks,
            "tested_at": time.time(),
        }


class SkillRegistryV3:
    """Persistent Skill Registry, Resolver, Router, Version Manager & Rollback Manager."""

    def __init__(self, home_getter):
        self.home_getter = home_getter if callable(home_getter) else (lambda p=Path(home_getter): p)
        self._lock = threading.RLock()
        self._builtin = {s["skill_id"]: s for s in builtin_skills_v3()}

    @property
    def root(self) -> Path:
        return Path(self.home_getter()) / "skillcenter" / "v3"

    @property
    def state_file(self) -> Path:
        return self.root / "registry_v3.json"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    def _load_state(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("overrides", {})
                data.setdefault("disabled", [])
                data.setdefault("versions", {})
                data.setdefault("test_results", {})
                return data
        except (OSError, ValueError):
            pass
        return {"overrides": {}, "disabled": [], "versions": {}, "test_results": {}}

    def _save_state(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.state_file)

    def _all_raw(self, state: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        state = state if state is not None else self._load_state()
        disabled = set(state.get("disabled") or [])
        merged: dict[str, dict[str, Any]] = {}
        for sid, skill in self._builtin.items():
            item = copy.deepcopy(skill)
            item["enabled"] = sid not in disabled
            merged[sid] = item
        for sid, custom in (state.get("overrides") or {}).items():
            if isinstance(custom, dict):
                item = copy.deepcopy(custom)
                item["enabled"] = sid not in disabled
                merged[sid] = item
        return merged

    # ---- Level 1 / 2 / 3 Progressive Disclosure Resolver ----
    def list_skills(self, query: str = "", category: str = "", enabled_only: bool = False) -> list[dict[str, Any]]:
        """Level 1 metadata listing with search & category filtering."""
        with self._lock:
            state = self._load_state()
            all_skills = self._all_raw(state)
            tests = state.get("test_results") or {}
            versions = state.get("versions") or {}
        q = query.strip().lower()
        out = []
        for sid in sorted(all_skills):
            skill = all_skills[sid]
            if category and skill.get("category") != category:
                continue
            if enabled_only and not skill.get("enabled", True):
                continue
            if q and q not in f"{sid} {skill.get('name', '')} {skill.get('description', '')} {skill.get('category', '')}".lower():
                continue
            meta = level1_metadata(skill)
            t = tests.get(sid) or {}
            meta["test_status"] = "PASS" if t.get("ok") is True else ("FAIL" if t.get("ok") is False else "UNTESTED")
            meta["quality_score"] = t.get("score")
            meta["history_count"] = len(versions.get(sid) or [])
            meta["last_updated"] = (skill.get("changelog") or [{}])[0].get("date", "")
            out.append(meta)
        return out

    def resolve(self, skill_id: str, level: int = 2) -> dict[str, Any]:
        """Load a skill at Progressive Disclosure Level 1 (metadata), 2 (instructions), or 3 (full resources)."""
        with self._lock:
            skill = self._all_raw().get(skill_id)
        if not skill:
            raise SkillV3Error(f"Skill '{skill_id}' not found.")
        if level <= 1:
            return level1_metadata(skill)
        if level == 2:
            return level2_instructions(skill)
        return level3_resources(skill)

    # ---- Router & Activation Engine (Never stuffs all skills into one prompt) ----
    def route(
        self,
        task: str,
        *,
        model: str = "",
        mode: str = "",
        include_resources: bool = False,
    ) -> dict[str, Any]:
        """Activate ONLY the minimal relevant skills + their dependencies in topological order."""
        with self._lock:
            all_skills = self._all_raw()
        enabled_skills = {sid: s for sid, s in all_skills.items() if s.get("enabled", True)}
        chosen: list[str] = []
        low_task = str(task or "").strip().lower()

        for sid, skill in enabled_skills.items():
            cond = skill.get("activation_conditions") or {}
            tasks = [t.lower() for t in (cond.get("tasks") or [])]
            if low_task and low_task in tasks:
                chosen.append(sid)
            if model and cond.get("model") == model.lower():
                chosen.append(sid)
            if mode and cond.get("mode") == mode.lower():
                chosen.append(sid)

        if not chosen and low_task:
            if "review" in low_task or "fact" in low_task or "qc" in low_task:
                chosen.append("content-quality-review-v3")
            elif "seo" in low_task or "youtube" in low_task or "thumb" in low_task:
                chosen.append("youtube-strategy-seo-v3")
            elif "analy" in low_task:
                chosen.append("video-analysis-v3")
            elif "script" in low_task:
                chosen.append("script-writing-v3")
            else:
                chosen.append("prompt-engineering-v4")

        ordered_ids = SkillDependencyManager.resolve_order(enabled_skills, list(dict.fromkeys(chosen)))
        active_full = [enabled_skills[sid] for sid in ordered_ids]
        conflicts = SkillConflictDetector.detect(active_full)
        loader = level3_resources if include_resources else level2_instructions
        return {
            "task": task,
            "model": model,
            "mode": mode,
            "active_skill_ids": ordered_ids,
            "disclosure_level": 3 if include_resources else 2,
            "skills": [loader(s) for s in active_full],
            "conflicts": conflicts,
            "skipped_count": len(enabled_skills) - len(ordered_ids),
        }

    # ---- Enable / Disable ----
    def set_enabled(self, skill_id: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            all_skills = self._all_raw(state)
            if skill_id not in all_skills:
                raise SkillV3Error(f"Skill '{skill_id}' not found.")
            disabled = set(state.get("disabled") or [])
            if enabled:
                disabled.discard(skill_id)
            else:
                disabled.add(skill_id)
            state["disabled"] = sorted(disabled)
            self._save_state(state)
        return self.resolve(skill_id, level=1)

    # ---- Version Manager & Backup-before-Upgrade ----
    def upgrade_skill(
        self,
        skill_id: str,
        updated_fields: dict[str, Any],
        *,
        actor: str = "super_admin",
        note: str = "",
        bump_part: str = "minor",
    ) -> dict[str, Any]:
        """Upgrade a skill with backup snapshot, validation, security scan, and anti-cosmetic-bump check."""
        with self._lock:
            state = self._load_state()
            all_skills = self._all_raw(state)
            current = all_skills.get(skill_id)
            if not current:
                raise SkillV3Error(f"Skill '{skill_id}' not found.")
            candidate = copy.deepcopy(current)
            for key, val in (updated_fields or {}).items():
                if key not in ("skill_id", "version", "changelog"):
                    candidate[key] = copy.deepcopy(val)
            # Refuse cosmetic version bump if functional content did not actually improve/change
            if content_digest(candidate) == content_digest(current):
                raise SkillV3Error("No functional content changes detected — refusing cosmetic version bump.")
            errors = validate_skill_v3(candidate)
            if errors:
                raise SkillV3Error("Skill validation failed: " + "; ".join(errors))
            ev = SkillEvaluationEngine.evaluate(candidate)
            if not ev["ok"]:
                raise SkillV3Error("Skill test cases failed: " + "; ".join(c["detail"] for c in ev["checks"] if not c["ok"]))

            # Backup old version before upgrading
            self._snapshot_version(state, current, actor=actor, note=f"Backup before {note or 'upgrade'}")
            new_ver = _bump_semver(current["version"], bump_part)
            candidate["version"] = new_ver
            changelog = list(current.get("changelog") or [])
            changelog.insert(0, {
                "version": new_ver,
                "date": time.strftime("%Y-%m-%d"),
                "note": str(note or "Upgraded skill content")[:400],
                "by": str(actor)[:60],
            })
            candidate["changelog"] = changelog[:50]
            state["overrides"][skill_id] = candidate
            state["test_results"][skill_id] = ev
            self._save_state(state)
            return level3_resources(candidate)

    def _snapshot_version(self, state: dict[str, Any], skill: dict[str, Any], actor: str, note: str) -> None:
        sid = skill["skill_id"]
        safe = re.sub(r"[^a-zA-Z0-9._-]", "_", sid)
        snap_dir = self.backups_dir / safe
        snap_dir.mkdir(parents=True, exist_ok=True)
        stamp = f"v{skill['version']}_{int(time.time() * 1000)}"
        snap_path = snap_dir / f"{stamp}.json"
        snap_path.write_text(json.dumps(skill, ensure_ascii=False, indent=1), encoding="utf-8")
        history = state.setdefault("versions", {}).setdefault(sid, [])
        history.append({
            "version": skill["version"],
            "sha": content_digest(skill)[:16],
            "file": str(snap_path),
            "at": time.time(),
            "by": actor,
            "note": note[:300],
        })
        state["versions"][sid] = history[-30:]

    def versions(self, skill_id: str) -> list[dict[str, Any]]:
        with self._lock:
            state = self._load_state()
            return list((state.get("versions") or {}).get(skill_id) or [])

    def compare_versions(self, skill_id: str, version_index: int = -1) -> dict[str, Any]:
        """Unified diff between a saved backup snapshot and the currently live version."""
        with self._lock:
            state = self._load_state()
            current = self._all_raw(state).get(skill_id)
            history = (state.get("versions") or {}).get(skill_id) or []
        if not current:
            raise SkillV3Error(f"Skill '{skill_id}' not found.")
        if not history:
            return {"skill_id": skill_id, "diff": "", "note": "No previous backup snapshot yet."}
        snap_meta = history[version_index]
        old = json.loads(Path(snap_meta["file"]).read_text(encoding="utf-8"))
        diff_lines = list(difflib.unified_diff(
            render_skill_md(old).splitlines(True),
            render_skill_md(current).splitlines(True),
            fromfile=f"{skill_id}@v{old['version']}",
            tofile=f"{skill_id}@v{current['version']}",
        ))
        return {
            "skill_id": skill_id,
            "from_version": old["version"],
            "to_version": current["version"],
            "diff": "".join(diff_lines),
        }

    # ---- Rollback Manager ----
    def rollback(self, skill_id: str, target_version: str | None = None, actor: str = "super_admin") -> dict[str, Any]:
        """Instant rollback to a backed-up skill version (or built-in V3 default)."""
        with self._lock:
            state = self._load_state()
            history = (state.get("versions") or {}).get(skill_id) or []
            current = self._all_raw(state).get(skill_id)
            if not current:
                raise SkillV3Error(f"Skill '{skill_id}' not found.")
            snap = None
            if target_version:
                for entry in reversed(history):
                    if entry.get("version") == target_version:
                        snap = entry
                        break
            elif history:
                snap = history[-1]
            if snap and Path(snap["file"]).is_file():
                restored = json.loads(Path(snap["file"]).read_text(encoding="utf-8"))
                self._snapshot_version(state, current, actor=actor, note=f"Snapshot before rollback to v{restored['version']}")
                state["overrides"][skill_id] = restored
            elif skill_id in self._builtin:
                self._snapshot_version(state, current, actor=actor, note="Snapshot before rollback to built-in default")
                state["overrides"].pop(skill_id, None)
                restored = copy.deepcopy(self._builtin[skill_id])
            else:
                raise SkillV3Error(f"No rollback version available for '{skill_id}'.")
            state["test_results"][skill_id] = SkillEvaluationEngine.evaluate(restored)
            self._save_state(state)
            return level3_resources(restored)

    # ---- Evaluation & Import/Export ----
    def run_tests(self, skill_id: str | None = None) -> dict[str, Any]:
        """Run quality/schema/security tests for one skill or all V3 skills."""
        with self._lock:
            state = self._load_state()
            all_skills = self._all_raw(state)
            targets = [skill_id] if skill_id else sorted(all_skills)
            results = []
            for sid in targets:
                if sid not in all_skills:
                    raise SkillV3Error(f"Skill '{sid}' not found.")
                res = SkillEvaluationEngine.evaluate(all_skills[sid])
                state["test_results"][sid] = res
                results.append(res)
            self._save_state(state)
        passed = sum(1 for r in results if r["ok"])
        avg_score = round(sum(r["score"] for r in results) / max(1, len(results)), 1)
        return {"ok": passed == len(results), "passed": passed, "total": len(results), "avg_score": avg_score, "results": results}

    def export_skill(self, skill_id: str) -> dict[str, Any]:
        skill = self.resolve(skill_id, level=3)
        return {"skill": skill, "skill_md": render_skill_md(skill)}

    def import_skill(self, payload: dict[str, Any], actor: str = "super_admin") -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise SkillV3Error("Imported skill payload must be a JSON object.")
        skill = copy.deepcopy(payload.get("skill") if isinstance(payload.get("skill"), dict) else payload)
        sec_issues = scan_security(skill)
        if sec_issues:
            raise SkillV3Error("Imported skill rejected by security scan: " + "; ".join(sec_issues))
        errors = validate_skill_v3(skill)
        if errors:
            raise SkillV3Error("Imported skill rejected: " + "; ".join(errors))
        ev = SkillEvaluationEngine.evaluate(skill)
        if not ev["ok"]:
            raise SkillV3Error("Imported skill failed tests.")
        sid = skill["skill_id"]
        with self._lock:
            state = self._load_state()
            existing = self._all_raw(state).get(sid)
            if existing:
                self._snapshot_version(state, existing, actor=actor, note="Backup before import")
            state["overrides"][sid] = skill
            state["test_results"][sid] = ev
            self._save_state(state)
        return level3_resources(skill)
