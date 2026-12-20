"""Kiểm tra kịch bản / prompt trước khi duyệt — hàm thuần (không gọi AI, không tốn lượt).

Mức độ: error (lỗi bắt buộc, chặn duyệt) · warning (cảnh báo) · suggestion (gợi ý) · passed (đạt).
Chỉ phát hiện lỗi cấu trúc; chất lượng nội dung theo ngách do Skill quyết định (không cứng trong code).
"""
from __future__ import annotations

import re

LEVELS = ("error", "warning", "suggestion", "passed")
LEVEL_TEXT = {"error": "Lỗi bắt buộc", "warning": "Cảnh báo", "suggestion": "Gợi ý", "passed": "Đạt"}
MAX_CLIP = 10          # một clip thường tối đa 8–10 giây (cùng ngưỡng với backend scene_problems)
MAX_REFS = 10
LONG_PROMPT = 1500


def _norm(text):
    return re.sub(r"\W+", " ", str(text or "").lower()).strip()


def _num(v):
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def run_checks(scenes):
    """Trả {"findings":[{scene,level,code,message}], "counts":{error,warning,suggestion,passed}, "per_scene":{n:level}}"""
    findings = []

    def add(n, level, code, msg):
        findings.append({"scene": n, "level": level, "code": code, "message": msg})

    seen = {}
    numbers = []
    for i, s in enumerate(scenes):
        n = int(s.get("scene") or i + 1)
        numbers.append(n)
        prompt = " ".join(str(s.get("prompt") or "").split())
        if not prompt:
            add(n, "error", "missing_prompt", "Thiếu prompt.")
        else:
            key = _norm(prompt)
            if key in seen:
                add(n, "warning", "duplicate_prompt", f"Prompt trùng với cảnh {seen[key]}.")
            else:
                seen[key] = n
            if len(prompt) > LONG_PROMPT:
                add(n, "suggestion", "long_prompt", f"Prompt dài {len(prompt)} ký tự — nên rút gọn để model theo sát.")
        dur = _num(s.get("duration"))
        if s.get("duration") not in (None, "") and dur is None:
            add(n, "warning", "bad_duration", "Thời lượng không phải số dương.")
        elif dur is not None and dur > MAX_CLIP:
            add(n, "warning", "long_duration", f"Dài {dur:g} giây (một clip thường tối đa {MAX_CLIP} giây).")
        elif dur is None and prompt:
            add(n, "suggestion", "no_duration", "Chưa ghi thời lượng (sẽ dùng thời lượng chọn ở Tạo video hàng loạt).")
        refs = s.get("images") or []
        if len(refs) > MAX_REFS:
            add(n, "error", "too_many_refs", f"{len(refs)} ảnh tham chiếu — tối đa {MAX_REFS}.")
        if s.get("characters") and not refs:
            add(n, "suggestion", "no_refs", "Có nhân vật nhưng chưa gắn ảnh tham chiếu — nhân vật có thể không nhất quán.")
    # thứ tự / mã cảnh
    if numbers != list(range(1, len(numbers) + 1)):
        add(0, "error", "scene_order", "Mã / thứ tự cảnh không liên tục 1…n (cảnh bị thiếu hoặc lặp số).")
    dup = {n for n in numbers if numbers.count(n) > 1}
    if dup:
        add(0, "error", "scene_code_dup", "Trùng mã cảnh: " + ", ".join(f"{d:03d}" for d in sorted(dup)[:10]) + ".")
    # nhất quán: tên nhân vật xuất hiện nhưng cảnh liền trước/sau không có (gợi ý nhẹ)
    names = {str(c).strip() for s in scenes for c in (s.get("characters") or []) if str(c).strip()}
    for name in sorted(names):
        idx = [int(s.get("scene") or i + 1) for i, s in enumerate(scenes) if name in (s.get("characters") or [])]
        if len(idx) == 1 and len(scenes) > 3:
            add(idx[0], "suggestion", "single_character", f"Nhân vật «{name}» chỉ xuất hiện ở một cảnh — kiểm tra có gõ nhầm tên không.")
    rank = {"error": 3, "warning": 2, "suggestion": 1}
    per_scene = {}
    for f in findings:
        if f["scene"]:
            per_scene[f["scene"]] = max(per_scene.get(f["scene"], "passed"), f["level"], key=lambda x: rank.get(x, 0))
    clean = sum(1 for n in numbers if per_scene.get(n, "passed") in ("passed", "suggestion"))
    counts = {"error": sum(f["level"] == "error" for f in findings), "warning": sum(f["level"] == "warning" for f in findings),
              "suggestion": sum(f["level"] == "suggestion" for f in findings), "passed": clean}
    findings.sort(key=lambda f: (-rank.get(f["level"], 0), f["scene"]))
    return {"findings": findings, "counts": counts, "per_scene": per_scene}
