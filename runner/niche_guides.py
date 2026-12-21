"""Hướng dẫn làm video chuẩn theo đa ngách (hiện tự động mỗi khi mở app và mở lại được từ thanh công cụ).

Ngách Động Vật (ĐV) bám sát quy trình chuẩn từ tài liệu đào tạo nội bộ (Ngách_ĐV.docx),
kèm các ngách mở rộng dùng chung khung sản xuất 4 bước của HanaMedia.
"""
from __future__ import annotations

from typing import Any

DEFAULT_NICHE_ID = "dong-vat"

NICHE_GUIDES: list[dict[str, Any]] = [
    {
        "id": "dong-vat",
        "tab_label": "Ngách Động Vật (ĐV)",
        "badge": "Ngách chuẩn",
        "title": "Quy trình làm video chuẩn — Ngách Động Vật (ĐV)",
        "tagline": (
            "Quy trình 4 phần đầy đủ: Video AI (NotebookLM → Tách sườn → Chạy tự động viết kịch bản & Prompt → Tạo video hàng loạt Muse/Veo 3) "
            "→ Nguồn thật (Envato/Storyblocks) → Kịch bản hoàn chỉnh → Lời thoại (AI33 / ElevenLabs)."
        ),
        "studio_preset": [
            ("Chế độ", "Prompt → video"),
            ("Ký tự ngăn cách", "Mỗi dòng một prompt"),
            ("Tỉ lệ khung", "16:9 Ngang"),
            ("Thời lượng", "Để Muse tự chọn"),
            ("Độ phân giải", "Giữ nguyên của Muse"),
            ("Nick Muse", "Xoay vòng nick"),
            ("Tự ghép video dài", "BẬT (ON)"),
        ],
        "sections": [
            {
                "code": "1.1",
                "title": "Video AI — Kịch bản và Prompt",
                "callout": "",
                "copy_label": "Câu lệnh mẫu cho NotebookLM (bấm sao chép):",
                "copy_text": (
                    "Phân tích chi tiết từng hồi sử dụng những từ ngữ đánh nhau để sau tôi viết prompt "
                    "chuẩn hơn theo từng hồi câu chuyện, tôi tin bạn làm được mà"
                ),
                "steps": [
                    "Vào NotebookLM → phân tích kịch bản theo từng hồi bằng câu lệnh mẫu phía trên → sao chép câu trả lời.",
                    "Vào «Viết kịch bản» → bước 01 «Sườn kịch bản» → bấm «Tách sườn từ kịch bản» (cửa sổ nhỏ hiện ra) → dán câu trả lời của NotebookLM → chọn Agent (Claude Code / Codex / Gemini CLI) → bấm «Chạy tách sườn». Chờ bản «Chờ lưu» hiện trong cột thư viện bên trái → bấm vào, kiểm tra từng hồi → bấm «Lưu vào thư viện» và chờ báo lưu xong. (Không có NotebookLM thì bấm «Thêm sườn mới» và tự gõ các hồi.)",
                    "Vẫn ở bước 01, trong khối «Viết kịch bản tự động»:",
                    "  • Bấm chọn sườn vừa lưu ở cột thư viện (tên sườn hiện trong khối là đúng).",
                    "  • Gõ ý tưởng mới vào ô «Chủ đề» (ví dụ: đổi bối cảnh, nhân vật…). Bắt buộc, để trống sẽ không chạy.",
                    "  • (Tùy chọn) mở «Nhân vật và thời lượng» để ghi nhân vật chính và số giây.",
                    "  • Chọn Agent ở ô «Agent» rồi bấm «Chạy tự động». Đầu trang hiện «Bước i/n · %», để app chạy đến khi tự mở bước 04.",
                    "Ở bước 04 «Kiểm duyệt»: đọc từng cảnh, sửa hết lỗi bắt buộc → bấm «Duyệt và chuyển sang Tạo video hàng loạt». Sang trang đó vẫn phải tự bấm chạy thì video mới tạo.",
                ],
                "result": "Kết quả: Bộ kịch bản hoàn chỉnh và danh sách Prompt chuẩn từng cảnh.",
                "actions": [
                    {"label": "Mở Viết kịch bản", "page": "agents"},
                ],
            },
            {
                "code": "1.2",
                "title": "Setup trang tạo video hàng loạt AI (Muse, Veo 3)",
                "callout": "Lưu ý bắt buộc: Vào mục «Tài khoản Muse» để nhập Proxy hàng loạt và bật chế độ xoay vòng Proxy Pool (KHÔNG cài proxy lẻ trong Cài đặt).",
                "copy_label": "Định dạng dán nhiều mail Muse (mỗi mail 1 dòng):",
                "copy_text": "mail1@domain.com\nmail2@domain.com",
                "steps": [
                    "Nhập Proxy hàng loạt & bật xoay vòng Pool: Vào mục «Tài khoản Muse» (Quản lý Muse) → bấm nút «Proxy hàng loạt» ở thanh công cụ phía trên.",
                    "  • Dán danh sách nhiều dòng proxy (định dạng IP:port:user:pass, IP:port, http://… hoặc socks5://…) vào ô «Danh sách proxy cần nhập» → bấm «Nhập hàng loạt».",
                    "  • Bấm «Kiểm tra sống/chết tất cả» → bấm «Xóa proxy chết» để lọc sạch proxy lỗi.",
                    "  • Đóng hộp thoại → bấm nút xanh «Chạy theo lượt» → tích «Bật», tích đúng số proxy sống (5 proxy = 5 tài khoản chạy cùng lúc) → «Lưu và chia lượt lại». Tài khoản nào hết hạn mức tự nhường proxy cho tài khoản kế tiếp.",
                    "Đăng nhập dàn acc Muse: Sao chép danh sách mail theo định dạng 1 mail 1 dòng → thêm vào «Tài khoản Muse» → bấm «Đăng nhập» từng nick, lấy mã OTP, đợi vào hẳn trang Muse rồi mới thoát Chrome đó ra. Đăng nhập đủ toàn bộ các acc Muse.",
                    "Thiết lập phần thông số trong «Tạo video hàng loạt» đúng như bảng thông số chuẩn ở trên (Prompt → video · Mỗi dòng một prompt · 16:9 Ngang · Để Muse tự chọn · Giữ nguyên của Muse · Xoay vòng nick · BẬT Tự ghép thành video dài) → bấm «⚡ Chạy ngay».",
                ],
                "result": "Kết quả: Hệ thống tự xoay vòng Proxy Pool + xoay vòng acc Muse, tạo video song song và tự ghép thành video dài.",
                "actions": [
                    {"label": "Mở Tài khoản Muse (Proxy hàng loạt)", "page": "accounts"},
                    {"label": "Mở Tạo video hàng loạt", "page": "studio"},
                ],
            },
            {
                "code": "2",
                "title": "Nguồn thật (Envato, Storyblocks)",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Tải app Dashboard trong nhóm nội bộ.",
                    "Đăng nhập app Dashboard bằng token do sếp cấp.",
                    "Tìm và tải các đoạn video nguồn thật từ Envato / Storyblocks phù hợp với từng cảnh trong kịch bản.",
                ],
                "result": "Kết quả: Kho footage thật chất lượng cao để dựng xen kẽ cùng video AI.",
                "actions": [],
            },
            {
                "code": "3",
                "title": "Kịch bản hoàn chỉnh",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Rà lại toàn bộ kịch bản đã duyệt theo từng hồi (mở đầu — diễn biến — cao trào — kết).",
                    "Ghép khớp thứ tự các cảnh Video AI với clip Nguồn thật trước khi đưa sang khâu thu lời thoại và dựng phim.",
                ],
                "result": "",
                "actions": [],
            },
            {
                "code": "4",
                "title": "Lời thoại (AI33 & ElevenLabs)",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "AI33: Đăng nhập bằng tài khoản AI33 để tạo giọng đọc lời thoại cho video.",
                    "ElevenLabs: Miễn phí 10.000 ký tự khi đăng nhập bằng tài khoản Google.",
                    "Ngoài ra có thể dùng trực tiếp mục «AI Voice» hoặc «Thoại phim» ngay trên app nếu đã bật tính năng.",
                ],
                "result": "Kết quả: File lời thoại chuẩn nhịp sẵn sàng ghép hoàn thiện video.",
                "actions": [
                    {"label": "Mở Thoại phim", "page": "narration"},
                    {"label": "Mở AI Voice", "page": "voice"},
                ],
            },
        ],
    },
    {
        "id": "tai-lieu",
        "tab_label": "Tài liệu / Lịch sử (16:9)",
        "badge": "Đa ngách",
        "title": "Quy trình làm video chuẩn — Ngách Tài Liệu / Lịch Sử / Khám Phá",
        "tagline": (
            "Phù hợp video YouTube dài 16:9 kể chuyện lịch sử, bí ẩn, khoa học hoặc nhân vật: "
            "tách hồi rõ mốc thời gian, giữ đồng nhất bối cảnh và kết hợp clip nguồn thật."
        ),
        "studio_preset": [
            ("Chế độ", "Prompt → video"),
            ("Ký tự ngăn cách", "Mỗi dòng một prompt"),
            ("Tỉ lệ khung", "16:9 Ngang"),
            ("Thời lượng", "Để Muse tự chọn"),
            ("Độ phân giải", "Giữ nguyên của Muse"),
            ("Nick Muse", "Xoay vòng nick"),
            ("Tự ghép video dài", "BẬT (ON)"),
        ],
        "sections": [
            {
                "code": "1",
                "title": "Phân tích tư liệu & Tách sườn theo hồi",
                "callout": "",
                "copy_label": "Câu lệnh mẫu cho NotebookLM (tài liệu / lịch sử):",
                "copy_text": (
                    "Phân tích chi tiết từng hồi theo trình tự thời gian, nêu rõ bối cảnh, nhân vật, "
                    "cao trào và chi tiết hình ảnh nổi bật để tôi viết prompt video chuẩn từng cảnh"
                ),
                "steps": [
                    "Đưa tài liệu gốc hoặc kịch bản tham khảo vào NotebookLM → chạy câu lệnh mẫu trên để tách hồi rõ ràng.",
                    "Vào «Viết kịch bản» → bước 01 «Sườn kịch bản» → bấm «Tách sườn từ kịch bản» (cửa sổ nhỏ hiện ra) → dán câu trả lời của NotebookLM → chọn Agent (Claude Code / Codex / Gemini CLI) → bấm «Chạy tách sườn». Chờ bản «Chờ lưu» hiện trong cột thư viện bên trái → bấm vào, kiểm tra từng hồi → bấm «Lưu vào thư viện» và chờ báo lưu xong.",
                    "Ở bước 01: chọn sườn vừa lưu → gõ chủ đề / giai đoạn mới vào ô «Chủ đề» → chọn Agent → bấm «Chạy tự động» → chờ app tự mở bước 04 → đọc, sửa rồi bấm «Duyệt và chuyển sang Tạo video hàng loạt».",
                ],
                "result": "Kết quả: Bộ prompt nối cảnh liền mạch theo đúng sườn đã tách.",
                "actions": [
                    {"label": "Mở Viết kịch bản", "page": "agents"},
                ],
            },
            {
                "code": "2",
                "title": "Tạo video hàng loạt hàng loạt (Muse / Veo 3) + Proxy Pool",
                "callout": "Vào «Tài khoản Muse» → «Proxy hàng loạt» để nhập danh sách proxy, lọc proxy chết rồi bật «Chạy theo lượt» (mỗi lượt giữ 1 proxy, hết hạn mức tự chuyển sang tài khoản kế tiếp) trước khi bấm chạy.",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Tài khoản Muse» → bấm «Proxy hàng loạt» → dán danh sách proxy → «Kiểm tra sống/chết tất cả» → «Xóa proxy chết» → đóng → bấm «Chạy theo lượt» → tích «Bật» và tích các proxy sống → «Lưu và chia lượt lại».",
                    "Đảm bảo dàn tài khoản Muse đã đăng nhập OTP vào hẳn trang Muse.",
                    "Vào «Tạo video hàng loạt» → dán danh sách prompt (Mỗi dòng một prompt) → chọn tỉ lệ 16:9 Ngang, Nick Muse «Xoay vòng nick», BẬT «Tự ghép thành video dài» → bấm «⚡ Chạy ngay».",
                ],
                "result": "",
                "actions": [
                    {"label": "Mở Tài khoản Muse (Proxy hàng loạt)", "page": "accounts"},
                    {"label": "Mở Tạo video hàng loạt", "page": "studio"},
                ],
            },
            {
                "code": "3",
                "title": "Nguồn thật (Envato / Storyblocks) & Lời thoại",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Lấy clip B-roll tư liệu thật (bản đồ, phong cảnh, tư liệu lịch sử) qua app Dashboard (Envato / Storyblocks) bằng token do sếp cấp.",
                    "Tạo giọng đọc truyền cảm bằng tài khoản AI33, ElevenLabs (10.000 ký tự miễn phí qua Google) hoặc «AI Voice» ngay trong tool.",
                ],
                "result": "",
                "actions": [
                    {"label": "Mở AI Voice", "page": "voice"},
                ],
            },
        ],
    },
    {
        "id": "shorts-reels",
        "tab_label": "Shorts / Reels (9:16)",
        "badge": "Video dọc",
        "title": "Quy trình làm video chuẩn — Ngách Shorts / Reels / TikTok (9:16 Dọc)",
        "tagline": (
            "Tối ưu cho video dọc 9:16 nhịp nhanh, giữ chân 3 giây đầu và nhiều cao trào ngắn."
        ),
        "studio_preset": [
            ("Chế độ", "Prompt → video"),
            ("Ký tự ngăn cách", "Mỗi dòng một prompt"),
            ("Tỉ lệ khung", "9:16 Dọc"),
            ("Thời lượng", "Để Muse tự chọn"),
            ("Độ phân giải", "Giữ nguyên của Muse"),
            ("Nick Muse", "Xoay vòng nick"),
            ("Tự ghép video dài", "BẬT (ON)"),
        ],
        "sections": [
            {
                "code": "1",
                "title": "Tách nhịp Hook 3 giây & Viết Prompt ngắn gọn",
                "callout": "",
                "copy_label": "Câu lệnh mẫu cho NotebookLM (Shorts / Reels 9:16):",
                "copy_text": (
                    "Phân tích kịch bản theo từng nhịp 3–5 giây gồm: Hook mở đầu gây tò mò, diễn biến cao trào "
                    "và cú chốt cuối để tôi viết prompt tạo video dọc 9:16 chuẩn từng cảnh"
                ),
                "steps": [
                    "Phân tích video mẫu trên NotebookLM bằng câu lệnh trên → sao chép câu trả lời. Vào «Viết kịch bản» → bước 01 «Sườn kịch bản» → bấm «Tách sườn từ kịch bản» (cửa sổ nhỏ hiện ra) → dán câu trả lời của NotebookLM → chọn Agent (Claude Code / Codex / Gemini CLI) → bấm «Chạy tách sườn». Chờ bản «Chờ lưu» hiện trong cột thư viện bên trái → bấm vào, kiểm tra từng hồi → bấm «Lưu vào thư viện» và chờ báo lưu xong.",
                    "Ở bước 01: chọn sườn → gõ ý tưởng mới vào ô «Chủ đề» → chọn Agent → bấm «Chạy tự động» → chờ app tự mở bước 04 → kiểm tra các cảnh ngắn rồi bấm «Duyệt và chuyển sang Tạo video hàng loạt».",
                ],
                "result": "",
                "actions": [
                    {"label": "Mở Viết kịch bản", "page": "agents"},
                ],
            },
            {
                "code": "2",
                "title": "Chạy video dọc 9:16 (Proxy Pool) & Thu thoại nhịp nhanh",
                "callout": "Lưu ý chọn đúng tỉ lệ khung «9:16 Dọc» trong Tạo video hàng loạt và nhập Proxy hàng loạt rồi bật «Chạy theo lượt» tại Tài khoản Muse trước khi chạy.",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Tài khoản Muse» → bấm «Proxy hàng loạt» → nhập danh sách proxy → kiểm tra sống/chết → «Chạy theo lượt» (tích các proxy sống) và đăng nhập đầy đủ dàn nick Muse.",
                    "Trong «Tạo video hàng loạt», chọn Prompt → video · Mỗi dòng một prompt · Tỉ lệ khung «9:16 Dọc» · Nick Muse «Xoay vòng nick» · BẬT «Tự ghép thành video dài» → bấm «⚡ Chạy ngay».",
                    "Bổ sung clip nguồn thật từ app Dashboard (Envato / Storyblocks) nếu cần, sau đó tạo lời thoại bằng AI33 / ElevenLabs (10.000 ký tự miễn phí) hoặc «AI Voice».",
                ],
                "result": "",
                "actions": [
                    {"label": "Mở Tài khoản Muse (Proxy hàng loạt)", "page": "accounts"},
                    {"label": "Mở Tạo video hàng loạt", "page": "studio"},
                    {"label": "Mở AI Voice", "page": "voice"},
                ],
            },
        ],
    },
    {
        "id": "da-ngach",
        "tab_label": "Khung chung Đa ngách",
        "badge": "Tổng quát",
        "title": "Khung 4 bước chuẩn áp dụng cho MỌI ngách mới",
        "tagline": (
            "Công thức chuẩn của HanaMedia để nhân bản nhanh bất kỳ ngách nội dung mới nào: "
            "Sườn chuẩn → Prompt chuẩn → Proxy Pool & Chạy hàng loạt → Nguồn thật + Lời thoại."
        ),
        "studio_preset": [
            ("Bước 1", "NotebookLM + Tách sườn AI"),
            ("Bước 2", "Viết kịch bản theo sườn"),
            ("Bước 3", "Proxy Pool + Dàn acc Muse/Veo 3"),
            ("Bước 4", "Nguồn thật + AI33/ElevenLabs"),
        ],
        "sections": [
            {
                "code": "B1",
                "title": "Chuẩn hóa sườn từ video thắng (NotebookLM → Tách sườn từ kịch bản)",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Lấy kịch bản của 1 video đang hiệu quả trong ngách → đưa vào NotebookLM phân tích chi tiết từng hồi.",
                    "Vào «Viết kịch bản» → bước 01 «Sườn kịch bản» → bấm «Tách sườn từ kịch bản» (cửa sổ nhỏ hiện ra) → dán câu trả lời của NotebookLM → chọn Agent (Claude Code / Codex / Gemini CLI) → bấm «Chạy tách sườn». Chờ bản «Chờ lưu» hiện trong cột thư viện bên trái → bấm vào, kiểm tra từng hồi → bấm «Lưu vào thư viện» và chờ báo lưu xong. Sườn đã lưu dùng lại được nhiều lần.",
                ],
                "result": "",
                "actions": [{"label": "Mở Viết kịch bản", "page": "agents"}],
            },
            {
                "code": "B2",
                "title": "Nhân bản kịch bản & Prompt mới bằng «Chạy tự động»",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Viết kịch bản» → bước 01 → bấm chọn sườn vừa lưu → gõ ý tưởng / bối cảnh / nhân vật mới vào ô «Chủ đề».",
                    "Chọn Agent → bấm «Chạy tự động» → chờ app tự mở bước 04 «Kiểm duyệt».",
                    "Đọc, sửa hết lỗi bắt buộc rồi bấm «Duyệt và chuyển sang Tạo video hàng loạt» (app không tự duyệt, không tự chạy video).",
                ],
                "result": "",
                "actions": [{"label": "Mở Viết kịch bản", "page": "agents"}],
            },
            {
                "code": "B3",
                "title": "Chạy video hàng loạt an toàn (Proxy hàng loạt · Chạy theo lượt + Dàn acc Muse)",
                "callout": "Nhập danh sách Proxy tại «Tài khoản Muse → Proxy hàng loạt» rồi bật «Chạy theo lượt»: chỉ N tài khoản chạy cùng lúc, mỗi cái 1 proxy, hết hạn mức tự chuyển proxy sang tài khoản kế tiếp.",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Tài khoản Muse» → bấm «Proxy hàng loạt» → dán danh sách nhiều dòng proxy → «Kiểm tra sống/chết tất cả» → «Xóa proxy chết» → đóng → «Chạy theo lượt» → tích «Bật» và các proxy sống → «Lưu và chia lượt lại».",
                    "Đăng nhập OTP đầy đủ các acc Muse (dán 1 mail 1 dòng), sau đó vào «Tạo video hàng loạt» chọn đúng tỉ lệ khung (16:9 hoặc 9:16), «Xoay vòng nick», BẬT «Tự ghép thành video dài» → bấm «⚡ Chạy ngay».",
                ],
                "result": "",
                "actions": [
                    {"label": "Mở Tài khoản Muse (Proxy hàng loạt)", "page": "accounts"},
                    {"label": "Mở Tạo video hàng loạt", "page": "studio"},
                ],
            },
            {
                "code": "B4",
                "title": "Bổ sung nguồn thật & Thu lời thoại hoàn thiện",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Tải thêm nguồn thật (Envato, Storyblocks) qua app Dashboard trong nhóm (đăng nhập bằng token do sếp cấp).",
                    "Tạo giọng đọc bằng tài khoản AI33, ElevenLabs (10.000 ký tự miễn phí qua Google) hoặc «AI Voice» ngay trong tool.",
                ],
                "result": "",
                "actions": [{"label": "Mở AI Voice", "page": "voice"}],
            },
        ],
    },
]


def niche_ids() -> list[str]:
    return [str(n["id"]) for n in NICHE_GUIDES]


def niche_guide_payload(store) -> dict[str, Any]:
    """Trả dữ liệu popup Hướng dẫn làm video đa ngách kèm trạng thái tự hiện khi mở app."""
    raw_show = store.setting("niche_guide_on_startup", True)
    show_on_startup = True if raw_show is None else bool(raw_show)
    last_id = str(store.setting("niche_guide_last_id", DEFAULT_NICHE_ID) or DEFAULT_NICHE_ID)
    if last_id not in niche_ids():
        last_id = DEFAULT_NICHE_ID
    return {
        "show_on_startup": show_on_startup,
        "default_niche": last_id,
        "niches": NICHE_GUIDES,
    }


def save_niche_guide_pref(store, *, show_on_startup: bool | None = None, last_niche: str | None = None) -> dict[str, Any]:
    if show_on_startup is not None:
        store.save_setting("niche_guide_on_startup", bool(show_on_startup))
    if last_niche is not None and str(last_niche) in niche_ids():
        store.save_setting("niche_guide_last_id", str(last_niche))
    return niche_guide_payload(store)
