"""Workflow "Kịch bản theo sườn": bộ kỹ năng gốc (tách sườn theo hồi, viết kịch bản mới theo sườn).

Sườn lưu ở <HanaMedia>/outlines/<tên-sườn>/outline.json (+ outline.md dễ đọc) — xem runner/skillcenter/outlines.py.
"""
SLUG = "kich-ban"
# Bản gốc cũ chưa sửa tay (prompt «SCENE n | Duration…») → tool nâng lên bản mới; bản đã sửa tay giữ nguyên.
UPGRADES = {f"story-outline-writer/SKILL.md": ("90a1aa900cfca7dc", "df6d40c652e32a77", "39dc713484c4ef7b")}
EXTRACTOR = "story-outline-extractor"
WRITER = "story-outline-writer"

WORKFLOW = {
    "name": "Kịch bản theo sườn", "builtin": True,
    "command": f"Chạy {WRITER}",
    "description": "Sườn kịch bản theo hồi (học từ truyện / video / đoạn chat) → kịch bản mới bám đúng từng hồi → Duyệt kịch bản → Studio.",
    "agents": {
        "conductor": {"name": "Master Agent", "role": "Điều phối kịch bản", "skill": WRITER},
        "analyst": {"name": "Agent 1", "role": "Tách sườn theo hồi", "skill": EXTRACTOR},
        "writer": {"name": "Agent 2", "role": "Viết kịch bản theo sườn", "skill": WRITER},
        "studio": {"name": "Agent 3", "role": "Studio", "skill": ""},
    },
}

OUTLINE_SCHEMA = '''{
  "name": "tên sườn ngắn", "genre": "thể loại", "tags": ["..."], "duration": 120, "language": "vi",
  "source": {"title": "tên truyện / video đã học", "url": "", "note": ""},
  "hook": "cách mở đầu giữ người xem 3 giây đầu",
  "ending": "kiểu kết",
  "characters": [{"role": "nhân vật chính", "description": "vai trò trong mạch truyện (không tả ngoại hình cụ thể)"}],
  "acts": [
    {"title": "Hồi 1 — ...", "purpose": "mục đích của hồi", "events": ["sự kiện chính 1", "sự kiện chính 2"],
     "emotion": "cảm xúc người xem", "share": 25, "turning_point": "điểm ngoặt cuối hồi"}
  ],
  "rules": ["luật riêng / điều cấm"], "example": "một đoạn ví dụ ngắn (tùy chọn)", "notes": ""
}'''

EXTRACTOR_SKILL = f'''---
name: "{EXTRACTOR}"
description: "Tách SƯỜN KỊCH BẢN theo hồi từ một câu chuyện, đoạn chat hoặc bản phân tích video: hook, các hồi (mục đích, sự kiện, cảm xúc, tỉ lệ thời lượng, điểm ngoặt), vai nhân vật, kết. Dùng khi HanaMedia yêu cầu học sườn."
---
# Tách sườn kịch bản theo hồi

Mục tiêu: rút ra KHUNG kể chuyện dùng lại được cho câu chuyện mới — không chép nội dung, tên riêng hay lời thoại gốc.

## Đầu vào
- File nguồn HanaMedia chỉ định (đoạn chat, truyện, ghi chú, hoặc bản phân tích video `phan-tich_*.md`).
- Nếu nguồn đã chia hồi rõ (vd "Hồi 1: ...", "Act 2"), GIỮ ĐÚNG cách chia hồi và số hồi của người dùng.

## Các bước
1. Đọc hết nguồn. Xác định hook (3–5 giây đầu), số hồi, ranh giới từng hồi.
2. Mỗi hồi ghi: `title`, `purpose`, `events` (2–6 sự kiện, viết dạng khái quát), `emotion`, `share` (% thời lượng),
   `turning_point`.
3. Tổng `share` các hồi = 100. Không rõ thời lượng thì chia theo độ dài nội dung trong nguồn.
4. `characters`: chỉ VAI trong mạch truyện (nhân vật chính, đối thủ, người dẫn dắt...), không tả ngoại hình người thật.
5. `rules`: luật / điều cấm người dùng đã nêu trong nguồn (giữ nguyên ý).

## Đầu ra
Ghi đúng file JSON HanaMedia chỉ định, theo mẫu:
```json
{OUTLINE_SCHEMA}
```

## Tiêu chí nghiệm thu
- JSON hợp lệ, có ít nhất 1 hồi, tổng share ≈ 100 (±5).
- Không chép nguyên văn đoạn dài hay lời thoại của nguồn; không có thông tin cá nhân, mật khẩu, mã đăng nhập.
- Không hỏi lại người dùng giữa chừng.
'''

WRITER_SKILL = f'''---
name: "{WRITER}"
description: "Viết KỊCH BẢN MỚI bám đúng một sườn theo hồi trong outlines/<tên>/outline.json: chia cảnh theo từng hồi, đúng tỉ lệ thời lượng, mỗi cảnh có tỷ lệ khung hình + số giây + prompt video kèm thông số video. Xuất hanamedia_<dự án>.json cho HanaMedia (bản này chờ duyệt trước khi vào Studio)."
---
# Viết kịch bản theo sườn

## Đầu vào (HanaMedia ghi trong lệnh)
- `outlines/<tên-sườn>/outline.json` — sườn đã chọn (ĐỌC KỸ từng hồi, `rules`, `hook`, `ending`).
- Chủ đề mới, nhân vật mới, thời lượng mục tiêu, tỷ lệ khung hình (mặc định `16:9`), ngôn ngữ, ghi chú — trong file lệnh.

## Các bước
1. Tính số giây cho từng hồi = thời lượng mục tiêu × `share`/100.
2. Chia mỗi hồi thành các cảnh 4–10 giây (mặc định 8). Tổng giây các cảnh của một hồi lệch không quá 10% so với bước 1.
3. Cảnh đầu tiên làm đúng `hook`; cảnh cuối làm đúng `ending`; mỗi hồi kết bằng `turning_point` của hồi đó.
4. Mỗi cảnh ghi: `scene` (số thứ tự), `act` (số hồi, bắt đầu từ 1), `title`, `aspect` (`16:9`, `9:16`, `1:1`...; mặc định `16:9`),
   `duration` (giây), `description` (diễn biến, tiếng Việt), `dialogue` (lời thoại / lời dẫn nếu có), `camera`, `characters` (mã nhân vật),
   `prompt` (prompt video theo KIỂU ĐƠN GIẢN ở mục cuối kỹ năng: một câu bối cảnh + «1. … 2. … 3. … 4. …» + kết thúc bằng thông số video `Aspect ratio <tỷ lệ>, duration <số> seconds.`).
5. Nhân vật mới: mỗi nhân vật một `code` IN_HOA cố định, mô tả ngoại hình CỐ ĐỊNH dùng lại ở mọi cảnh.
6. Tuân thủ mọi `rules` của sườn. Không chép nội dung câu chuyện gốc mà sườn học từ đó.

## Đầu ra (bắt buộc)
- `output/<dự án>/hanamedia_<dự án>.json`:
```json
{{"video": "", "aspect": "16:9", "duration": 120, "character": "tên nhân vật chính", "outline": "<tên-sườn>",
  "characters": [{{"code": "MAIN_GIRL", "name": "Linh", "description": "ngoại hình cố định"}}],
  "scenes": [{{"scene": 1, "act": 1, "title": "...", "aspect": "16:9", "duration": 8, "description": "...", "dialogue": "...",
              "camera": "...", "characters": ["MAIN_GIRL"], "prompt": "<câu bối cảnh>. 1. ... 2. ... 3. ... 4. ... Aspect ratio 16:9, duration 8 seconds."}}]}}
```
- `output/<dự án>/kich-ban_<dự án>.md`: kịch bản dễ đọc, chia theo hồi.
- Tiến độ: `output/_status/{SLUG}.json` dạng {{"agents": {{"{WRITER}": "working|done|error"}}, "item": "<dự án>", "percent": 0-100}}.

## Tiêu chí nghiệm thu (HanaMedia tự kiểm sau khi bạn xong)
- Có đủ mọi hồi của sườn, cảnh nào cũng có `act`, `aspect`, `duration`, `prompt`.
- Prompt nào cũng đúng kiểu đơn giản: có «1. … 2. …», kết thúc bằng `Aspect ratio <tỷ lệ>, duration <số> seconds.`, không «SCENE», không trường có nhãn.
- Tỉ lệ thời lượng từng hồi lệch sườn không quá 10 điểm phần trăm; tổng thời lượng lệch mục tiêu không quá 20%.
- CHỈ tạo kịch bản và prompt video văn bản; TUYỆT ĐỐI KHÔNG tự tạo hình ảnh, KHÔNG gọi công cụ tạo ảnh, KHÔNG vẽ/cắt xuất file ảnh (`.png`, `.jpg`, `.webp`) và KHÔNG tạo thư mục `anh-tham-chieu/`.
- Kịch bản dừng ở trạng thái chờ duyệt: KHÔNG tự đưa vào Studio, KHÔNG tạo video, KHÔNG hỏi lại người dùng giữa chừng.
'''


def files():
    return {f"{EXTRACTOR}/SKILL.md": EXTRACTOR_SKILL, f"{WRITER}/SKILL.md": WRITER_SKILL}


def manifests():
    """skill.json cho hai kỹ năng (đủ trường Skill Registry: schema, quy trình, kiểm thử...)."""
    return {
        EXTRACTOR: {
            "id": f"{SLUG}/{EXTRACTOR}", "name": EXTRACTOR, "version": "1.0.0", "category": "content", "state": "Published",
            "status": "implemented", "engines": ["claude", "codex", "gemini"], "permissions": ["read_input", "write_output"],
            "description": "Tách sườn kịch bản theo hồi từ truyện / đoạn chat / bản phân tích video.",
            "input_schema": {"source_file": "đường dẫn file nguồn trong thư mục HanaMedia", "output_file": "outlines/_drafts/<mã>.json"},
            "output_schema": {"name": "str", "acts": "[{title, purpose, events[], emotion, share, turning_point}]",
                              "hook": "str", "ending": "str", "characters": "[{role, description}]", "rules": "[str]"},
            "dependencies": [], "workflow": ["Đọc nguồn", "Xác định hook + ranh giới hồi", "Ghi từng hồi", "Cân tỉ lệ = 100", "Ghi JSON"],
            "validation": ["JSON hợp lệ", "≥ 1 hồi", "tổng share 95–105"],
            "failure_handling": "JSON sai / thiếu hồi → HanaMedia báo lỗi, bản nháp không vào thư viện; người dùng sửa tay hoặc chạy lại.",
            "tests": [{"name": "Có mục Đầu ra", "must_contain": ["## Đầu ra"], "must_not_contain": [], "sections": ["Các bước"]}],
            "changelog": [{"version": "1.0.0", "date": "2026-12-04", "note": "Bản đầu", "by": "HanaMedia"}],
        },
        WRITER: {
            "id": f"{SLUG}/{WRITER}", "name": WRITER, "version": "1.1.0", "category": "content", "state": "Published",
            "status": "implemented", "engines": ["claude", "codex", "gemini"], "permissions": ["read_input", "write_output"],
            "description": "Viết kịch bản mới bám đúng sườn theo hồi, xuất hanamedia_<dự án>.json chờ duyệt.",
            "input_schema": {"outline": "outlines/<tên>/outline.json", "topic": "str", "characters": "str",
                             "duration": "giây", "language": "vi|en", "project": "tên dự án"},
            "output_schema": {"file": "output/<dự án>/hanamedia_<dự án>.json",
                              "scenes": "[{scene, act, title, duration, description, dialogue, camera, characters[], prompt}]"},
            "dependencies": [f"{SLUG}/{EXTRACTOR}"],
            "workflow": ["Tính giây mỗi hồi", "Chia cảnh", "Hook / điểm ngoặt / kết", "Viết prompt", "Ghi JSON + md + tiến độ"],
            "validation": ["đủ hồi", "mỗi cảnh có act + duration + prompt", "tỉ lệ hồi lệch ≤ 10 điểm %", "tổng thời lượng lệch ≤ 20%"],
            "failure_handling": "Thiếu hồi / lệch tỉ lệ → báo trong Duyệt kịch bản; không tự vào Studio.",
            "tests": [{"name": "Giữ tiêu chí nghiệm thu", "must_contain": ["KHÔNG tự đưa vào Studio", "## Tiêu chí nghiệm thu"],
                       "must_not_contain": [], "sections": ["Đầu ra (bắt buộc)"]}],
            "changelog": [{"version": "1.1.0", "date": "2026-12-07", "note": "Prompt kiểu đơn giản «1. … 2. …», bỏ chữ kỹ thuật", "by": "HanaMedia"},
                          {"version": "1.0.0", "date": "2026-12-04", "note": "Bản đầu", "by": "HanaMedia"}],
        },
    }
