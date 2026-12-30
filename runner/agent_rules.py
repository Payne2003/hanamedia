"""Quy tắc nhận diện hành động của workflow Wildlife, gắn vào đúng các SKILL.md mà workflow thực sự nạp.

Workflow nạp kỹ năng từ  <HanaMedia>/workflows/wildlife/skills/<tên>/SKILL.md  (rồi chép sang .claude/skills và ~/.codex/skills).
Kỹ năng do người dùng nạp (phan-tich-video-doi-thu, wildlife-motion-prompt-meta, hanamedia-wildlife-workflow) không nằm trong
repo, nên tool ghi MỘT KHỐI quy tắc có mốc BEGIN/END vào cuối từng SKILL.md: ghi lại nhiều lần vẫn chỉ một khối, cập nhật khi
khối đổi, không đụng phần còn lại của kỹ năng.
"""
from pathlib import Path

from . import simple_prompt

VERSION = 10
MARK = "HANAMEDIA:action-analysis"


def begin(role):
    return f"<!-- {MARK}:{role} v{VERSION} BEGIN -->"


def end(role):
    return f"<!-- {MARK}:{role} END -->"


SHEET_MATRIX = """## Nâng cấp Ma trận 3 ảnh — Phân tích kỹ 3 khung & Viết Prompt chi tiết (Kết hợp bản cũ + bản mới)

Khi nhận tờ ảnh (`sheets/sNN.jpg`, ảnh lưới storyboard hoặc `sheet_matrix_manifest.json`) qua CLI:
1. **Duyệt đúng Ma trận 3 ảnh (Trái → Phải, Trên → Dưới, không bỏ sót ô nào):**
   - Hàng 1: Ô 1–3 (Ảnh 1 · Ảnh 2 · Ảnh 3) → **Prompt 1**; Ô 4–6 → **Prompt 2**.
   - Hàng 2: Ô 1–3 → **Prompt 3**; Ô 4–6 → **Prompt 4**; tiếp tục lần lượt hết mọi hàng và mọi tờ ảnh.
   - Chỉ bỏ qua cụm mà cả 3 ô đều đen hoàn toàn (padding cuối tờ). Cụm có 1–2 ảnh thật vẫn phân tích kỹ và tạo đúng 1 prompt.
2. **Phân tích cực kỹ bên trong từng cụm 3 ảnh trước khi viết prompt (không đoán mò):**
   - **Ảnh 1 (Khởi đầu / Initial State):** Đếm chính xác số lượng chủ thể, nhận diện ngoại hình/màu lông/trang phục/đặc điểm riêng, vị trí trong khung, tư thế, biểu cảm, bối cảnh (địa hình, vật thể, ánh sáng, thời điểm trong ngày).
   - **Ảnh 2 (Diễn biến & Tương tác / Action Beat):** Quan sát rõ dịch chuyển cơ thể/bộ phận nào, hướng di chuyển (trái→phải, lao về máy, bật lên...), điểm tiếp xúc vật lý (phân biệt rõ *tiến tới* < *chạm* < *bắt giữ*, bị che khuất thì không bịa), suy luận chuyển động camera từ độ dịch chuyển hậu cảnh (đứng yên / lia theo / bám sát / đẩy máy).
   - **Ảnh 3 (Kết thúc & Phản ứng / Final State):** Trạng thái kết thúc của chủ thể, phản ứng của đối tượng và môi trường (bụi bay, nước bắn, cỏ rạp, ánh sáng đổi), giữ móc nối liên tục sang cụm 3 ảnh liền sau.
3. **Chỉ tạo Prompt — Tuyệt đối KHÔNG tạo ảnh:** Chỉ đọc và phân tích tờ ảnh có sẵn để viết prompt văn bản chi tiết; TUYỆT ĐỐI KHÔNG tự tạo hình ảnh, KHÔNG vẽ hay cắt xuất lưu bất kỳ file ảnh (`.png`, `.jpg`, `.webp`) hoặc thư mục `anh-tham-chieu/` nào vào `output/`.
4. **Viết Prompt tạo video chi tiết kèm Thông số Video (Tỷ lệ khung hình & Thời lượng):**
   - Giữ trọn phong cách, cấu trúc file và quy tắc chuyên môn của skill bản cũ; mỗi cụm 3 ảnh viết thành **1 prompt tiếng Anh chi tiết, giàu hình ảnh, tự nhiên**:
     - **Câu mở bối cảnh:** Chủ thể cụ thể + ngoại hình/số lượng + môi trường chi tiết + cỡ cảnh + góc quay/chuyển động camera + ánh sáng tự nhiên & chất phim.
     - **2–3 nhịp hành động đánh số (`1. ... 2. ... 3. ...`):** Bám sát đúng diễn biến vật lý Ảnh 1 → Ảnh 2 → Ảnh 3, kèm phản ứng môi trường và nhịp độ (`fast continuous action` cho cảnh kịch tính, `smooth steady motion` cho cảnh êm).
     - **Thông số video bắt buộc ở cuối mỗi prompt:** Luôn kết thúc prompt bằng `Aspect ratio <tỷ lệ>, duration <số> seconds.` (lấy tỷ lệ khung hình từ `video_spec.json` / yêu cầu người dùng, mặc định `16:9`; thời lượng theo `shots.txt` / `groups.json`, mặc định `8 seconds` — ví dụ: `Aspect ratio 16:9, duration 8 seconds.`).
   - **Tuyệt đối không chèn tiêu đề kỹ thuật ở đầu câu** (`SCENE 1 |`, `Setting:`, `Camera:`, `Action:`) hay dấu `|` vào nội dung prompt gửi cho Studio/Muse/Veo.
   - Lưu kết quả cuối vào thư mục `output/` (trạng thái **Chưa duyệt**) để mở trực tiếp trên trang **Duyệt kịch bản**."""


ANALYST = """## Nhận diện hành động — bổ sung của HanaMedia (bắt buộc)

Mục tiêu: biết CON NÀO đang làm GÌ, hướng tới CON NÀO, diễn biến THEO THỨ TỰ NÀO và kết quả nào THỰC SỰ nhìn thấy.

1. **Đối chiếu bằng giây thật.** Mỗi ảnh trong `sheets/` có nhãn «C<cảnh> <giây>»; `frames.txt` liệt kê số cảnh, giây thật, tờ, hàng, cột
   của từng ảnh. Cảnh chỉ có 1–2 khung thì chỉ có 1–2 ô (ô còn lại đen) — đừng suy ra khung không có. Sắp diễn biến theo giây thật.
2. **Ghi mọi hành động quan trọng thành một dòng** trong mục «Hành động quan trọng» ở CUỐI file phân tích (không đổi các bảng cũ):
   `Cảnh | Chủ thể (con nào, nhận dạng bằng gì) | Hành động | Đối tượng (hướng tới con nào) | Thứ tự (1→2→3) | Căn cứ (cảnh + giây thật
   của ảnh) | Kết quả quan sát được | Mức chắc chắn (chắc chắn / có thể / chưa xác định)`.
3. **Phân biệt ba mức và chỉ ghi mức nhìn thấy:** «lao về phía» (đang tiến tới, chưa thấy chạm) < «chạm vào» (thấy hai cơ thể tiếp xúc)
   < «bắt giữ» (thấy giữ / ngoạm / kẹp lại SAU tiếp xúc). Không thấy điểm tiếp xúc (bị đá, cỏ, con khác che) → ghi **«chưa xác định tiếp xúc»**,
   tuyệt đối không nâng lên «chạm» hay «bắt giữ».
4. **Camera cắt sang góc khác:** đánh dấu «CẮT CẢNH tại giây X» TRƯỚC khi suy luận. Không suy ra hành động tiếp diễn qua điểm cắt; con vật ở
   cảnh sau chỉ được coi là con ở cảnh trước khi có căn cứ nhận dạng (màu lông, vết, kích cỡ, vị trí).
5. **Cảnh khó thì XIN XEM KỸ, đừng đoán:** hai con áp sát, giao nhau, chồng lên nhau, bị che khuất, hoặc chưa rõ chủ thể / hướng đi / kết quả
   tiếp xúc → đọc `REVIEW.md` trong gói `input/<ten>_pack/`, ghi `review_request.json` (cảnh + khoảng giây nghi vấn + câu hỏi). HanaMedia tự
   trích dải khung liên tiếp từ video gốc vào `review/` và `review_status.json`; xem ảnh rồi ghi `review_conclusions.json` cho từng yêu cầu
   (kết luận + mức chắc chắn + giây làm căn cứ). `motion.txt` chỉ là GỢI Ý chỗ cần xem: máy lia / rung làm cả khung đổi, còn con vật chuyển động
   nhỏ vẫn có thể quan trọng dù điểm thấp — quyết định theo nội dung ảnh, không theo điểm số.
6. **Chỉ báo xong bước phân tích** (ghi `analyst: done`, bàn giao cho Agent Viết prompt) khi MỌI yêu cầu xem kỹ đã có kết luận và đã được
   đưa vào mục «Hành động quan trọng». Còn yêu cầu mở thì bước này vẫn là «working».
7. Giữ nguyên định dạng file đầu ra hiện có (Studio / Muse đọc chúng); chỉ THÊM mục «Hành động quan trọng», không sửa cột hay thứ tự cũ.
8. **Mô tả hình ảnh đủ chi tiết để dựng lại video GẦN Y HỆT đối thủ.** Thêm mục «Mô tả dựng lại» ở cuối file, mỗi cảnh một dòng:
   `Cảnh | Con vật (loài, màu lông, kích cỡ, dấu nhận dạng, số lượng) | Bối cảnh (địa hình, cây cỏ, nước, đá, thời tiết, giờ trong ngày) |
   Cỡ cảnh (cận / trung / toàn) | Máy quay (đứng yên / lia theo / bám sát / từ trên cao / tốc độ) | Ánh sáng & màu | Vị trí và hướng di
   chuyển của từng con trong khung (trái→phải, lại gần máy…) | Tốc độ & cường độ (chậm / nhanh / bùng nổ)`. Chỉ ghi điều NHÌN THẤY trong ảnh.
9. **Cảnh đánh nhau / kịch tính** (rượt đuổi, vồ mồi, húc, cắn, quật, giành mồi, phản đòn): đánh dấu «KỊCH TÍNH» và tách TỪNG ĐÒN theo
   giây thật — ai ra đòn, đòn gì (vồ, cắn, húc, cào, quật đuôi, đá hậu), trúng chỗ nào nếu thấy, con kia phản ứng ra sao (ngã, lăn, bật lại,
   tháo chạy), bụi / nước / cỏ văng thế nào. Dải khung thưa mà đòn diễn ra nhanh thì XIN XEM KỸ (mục 5) để có đủ từng nhịp."""

WRITER = """## Giữ đúng mức chắc chắn của bản phân tích — bổ sung của HanaMedia (bắt buộc)

- Đọc mục «Hành động quan trọng» trong file phân tích và `input/<ten>_pack/review_handoff.md` (nếu có). **Còn dòng «CHƯA CÓ KẾT LUẬN» thì
  CHƯA viết prompt cho cảnh đó**; báo Agent Phân tích xử lý xong trước.
- Prompt phải giữ ĐÚNG mức chắc chắn: «chắc chắn» → mô tả đầy đủ; «có thể» → mô tả mềm (hướng tới, dường như), không khẳng định kết quả;
  «chưa xác định» → chỉ mô tả điều thấy được. Ví dụ: bản phân tích ghi «Báo nhảy về phía dê, điểm tiếp xúc bị đá che» thì prompt mô tả cú nhảy
  và tảng đá che khuất; KHÔNG tự thêm «ngoạm được dê», «vồ trúng», «kéo xuống».
- Giữ đúng chủ thể, đối tượng và thứ tự diễn biến của bản phân tích; camera đã cắt sang góc khác thì viết như cảnh mới, không nối hành động
  qua điểm cắt.
- **Dựng lại gần y hệt video đối thủ:** dùng mục «Mô tả dựng lại» — giữ đúng loài, màu lông, số con, bối cảnh, cỡ cảnh, cách máy
  quay chạy, ánh sáng và hướng di chuyển trong khung của từng cảnh, viết gọn trong câu bối cảnh; tình tiết đi đúng thứ tự giây thật.
- **Cảnh «KỊCH TÍNH» (đánh nhau, rượt đuổi, vồ mồi) phải ra video mạnh mẽ:** mỗi tình tiết một đòn rõ ràng theo bản phân tích, dùng động
  từ mạnh (lunges explosively, slams into, bites hard, rams, swipes, flips, tumbles, dust and water spray), «very fast, powerful,
  continuous action, no pauses», máy quay bám sát tốc độ cao. Mạnh ở cách chuyển động — vẫn giữ đúng mức chắc chắn ở trên, không bịa
  kết quả và không tả máu me / vết thương ghê rợn.
- Các quy tắc an toàn Meta / Muse vẫn áp dụng. CẤU TRÚC FILE giữ nguyên để tool đưa vào Studio (mỗi dòng một cảnh,
  `Wildlife_Prompts_EN_*.txt` / `hanamedia_*.json`), nhưng NỘI DUNG từng prompt viết theo kiểu đơn giản ở mục dưới.

""" + simple_prompt.RULES

CONDUCTOR = """## Thứ tự bàn giao — bổ sung của HanaMedia (bắt buộc)

Sau bước phân tích: nếu `input/<ten>_pack/review_request.json` có yêu cầu thì ĐỢI HanaMedia trích ảnh (`review_status.json`) và Agent Phân tích
ghi `review_conclusions.json` cho từng yêu cầu. Chỉ chuyển sang Agent Viết prompt khi `review_handoff.md` không còn dòng «CHƯA CÓ KẾT LUẬN».
Ghi tiến độ `analyst: working` cho tới lúc đó."""

DRAMA = """## Cảnh kịch tính phải ra video mạnh mẽ — bổ sung của HanaMedia (bắt buộc)

- Cảnh đánh nhau, rượt đuổi, vồ mồi, va chạm: mỗi tình tiết một đòn / một pha rõ ràng (ai làm gì, đối phương phản ứng ra sao), động từ
  mạnh (lunges explosively, slams into, bites hard, rams, swipes, flips, tumbles, dust and water spray), «very fast, powerful, continuous
  action, no pauses», máy quay bám sát tốc độ cao. Không tả máu me / vết thương ghê rợn.
- Cảnh yên (giới thiệu, cảm xúc, kết) thì chậm và êm — áp kiểu cho TỪNG cảnh, không áp chung cả kịch bản.

"""


def library_block():
    """Mẫu Master Prompt cho Muse (runner/prompt_library_data) dạng gọn để agent viết prompt chọn mẫu khớp kiểu cảnh."""
    from . import prompt_library
    names = {"wildlife_documentary": "Wildlife Documentary", "engineering_documentary": "Engineering Documentary",
             "cinematic": "Cinematic", "viral_shorts": "Viral Shorts"}
    lines = ["## Mẫu prompt Muse theo chủ đề — bổ sung của HanaMedia",
             "",
             "Trước khi viết prompt mỗi cảnh, chọn mẫu khớp KIỂU của cảnh đó (đánh nhau, săn, rượt, cảnh yên, thi công, cơ chế máy, cảnh",
             "điện ảnh liền mạch, cảnh kịch tính có nhân vật, phim nhiều cảnh, shorts hài / POV / biến đổi) rồi THAY toàn bộ nội dung cho đúng",
             "kịch bản; chỉ giữ cấu trúc. Các mẫu chưa được thử trên Muse — dùng làm khung, không chép nguyên.",
             ""]
    for theme in prompt_library.THEMES:
        lines.append(f"**{names[theme]}**")
        for m in prompt_library.masters(theme):
            lines.append(f"- {m['title']} ({m['when_to_use']}) — «{m['example']}»")
        lines.append("")
    return "\n".join(lines) + "\n"


def story_prompt_block():
    return DRAMA + SHEET_MATRIX + "\n\n" + library_block() + simple_prompt.RULES


BLOCKS = {"analyst": ANALYST, "writer": WRITER, "conductor": CONDUCTOR, "prompt": simple_prompt.RULES, "sheet_matrix": SHEET_MATRIX}
# Workflow khác Wildlife: kỹ năng viết prompt nhận khối «kiểu prompt đơn giản».
PROMPT_SKILLS = {"kich-ban": "story-outline-writer", "universal": "universal-prompt-generator"}


def render(role):
    body = {
        "prompt": story_prompt_block,
        "analyst": lambda: ANALYST + "\n\n" + SHEET_MATRIX,
        "conductor": lambda: CONDUCTOR + "\n\n" + SHEET_MATRIX,
        "writer": lambda: WRITER + "\n\n" + SHEET_MATRIX + "\n" + library_block(),
    }.get(role, lambda: BLOCKS[role])()
    return f"{begin(role)}\n{body}\n{end(role)}\n"


def apply_block(skill_file, role):
    """Ghi (hoặc cập nhật) khối quy tắc `role` vào cuối SKILL.md. Trả về True nếu file thay đổi."""
    path = Path(skill_file)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    block = render(role)
    start = text.find(f"<!-- {MARK}:{role} ")
    stop = text.find(end(role))
    if start != -1 and stop != -1 and stop > start:
        new = text[:start] + block + text[stop + len(end(role)):].lstrip("\n")
    else:
        new = text.rstrip("\n") + "\n\n" + block
    if new == text:
        return False
    path.write_text(new, encoding="utf-8", newline="\n")
    return True
