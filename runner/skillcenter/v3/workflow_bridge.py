"""Bridge upgrading live HanaMedia workflow skills (1.0.0 → 3.0.0 / 4.0.0) and syncing V3 skills to Claude Code & Codex.

When HanaMedia starts after an update (`AppServer.refresh_skills` → `Workflows.refresh_all`), this bridge:
1. Snapshots the existing `1.0.0` skill folder into Skill Registry version history (so Super Admin can diff/rollback anytime).
2. Appends a compact, managed V3.0/V4.0 upgrade block (`<!-- HANAMEDIA:skill-v3:... BEGIN/END -->`) into each workflow's
   `SKILL.md` without modifying or deleting the user's existing instructions above the block.
3. Updates `skill.json` version to `3.0.0` or `4.0.0` (never downgrading higher custom versions) and records a changelog entry.
4. Exports & syncs all enabled built-in V3.0/V4.0 standalone skills (`runner/skillcenter/v3/skills_catalog.py`) into
   `.claude/skills`, `.agents/skills`, and `~/.codex/skills` via the protected `installer.sync_skills()` mechanism
   (manual user edits on synced copies are never overwritten).

100% idempotent: running a second time when already upgraded makes zero file writes and returns 0.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .. import installer, manifest as mf
from ..registry import Registry
from .schema import render_skill_md
from .skills_catalog import builtin_skills_v3

V3_MARK = "HANAMEDIA:skill-v3"

# Exact mapping of built-in workflow skill names → (target_version, list of V3/V4 skill_ids to distill, concise upgrade note)
WORKFLOW_SKILL_UPGRADES: dict[str, tuple[str, tuple[str, ...], str]] = {
    # Kịch bản theo sườn
    "story-outline-extractor": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "script-writing-v3", "video-analysis-v3"),
        "Nâng cấp kết hợp bản cũ + Phân tích kỹ Ma trận 3 ảnh (3 ảnh = 1 prompt chi tiết) & Script/Video Analysis V3.1.",
    ),
    "story-outline-writer": (
        "4.1.0",
        ("sheet-matrix-prompt-v3", "prompt-engineering-v4", "script-writing-v3", "model-muse", "model-veo"),
        "Nâng cấp kết hợp bản cũ + Prompt theo Ma trận 3 ảnh phân tích kỹ & Prompt Engineering V4.1 (Rubric 100đ, Model Skills).",
    ),
    # Thoại phim
    "bien-kich-thoai": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "script-writing-v3", "continuity-bible-v3"),
        "Nâng cấp kết hợp bản cũ + Ma trận 3 ảnh (đồng bộ cảnh 3 khung với lời thoại) & Script Writing V3.1.",
    ),
    "kiem-duyet-thoai": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "content-quality-review-v3", "continuity-bible-v3"),
        "Nâng cấp kết hợp bản cũ + kiểm duyệt đối chiếu từng cụm Ma trận 3 ảnh & Content/Narrative QC V3.1.",
    ),
    "phan-tich-video-doi-thu": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "video-analysis-v3", "action-analysis-v3", "cinematography-v3"),
        "Nâng cấp kết hợp bản cũ + Phân tích cực kỹ từng cụm 3 ảnh trong tờ ảnh (Ảnh 1→2→3, hành động, camera, ánh sáng) V3.1.",
    ),
    "thoai-phim-workflow": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "script-writing-v3", "content-quality-review-v3"),
        "Nâng cấp kết hợp bản cũ + điều phối Thoại phim theo Ma trận 3 ảnh & Multi-Agent V3.1.",
    ),
    # Universal
    "adaptive-quality-control": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "prompt-engineering-v4", "continuity-bible-v3", "content-quality-review-v3"),
        "Nâng cấp kết hợp bản cũ + kiểm duyệt đủ 1-1 cụm Ma trận 3 ảnh, Rubric 100đ & Continuity Bible V3.1.",
    ),
    "dynamic-style-master": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "cinematography-v3", "continuity-bible-v3"),
        "Nâng cấp kết hợp bản cũ + trích xuất ánh sáng/góc máy/bố cục chuẩn từ cụm 3 ảnh & Cinematography V3.1.",
    ),
    "scene-render-router": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "model-muse", "model-veo", "model-flow", "model-seedance", "model-kling", "model-hailuo", "model-image-gen"),
        "Nâng cấp kết hợp bản cũ + định tuyến prompt Ma trận 3 ảnh tối ưu cho 7 Model AI Render V3.1.",
    ),
    "scene-script-planner": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "script-writing-v3", "continuity-bible-v3"),
        "Nâng cấp kết hợp bản cũ + lập kế hoạch phân cảnh 1-1 theo cụm Ma trận 3 ảnh & Production Bible V3.1.",
    ),
    "universal-asset-master": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "continuity-bible-v3", "model-image-gen", "mode-reference-to-video"),
        "Nâng cấp kết hợp bản cũ + chọn khung ảnh tham chiếu sắc nét nhất trong mỗi cụm 3 ảnh & Continuity Bible V3.1.",
    ),
    "universal-prompt-generator": (
        "4.1.0",
        ("sheet-matrix-prompt-v3", "prompt-engineering-v4", "cinematography-v3", "action-analysis-v3", "model-muse", "model-veo"),
        "Nâng cấp kết hợp bản cũ + Prompt theo Ma trận 3 ảnh phân tích kỹ (Ảnh 1→2→3) & Prompt Engineering Engine V4.1.",
    ),
    "universal-video-analyzer": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "video-analysis-v3", "action-analysis-v3", "cinematography-v3"),
        "Nâng cấp kết hợp bản cũ + Phân tích sâu từng cụm 3 ảnh trên tờ ảnh (hành động, góc quay, chuyển động camera) V3.1.",
    ),
    # Wildlife
    "wildlife-motion-prompt-meta": (
        "4.1.0",
        ("sheet-matrix-prompt-v3", "prompt-engineering-v4", "action-analysis-v3", "cinematography-v3", "model-muse"),
        "Nâng cấp kết hợp bản cũ + Prompt Wildlife theo Ma trận 3 ảnh phân tích cực kỹ động vật & Prompt Engineering V4.1.",
    ),
    "hanamedia-wildlife-workflow": (
        "3.1.0",
        ("sheet-matrix-prompt-v3", "video-analysis-v3", "action-analysis-v3", "continuity-bible-v3"),
        "Nâng cấp kết hợp bản cũ + điều phối Wildlife theo Ma trận 3 ảnh (3 ảnh = 1 prompt chi tiết) V3.1.",
    ),
}

# Fallback mapping by skill category for custom user-created workflow skills
CATEGORY_UPGRADES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "prompt": ("4.1.0", ("sheet-matrix-prompt-v3", "prompt-engineering-v4", "cinematography-v3"), "Nâng cấp kết hợp bản cũ + Prompt theo Ma trận 3 ảnh phân tích kỹ V4.1."),
    "analysis": ("3.1.0", ("sheet-matrix-prompt-v3", "video-analysis-v3", "action-analysis-v3"), "Nâng cấp kết hợp bản cũ + Phân tích kỹ Ma trận 3 ảnh V3.1."),
    "character": ("3.1.0", ("sheet-matrix-prompt-v3", "continuity-bible-v3", "mode-reference-to-video"), "Nâng cấp kết hợp bản cũ + chọn ảnh tham chiếu theo Ma trận 3 ảnh V3.1."),
    "content": ("3.1.0", ("sheet-matrix-prompt-v3", "script-writing-v3", "youtube-strategy-seo-v3"), "Nâng cấp kết hợp bản cũ + biên kịch & chiến lược nội dung theo Ma trận 3 ảnh V3.1."),
    "qc": ("3.1.0", ("sheet-matrix-prompt-v3", "prompt-engineering-v4", "content-quality-review-v3"), "Nâng cấp kết hợp bản cũ + QC đủ 1-1 cụm Ma trận 3 ảnh V3.1."),
    "rendering": ("3.1.0", ("sheet-matrix-prompt-v3", "model-muse", "model-veo", "model-flow"), "Nâng cấp kết hợp bản cũ + định tuyến prompt Ma trận 3 ảnh cho model render V3.1."),
    "narration": ("3.1.0", ("sheet-matrix-prompt-v3", "script-writing-v3", "content-quality-review-v3"), "Nâng cấp kết hợp bản cũ + đồng bộ lời thoại theo Ma trận 3 ảnh V3.1."),
    "system": ("3.1.0", ("sheet-matrix-prompt-v3", "continuity-bible-v3", "content-quality-review-v3"), "Nâng cấp kết hợp bản cũ + điều phối workflow Ma trận 3 ảnh V3.1."),
}


def _parse_ver(version: str) -> tuple[int, int, int]:
    m = mf.VERSION.match(str(version or ""))
    return tuple(int(x) for x in m.groups()) if m else (1, 0, 0)


def _v3_catalog_map() -> dict[str, dict[str, Any]]:
    return {s["skill_id"]: s for s in builtin_skills_v3()}


def _build_managed_v3_block(skill_name: str, target_ver: str, skill_ids: tuple[str, ...]) -> str:
    """Build a compact, high-signal managed Markdown block distilled from V3.0/V4.0 skills."""
    catalog = _v3_catalog_map()
    begin = f"<!-- {V3_MARK}:{skill_name} v{target_ver} BEGIN -->"
    end = f"<!-- {V3_MARK}:{skill_name} END -->"
    lines = [
        begin,
        f"## HanaMedia Skill Engine Upgrade (v{target_ver})",
        "",
        "Khối tri thức được đồng bộ tự động từ **HanaMedia Master Skill Engine V3.0 / Prompt Engineering V4.0**.",
        "Giữ nguyên định dạng đầu ra của workflow hiện tại; áp dụng các tiêu chuẩn chuyên môn sau:",
        "",
    ]
    for sid in skill_ids:
        sk = catalog.get(sid)
        if not sk:
            continue
        lines.append(f"### {sk['name']} (`{sid}` v{sk['version']})")
        # Keep instructions concise so combined SKILL.md stays well below MAX_SKILL_MD (200 KB)
        inst = str(sk.get("instructions") or "").strip()
        if len(inst) > 1800:
            inst = inst[:1800].rsplit("\n", 1)[0].rstrip() + "\n..."
        lines.append(inst)
        rules = list(sk.get("validation_rules") or [])[:6]
        if rules:
            lines.append("")
            lines.append("**Quy tắc kiểm tra bắt buộc:**")
            for r in rules:
                lines.append(f"- {r}")
        lines.append("")
    lines.append(end)
    return "\n".join(lines).rstrip() + "\n"


def _apply_v3_block(skill_md_path: Path, skill_name: str, target_ver: str, skill_ids: tuple[str, ...]) -> bool:
    try:
        text = skill_md_path.read_text(encoding="utf-8")
    except OSError:
        return False
    block = _build_managed_v3_block(skill_name, target_ver, skill_ids)
    start = text.find(f"<!-- {V3_MARK}:{skill_name} ")
    end_marker = f"<!-- {V3_MARK}:{skill_name} END -->"
    stop = text.find(end_marker)
    if start != -1 and stop != -1 and stop > start:
        new_text = text[:start] + block + text[stop + len(end_marker):].lstrip("\n")
    else:
        new_text = text.rstrip("\n") + "\n\n" + block
    if new_text == text or len(new_text.encode("utf-8")) > mf.MAX_SKILL_MD - 2048:
        return False
    skill_md_path.write_text(new_text, encoding="utf-8", newline="\n")
    return True


def upgrade_workflow_skills(workflows, slug: str, stop_event=None) -> int:
    """Upgrade all workflow skills under `workflows/<slug>/skills/*` to V3.0/V4.0 with 1.x backup & manifest bump.

    Returns the number of skills upgraded (0 if already up to date — idempotent).
    """
    if stop_event is not None and stop_event.is_set():
        return 0
    skills_root = workflows.root / slug / "skills"
    if not skills_root.is_dir():
        return 0
    reg = Registry(lambda: workflows.home)
    upgraded_count = 0

    for skill_md in sorted(skills_root.glob("*/SKILL.md")):
        if stop_event is not None and stop_event.is_set():
            break
        folder = skill_md.parent
        name = folder.name
        data, errors = mf.read(folder, slug)
        if errors:
            continue
        category = data.get("category") or Registry.guess_category(name)
        spec = WORKFLOW_SKILL_UPGRADES.get(name) or CATEGORY_UPGRADES.get(category)
        if not spec:
            continue
        target_ver, v3_ids, note = spec
        cur_ver = str(data.get("version") or "1.0.0")
        need_ver_bump = _parse_ver(cur_ver) < _parse_ver(target_ver)
        effective_ver = target_ver if need_ver_bump else cur_ver

        skill_id = f"{slug}/{name}"
        existing_text = skill_md.read_text(encoding="utf-8", errors="replace")
        expected_block = _build_managed_v3_block(name, effective_ver, v3_ids).strip()
        has_block = expected_block in existing_text
        if not need_ver_bump and has_block:
            continue

        try:
            existing_versions = reg.versions(skill_id)
            if not any(v.get("version") == cur_ver for v in existing_versions if isinstance(v, dict)):
                reg.snapshot(skill_id, cur_ver, f"Sao lưu tự động bản {cur_ver} trước khi nâng cấp kết hợp lên v{effective_ver}", "system")
        except Exception:
            # Never mutate live SKILL.md or bump manifest when pre-upgrade snapshot backup fails.
            continue

        md_changed = _apply_v3_block(skill_md, name, effective_ver, v3_ids) if not has_block else False
        if not has_block and not md_changed:
            # Failed to apply managed V3 block (e.g. read-only / over size limit); keep old manifest intact.
            continue
        manifest_changed = False
        if need_ver_bump or not (folder / mf.MANIFEST).is_file():
            data["version"] = effective_ver
            data["category"] = category
            data.pop("migrated", None)
            changelog = list(data.get("changelog") or [])
            if not any(c.get("version") == effective_ver for c in changelog if isinstance(c, dict)):
                changelog.append({
                    "version": effective_ver,
                    "date": time.strftime("%Y-%m-%d"),
                    "note": note,
                    "by": "HanaMedia Skill Engine V3",
                })
            data["changelog"] = changelog[-100:]
            mf.write(folder, data)
            manifest_changed = True

        if md_changed or manifest_changed:
            upgraded_count += 1
            try:
                reg.snapshot(skill_id, effective_ver, note, "system")
            except Exception:
                pass

    if upgraded_count and not (stop_event is not None and stop_event.is_set()):
        try:
            reg.scan("system")
        except Exception:
            pass
    return upgraded_count


def sync_v3_skills_to_targets(home: str | Path, sync_targets: list[tuple[str, Path]], stop_event=None) -> dict[str, Any]:
    """Export all enabled V3.0/V4.0 standalone skills (honoring registry overrides & disabled state) and sync safely."""
    import shutil
    from .registry_v3 import SkillRegistryV3

    if stop_event is not None and stop_event.is_set():
        return {"skills": 0, "copied": 0, "unchanged": 0, "conflicts": 0}
    base = Path(home)
    if not base.is_dir():
        return {"skills": 0, "copied": 0, "unchanged": 0, "conflicts": 0}
    live_root = base / "skillcenter" / "v3" / "live"
    live_root.mkdir(parents=True, exist_ok=True)
    reg3 = SkillRegistryV3(lambda: base)
    with reg3._lock:
        effective_skills = reg3._all_raw()
    skill_dirs: list[Path] = []

    for sid in sorted(effective_skills):
        if stop_event is not None and stop_event.is_set():
            return {"skills": len(skill_dirs), "copied": 0, "unchanged": 0, "conflicts": 0}
        sk = effective_skills[sid]
        folder = live_root / sid
        if not sk.get("enabled", True):
            if folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)
            continue
        folder.mkdir(parents=True, exist_ok=True)
        md_text = render_skill_md(sk)
        md_path = folder / "SKILL.md"
        if not md_path.is_file() or md_path.read_text(encoding="utf-8", errors="replace") != md_text:
            md_path.write_text(md_text, encoding="utf-8", newline="\n")
        manifest_path = folder / mf.MANIFEST
        target_manifest = {
            "id": f"skill-engine-v3/{sid}",
            "name": sid,
            "description": str(sk.get("description") or "")[:600],
            "version": str(sk.get("version") or "3.0.0"),
            "category": "prompt" if "prompt" in sid or sid.startswith(("model-", "mode-")) else "other",
            "state": "Published",
            "status": "implemented",
            "engines": ["claude", "codex", "gemini"],
            "permissions": ["read_input", "write_output"],
            "input_schema": sk.get("input_schema") if isinstance(sk.get("input_schema"), dict) else {},
            "output_schema": sk.get("output_schema") if isinstance(sk.get("output_schema"), dict) else {},
            "dependencies": list(sk.get("dependencies") or []),
            "workflow": [str(x)[:380] for x in (sk.get("workflow") or [])[:40]],
            "validation": [str(x)[:380] for x in (sk.get("validation_rules") or [])[:40]],
            "failure_handling": "",
            "tests": [],
            "changelog": [
                {"version": str(sk.get("version") or "3.0.0"), "date": time.strftime("%Y-%m-%d"), "note": "HanaMedia Skill Engine V3.0", "by": "system"}
            ],
        }
        cur_m, _ = mf.read(folder, "skill-engine-v3")
        if not manifest_path.is_file() or cur_m.get("version") != target_manifest["version"]:
            mf.write(folder, target_manifest)
        skill_dirs.append(folder)

    if stop_event is not None and stop_event.is_set():
        return {"skills": len(skill_dirs), "copied": 0, "unchanged": 0, "conflicts": 0}
    report = installer.sync_skills(
        skill_dirs,
        sync_targets,
        base / "skillcenter" / "sync.json",
        base / "skillcenter" / "backups",
        "skill-engine-v3",
    )
    copied = sum(1 for r in report if r.get("status") == "copied")
    unchanged = sum(1 for r in report if r.get("status") == "unchanged")
    conflicts = sum(1 for r in report if r.get("status") == "conflict")
    return {"skills": len(skill_dirs), "copied": copied, "unchanged": unchanged, "conflicts": conflicts}
