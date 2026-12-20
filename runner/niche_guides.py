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
            "Quy trình 4 phần đầy đủ: Video AI (NotebookLM → Sườn kịch bản → Viết kịch bản & Prompt → Tạo video hàng loạt Muse/Veo 3) "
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
                    "Vào tool → mục «AI Skill Center» → tab «Sườn kịch bản» → bấm «Chạy tách sườn» bằng AI (Claude Code / Codex) hoặc viết bằng tay → bấm lưu và chờ lưu xong.",
                    "Ở thanh menu bên trái ngoài cùng, vào «Viết kịch bản»:",
                    "  • Chọn workflow: «Kịch bản theo sườn».",
                    "  • Chọn sườn vừa lưu (hoặc sườn muốn chạy).",
                    "  • Ghi ý tưởng mới (ví dụ: thay đổi bối cảnh, nhân vật…).",
                    "  • Chạy bằng Codex / Claude → đọc và duyệt Kịch bản & Prompt.",
                ],
                "result": "Kết quả: Bộ kịch bản hoàn chỉnh và danh sách Prompt chuẩn từng cảnh.",
                "actions": [
                    {"label": "Mở AI Skill Center", "page": "skills"},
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
                    "  • Bấm «Đặt sang Tự xoay Pool» để hệ thống tự cấp proxy sống khác nhau cho từng tài khoản Muse và tự động đổi IP khi proxy gặp lỗi mạng.",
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
                    "Vào «AI Skill Center» → «Sườn kịch bản» → chạy «Chạy tách sườn» bằng AI rồi lưu vào thư viện sườn.",
                    "Vào «Viết kịch bản» → chọn workflow «Kịch bản theo sườn» → nhập chủ đề / giai đoạn mới → chạy Codex / Claude → duyệt kịch bản & prompt.",
                ],
                "result": "Kết quả: Bộ prompt nối cảnh liền mạch theo đúng sườn đã tách.",
                "actions": [
                    {"label": "Mở AI Skill Center", "page": "skills"},
                    {"label": "Mở Viết kịch bản", "page": "agents"},
                ],
            },
            {
                "code": "2",
                "title": "Tạo video hàng loạt hàng loạt (Muse / Veo 3) + Proxy Pool",
                "callout": "Vào «Tài khoản Muse» → «Proxy hàng loạt» để nhập danh sách proxy, lọc proxy chết và bật «Đặt sang Tự xoay Pool» trước khi bấm chạy.",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Tài khoản Muse» → bấm «Proxy hàng loạt» → dán danh sách proxy → «Kiểm tra sống/chết tất cả» → «Xóa proxy chết» → bấm «Đặt sang Tự xoay Pool».",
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
                    "Phân tích video mẫu trên NotebookLM bằng câu lệnh trên → tách thành sườn trong «AI Skill Center → Sườn kịch bản».",
                    "Vào «Viết kịch bản» → chọn «Kịch bản theo sườn» → nhập ý tưởng mới → chạy Codex / Claude để xuất kịch bản & prompt từng cảnh ngắn.",
                ],
                "result": "",
                "actions": [
                    {"label": "Mở AI Skill Center", "page": "skills"},
                    {"label": "Mở Viết kịch bản", "page": "agents"},
                ],
            },
            {
                "code": "2",
                "title": "Chạy video dọc 9:16 (Proxy Pool) & Thu thoại nhịp nhanh",
                "callout": "Lưu ý chọn đúng tỉ lệ khung «9:16 Dọc» trong Tạo video hàng loạt và nhập Proxy hàng loạt (Tự xoay Pool) tại Tài khoản Muse trước khi chạy.",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Tài khoản Muse» → bấm «Proxy hàng loạt» → nhập danh sách proxy → kiểm tra sống/chết → «Đặt sang Tự xoay Pool» và đăng nhập đầy đủ dàn nick Muse.",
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
                "title": "Chuẩn hóa sườn từ video thắng (NotebookLM → AI Skill Center)",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Lấy kịch bản của 1 video đang hiệu quả trong ngách → đưa vào NotebookLM phân tích chi tiết từng hồi.",
                    "Vào «AI Skill Center → Sườn kịch bản» → chạy «Chạy tách sườn» bằng Claude Code / Codex → lưu thành mẫu sườn dùng lại nhiều lần.",
                ],
                "result": "",
                "actions": [{"label": "Mở AI Skill Center", "page": "skills"}],
            },
            {
                "code": "B2",
                "title": "Nhân bản kịch bản & Prompt mới bằng «Kịch bản theo sườn»",
                "callout": "",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Viết kịch bản» → chọn workflow «Kịch bản theo sườn» → chọn sườn vừa lưu → nhập ý tưởng / bối cảnh / nhân vật mới.",
                    "Chạy Codex / Claude → đọc, kiểm tra và duyệt trọn bộ kịch bản + prompt.",
                ],
                "result": "",
                "actions": [{"label": "Mở Viết kịch bản", "page": "agents"}],
            },
            {
                "code": "B3",
                "title": "Chạy video hàng loạt an toàn (Proxy hàng loạt · Tự xoay Pool + Dàn acc Muse)",
                "callout": "Nhập danh sách Proxy tại «Tài khoản Muse → Proxy hàng loạt» và chọn «Đặt sang Tự xoay Pool» để dàn acc tự đổi IP, chạy ổn định và tải video không lỗi.",
                "copy_label": "",
                "copy_text": "",
                "steps": [
                    "Vào «Tài khoản Muse» → bấm «Proxy hàng loạt» → dán danh sách nhiều dòng proxy → «Kiểm tra sống/chết tất cả» → «Xóa proxy chết» → «Đặt sang Tự xoay Pool».",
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
