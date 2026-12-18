"""Ghi chú phát hành & Hướng dẫn nhanh cho popup «Có gì mới» sau mỗi lần cập nhật ứng dụng.

Quy ước cho các bản phát hành sau:
- Mỗi khi cập nhật tính năng mới, tăng `LATEST_RELEASE_ID` (ví dụ "2026-12-20-ten-tinh-nang")
  và thêm/cập nhật mục hướng dẫn trong `CURRENT_RELEASE`.
- Lần đầu mở app sau khi cập nhật, ứng dụng so `whats_new_seen_id` trong Store với `LATEST_RELEASE_ID`:
  nếu khác nhau sẽ tự bật popup hướng dẫn thao tác từng bước kèm nút mở nhanh đúng trang tính năng.
"""
from __future__ import annotations

from typing import Any

from .version import APP_VERSION

LATEST_RELEASE_ID = "2026-12-18-v2-ai-link-autopilot"

CURRENT_RELEASE: dict[str, Any] = {
    "id": LATEST_RELEASE_ID,
    "headline": "Có gì mới trong bản cập nhật 2.0",
    "summary": (
        "Bản cập nhật mới bổ sung nút «AI làm từ Link» (dán 1 link YouTube/TikTok/Reels/MP4 để Claude Code / Codex / Gemini CLI "
        "tự điều khiển toàn bộ ứng dụng qua 13 công cụ MCP), cùng bảng Proxy hàng loạt Sửa/Xóa và ghép video theo mẫu."
    ),
    "items": [
        {
            "badge": "Mới",
            "title": "Nút «AI làm từ Link» — Dán 1 link video là AI Agent CLI tự điều khiển app làm hết",
            "summary": "Chỉ cần dán link YouTube, TikTok, Reels, Shorts, Facebook hoặc file .mp4: app tự tải video bằng yt-dlp, đo nhịp cắt, gắn .mcp.json nối 13 công cụ điều khiển app trực tiếp (Proxy Pool, Tài khoản Muse, Tạo video AI, AI Voice, Ghép theo mẫu) rồi gọi Claude Code / Codex / Gemini CLI chạy trọn gói.",
            "steps": [
                "Bấm nút «AI làm từ Link» ngay trên thanh trên cùng (hoặc trong popup Hướng dẫn đa ngách).",
                "Dán link video nguồn + nhập ý tưởng biến tấu (nếu muốn) → chọn Ngách, Tỉ lệ khung và AI Agent CLI.",
                "Tích các bước muốn AI tự làm (nạp Tạo video AI & Chạy ngay, AI Voice, Ghép theo mẫu) → bấm «Tải link & Gọi AI Agent làm hết».",
                "AI sẽ tự điều khiển app làm lần lượt và dừng nhắc bạn ở các bước an toàn (nhập OTP Muse nếu nick chưa đăng nhập, duyệt ảnh preview trước khi xuất video cuối).",
            ],
            "action_page": "agents",
            "action_label": "Mở không gian AI Agent",
        },
        {
            "badge": "Sửa lỗi",
            "title": "Hiển thị đầy đủ danh sách Proxy · Sửa, Xóa từng dòng & Tải từ file .txt",
            "summary": "Khắc phục triệt để lỗi tải danh sách proxy lên không hiện bảng trong mục Proxy hàng loạt; bổ sung nút «Sửa» (hoặc bấm đúp dòng) để đổi tên/địa chỉ proxy, «Xóa», «Xóa tất cả» và «Tải từ file .txt».",
            "steps": [
                "Vào mục «Tài khoản Muse» → bấm nút «Proxy hàng loạt».",
                "Dán danh sách hoặc bấm «Tải từ file .txt» → bấm «Nhập hàng loạt»: danh sách proxy sẽ hiện ngay ở bảng bên dưới.",
                "Bấm «Sửa» (hoặc bấm đúp vào dòng) để sửa tên/địa chỉ proxy, bấm «Kiểm» để test từng cái, «Xóa» từng dòng hoặc «Xóa proxy chết» / «Xóa tất cả».",
                "Bấm «Đặt sang Tự xoay Pool» để dàn nick Muse tự xoay vòng các proxy sống.",
            ],
            "action_page": "accounts",
            "action_label": "Mở Tài khoản Muse · Proxy hàng loạt",
        },
        {
            "badge": "Mới",
            "title": "Nối skill video-style-remake với HanaMedia (5 đầu vào · Duyệt ảnh · -14 LUFS)",
            "summary": "Chọn 5 đầu vào (Video mẫu, Dự án Hana, Thư mục clip Studio, Thư mục thoại, Thư mục nhạc thương mại), tự tạo hana_job.json, gọi Claude Code hoặc ghép thẳng theo nhịp Style DNA, vẽ chữ/nhãn/CTA nền trong suốt (Playwright omit_background), dừng xem ảnh trước khi xuất Final\\<dự-án>\\<tên>_v01.mp4 không ghi đè.",
            "steps": [
                "Vào mục «Viết kịch bản» → bấm «Ghép theo Video Mẫu» (hoặc vào «Tạo video AI» → bấm «Ghép theo mẫu»).",
                "Chọn 5 đầu vào bằng hộp thoại chọn file/thư mục (app CHỈ ĐỌC nguồn, không sửa Video Mẫu, Soucre hay input\\) → bấm «1. Tạo hana_job.json & Khớp clip» để kiểm tra bảng khớp clip Studio.",
                "Bấm «Gọi Claude Code» nếu muốn Claude dựng tiếp bằng skill video-style-remake, HOẶC bấm «2. Xuất ảnh xem trước» để xem ảnh đã chồng chữ/nhãn/CTA.",
                "Kiểm tra ảnh xem trước xong → bấm «3. Duyệt ảnh & Xuất Final (_v01.mp4)» để trộn thoại + nhạc (-14 LUFS) và xuất file không ghi đè.",
            ],
            "action_page": "agents",
            "action_label": "Mở Viết kịch bản · Ghép theo mẫu",
        },
        {
            "badge": "Mới",
            "title": "Popup Hướng dẫn làm video chuẩn theo đa ngách (hiện mỗi khi mở tool)",
            "summary": "Tổng hợp trọn bộ quy trình chuẩn cho Ngách Động Vật (ĐV), Tài liệu / Lịch sử (16:9), Shorts / Reels (9:16) và Khung đa ngách — kèm nút sao chép nhanh câu lệnh NotebookLM, bảng thông số Studio chuẩn và nút nhảy thẳng tới từng mục.",
            "steps": [
                "Mỗi lần mở tool, popup hướng dẫn đa ngách sẽ tự động hiện lên để cả team làm đúng chuẩn ngay từ đầu.",
                "Chọn tab ngách muốn chạy (ví dụ «Ngách Động Vật (ĐV)») → bấm «Sao chép mẫu» câu lệnh NotebookLM hoặc bấm nút mở nhanh AI Skill Center / Viết kịch bản / Tạo video AI.",
                "Có thể mở lại bất cứ lúc nào bằng nút «Hướng dẫn đa ngách» ở thanh trên cùng hoặc bật/tắt tự hiện khi mở app ngay ở chân popup / Cài đặt.",
            ],
            "action_page": "studio",
            "action_label": "Mở Tạo video AI",
        },
        {
            "badge": "Mới",
            "title": "Nhập Proxy hàng loạt, kiểm tra sống/chết & Tự xoay Proxy Pool",
            "summary": "Nhập một lần nhiều dòng proxy, chia 1-1 cho dàn nick Muse hoặc bật tự động đổi IP khi proxy gặp lỗi mạng (không cần cài extension VPN vào Chrome).",
            "steps": [
                "Vào mục Tài khoản → bấm nút «Proxy hàng loạt» ở thanh công cụ phía trên.",
                "Dán danh sách nhiều dòng proxy vào ô «Danh sách proxy cần nhập» (IP:port:user:pass, IP:port, http://… hoặc socks5://…) rồi bấm «Nhập hàng loạt».",
                "Bấm «Kiểm tra sống/chết tất cả» → bấm «Xóa proxy chết» để lọc sạch proxy lỗi.",
                "Bấm «Chia 1-1 cho tài khoản» (chia đều cố định cho từng nick) hoặc «Đặt sang Tự xoay Pool» (tự chọn proxy sống khác nhau cho từng Chrome và tự đổi khi lỗi mạng).",
            ],
            "action_page": "accounts",
            "action_label": "Mở Tài khoản & Proxy hàng loạt",
        },
        {
            "badge": "Mới",
            "title": "Tự kiểm tra giới hạn mỗi ngày mỗi khi mở app",
            "summary": "Mỗi lần mở app, hệ thống tự giải phóng các nick đã hết thời gian nghỉ 24h, kiểm tra nền giới hạn ngày trên Muse và hiện đếm ngược thời gian còn lại.",
            "steps": [
                "Mở mục Tài khoản để xem số video đã tạo hôm nay và đồng hồ đếm ngược (ví dụ: «Hết hạn mức · còn 14g 20p»).",
                "Bấm nút «Kiểm tra giới hạn» bất cứ lúc nào nếu muốn kiểm tra lại toàn bộ dàn tài khoản ngay.",
                "Có thể bật/tắt tự kiểm tra lúc mở app tại Cài đặt → Tài khoản Muse & Proxy → «Tự kiểm tra giới hạn mỗi ngày khi mở app».",
            ],
            "action_page": "accounts",
            "action_label": "Xem trạng thái tài khoản",
        },
        {
            "badge": "Nâng cấp",
            "title": "Tối ưu tốc độ phân tích video (PyAV), tải video & AI Agent 2.0",
            "summary": "Cắt khung hình trong RAM nhanh hơn, tự thử tải lại Muse mỗi 10 giây kèm reload trang, tích hợp MCP + Bộ nhớ Vector giữ đồng nhất nhân vật và lọc ồn thông minh VAD cho AI Voice.",
            "steps": [
                "Khi gửi video vào Agent viết kịch bản, app tự tạo file .mcp.json để Claude Code / Codex đọc trực tiếp Character Bible và bộ nhớ prompt.",
                "Nếu Muse tải video bị đứng, app tự tải lại theo chu kỳ 10 giây (tối đa 12 lần) rồi mới chuyển lượt, không gửi trùng prompt.",
                "Bấm «Có gì mới & Hướng dẫn» trong Cài đặt → Cập nhật ứng dụng bất cứ lúc nào để xem lại bảng hướng dẫn này.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt",
        },
    ],
}


def whats_new_payload(store, app_version: str = APP_VERSION) -> dict[str, Any]:
    """Trả dữ liệu popup «Có gì mới» kèm cờ `unseen` cho /api/state."""
    seen_id = str(store.setting("whats_new_seen_id", "") or "")
    rel_id = str(CURRENT_RELEASE["id"])
    return {
        "id": rel_id,
        "version": str(app_version or APP_VERSION),
        "headline": CURRENT_RELEASE["headline"],
        "summary": CURRENT_RELEASE["summary"],
        "items": list(CURRENT_RELEASE["items"]),
        "unseen": seen_id != rel_id,
    }


def mark_whats_new_seen(store, release_id: str = "") -> str:
    """Đánh dấu người dùng đã xem popup hướng dẫn của bản cập nhật này."""
    rid = str(release_id or CURRENT_RELEASE["id"]).strip()[:120] or str(CURRENT_RELEASE["id"])
    store.save_setting("whats_new_seen_id", rid)
    return rid
