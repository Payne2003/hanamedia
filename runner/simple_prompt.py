"""Kiểu prompt ĐƠN GIẢN (người dùng chạy tay ra video đẹp nhất): một câu bối cảnh tự nhiên + các tình tiết đánh số
«1. … 2. … 3. … 4. …» (hoặc «1 là … 2 là …»). Không mã cảnh, không «Duration», không trường có nhãn (Setting:/Camera:/Action:...).

Dùng chung cho: kỹ năng viết prompt của Claude Code / Codex (workflow Wildlife, Kịch bản theo sườn, Universal), sửa kịch bản,
ảnh tham chiếu từng cảnh (một ảnh gộp các tình tiết) và lớp dọn chữ kỹ thuật trước khi gửi Muse.
"""
import re

EXAMPLE_VIDEO = ("Mountain goat mother and kid on a high rocky slope in North America, medium shot, realistic like BBC, natural "
                 "morning colors with no color cast, softly blurred background. 1. The mother and kid stand on the slope and "
                 "look ahead, startled. 2. Both turn around in fear, bodies tense, ready to run. 3. The mother leads and the kid "
                 "follows as they rush down the slope. 4. Both run very fast down the rocky hill, the kid right behind. "
                 "Aspect ratio 16:9, duration 8 seconds.")

EXAMPLE_CHASE = ("Pallas's cat and golden eagle by a narrow rock crevice, medium shot, camera tracking the animals at very high "
                 "speed, realistic like BBC, natural morning colors. 1. The cat sprints toward the crevice, the eagle diving fast "
                 "behind it. 2. The cat reaches the crevice entrance, the eagle right behind with talons spread to strike. "
                 "3. The cat squeezes into the crevice just in time and the eagle misses. 4. The eagle sweeps past, the cat safe "
                 "inside. Continuous action, no pauses. Aspect ratio 16:9, duration 8 seconds.")

EXAMPLE_FIGHT = ("Two male bighorn rams on a dusty mountain ledge, medium shot, camera tracking close at high speed, realistic like "
                 "BBC, natural afternoon light. 1. Both rams rear up and charge at each other very fast. 2. Their horns slam "
                 "together with a powerful crack, dust exploding around them. 3. The bigger ram drives forward and shoves the other "
                 "back toward the edge. 4. The smaller ram stumbles, spins away and flees down the slope. Very fast, powerful, "
                 "continuous action, no pauses. Aspect ratio 16:9, duration 8 seconds.")

EXAMPLE_HUNT = ("Snow leopard and blue sheep on a steep rocky cliff in the Himalayas, medium shot, camera tracking close, realistic "
                "like BBC, natural cold morning light. 1. The snow leopard crouches low behind a boulder, eyes locked on the sheep. "
                "2. It explodes forward and races down the cliff at full speed. 3. It leaps at the sheep, the sheep jumping away at "
                "the last moment. 4. Both tumble down the scree in a cloud of snow and rocks. Explosive burst of speed, continuous "
                "action, no pauses. Aspect ratio 16:9, duration 8 seconds.")

EXAMPLE_CALM = ("African elephant mother and calf at a muddy riverbank at sunset, wide shot, slow gentle camera push-in, realistic "
                "like BBC, warm natural colors. 1. The mother sprays water over her back with her trunk. 2. The calf splashes "
                "beside her and leans against her leg. 3. Both walk slowly out of the water side by side. "
                "Aspect ratio 16:9, duration 8 seconds.")

# Video Muse nói theo ngôn ngữ của prompt: luôn dặn tiếng Anh (người dùng cần video tiếng Anh).
ENGLISH = "All speech, dialogue, narration and on-screen text must be in English."


# Kiểu của TỪNG prompt (không theo ngách / cả video): prompt nào là cảnh đánh nhau thì áp kiểu đánh nhau, cảnh săn mồi áp kiểu
# săn mồi, cảnh rượt đuổi áp kiểu rượt đuổi; cảnh yên (giới thiệu, ăn, nghỉ, chăm con) giữ nguyên. Thứ tự = ưu tiên.
STYLES = (
    ("fight", re.compile(r"\b(fight\w*|battl\w*|clash\w*|brawl\w*|duel\w*|rams? into|ramm\w+|slam\w*|headbutt\w*|wrestl\w*|"
                         r"grappl\w*|bites? (?:at|into|down)|counter-?attack\w*|đánh nhau|giao chiến|húc|quật|cắn nhau|phản đòn|vật nhau)\b",
                         re.I),
     "Very fast, powerful fight with clear hits and reactions, dust and debris flying, camera tracking close at high speed, "
     "continuous action, no pauses."),
    ("hunt", re.compile(r"\b(hunt\w*|pounc\w*|ambush\w*|stalk\w*|prey|lunges? at|strik\w+ at|snatch\w*|săn|vồ|rình|đớp mồi)\b",
                        re.I),
     "Explosive burst of speed at the strike, camera tracking close, continuous action, no pauses."),
    ("chase", re.compile(r"\b(chas\w+|pursu\w+|flee\w*|flees|escap\w+|runs? away|sprint\w*|bolts?|rượt|đuổi|chạy trốn|tháo chạy)\b",
                         re.I),
     "Very fast chase, camera tracking at high speed alongside the animals, continuous action, no pauses."),
)
STYLE_DONE = re.compile(r"no pauses|continuous action|không khựng|liên tục", re.I)


def style_of(text):
    """Kiểu của prompt này: 'fight' / 'hunt' / 'chase' hoặc '' (cảnh yên)."""
    for name, pattern, _ in STYLES:
        if pattern.search(str(text or "")):
            return name
    return ""


def apply_style(text):
    """Thêm một câu nhịp độ đúng kiểu của CHÍNH prompt này (không thêm nếu prompt đã tự ghi nhịp độ hoặc là cảnh yên)."""
    text = str(text or "").strip()
    kind = style_of(text)
    if not text or not kind or STYLE_DONE.search(text):
        return text
    sentence = next(line for name, _, line in STYLES if name == kind)
    return text + ("" if text.endswith((".", "!", "?")) else ".") + " " + sentence


def english(text):
    """Thêm câu dặn tiếng Anh vào cuối prompt (không thêm nếu prompt rỗng hoặc đã có)."""
    text = str(text or "").strip()
    if not text or ENGLISH.lower() in text.lower():
        return text
    return text + ("" if text.endswith((".", "!", "?")) else ".") + " " + ENGLISH


RULES = f"""## Kiểu prompt ĐƠN GIẢN — bổ sung của HanaMedia (bắt buộc, THẮNG mọi mẫu prompt khác trong kỹ năng này)

Người dùng viết tay kiểu này thì ra video đẹp; prompt dài nhiều trường kỹ thuật thì ra video cứng, lặp. Mỗi prompt cảnh viết ĐÚNG như sau:

1. **Một câu bối cảnh ngắn, tự nhiên:** con gì, ở đâu, trung cảnh / cận cảnh, «chân thực như BBC, màu tự nhiên không ám màu».
2. **Rồi 2–4 tình tiết đánh số, viết liền trong prompt:** «1. … 2. … 3. … 4. …». Mỗi tình tiết MỘT hành động rõ ràng,
   theo đúng thứ tự xảy ra. Cảnh ngắn (≤ 4 giây) chỉ 2 tình tiết.
3. **Hành động rất nhanh, mạnh, kịch tính:** rượt đuổi «lao rất nhanh», vồ mồi «vồ mạnh», «bật mạnh», «hành động liên tục, không
   khựng lại, không đứng yên». Không cảnh đứng nhìn lâu, không lặp lại một động tác.
4. **Không nhồi:** mỗi cảnh chỉ một diễn biến chính; không liệt kê nhiều góc máy, không mô tả lông / ánh sáng dài dòng, không
   danh sách điều cấm dài (tối đa một câu ngắn nếu thật cần).
5. **BẮT BUỘC ghi kèm thông số video (tỷ lệ khung hình & thời lượng) ở cuối mỗi prompt** bằng câu tiếng Anh tự nhiên:
   `Aspect ratio <tỷ lệ>, duration <số> seconds.` (ví dụ: `Aspect ratio 16:9, duration 8 seconds.` hoặc `Aspect ratio 9:16, duration 8 seconds.`).
   - Lấy đúng tỷ lệ khung hình của video gốc (`input/<ten>_pack/video_spec.json` nếu có, hoặc theo yêu cầu người dùng; mặc định `16:9`).
   - Lấy đúng thời lượng cảnh (`shots.txt` / `groups.json` / `scenes[].duration`, từ 2–10 giây; mặc định `8 seconds`).
   - **TUYỆT ĐỐI KHÔNG** viết tiêu đề kỹ thuật ở đầu prompt kiểu «SCENE 1 | Duration 8 seconds |», không dùng các trường có nhãn
     (Setting:, Camera:, Character behavior:, Action:, Audio:, Style:, ENVIRONMENT:, CHARACTERS:, CONTINUITY:, NEGATIVE…) và không dùng dấu «|».
6. **Viết prompt bằng TIẾNG ANH** (video phải ra tiếng Anh; prompt tiếng Việt làm Muse nói tiếng Việt). Tên con vật gọi giống nhau ở mọi cảnh.

7. **Áp kiểu cho TỪNG prompt, không áp chung cho cả video hay cả ngách:** trước khi viết mỗi cảnh, tự xác định kiểu của chính cảnh đó
   rồi viết theo khung của kiểu ấy; các cảnh trong cùng video có thể khác kiểu.
   - **Đánh nhau** (húc, cắn, quật, vật nhau, phản đòn): mỗi tình tiết một đòn rõ — ai ra đòn, đòn gì, con kia phản ứng ra sao; bụi /
     nước / cỏ văng; máy quay bám sát tốc độ cao; «very fast, powerful, continuous action, no pauses».
   - **Săn / vồ mồi**: rình → bùng nổ tốc độ → cú vồ → kết quả đúng mức nhìn thấy; máy quay bám sát lúc vồ.
   - **Rượt đuổi / chạy trốn**: hướng chạy rõ trong khung, khoảng cách hai con thay đổi, máy quay chạy song song tốc độ cao.
   - **Cảnh yên** (giới thiệu, ăn, nghỉ, chăm con): chuyển động tự nhiên, máy quay chậm và êm, không ép tốc độ.
   Đi theo diễn biến mở → cao trào → kết, chi tiết cụ thể (loài, số con, vị trí, hướng), không mô tả chung chung.

8. **Bài học từ prompt Muse có bằng chứng** (thư viện `runner/prompt_library_data`, chưa thử trong HanaMedia — dùng làm định hướng):
   - Nói **đúng số con** và giữ nguyên: «exactly two wolves, the same two throughout».
   - Một khoảnh khắc liền mạch có mở – bước ngoặt – kết; cảnh tài liệu yên ưu tiên «one continuous shot, no cuts».
   - Tả **tiếp xúc và phản lực**: bụi tung, nước bắn, thân bị hất lùi; mọi động từ phải làm được ngoài đời thật.
   - Âm thanh tự nhiên khớp hành động trong một câu ngắn («Only natural sounds of hooves on rock and heavy breathing.»).
   - Giữ một địa hình, một nguồn sáng, một ngoại hình con vật suốt cảnh; chất phim tài liệu thật, không da/lông bóng nhựa.

Ví dụ prompt đúng (theo thứ tự: rượt đuổi / chạy trốn, rượt đuổi, đánh nhau, săn mồi, cảnh yên):
- {EXAMPLE_VIDEO}
- {EXAMPLE_CHASE}
- {EXAMPLE_FIGHT}
- {EXAMPLE_HUNT}
- {EXAMPLE_CALM}

CHỈ tạo prompt văn bản cho các cảnh (kèm thông số tỷ lệ khung hình & thời lượng ở cuối mỗi prompt); TUYỆT ĐỐI KHÔNG tự tạo hình ảnh, KHÔNG gọi công cụ tạo ảnh, KHÔNG chạy script vẽ hay cắt xuất file ảnh (.png, .jpg, .webp) và KHÔNG tạo thư mục anh-tham-chieu/.

Tự kiểm trước khi ghi file: prompt nào thiếu `Aspect ratio ..., duration ... seconds.` hoặc còn «SCENE», dấu «|» hay nhãn «Xxx:» là SAI → viết lại cho đúng kiểu trên."""

SHORT_RULE = ("Prompt viết bằng TIẾNG ANH theo KIỂU ĐƠN GIẢN: một câu bối cảnh tự nhiên (con gì, ở đâu, trung cảnh, chân thực như BBC, màu tự "
              "nhiên) rồi 2–4 tình tiết «1. … 2. … 3. … 4. …», mỗi tình tiết một hành động rõ, rất nhanh, liên tục, "
              "không khựng lại, và KẾT THÚC bằng thông số video «Aspect ratio <16:9|9:16|...>, duration <số> seconds.». "
              "KHÔNG «SCENE n», KHÔNG trường có nhãn (Setting:/Camera:/Action:…), KHÔNG dấu «|». "
              "Ví dụ: «" + EXAMPLE_VIDEO + "»")

HEADER = re.compile(r"^\s*(?:SCENE|CẢNH|SHOT)\s*#?\d[\w.\-]*\s*(?:\([^)]*\))?\s*(?:[|:—–\-]\s*)?"
                    r"(?:(?:exact\s+)?duration\s*:?\s*[\d.,]+\s*(?:s|sec|secs|seconds|giây)\b\s*(?:[|:—–\-]\s*)?)?", re.I)
DURATION_ONLY = re.compile(r"^\s*(?:exact\s+)?duration\s*:?\s*[\d.,]+\s*(?:s|sec|secs|seconds|giây)\b\s*[|:—–\-.]\s*", re.I)
BEAT = re.compile(r"(?:(?<=^)|(?<=[\s.;,!?]))([1-9])\s*(?:là|[.)]|:)\s+", re.I)
LABEL = re.compile(r"(?:^|[|;\n])\s*[A-Z][A-Za-z ]{2,30}:", re.M)


def strip_header(prompt):
    """Bỏ phần đầu kỹ thuật «SCENE 001 | Duration 8 seconds |» (Muse không cần; số giây đã do tool quản lý)."""
    text = str(prompt or "").strip()
    match = HEADER.match(text)
    if match:
        text = text[match.end():].strip()
    text = DURATION_ONLY.sub("", text, count=1).strip()
    return text


def beats(text, limit=4):
    """Các tình tiết «1 là … 2 là …» trong prompt (đúng thứ tự 1, 2, 3...). Không đủ ≥ 2 tình tiết liên tiếp → []."""
    text = str(text or "")
    found, expected, picks = [], 1, []
    for m in BEAT.finditer(text):
        if int(m.group(1)) == expected:
            picks.append(m)
            expected += 1
    if len(picks) < 2:
        return []
    for n, m in enumerate(picks):
        end = picks[n + 1].start() if n + 1 < len(picks) else len(text)
        part = text[m.end():end].strip().rstrip(".;,").strip()
        if part:
            found.append(part)
    return found[:limit] if len(found) >= 2 else []


def intro(text):
    """Câu bối cảnh đứng trước tình tiết số 1 (rỗng nếu không có tình tiết)."""
    text = str(text or "")
    for m in BEAT.finditer(text):
        if m.group(1) == "1":
            return text[:m.start()].strip()
    return ""


def is_simple(prompt):
    """Prompt đúng kiểu đơn giản: có ≥ 2 tình tiết đánh số và không có đầu kỹ thuật / dấu «|» / trường có nhãn."""
    text = str(prompt or "")
    return not problems(text)


def problems(prompt):
    """Lỗi so với kiểu đơn giản (để Duyệt kịch bản cảnh báo)."""
    text = str(prompt or "")
    out = []
    if HEADER.match(text) or DURATION_ONLY.match(text) or re.search(r"\bduration\s*:\s*\d", text, re.I):
        out.append("còn chữ kỹ thuật (SCENE / Duration)")
    if "|" in text or LABEL.search(text):
        out.append("còn trường có nhãn / dấu «|»")
    if not beats(text):
        out.append("chưa có tình tiết «1. … 2. …»")
    return out


# ---- Bỏ trường có nhãn (ENVIRONMENT: … | CHARACTERS: … | CAMERA: … | RENDERING RULES: …) -------------------------------
# Người dùng không nhận prompt kiểu trường kỹ thuật nữa: giữ NỘI DUNG bối cảnh / nhân vật / hành động thành câu thường,
# bỏ hẳn các trường kỹ thuật (máy quay, âm thanh, luật render, cấm…). Video Muse hay hơn với câu đơn giản.
KEEP_FIELDS = {"environment", "setting", "location", "scene", "background", "context", "characters", "character", "subject",
               "subjects", "animal", "animals", "action", "actions", "beats", "story", "motion", "event", "events", "moment",
               "aspect ratio", "duration"}
DROP_FIELDS = {"camera", "camera move", "camera movement", "shot", "framing", "lens", "audio", "sound", "music", "sfx",
               "rendering rules", "rendering", "render", "rules", "negative", "negatives", "negative prompt", "avoid",
               "style", "look", "quality", "format", "resolution", "technical", "constraints", "notes",
               "lighting", "light", "color", "colour", "grade", "mood", "timing", "continuity", "lock",
               "strict negative", "do not", "dont", "don't"}
FIELD = re.compile(r"(?:^|[|\n;])\s*([A-Za-z][A-Za-z /&'_\-]{1,30}?)\s*:")


def _is_field(label):
    name = re.sub(r"\s+", " ", label).strip().lower()
    return name in KEEP_FIELDS or name in DROP_FIELDS or (label.strip().isupper() and len(label.strip()) >= 3)


def unfield(text):
    """«ENVIRONMENT: a | CHARACTERS: b | CAMERA: c» → «a. b.» Không có trường nhãn thì giữ nguyên."""
    text = str(text or "").strip()
    marks = [m for m in FIELD.finditer(text) if _is_field(m.group(1))]
    if not marks:
        return text
    parts = []
    head = text[:marks[0].start()].strip(" |;\n")
    if head:
        parts.append(head)
    for n, m in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(text)
        name = re.sub(r"\s+", " ", m.group(1)).strip().lower()
        body = text[m.end():end].strip(" |;\n")
        if name in DROP_FIELDS or not body:
            continue
        parts.append(body)
    out = " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts)
    return re.sub(r"\s*\|\s*", ", ", out).strip()


def clean(prompt):
    """Prompt đưa vào hàng chờ: giữ phần đầu SCENE / Duration (tool quản lý số giây), phần còn lại bỏ trường có nhãn."""
    text = str(prompt or "").strip()
    match = HEADER.match(text)
    head = text[:match.end()] if match else ""
    body = unfield(text[len(head):])
    return (head.rstrip() + " " + body).strip() if head else body
