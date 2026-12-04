"""Engine GIẢ thay Claude Code / Codex trong test Skill Center: đọc lệnh từ stdin, làm đúng việc được giao bằng quy tắc cố
định (không có AI). Dùng để kiểm luồng của tool, KHÔNG phải kết quả AI thật."""
import json
import re
import sys
from pathlib import Path

prompt = sys.stdin.read()
home = Path.cwd()
print("FAKE ENGINE", prompt.splitlines()[0][:80])

match = re.search(r"Ghi sườn \(JSON[^)]*\) vào: (\S+)", prompt)
if match:
    (home / match.group(1)).write_text(json.dumps({
        "name": "Báo thù ba hồi", "genre": "kịch tính", "duration": 60, "source": {"title": "đoạn chat"},
        "hook": "Mở bằng cảnh mất mát", "ending": "Kết mở",
        "acts": [{"title": "Hồi 1 — Mất mát", "purpose": "giới thiệu", "events": ["mất người thân"], "share": 25},
                 {"title": "Hồi 2 — Rèn luyện", "purpose": "trưởng thành", "events": ["gặp thầy"], "share": 50},
                 {"title": "Hồi 3 — Đối đầu", "purpose": "cao trào", "events": ["trận cuối"], "share": 25}]},
        ensure_ascii=False), encoding="utf-8")

match = re.search(r"DỰ ÁN: (\S+) →", prompt)
if match:
    project = match.group(1)
    folder = home / "output" / project
    folder.mkdir(parents=True, exist_ok=True)
    skip_act3 = "BỎ-HỒI-3" in prompt
    scenes, number = [], 1
    for act, count in ((1, 2), (2, 4), (3, 0 if skip_act3 else 2)):
        for _ in range(count):
            scenes.append({"scene": number, "act": act, "title": f"Cảnh {number}", "duration": 7.5,
                           "description": "diễn biến", "dialogue": "", "camera": "medium shot", "characters": ["HERO"],
                           "prompt": f"SCENE {number} | Duration 7.5 seconds | hero walks"})
            number += 1
    (folder / f"hanamedia_{project}.json").write_text(json.dumps({
        "duration": 60, "character": "Hero", "characters": [{"code": "HERO", "name": "Hero", "description": "tall"}],
        "scenes": scenes}, ensure_ascii=False), encoding="utf-8")

match = re.search(r"- Bản ứng viên: (\S+)/SKILL\.md", prompt)
if match:
    folder = home / match.group(1)
    report = re.search(r'"name": "Lỗi ([^"]+)"', prompt).group(1)
    rule = "Không đổi màu lông nhân vật giữa các cảnh"
    skill = folder / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + f"\n## Luật rút ra từ lỗi video\n- {rule}\n", encoding="utf-8")
    data = json.loads((folder / "skill.json").read_text(encoding="utf-8"))
    data.setdefault("tests", []).append({"name": f"Lỗi {report}", "must_contain": [rule]})
    (folder / "skill.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

match = re.search(r"Ghi bản sửa vào (\S+revise\.json)", prompt)
if match:
    current = json.loads((home / re.search(r"Kịch bản hiện tại \(chỉ đọc\): (\S+)", prompt).group(1)).read_text(encoding="utf-8"))
    scenes = [dict(s) for s in current["scenes"]]
    if "BỎ-CẢNH-CUỐI" in prompt:
        scenes = scenes[:-1]
    scenes[0]["dialogue"] = "Ta sẽ trở lại."
    (home / match.group(1)).write_text(json.dumps({"summary": "Đã sửa theo yêu cầu. Hồi 1: mất mát — 2 cảnh.",
                                                   "scenes": scenes}, ensure_ascii=False), encoding="utf-8")

match = re.search(r"Ghi kết quả vào (\S+rewrite_(\d+)\.json)", prompt)
if match:
    (home / match.group(1)).write_text(json.dumps({"scene": int(match.group(2)), "prompt": "SCENE 1 | Duration 8 seconds | rewritten",
                                                   "duration": 8}), encoding="utf-8")
print("xong")
