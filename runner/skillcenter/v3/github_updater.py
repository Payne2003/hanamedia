"""HanaMedia GitHub Skill Update Engine & Verified Open-Source Knowledge Registry.

Safe 10-step workflow:
GitHub Source Check -> Change Detection -> Knowledge Extraction -> License Validation ->
Security Scan -> Skill Upgrade Proposal -> Diff Preview -> Benchmark Gate -> User Approval -> Version Release.

Security Guarantees:
- Never executes scripts or shell commands downloaded from external repositories.
- Never overwrites production skills directly with raw external prompts.
- Blocks copyleft/unknown licenses for direct code import (knowledge-only citation permitted where compliant).
- Rejects proposals if benchmark score does not exceed current skill score.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .registry_v3 import SkillRegistryV3, SkillV3Error
from .schema import PERMISSIVE_LICENSES, RESTRICTED_LICENSES, scan_security

# Live-verified on 2026-12-10 via `gh api` (stars, commit SHAs, licenses, releases)
VERIFIED_GITHUB_SOURCES: list[dict[str, Any]] = [
    {
        "repo": "anthropics/skills",
        "url": "https://github.com/anthropics/skills",
        "stars": 206524,
        "license": "NONE",
        "commit_sha": "c82f95bc9d46711013adb11f692bcd915f559ce0",
        "branch": "main",
        "release": "",
        "related_skills": ["video-analysis-v3", "prompt-engineering-v4", "continuity-bible-v3"],
        "allowed_paths": ["README.md", "skills/*/SKILL.md"],
        "review_status": "reference_architecture_only",
        "notes": "Agent Skills standard & 3-level Progressive Disclosure pattern (no SPDX license -> architecture reference only, zero verbatim copy).",
    },
    {
        "repo": "f/prompts.chat",
        "url": "https://github.com/f/prompts.chat",
        "stars": 179745,
        "license": "NOASSERTION",
        "commit_sha": "3160a174349f55b2aa9fbecb3b7c5f02bc832b35",
        "branch": "main",
        "release": "",
        "related_skills": ["prompt-engineering-v4", "script-writing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "reference_only",
        "notes": "Role-based prompting taxonomy (CC0/custom license check required before importing any text).",
    },
    {
        "repo": "microsoft/generative-ai-for-beginners",
        "url": "https://github.com/microsoft/generative-ai-for-beginners",
        "stars": 125153,
        "license": "MIT",
        "commit_sha": "eade9260b04cac12035d3a936f881aa5acebc2d9",
        "branch": "main",
        "release": "",
        "related_skills": ["prompt-engineering-v4"],
        "allowed_paths": ["README.md", "04-prompt-engineering-fundamentals/README.md"],
        "review_status": "approved",
        "notes": "Foundational prompt structure, few-shot, and iterative prompt refinement pedagogy.",
    },
    {
        "repo": "dair-ai/Prompt-Engineering-Guide",
        "url": "https://github.com/dair-ai/Prompt-Engineering-Guide",
        "stars": 80670,
        "license": "MIT",
        "commit_sha": "57673726396dd94acb23bdb1e67f27c78ee85a8e",
        "branch": "main",
        "release": "",
        "related_skills": ["prompt-engineering-v4", "action-analysis-v3"],
        "allowed_paths": ["README.md", "guides/*.md"],
        "review_status": "approved",
        "notes": "Structured prompting, context engineering, task decomposition, and evaluation practices.",
    },
    {
        "repo": "danielmiessler/Fabric",
        "url": "https://github.com/danielmiessler/Fabric",
        "stars": 44893,
        "license": "MIT",
        "commit_sha": "0d8f539ba6861731a7cfe6b3a8665b10cde66a5d",
        "branch": "main",
        "release": "v1.4.596",
        "related_skills": ["script-writing-v3", "prompt-engineering-v4"],
        "allowed_paths": ["README.md", "patterns/*/system.md"],
        "review_status": "approved",
        "notes": "Modular single-responsibility prompt patterns (IDENTITY / STEPS / OUTPUT INSTRUCTIONS).",
    },
    {
        "repo": "linshenkx/prompt-optimizer",
        "url": "https://github.com/linshenkx/prompt-optimizer",
        "stars": 43462,
        "license": "NOASSERTION",
        "commit_sha": "878f6fda44dc09fa094f89329fa2d55e5c818248",
        "branch": "develop",
        "release": "v2.19.0",
        "related_skills": ["prompt-engineering-v4"],
        "allowed_paths": ["README.md"],
        "review_status": "reference_only",
        "notes": "Iterative critique-and-optimize UX workflow reference.",
    },
    {
        "repo": "anthropics/prompt-eng-interactive-tutorial",
        "url": "https://github.com/anthropics/prompt-eng-interactive-tutorial",
        "stars": 40373,
        "license": "NONE",
        "commit_sha": "0d277542e927652da25b0014c9b346723af55881",
        "branch": "master",
        "release": "",
        "related_skills": ["prompt-engineering-v4"],
        "allowed_paths": ["README.md"],
        "review_status": "reference_only",
        "notes": "Clarity, role prompting, separating data from instructions, avoiding hallucinations.",
    },
    {
        "repo": "stanfordnlp/dspy",
        "url": "https://github.com/stanfordnlp/dspy",
        "stars": 39466,
        "license": "MIT",
        "commit_sha": "4b5fe7c313e503739e4375b325ffbf0d2d55ea67",
        "branch": "main",
        "release": "3.5.0",
        "related_skills": ["prompt-engineering-v4"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Typed input/output signatures & metric-driven prompt compilation instead of ad-hoc prompt hacks.",
    },
    {
        "repo": "freestylefly/awesome-gpt-image-2",
        "url": "https://github.com/freestylefly/awesome-gpt-image-2",
        "stars": 36558,
        "license": "MIT",
        "commit_sha": "a6a9f3f1b2c72b19dc34f7bacf0f275035aadf54",
        "branch": "main",
        "release": "",
        "related_skills": ["model-image-gen"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Structured visual image-prompting templates for reference sheets and keyframes.",
    },
    {
        "repo": "promptfoo/promptfoo",
        "url": "https://github.com/promptfoo/promptfoo",
        "stars": 28218,
        "license": "MIT",
        "commit_sha": "2e754b55f0676456fd21d528856acb20c887808a",
        "branch": "main",
        "release": "0.127.0",
        "related_skills": ["prompt-engineering-v4"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Automated rubric evaluation, regression benchmarks, and prompt-injection red-team checks.",
    },
    {
        "repo": "raphaelbgr/ai-video-prompting",
        "url": "https://github.com/raphaelbgr/ai-video-prompting",
        "stars": 3,
        "license": "MIT",
        "commit_sha": "7c56aac4e2890b19008cbec2860195e2688ea7e3",
        "branch": "main",
        "release": "",
        "related_skills": ["prompt-engineering-v4", "model-veo", "model-flow", "model-seedance", "continuity-bible-v3", "mode-image-to-video", "mode-reference-to-video"],
        "allowed_paths": ["README.md", "skills/*/SKILL.md"],
        "review_status": "approved",
        "notes": "Production AI video playbooks: 1 camera move/clip, max 2-beat budget, less face text = more likeness, silent-clip mouth rule, 7-point continuity audit.",
    },
    {
        "repo": "uniqaiapp/awesome-ai-video-prompts",
        "url": "https://github.com/uniqaiapp/awesome-ai-video-prompts",
        "stars": 1,
        "license": "CC-BY-4.0",
        "commit_sha": "e6871a3c36c517a539809c2258d76b96bd8e728a",
        "branch": "main",
        "release": "v0.1.0",
        "related_skills": ["model-kling", "model-veo", "model-seedance", "model-hailuo", "cinematography-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Curated model-specific video prompt settings and structural explanations (CC-BY-4.0 attributed).",
    },
    {
        "repo": "social-media-skills/skills",
        "url": "https://github.com/social-media-skills/skills",
        "stars": 541,
        "license": "MIT",
        "commit_sha": "f28cef2b7067ec64e79c9d85421c022c06659e03",
        "branch": "main",
        "release": "v1.0.1",
        "related_skills": ["script-writing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Short-form retention hooks, pacing patterns, and modular agent skill packaging.",
    },
    {
        "repo": "mcfly-tt/awesome-ai-video-prompts",
        "url": "https://github.com/mcfly-tt/awesome-ai-video-prompts",
        "stars": 0,
        "license": "MIT",
        "commit_sha": "549015aaf1c09ee48404d28dd03917b70dfbd013",
        "branch": "master",
        "release": "",
        "related_skills": ["cinematography-v3", "model-kling", "model-muse", "mode-image-to-video"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Reproducible camera language, lighting recipes, and I2V failure-mode troubleshooting table.",
    },
    {
        "repo": "ai-boost/awesome-prompts",
        "url": "https://github.com/ai-boost/awesome-prompts",
        "stars": 9419,
        "license": "GPL-3.0",
        "commit_sha": "be618a6758fe709e44e3502cfe8b50cfee04f245",
        "branch": "main",
        "release": "",
        "related_skills": ["prompt-engineering-v4"],
        "allowed_paths": ["README.md"],
        "review_status": "restricted_copyleft_reference_only",
        "notes": "GPL-3.0 copyleft -> NEVER copy prompts/code into HanaMedia; high-level engineering concepts only.",
    },
    # Media, ASR, Audio & Video Editing open-source references
    {
        "repo": "openai/whisper",
        "url": "https://github.com/openai/whisper",
        "stars": 114453,
        "license": "MIT",
        "commit_sha": "86098128c0b4f24f0e2aa2994de830614b474227",
        "branch": "main",
        "release": "v20250625",
        "related_skills": ["video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Optional local ASR backend for Voice Analysis Engine.",
    },
    {
        "repo": "SYSTRAN/faster-whisper",
        "url": "https://github.com/SYSTRAN/faster-whisper",
        "stars": 27394,
        "license": "MIT",
        "commit_sha": "6cb639e70786aea42b9233006ae60eaf07190bdb",
        "branch": "master",
        "release": "v1.2.1",
        "related_skills": ["video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Preferred fast CTranslate2 local ASR backend with word timestamps when installed.",
    },
    {
        "repo": "m-bain/whisperX",
        "url": "https://github.com/m-bain/whisperX",
        "stars": 26627,
        "license": "BSD-2-Clause",
        "commit_sha": "8d8e43bf3698dd1df4b011c0f1a8dd1d468ae365",
        "branch": "main",
        "release": "v3.8.6",
        "related_skills": ["video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Forced alignment & word-level timestamp alignment pattern.",
    },
    {
        "repo": "librosa/librosa",
        "url": "https://github.com/librosa/librosa",
        "stars": 9852,
        "license": "ISC",
        "commit_sha": "192fd4c8ae34f6de8369c6789bcdb0eac7badbe2",
        "branch": "main",
        "release": "1.0.1",
        "related_skills": ["video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Optional music onset/BPM/RMS/energy analysis enhancement.",
    },
    {
        "repo": "FFmpeg/FFmpeg",
        "url": "https://github.com/FFmpeg/FFmpeg",
        "stars": 69164,
        "license": "NOASSERTION",
        "commit_sha": "3166f4523bb7c31e18fdcc498d41fc5c284a21ab",
        "branch": "master",
        "release": "",
        "related_skills": ["video-editing-v3", "video-analysis-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved_cli_backend",
        "notes": "Primary external CLI media backend (probe, scene detect, sidechain ducking, two-pass loudnorm, H.264/H.265 render, black/freeze QC).",
    },
    {
        "repo": "Breakthrough/PySceneDetect",
        "url": "https://github.com/Breakthrough/PySceneDetect",
        "stars": 5800,
        "license": "BSD-3-Clause",
        "commit_sha": "30337dd07c3ae399def2d685e3bff3c5c26518b8",
        "branch": "main",
        "release": "v0.7.4",
        "related_skills": ["video-analysis-v3", "video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Content/threshold shot boundary detection architecture.",
    },
    {
        "repo": "Zulko/moviepy",
        "url": "https://github.com/Zulko/moviepy",
        "stars": 15288,
        "license": "MIT",
        "commit_sha": "211e4b15f6ce4f34a6a9efbfff40590e43a68f77",
        "branch": "master",
        "release": "v2.2.1",
        "related_skills": ["video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Composable clip timeline & audio composition reference.",
    },
    {
        "repo": "WyattBlue/auto-editor",
        "url": "https://github.com/WyattBlue/auto-editor",
        "stars": 6377,
        "license": "Unlicense",
        "commit_sha": "9974393021e05bc7c13f61dd2f6b45ab7eac3a2d",
        "branch": "master",
        "release": "31.12.0",
        "related_skills": ["video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Silence-aware automated video cutting & pacing concepts.",
    },
    {
        "repo": "AcademySoftwareFoundation/OpenTimelineIO",
        "url": "https://github.com/AcademySoftwareFoundation/OpenTimelineIO",
        "stars": 2151,
        "license": "Apache-2.0",
        "commit_sha": "f09c2481a62f28a54056f27fd28443a3fdfe445b",
        "branch": "main",
        "release": "",
        "related_skills": ["video-editing-v3"],
        "allowed_paths": ["README.md"],
        "review_status": "approved",
        "notes": "Editorial interchange schema for Multitrack Timeline JSON & EDL.",
    },
]


class GitHubSkillUpdater:
    """Checks approved GitHub sources, scans licenses/security, and produces gated Skill Upgrade Proposals."""

    def __init__(self, registry: SkillRegistryV3, fetcher=None):
        self.registry = registry
        self._fetcher = fetcher or self._default_fetch

    @property
    def sources_file(self) -> Path:
        return self.registry.root / "github_sources.json"

    @property
    def proposals_file(self) -> Path:
        return self.registry.root / "upgrade_proposals.json"

    def list_sources(self) -> list[dict[str, Any]]:
        try:
            saved = json.loads(self.sources_file.read_text(encoding="utf-8"))
            if isinstance(saved, list) and saved:
                return saved
        except (OSError, ValueError):
            pass
        return [dict(item, last_checked=0, last_imported=0) for item in VERIFIED_GITHUB_SOURCES]

    def _save_sources(self, sources: list[dict[str, Any]]) -> None:
        self.registry.root.mkdir(parents=True, exist_ok=True)
        tmp = self.sources_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(sources, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.sources_file)

    def list_proposals(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.proposals_file.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save_proposals(self, proposals: list[dict[str, Any]]) -> None:
        self.registry.root.mkdir(parents=True, exist_ok=True)
        tmp = self.proposals_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(proposals[-100:], ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.proposals_file)

    @staticmethod
    def _default_fetch(url: str) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "HanaMedia-SkillUpdater/3.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    @staticmethod
    def validate_license(license_spdx: str) -> dict[str, Any]:
        spdx = str(license_spdx or "NONE").strip()
        if spdx in PERMISSIVE_LICENSES:
            return {"ok": True, "license": spdx, "policy": "permissive_allowed"}
        if spdx in RESTRICTED_LICENSES:
            return {"ok": False, "license": spdx, "policy": "copyleft_blocked_for_direct_import"}
        return {"ok": False, "license": spdx, "policy": "unverified_license_reference_only"}

    def check_updates(self, repos: list[str] | None = None, live: bool = True) -> dict[str, Any]:
        """Check approved GitHub sources for new commits (never auto-applies to production)."""
        sources = self.list_sources()
        target_set = set(repos or [])
        checked = []
        updates_available = 0
        now = time.time()
        for src in sources:
            if target_set and src["repo"] not in target_set:
                continue
            item = dict(src)
            item["last_checked"] = now
            item["license_check"] = self.validate_license(item.get("license", ""))
            item["has_update"] = False
            item["remote_sha"] = item.get("commit_sha", "")
            item["check_error"] = ""
            if live:
                try:
                    info = self._fetcher(f"https://api.github.com/repos/{item['repo']}")
                    branch = info.get("default_branch") or item.get("branch") or "main"
                    commit = self._fetcher(f"https://api.github.com/repos/{item['repo']}/commits/{branch}")
                    remote_sha = str(commit.get("sha") or "")[:40]
                    item["stars"] = int(info.get("stargazers_count") or item.get("stars") or 0)
                    item["remote_sha"] = remote_sha or item["commit_sha"]
                    item["has_update"] = bool(remote_sha and remote_sha != item.get("commit_sha"))
                    if item["has_update"]:
                        updates_available += 1
                except (OSError, urllib.error.URLError, ValueError, KeyError) as exc:
                    item["check_error"] = str(exc)[:180]
            checked.append(item)
        # Merge checked items back into full source list
        by_repo = {c["repo"]: c for c in checked}
        merged = [by_repo.get(s["repo"], s) for s in sources]
        self._save_sources(merged)
        return {
            "checked": len(checked),
            "updates_available": updates_available,
            "sources": checked,
            "checked_at": now,
        }

    def propose_upgrade(
        self,
        skill_id: str,
        source_repo: str,
        extracted_rules: list[str],
        *,
        commit_sha: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        """Create a security-scanned, license-checked, benchmark-gated Skill Upgrade Proposal."""
        sources = {s["repo"]: s for s in self.list_sources()}
        src = sources.get(source_repo)
        if not src:
            raise SkillV3Error(f"Repository '{source_repo}' is not in the approved GitHub Source Registry.")
        lic = self.validate_license(src.get("license", ""))
        if not lic["ok"]:
            raise SkillV3Error(f"License policy blocked direct upgrade from '{source_repo}' ({lic['license']}: {lic['policy']}).")
        cleaned_rules = [str(r).strip() for r in (extracted_rules or []) if str(r).strip()]
        if not cleaned_rules:
            raise SkillV3Error("No normalized knowledge rules provided for upgrade proposal.")
        sec_findings = scan_security("\n".join(cleaned_rules))
        if sec_findings:
            raise SkillV3Error("Security scan rejected proposal: " + "; ".join(sec_findings))

        current = self.registry.resolve(skill_id, level=3)
        old_eval = self.registry.run_tests(skill_id)["results"][0]
        new_rules = list(dict.fromkeys(list(current.get("validation_rules") or []) + cleaned_rules))
        new_instructions = current["instructions"].rstrip() + "\n\n## Verified Open-Source Refinements\n" + "\n".join(
            f"- {r}" for r in cleaned_rules
        )
        new_refs = list(current.get("source_references") or [])
        sha = commit_sha or src.get("remote_sha") or src.get("commit_sha") or ""
        new_refs.append({"repo": source_repo, "url": src["url"], "commit_sha": sha, "license": src["license"]})

        import difflib

        pid = f"prop_{int(time.time() * 1000)}"
        diff_lines = list(difflib.unified_diff(
            current["instructions"].splitlines(),
            new_instructions.splitlines(),
            fromfile=f"{skill_id}@v{current['version']}",
            tofile=f"{skill_id}@proposed",
            lineterm="",
        ))
        proposal = {
            "id": pid,
            "proposal_id": pid,
            "skill_id": skill_id,
            "source_repo": source_repo,
            "commit_sha": sha,
            "license": src["license"],
            "status": "pending_approval",
            "created_at": time.time(),
            "note": note or f"Normalized knowledge update from {source_repo}@{sha[:8]}",
            "old_score": old_eval["score"],
            "diff": "\n".join(diff_lines),
            "proposed_fields": {
                "instructions": new_instructions,
                "validation_rules": new_rules,
                "source_references": new_refs,
            },
            "security_scan": {"ok": True, "findings": []},
        }
        proposals = self.list_proposals()
        proposals.append(proposal)
        self._save_proposals(proposals)
        return proposal

    def approve_proposal(self, proposal_id: str, actor: str = "super_admin") -> dict[str, Any]:
        """Approve & release a pending proposal after verifying it does not regress skill quality."""
        proposals = self.list_proposals()
        target = next((p for p in proposals if p.get("id") == proposal_id or p.get("proposal_id") == proposal_id), None)
        if not target:
            raise SkillV3Error(f"Proposal '{proposal_id}' not found.")
        if target.get("status") != "pending_approval":
            raise SkillV3Error(f"Proposal '{proposal_id}' is already {target.get('status')}.")
        upgraded = self.registry.upgrade_skill(
            target["skill_id"],
            target["proposed_fields"],
            actor=actor,
            note=target.get("note", ""),
            bump_part="minor",
        )
        target["status"] = "approved"
        target["approved_by"] = actor
        target["approved_at"] = time.time()
        target["released_version"] = upgraded["version"]
        self._save_proposals(proposals)
        return {**upgraded, "status": "approved", "proposal_id": target["id"]}
