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

LATEST_RELEASE_ID = "2027-01-01-khong-gui-lai-canh"

CURRENT_RELEASE: dict[str, Any] = {
    "id": LATEST_RELEASE_ID,
    "headline": "Có gì mới: viết kịch bản tự động từ sườn, giao diện gọn hơn",
    "summary": (
        "«Viết kịch bản» gom thành một không gian 5 bước (Sườn → Viết kịch bản → Viết Prompt → Kiểm duyệt → Xuất kết quả), chuyển bước tự do không mất dữ liệu. "
        "«Tạo video AI» đổi tên thành «Tạo video hàng loạt» với 4 mục ngang và nhận cảnh trực tiếp từ kịch bản (không cần xuất / nhập tệp, không tự chạy). "
        "AI Skill Center bỏ thanh bên: còn 2 mục ngang là Thư viện Skill và Cài đặt Skill & hệ thống. "
        "Đây là bản tái cấu trúc giao diện: chưa kiểm chứng trên Windows / Muse / Claude Code / Codex thật."
    ),
    "items": [
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Có video là tải được ở cửa sổ nhỏ, Chrome bị đóng không còn phải gửi lại cảnh",
            "summary": (
                "Cửa sổ nhỏ hiện đủ trang Muse nên nút tải không bị che; bảng giới thiệu của Muse tự đóng. "
                "Cảnh đã gửi mà Chrome bị đóng: tool mở lại đúng cuộc trò chuyện để lấy video trước, không lấy được mới gửi lại bằng tài khoản khác. "
                "Hai video trùng tên tải xong cùng lúc không còn đè nhau. Đã thử tải thật trên 1 tài khoản; chưa chạy thật 16–20 tài khoản với bản này."
            ),
            "steps": [
                "BƯỚC 1 — Đợi các video đang chạy xong rồi mới cập nhật và mở lại app.",
                "BƯỚC 2 — Chạy thử 5 tài khoản trước, thấy video tự tải về thì tăng dần.",
                "BƯỚC 3 — Khi đang chạy, đừng bấm X đóng cửa sổ Chrome của tool.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Chạy tới 20 tài khoản Muse cùng lúc, mỗi tài khoản một cửa sổ nhỏ, tải đúng video của mình",
            "summary": (
                "Chrome mở lần lượt thay vì mở dồn, tài khoản rảnh làm luôn dự án sau, cửa sổ tự thu nhỏ và xếp đều màn hình khi chạy từ 5 tài khoản. Các tài khoản tải chung một thư mục không ghi đè nhau. "
                "Muse báo «đệ 1 hết lượt» không còn làm tool khóa nhầm cả tài khoản. "
                "Đã thử thật trên 1 tài khoản; 20 tài khoản mới chạy thử giả lập."
            ),
            "steps": [
                "BƯỚC 1 — Vào «Tài khoản», thêm và đăng nhập đủ số tài khoản Muse muốn chạy.",
                "BƯỚC 2 — Mở «Cài đặt», đặt «Số tài khoản chạy cùng lúc» (tối đa 20). Mỗi tài khoản cần khoảng 1,5 GB RAM: 16 tài khoản nên có máy 32 GB.",
                "BƯỚC 3 — Cũng trong «Cài đặt»: bật / tắt «Cửa sổ Chrome nhỏ, xếp đều màn hình» nếu muốn tự chọn cỡ cửa sổ.",
                "BƯỚC 4 — Vào «Tạo video hàng loạt», chạy thử 5 tài khoản trước, máy vẫn mượt thì tăng dần.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Tạo video bằng API không còn bị đặt và trừ tiền hai lần, lấy lại được video đã trả tiền",
            "summary": (
                "Khi nhà cung cấp API báo bận hoặc rớt mạng lúc đang chờ video, tool chờ tiếp thay vì đặt lại. Chọn API mà chưa có khóa thì hàng đợi đứng chờ, "
                "không tự dùng tài khoản Muse. Kèm nhiều sửa lỗi ở Kịch bản, Ảnh tham chiếu, Tạo hình ảnh, Tài khoản, Veo và Giọng đọc."
            ),
            "steps": [
                "BƯỚC 1 — Mở «Cài đặt» → «Video & ảnh bằng API», chọn nhà cung cấp, bấm «Kiểm tra khóa» để xem số dư.",
                "BƯỚC 2 — Vào «Tạo video hàng loạt», chạy thử 1 prompt ngắn trước khi chạy cả lô.",
                "BƯỚC 3 — Nếu một video báo lỗi sau khi đã gửi: mở menu của cảnh đó, bấm «Lấy video đã tạo». Tool tải lại video đã đặt, không đặt mới.",
                "BƯỚC 4 — Chỉ bấm «Tạo lại (tốn credit)…» khi thật sự muốn đặt video mới.",
            ],
            "action_page": "studio",
            "action_label": "Mở Tạo video hàng loạt",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Tạo ảnh hàng loạt không còn dừng khi đệ chưa gửi ảnh — tự nhắc tất cả đệ gửi về",
            "summary": (
                "Khi đã im lặng một lúc mà vẫn còn thiếu ảnh, tool gửi một tin vào đúng đoạn chat, nêu rõ các ảnh còn thiếu và nhờ tất cả đệ gửi về ngay (không tạo ảnh mới). "
                "Tối đa 5 lần nhắc trong một đợt; sau đó đợt vẫn tạm dừng để bạn kiểm tra như trước. "
                "Chưa kiểm chứng trên tài khoản Muse thật."
            ),
            "steps": [
                "BƯỚC 1 — Không cần cài đặt gì thêm. Chạy «Tạo ảnh hàng loạt» như bình thường.",
                "BƯỚC 2 — Nếu đệ im lặng khoảng 2 phút mà chưa đủ ảnh, bạn sẽ thấy dòng «Đã nhắc các đệ gửi ảnh số …» trên thanh trạng thái.",
                "BƯỚC 3 — Trong Chrome, đoạn chat phụ sẽ có tin nhắc của tool. Đệ nào đã làm xong sẽ gửi ảnh về; ảnh tải về vẫn vào <thư mục lưu>/Anh/.",
                "BƯỚC 4 — Nếu sau 5 lần nhắc vẫn thiếu, đợt tạm dừng: bấm «Tải lại» hoặc chạy lại phần còn thiếu, không cần làm lại ảnh đã xong.",
            ],
            "action_page": "batch_images",
            "action_label": "Mở Tạo ảnh hàng loạt",
        },
        {
            "badge": "Thử nghiệm",
            "title": "ĐỌC KỸ: Thêm «Số tab song song» cho Tạo ảnh hàng loạt — mặc định 1 tab, 2 tab để thử",
            "summary": (
                "Thêm ô «Số tab song song» ở mục «2. Thiết lập» của Tạo ảnh hàng loạt. 1 tab (mặc định): chạy như cũ. "
                "2 tab: hai đợt ảnh chạy song song, mỗi đợt trên một đoạn chat phụ riêng trong Chrome. "
                "Chưa kiểm chứng trên tài khoản Muse thật: nên thử với 2–3 prompt trước khi chạy cả lô."
            ),
            "steps": [
                "BƯỚC 1 — Mặc định ô «Số tab song song» là 1 tab. Không làm gì thì cách chạy không đổi.",
                "BƯỚC 2 — Muốn thử: mở «Tạo ảnh hàng loạt», mục «2. Thiết lập», chọn «2 tab song song (thử nghiệm)».",
                "BƯỚC 3 — Thêm 2–3 prompt và bấm Chạy. Quan sát Chrome: sẽ có hai đoạn chat phụ cùng làm việc.",
                "BƯỚC 4 — Nếu Muse báo giới hạn, hoặc một tab dừng, chọn lại «1 tab» và chạy lại; các ảnh chưa xong vẫn ở hàng đợi.",
                "BƯỚC 5 — Ảnh tải về vẫn vào <thư mục lưu>/Anh/ như trước. Báo lại kết quả để chúng tôi quyết định có mở rộng hay không.",
            ],
            "action_page": "batch_images",
            "action_label": "Mở Tạo ảnh hàng loạt",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Thêm «Xếp hàng theo đệ» cho Tạo ảnh và Tạo video hàng loạt (Muse Network) — mặc định TẮT",
            "summary": (
                "Thêm công tắc «Xếp hàng theo đệ». TẮT (mặc định): vẫn chạy như cũ, cả đợt N ảnh/video xong và tải đủ mới nhập đợt mới. "
                "BẬT: đệ nào xong và tải xong thì được giao ngay mục kế tiếp (cùng tỉ lệ / thời lượng) trong cùng đoạn chat Muse; đợt vẫn kết thúc khi đủ mọi mục. "
                "Chưa kiểm chứng trên tài khoản Muse thật: hãy bật thử với 2–3 mục trước khi chạy cả lô."
            ),
            "steps": [
                "BƯỚC 1 — Mặc định công tắc «Xếp hàng theo đệ» đang TẮT. Không làm gì thì cách chạy không đổi.",
                "BƯỚC 2 — Muốn thử: mở «Tạo ảnh hàng loạt» (mục «2. Thiết lập») hoặc Studio › Muse Network và bật «Xếp hàng theo đệ».",
                "BƯỚC 3 — Thử với 2–3 prompt trước. Khi một đệ xong và tải về, trong Chrome sẽ thấy tin nhắn giao việc tiếp theo trong cùng đoạn chat.",
                "BƯỚC 4 — Nếu Muse không nhận tin giao việc tiếp hoặc đệ không trả về đúng số ảnh/cảnh, tắt công tắc và báo lại để kiểm tra log.",
                "BƯỚC 5 — Kết quả vẫn tải vào <thư mục lưu>/Anh/ hoặc thư mục Video như trước; mục nào lỗi tải thì bấm «Tải lại» mà không gửi lại prompt.",
            ],
            "action_page": "batch_images",
            "action_label": "Mở Tạo ảnh hàng loạt",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Sửa triệt để lỗi «Tạo ảnh hàng loạt» tự dừng khi Muse chưa trả ảnh — bỏ hoàn toàn thoát sớm 10 giây & tăng thời gian xác nhận gửi prompt dài",
            "summary": (
                "Đã sửa triệt để 3 nguyên nhân khiến «Tạo ảnh hàng loạt» dừng ngang rồi trả các dòng về Chờ dù Muse vẫn đang tạo ảnh trong Chrome: "
                "(1) tăng thời gian xác nhận đã gửi cho prompt 8 dòng dài (~10 giây thay vì 1,95 giây) và chống bấm nhầm nút Dừng; "
                "(2) gỡ hoàn toàn nhánh thoát sớm sau 10 giây theo chữ phản hồi của Muse (reply_problem / nhắc quy tắc đệ) và không còn ngắt sóng ảnh theo text; "
                "(3) hiển thị trực tiếp trạng thái đang chờ từng ảnh & lý do nếu tạm dừng ngay trên thanh trên cùng thay vì giấu sau nhãn Sẵn sàng."
            ),
            "steps": [
                "BƯỚC 1 — Mở mục «Tạo ảnh hàng loạt» ở thanh bên. Dán danh sách prompt (mỗi dòng 1 ảnh) hoặc bấm «Nhập file TXT», có thể thêm ảnh tham chiếu.",
                "BƯỚC 2 — Ở mục «2. Thiết lập», chọn tài khoản Muse, đặt «Số đệ (N)», chọn tỉ lệ khung hình và thư mục lưu (ảnh tự lưu vào <thư mục lưu>/Anh/).",
                "BƯỚC 3 — Bấm «Chạy»: tool chờ xác nhận gửi gọn cho prompt dài (tối đa 10 giây), giữ nguyên đoạn chat phụ và CHỜ ĐỦ TẤT CẢ N ẢNH tải xong về máy mới chuyển sang đợt mới — không còn tự dừng sau 2–10 giây khi Muse đang chạy.",
                "BƯỚC 4 — Thanh trạng thái phía trên nay cập nhật trực tiếp tiến độ từng ảnh (ví dụ: đang chờ đủ ảnh 3/8, hoặc đang chờ bạn xác nhận đổi đệ trong Chrome).",
                "BƯỚC 5 — Ảnh nào xong tải ngay vào <thư mục lưu>/Anh/ (001_, 002_…) và hiện trên lưới «4. Kết quả»; nếu đợt chưa tải đủ ảnh, tool tạm dừng để bạn kiểm tra và bấm «Tải lại» mà KHÔNG gửi lại prompt.",
            ],
            "action_page": "batch_images",
            "action_label": "Mở Tạo ảnh hàng loạt",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Sửa triệt để lỗi tạo đồng thời N video (Muse Network) không chờ đủ video — chọn đúng đợt mới nhất trên Đoạn chat chính & bỏ thoát sớm 4 giây",
            "summary": (
                "Đã sửa triệt để 3 nguyên nhân khiến nút «Tạo cùng lúc N video» dừng sớm hoặc báo «Không thấy video trả về» khi Muse vẫn đang sản xuất video: "
                "(1) bộ đọc DOM Đoạn chat chính nay chọn ĐÚNG lượt mới nhất theo cả tiêu đề lẫn prompt cảnh đầu tiên (không còn đọc nhầm lượt cũ khi Đoạn chat chính còn lịch sử); "
                "(2) bỏ hoàn toàn nhánh thoát sớm 4 giây khi Muse nhắc lỗi/đổi đệ lẻ và tăng thời gian xác nhận gửi prompt dài; "
                "(3) chờ đủ tất cả N video tải xong và xác minh MP4 trong <thư mục lưu>/Video/ mới sang đợt tiếp theo."
            ),
            "steps": [
                "BƯỚC 1 — Mở «Tạo video hàng loạt» → tab «Muse». Chuẩn bị danh sách cảnh trong hàng đợi như bình thường.",
                "BƯỚC 2 — Tại thanh điều khiển Muse Network, đặt «Số đệ (N)» (tự lưu cho lần sau) và chọn thời lượng 5 giây, 8 giây, 10 giây hoặc «30 giây (Muse Network)» (chế độ thường vẫn tối đa 10 giây).",
                "BƯỚC 3 — Bấm «Tạo cùng lúc N video»: tool gửi 1 tin trên Đoạn chat chính, bám đúng lượt mới nhất của đợt hiện tại và kiên nhẫn chờ các đệ trả đủ toàn bộ N video về máy.",
                "BƯỚC 4 — Khi Muse hỏi xác nhận đổi đệ, tool giữ nguyên cửa sổ Chrome và chờ bạn bấm xác nhận trực tiếp, không tự hủy đợt hay tự nhảy sang chat mới.",
                "BƯỚC 5 — Video hoàn tất tự tải vào <thư mục lưu>/Video/ với tiền tố 001_, 002_…; khi tải lỗi, tool tự thử tải lại 3 lần mà KHÔNG gửi lại prompt, và chỉ sang đợt mới sau khi đủ N/N video đã tải về máy.",
            ],
            "action_page": "studio",
            "action_label": "Mở Tạo video hàng loạt",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Thêm Muse Video 2 (muse-video) qua SangTaoAI và ô chọn nguồn API ngay trong Studio",
            "summary": "Tab Muse ở Studio có thêm ô «Nguồn API»: chọn Muse 2 / Muse 1 (KVAPI), Muse Video 2 (SangTaoAI, 138 Credit mỗi video), Grok Video 1.5 (SangTaoAI hoặc xAI), hoặc Meta. Đổi ở Studio cũng đổi trong Cài đặt, không phải dán lại khóa. Muse Video 2 nhận tối đa 20 ảnh nhân vật/bối cảnh, video dài 3–30 giây, tỉ lệ 16:9 / 9:16 / 1:1 / 4:3 / 3:4 / 21:9. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Mở Studio → tab «Muse». Ngay bên phải ô «Muse / Veo 3» có ô «Nguồn API». Bấm vào và chọn «Muse Video 2 · SangTaoAI (138 Credit/video)».",
                "BƯỚC 2 — Nếu chưa có khóa SangTaoAI: vào Cài đặt › «Video & ảnh bằng API», chọn «SangTaoAI (Grok)», dán API key của sangtaoai.pro, bấm «Lưu khóa & cài đặt». Khóa lưu mã hóa trên máy.",
                "BƯỚC 3 — Quay lại Studio, xác nhận ô «Nguồn API» hiện đúng «Muse Video 2». Dòng trạng thái trong Cài đặt phải ghi «SangTaoAI · muse-video · …».",
                "BƯỚC 4 — Chọn «Chạy bằng API» trong Cài đặt (nếu chưa chọn). Tên trên hàng đợi sẽ là «SangTaoAI (Grok)».",
                "BƯỚC 5 — Ảnh nhân vật: thêm tối đa 20 ảnh vào prompt, gọi bằng @Image1, @Image2… (tool đổi sang @Ảnh 1, @Ảnh 2 cho Muse). Thứ tự ảnh được giữ đúng khi gửi.",
                "BƯỚC 6 — Thời lượng 3–30 giây, chọn độ phân giải: 1080p sẽ nâng lên 2K (tốn thêm phí và thêm vài phút). Các mức khác giữ bản gốc.",
                "BƯỚC 7 — Bấm «Chạy» ở Studio. Video Muse thường mất vài phút, tool tự tải về khi xong. Gói Grok vô hạn KHÔNG áp dụng cho Muse Video 2 — Muse trả Credit.",
                "BƯỚC 8 — Muốn quay về Grok hoặc KVAPI: chọn lại trong ô «Nguồn API». Không cần dán khóa lại.",
                "BƯỚC 9 — Chưa thử với khóa SangTaoAI thật: chạy thử 1 prompt ngắn 3 giây trước khi chạy hàng loạt.",
            ],
            "action_page": "studio",
            "action_label": "Mở Studio · Muse",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Đã chọn SangTaoAI / Grok nhưng thông báo và hàng đợi vẫn ghi «Muse API» — đã sửa",
            "summary": "Nhà cung cấp bạn chọn vẫn được dùng đúng (KVAPI, Grok xAI, SangTaoAI hay Meta). Lỗi chỉ là nhãn: thông báo lưu khóa, dòng trạng thái, nhãn «Muse API» ở hàng đợi và lỗi khi chạy vẫn ghi chữ Muse. Bản này hiện đúng tên nhà cung cấp đang chọn. Đọc và kiểm tra theo các bước.",
            "steps": [
                "BƯỚC 1 — Mở «Cài đặt» → «Video & ảnh bằng API». Ở «Nhà cung cấp API» chọn đúng nhà cung cấp bạn muốn (ví dụ «SangTaoAI (Grok)»).",
                "BƯỚC 2 — Dán khóa của nhà cung cấp đó → bấm «Lưu khóa & cài đặt». Thông báo phải ghi đúng tên, ví dụ «Đã lưu khóa SangTaoAI (Grok)». Nếu còn ghi «Muse API» nghĩa là bạn chưa cập nhật bản này.",
                "BƯỚC 3 — Dòng trạng thái ngay dưới nút phải có dạng «SangTaoAI · grok-imagine-video-1.5 · 720p». Bấm «Kiểm tra khóa» để xem số Credit hoặc số lượt còn lại.",
                "BƯỚC 4 — Chọn «Chạy bằng API» (nếu chưa chọn). Sang «Studio» bấm «Chạy» — ở cột tài khoản của hàng đợi, các video phải ghi đúng tên nhà cung cấp, không ghi «Muse API».",
                "BƯỚC 5 — Muốn đổi nhà cung cấp: chọn nhà cung cấp khác ở bước 1, lưu lại. Khóa của từng nhà cung cấp được giữ riêng, không phải dán lại.",
                "BƯỚC 6 — Nếu vẫn thấy sai tên hoặc nhà cung cấp không đổi: tắt app, mở lại, rồi làm lại bước 1 đến 3 và gửi ảnh chụp màn hình Cài đặt cho nhóm hỗ trợ.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt › Video & ảnh bằng API",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Chạy Grok Video hàng loạt bằng API key của SangTaoAI (sangtaoai.pro) — trả Credit hoặc gói Grok vô hạn",
            "summary": "Bản này thêm nhà cung cấp «SangTaoAI (Grok)». Dán API key của sangtaoai.pro là tool tự gửi prompt, chờ và tải video Grok Imagine Video 1.5 về, chạy song song, không mở Chrome. Trả bằng Credit trong ví sangtaoai (khoảng 257 Credit video 480p, 308 Credit 720p, 360 Credit 1080p; đơn lỗi tự hoàn), hoặc 0 Credit cho video 720p nếu tài khoản có «Gói Grok vô hạn». Video 6/8/10/15 giây, tối đa 5 ảnh nhân vật mỗi prompt. Khóa SangTaoAI lưu mã hóa, riêng với khóa KVAPI và Grok xAI. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Vào sangtaoai.pro › API cho nhà phát triển → tạo API key → sao chép. Nạp Credit, hoặc mua «Gói Grok vô hạn» nếu chạy nhiều.",
                "BƯỚC 2 — Mở «Cài đặt» → mục «Video & ảnh bằng API» → «Nhà cung cấp API» chọn «SangTaoAI (Grok)».",
                "BƯỚC 3 — Dán khóa vào ô «Khóa API». Độ phân giải chọn 720p. Có gói vô hạn thì TÍCH «Dùng gói Grok vô hạn» (0 Credit cho 720p; chọn 1080p sẽ bị tính phí nâng nét).",
                "BƯỚC 4 — Bấm «Lưu khóa & cài đặt» → bấm «Kiểm tra khóa». Dòng trạng thái hiện số Credit còn lại và gói Grok vô hạn (số luồng, số giờ còn). Không hiện là khóa sai.",
                "BƯỚC 5 — Ở «Cách tạo video & ảnh tham chiếu» chọn «Chạy bằng API» → đọc thông báo trừ Credit → đồng ý. «Gửi cùng lúc» đặt bằng số luồng gói của bạn (gói 2 luồng → 2).",
                "BƯỚC 6 — Vào «Tạo video hàng loạt» bấm «Chạy». Thời lượng lấy theo prompt rồi làm tròn lên mốc 6/8/10/15 giây. Video tự tải về thư mục xuất.",
                "BƯỚC 7 — Ảnh nhân vật: mỗi prompt tối đa 5 ảnh (gọi @Image1…@Image5 như cũ, tool tự đổi sang cách Grok hiểu). Có ảnh nhân vật thì tối đa 720p. Ảnh tham chiếu ở Reference Studio tạo bằng nano-banana-pro (trả Credit).",
                "BƯỚC 8 — Hết Credit hoặc quá số luồng: app báo rõ và tự gửi lại sau / tạm dừng; nạp thêm rồi bấm Chạy lại. Không dán API key vào chat hay gửi cho người khác — lộ khóa thì vào sangtaoai.pro xóa khóa cũ, tạo khóa mới.",
                "BƯỚC 9 — Chưa thử với khóa SangTaoAI thật: chạy thử 1 prompt ngắn 480p trước khi chạy hàng loạt.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt › Video & ảnh bằng API",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Tạo video & ảnh hàng loạt bằng Grok API chính hãng (xAI) — không cần tài khoản Grok mua lại",
            "summary": "Bản này thêm nhà cung cấp «Grok API (xAI)» cạnh KVAPI và Meta. Dùng khóa API của chính bạn lấy ở console.x.ai: tool gửi prompt, chờ, tải video MP4 về và tạo ảnh nhân vật (Grok Imagine) song song, không mở Chrome, không CAPTCHA. Trả tiền thẳng cho xAI: grok-imagine-video-1.5 $0,08 mỗi giây (video 10 giây = $0,80), bản lite $0,02 mỗi giây (nhưng không nhận ảnh nhân vật), ảnh $0,04. Video dài 1–15 giây. Khóa Grok lưu mã hóa, riêng với khóa KVAPI. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Vào console.x.ai bằng tài khoản của CHÍNH BẠN → Billing → nạp tiền → API Keys → Create API key → sao chép khóa (bắt đầu bằng xai-). Không dùng tài khoản Grok mua lại dạng email|pass.",
                "BƯỚC 2 — Mở «Cài đặt» → mục «Video & ảnh bằng API (KVAPI / Grok / Meta)» → «Nhà cung cấp API» chọn «Grok API (xAI)».",
                "BƯỚC 3 — Dán khóa vào ô «Khóa API». Chọn «Mô hình video Grok»: grok-imagine-video-1.5 (giữ nhân vật theo ảnh, nên dùng) hoặc bản lite (rẻ, chỉ prompt chữ). Chọn độ phân giải 720p.",
                "BƯỚC 4 — Bấm «Lưu khóa & cài đặt» → bấm «Kiểm tra khóa». Thấy «dùng được» là khóa đúng. Số dư tiền xem ở console.x.ai › Billing.",
                "BƯỚC 5 — Ở «Cách tạo video & ảnh tham chiếu» chọn «Chạy bằng API» → đọc thông báo trừ tiền → đồng ý. Đặt số video gửi cùng lúc (1–8).",
                "BƯỚC 6 — Vào «Tạo video hàng loạt» bấm «Chạy». Thẻ prompt ghi «Grok API đang tạo video»; thường xong sau 1–3 phút và tự tải về. Thời lượng lấy theo prompt, tối đa 15 giây.",
                "BƯỚC 7 — Ảnh nhân vật: prompt video kèm tối đa 14 ảnh (mô hình 1.5); tạo ảnh ở Reference Studio kèm tối đa 5 ảnh mẫu. Prompt bị Grok chặn kiểm duyệt VẪN bị tính tiền: tránh nội dung bạo lực, người thật nổi tiếng.",
                "BƯỚC 8 — Hết tiền: app báo «Grok API báo hết tiền» và tạm dừng; nạp thêm rồi bấm Chạy lại. Đổi về KVAPI chỉ cần chọn lại KVAPI, khóa KVAPI vẫn còn.",
                "BƯỚC 9 — Chưa thử với khóa Grok thật: chạy thử 1 prompt ngắn (lite, 480p) trước khi chạy hàng loạt.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt › Video & ảnh bằng API",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Veo 3 tự động chạy lại với giao diện Google Flow mới (tab Dự án, menu mô hình, thanh Độ dài)",
            "summary": "Google Flow vừa đổi giao diện: màn hình đầu có tab «Quy trình nhanh / Dự án / Học viện», bảng cài đặt có menu mô hình (Omni, Veo 3.1…), nút 360p/720p, thanh kéo «Độ dài» và menu tỉ lệ cho ảnh. Bản này cập nhật bộ điều khiển Flow: tự mở tab Dự án → «Dự án mới», chọn đúng mô hình Veo 3.1 trong menu, kéo Độ dài về 8 giây, chọn tỉ lệ 16:9 / 9:16, x1, rồi gửi prompt và tải video về như trước. Mô hình không có trong Flow thì app báo rõ danh sách mô hình Flow đang có. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Mở «Cài đặt» → mục «Veo 3 & Google Flow» → bấm «Đăng nhập Google». Đăng nhập trong cửa sổ Chrome của tool, thấy màn hình «Xin chào… Bạn muốn tạo gì?» thì ĐÓNG HẲN cửa sổ đó.",
                "BƯỚC 2 — Vào «Studio» → chọn tab «Veo 3». Chọn mô hình «Veo 3.1 - Fast» (rẻ nhất), «Quality» hoặc «Lite», chọn tỉ lệ 16:9 hoặc 9:16.",
                "BƯỚC 3 — Dán prompt (mỗi dòng 1 video) → bấm «Thêm vào hàng chờ» → bấm «Chạy». Không bấm chuột vào cửa sổ Chrome Flow khi tool đang chạy.",
                "BƯỚC 4 — Tool tự làm: mở tab «Dự án» → «Dự án mới» → mở bảng cài đặt → Video → chọn mô hình → tỉ lệ → Độ dài 8 giây → x1 → dán prompt → bấm Tạo → chờ → tải MP4 về thư mục kết quả.",
                "BƯỚC 5 — Mỗi video Veo 3.1 tốn tín dụng Google Flow (bảng cài đặt Flow ghi «Quá trình tạo sẽ tốn … tín dụng»). Hết tín dụng: tool dừng và báo, không gửi lại.",
                "BƯỚC 6 — Nếu thẻ prompt báo «Flow không có mô hình … (đang có: …)»: chọn một mô hình trong danh sách đó ở bước 2 rồi chạy lại.",
                "BƯỚC 7 — Nếu báo «Không thấy tab Dự án / nút Dự án mới» hoặc lỗi bảng cài đặt: chụp màn hình cửa sổ Flow và gửi kèm file profiles/flow-debug.txt (trong thư mục dữ liệu của app) để sửa tiếp.",
                "BƯỚC 8 — Bản sửa đã thử trên trang giả lập theo ảnh giao diện mới, CHƯA thử trên Google Flow thật: chạy thử 1 prompt trước khi chạy hàng loạt.",
            ],
            "action_page": "studio",
            "action_label": "Mở Studio › Veo 3",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Chạy video & ảnh bằng KVAPI (API Muse mua theo lượt) — không cần tài khoản Muse",
            "summary": "Bản này thêm nhà cung cấp KVAPI (muse.careflow-demo.online). Dán API key KVAPI là tool tạo video và ảnh nhân vật qua API: không mở Chrome, không cần nick Muse, chạy song song nhiều video. Tính phí bằng lượt KVAPI: muse-2 (mặc định) 0,2 lượt mỗi giây video (10 giây = 2 lượt), ảnh 1 lượt; muse-1 chỉ video 10 giây = 1 lượt, ảnh 0,5 lượt. Việc lỗi được KVAPI hoàn lượt. Khóa lưu mã hóa trên máy. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Mở «Cài đặt» → mục «Muse API (KVAPI / Meta)». Ở «Nhà cung cấp API» chọn «KVAPI».",
                "BƯỚC 2 — Dán API key KVAPI vào ô «Khóa API». Chọn model: muse-2 (video 4–30 giây theo prompt) hoặc muse-1 (chỉ 10 giây, rẻ hơn). Ô «Địa chỉ KVAPI» để trống (chỉ điền khi bên bán đổi tên miền).",
                "BƯỚC 3 — Bấm «Lưu khóa & cài đặt», rồi bấm «Kiểm tra khóa & số lượt (miễn phí)». Dòng trạng thái hiện số lượt video / ảnh còn lại là khóa dùng được.",
                "BƯỚC 4 — Ở «Cách tạo video & ảnh tham chiếu» chọn «Chạy bằng API» → đồng ý thông báo trừ lượt. Đặt số video gửi cùng lúc (1–8).",
                "BƯỚC 5 — Vào «Tạo video hàng loạt» bấm «Chạy». Thẻ prompt ghi «KVAPI đang tạo video»; video thường xong sau 60–90 giây và tự tải về thư mục kết quả.",
                "BƯỚC 6 — KVAPI chỉ nhận tối đa 5 ảnh tham chiếu mỗi prompt: prompt có hơn 5 nhân vật sẽ báo lỗi (không bị trừ lượt) — tách prompt cho ít nhân vật hơn. Video chỉ có tỉ lệ 16:9 hoặc 9:16.",
                "BƯỚC 7 — Hết lượt: app báo «KVAPI báo hết lượt» và tạm dừng gửi; nạp thêm lượt rồi bấm Chạy lại. Hàng chờ KVAPI đầy: tool tự gửi lại sau.",
                "BƯỚC 8 — Chưa kiểm chứng với khóa KVAPI thật: chạy thử 1–2 prompt ngắn trước khi chạy hàng loạt và báo lại.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt › Muse API",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Sửa lỗi tự cài Git «msstore / 0x8a15005e» — cài nền, hiện từng bước, có phương án dự phòng",
            "summary": "Trước đây nút «Cài Git / Node.js / Python» mở cửa sổ chạy winget không chỉ định nguồn, nên trên máy có Microsoft Store lỗi chứng chỉ thì báo «Failed when searching source: msstore — 0x8a15005e» và không cài được. Bản này: chỉ dùng nguồn winget (không hỏi msstore); kiểm tra đã có chưa trước khi cài; kiểm tra WinGet chạy được; cài nền và hiện từng bước ngay trong app; cài xong tự nạp lại PATH và chạy «git --version» để xác minh. Nếu WinGet hỏng, Git được tải từ bản phát hành chính thức Git for Windows, kiểm tra SHA-256 và chữ ký số trước khi cài. Không tắt kiểm tra chứng chỉ SSL. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Mở «Viết kịch bản» → «Kiểm tra máy», hoặc «AI Skill Center» → mục «Cài đặt Engine». Dòng Git / Node.js / Python chưa có thì bấm «Cài».",
                "BƯỚC 2 — App không mở cửa sổ đen nữa: dòng trạng thái ngay dưới (hoặc thông báo góc màn hình) hiện từng bước: kiểm tra đã có chưa → kiểm tra WinGet → đang cài → cập nhật PATH → xác minh «git --version».",
                "BƯỚC 3 — Windows hiện hộp hỏi quyền Administrator (UAC) thì bấm «Yes». Bấm «No» thì app báo «Cần quyền Administrator…» và không cài.",
                "BƯỚC 4 — Cài xong app báo «Đã cài xong Git: git version …» và tự kiểm tra máy lại. Không cần khởi động lại máy.",
                "BƯỚC 5 — Nếu WinGet trên máy hỏng (lỗi msstore / chứng chỉ / không có App Installer), app tự chuyển sang tải bộ cài Git for Windows chính thức, kiểm tra SHA-256 và chữ ký số «Johannes Schindelin» (người ký chính thức), sai thì xóa file và không cài.",
                "BƯỚC 6 — Lỗi thì app hiện hộp ghi 15 dòng nhật ký cuối (mã thoát, thông báo của winget / bộ cài). Chụp hộp đó gửi hỗ trợ. Node.js và Python lỗi thì làm theo đường dẫn trang chính thức trong thông báo.",
                "BƯỚC 7 — Chưa kiểm chứng trên Windows thật: thử bấm «Cài Git» trên máy đang bị lỗi msstore rồi báo lại kết quả.",
            ],
            "action_page": "agents",
            "action_label": "Mở Viết kịch bản › Kiểm tra máy",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Hàng đợi báo đúng khi chạy bằng Muse API — không còn báo «tài khoản Muse tạm dừng»",
            "summary": "Trước đây dòng cảnh báo vàng trên hàng đợi luôn kiểm tra tài khoản Muse, kể cả khi bạn đã chọn Muse API, nên báo «Các tài khoản Muse đều đang tạm dừng». Bản này: chạy bằng API thì hàng đợi báo đúng tình trạng API (chưa bấm Chạy, chưa có khóa, khóa sai, Meta đang giới hạn tốc độ); thẻ prompt ghi «Muse API» thay vì «Chưa có TK». Nếu bạn ĐÃ lưu khóa nhưng vẫn để chạy bằng tài khoản Muse, dòng cảnh báo nhắc bạn chuyển sang API. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Có khóa API chưa đủ: phải CHỌN chạy bằng API. Mở «Cài đặt» → mục «Muse API (Meta Model API)» → ô «Cách tạo video & ảnh tham chiếu» chọn «Chạy bằng Muse API» → đồng ý thông báo trừ tiền.",
                "BƯỚC 2 — Thấy nhãn mục đó ghi «Đang chạy bằng API» là đúng. Nếu ghi «Đã có khóa» nghĩa là vẫn đang chạy bằng tài khoản Muse.",
                "BƯỚC 3 — Về «Tạo video hàng loạt», bấm «Chạy». Dòng cảnh báo vàng về tài khoản Muse phải biến mất; thẻ prompt ghi «Muse API» và lần lượt chuyển sang «Muse API đang tạo video (x%)».",
                "BƯỚC 4 — Nếu dòng vàng ghi «Muse API tạm dừng gửi: …» thì đọc lý do: khóa sai → kiểm tra lại khóa ở Cài đặt (bấm «Kiểm tra khóa»); giới hạn tốc độ / hết tiền → đợi hoặc nạp tiền ở trang Meta, tool tự gửi lại prompt chưa gửi.",
                "BƯỚC 5 — Prompt nào còn chờ ảnh nhân vật (Tạo hình ảnh chưa xong) thì vẫn đứng ở «Chờ» cho tới khi có ảnh — đó không phải lỗi.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt › Muse API",
        },
        {
            "badge": "Tự động",
            "title": "ĐỌC KỸ: Có kịch bản mới là tool TỰ báo cần ảnh nhân vật nào → tự tạo → tự đặt tên → tự duyệt → tự gán vào prompt",
            "summary": "Bạn không phải mở trang Tạo hình ảnh hay bấm gì nữa. Tool tự canh thư mục output (khoảng 20 giây một lần). Khi Claude / Codex viết xong kịch bản prompt mới, tool: (1) nạp thành dự án; (2) hiện thông báo «Kịch bản mới …: cần tạo N ảnh nhân vật — BAO_ME - Báo mẹ.png, …»; (3) tạo ảnh Master cho từng nhân vật còn thiếu (mỗi con một ảnh, theo cách viết prompt Muse Video 2: sheet nhiều góc); (4) đặt tên file theo nhân vật; (5) tự duyệt và tự gán vào đúng prompt có nhân vật đó, kèm câu «Báo mẹ from @Image1…». Kịch bản CŨ đã có trong output chỉ được nạp, không tự tạo ảnh để không tốn lượt. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Cài bản mới và mở app như bình thường. Tính năng tự động BẬT sẵn. Muốn tắt: trang «Tạo hình ảnh» → tắt công tắc «Kịch bản mới trong output: tự tạo ảnh nhân vật, tự duyệt và tự gán vào prompt».",
                "BƯỚC 2 — Đảm bảo tool có thứ để tạo ảnh: hoặc có tài khoản Muse sẵn sàng ở trang Tài khoản, hoặc đã chọn «Chạy bằng Muse API» ở Cài đặt (trả phí), hoặc chọn Veo 3 ở trang Tạo hình ảnh.",
                "BƯỚC 3 — Cho Claude / Codex viết kịch bản như mọi khi. Khi file kết quả xuất hiện trong output, trong khoảng 20 giây app hiện thông báo kèm danh sách tên ảnh cần tạo (ví dụ «A - Báo mẹ.png, B - Báo con.png»).",
                "BƯỚC 4 — Không cần làm gì thêm: tool tự tạo ảnh từng nhân vật, tự duyệt, rồi tự gán vào mọi prompt có nhân vật đó. Muốn xem thì mở «Tạo hình ảnh» → chọn dự án → tab Nhân vật. Ảnh nào sai thì bấm «Tạo lại» — tool gán lại ảnh mới.",
                "BƯỚC 5 — Gửi prompt sang «Tạo video hàng loạt» và bấm Chạy như bình thường: prompt nào có nhân vật sẽ đính kèm đúng ảnh nhân vật đó; nhân vật chưa có ảnh thì prompt chờ cho tới khi có ảnh.",
                "BƯỚC 6 — Kịch bản đã có từ trước khi cài bản này KHÔNG tự tạo ảnh (tránh tốn lượt hàng loạt). Muốn tạo cho dự án cũ: mở «Tạo hình ảnh», chọn dự án, bật «Tự động tạo & gán».",
                "BƯỚC 7 — Chưa kiểm chứng trên Muse / Windows thật: chạy thử một kịch bản ngắn, xem ảnh và prompt đã gán rồi báo lại.",
            ],
            "action_page": "references",
            "action_label": "Mở Tạo hình ảnh",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Thêm Muse API chính thức của Meta — tạo video & ảnh tham chiếu không cần Chrome, không cần tài khoản Muse (TRẢ PHÍ)",
            "summary": "Cài đặt có thêm mục «Muse API (Meta Model API)». Dán khóa API của Meta rồi chọn «Chạy bằng Muse API»: tool gửi prompt thẳng lên Muse Video 2 (video có tiếng, 4–30 giây) và tạo ảnh Master bằng Muse Image 2 — không mở Chrome, không đăng nhập, gửi nhiều video cùng lúc. Ảnh nhân vật vẫn tự đính kèm và gọi tên @Image1… như trước. LƯU Ý: Meta tính tiền thật vào tài khoản Meta Model API của bạn (khoảng $0,08 mỗi giây video — video 10 giây ≈ $0,80; khoảng $0,01 mỗi ảnh). Không có khóa thì tool vẫn chạy bằng tài khoản Muse như cũ. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Lấy khóa: đăng nhập trang Meta Model API (dev.meta.ai), vào phần API keys, tạo một khóa mới và nạp tiền / bật thanh toán cho dự án. Sao chép khóa (chuỗi dài, không có khoảng trắng). KHÔNG gửi khóa cho ai.",
                "BƯỚC 2 — Mở «Cài đặt», kéo xuống mục «Muse API (Meta Model API)». Dán khóa vào ô «Khóa API», bấm «Lưu khóa & số luồng». Khóa được mã hóa trên máy, giao diện không hiện lại khóa.",
                "BƯỚC 3 — Bấm «Kiểm tra khóa (miễn phí)». Thấy dòng «Kiểm tra khóa: dùng được» là khóa đúng. Báo lỗi khóa sai / chưa bật Muse thì kiểm tra lại trang Meta.",
                "BƯỚC 4 — Chọn «Gửi cùng lúc» (mặc định 2 video). Số càng lớn chạy càng nhanh nhưng tốn tiền nhanh hơn và dễ bị Meta giới hạn tốc độ; bị giới hạn thì tool tự đợi rồi gửi lại prompt chưa gửi.",
                "BƯỚC 5 — Ở ô «Cách tạo video & ảnh tham chiếu» chọn «Chạy bằng Muse API» → đọc kỹ thông báo trừ tiền → đồng ý. Từ lúc này nút Chạy ở «Tạo video hàng loạt» và «Tự động tạo & gán» ở trang Tạo hình ảnh đều dùng API, tài khoản Muse / Chrome để nghỉ.",
                "BƯỚC 6 — Bấm Chạy như bình thường. Mỗi prompt hiện «Muse API đang tạo video (x%)», xong là tự tải MP4 về đúng thư mục dự án (Cảnh 01, Cảnh 02…). Prompt đã gửi mà mất mạng / tắt app thì tool KHÔNG gửi lại (tránh mất tiền 2 lần) — mở lại app là tự chờ tiếp và tải video về.",
                "BƯỚC 7 — Muốn quay lại cách cũ: chọn «Chạy bằng tài khoản Muse (Chrome)» hoặc bấm «Xóa khóa». Chưa thử với khóa Meta thật — chạy thử 1–2 prompt ngắn trước, xem video và số tiền bị trừ rồi mới chạy cả dự án.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt › Muse API",
        },
        {
            "badge": "Nâng cấp",
            "title": "ĐỌC KỸ: Trang Tạo hình ảnh giờ mặc định CHỈ GÁN NHÂN VẬT — không tạo hàng trăm ảnh cảnh nữa; tự nạp dự án trong output",
            "summary": "Trước đây mỗi cảnh phải có một ảnh riêng nên dự án mấy trăm cảnh tạo ảnh rất lâu, và trang chỉ thấy dự án đã bấm gửi sang Tạo video. Bản này: (1) mặc định «Chỉ gán nhân vật (nhanh)» — tool chỉ tạo ảnh Master cho mỗi nhân vật (mỗi con một ảnh), rồi TỰ GÁN vào mọi prompt có con đó; cảnh không có nhân vật chạy bằng chữ ngay; (2) ảnh Master tự đặt tên theo nhân vật, ví dụ «BAO_ME - Báo mẹ.png»; (3) mọi kết quả trong thư mục output tự hiện thành dự án trên trang Tạo hình ảnh, không cần gửi sang Tạo video trước. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Cài bản mới, mở trang «Tạo hình ảnh». Danh sách dự án tự có mọi kết quả trong thư mục output (tên dự án = tên thư mục kết quả). Chưa thấy thì bấm «Làm mới» để quét output ngay. Kết quả chưa duyệt kịch bản (nếu bạn bật bắt buộc duyệt) hoặc file lỗi sẽ không hiện — duyệt / sửa xong bấm «Làm mới».",
                "BƯỚC 2 — Chọn dự án. Ở mục «Tự động tạo & gán», ô «Chế độ» đang là «Chỉ gán nhân vật (nhanh)» — để nguyên. Dự án cũ đang chạy kiểu cũ cũng được đổi sang chế độ này; các tác vụ ảnh cảnh CHƯA GỬI sẽ tự hủy để không tốn lượt Muse.",
                "BƯỚC 3 — Bật công tắc tạo ảnh: tool chỉ tạo ảnh Master còn thiếu (mỗi nhân vật một ảnh sheet nhiều góc). Dự án 300 cảnh mà 4 nhân vật thì chỉ tạo 4 ảnh thay vì 304 ảnh.",
                "BƯỚC 4 — Xem từng ảnh Master ở tab Nhân vật, duyệt ảnh đúng (sai thì «Tạo lại»). Ảnh trong Thư viện tự mang tên «MÃ - Tên nhân vật» nên dễ nhận ra.",
                "BƯỚC 5 — Duyệt xong là tool TỰ GÁN: mỗi prompt nhận đúng ảnh Master của các con có trong cảnh, theo thứ tự, và cuối prompt tự có câu «Báo mẹ from @Image1…» để Muse biết ảnh nào là con nào. Muốn chắc thì bấm «Gán lại ngay» ở mục «Gán ảnh vào Prompt».",
                "BƯỚC 6 — Chỉ khi cần video giống hệt một khung hình cụ thể mới chọn «Cả ảnh từng cảnh (chậm)» — tool hỏi xác nhận vì mỗi cảnh tốn thêm một lượt tạo ảnh.",
                "BƯỚC 7 — Xóa một dự án trên trang này thì tool nhớ và không tự nạp lại từ output nữa. Chưa kiểm chứng trên Muse/Windows thật — chạy thử một dự án và báo lại.",
            ],
            "action_page": "references",
            "action_label": "Mở Tạo hình ảnh",
        },
        {
            "badge": "Nâng cấp",
            "title": "ĐỌC KỸ: Video bám sát ảnh tham chiếu theo hướng dẫn chính thức Muse Video 2 — gọi tên @Image1, @Image2… và ảnh cảnh là khung mở đầu",
            "summary": "Trước đây tool gửi ảnh kèm prompt nhưng KHÔNG nói ảnh nào để làm gì, nên Muse đoán và video lệch ảnh; ảnh cảnh lại là lưới 2–4 khung — loại ảnh Meta không khuyên dùng. Bản này làm đúng hướng dẫn Muse Video 2: cuối mỗi prompt có câu «References» gọi tên từng ảnh theo đúng thứ tự đính kèm (@Image1 = khung mở đầu và bối cảnh, @Image2… = sheet nhân vật «Tên from @ImageN»), clip «opens on @Image1»; ảnh cảnh mới là MỘT khung hình mở đầu (không còn lưới); sheet nhân vật có đủ trước / 3/4 / nghiêng / sau / cận mặt, cùng tỉ lệ, cùng ánh sáng. Ảnh tự gắn vào prompt (không qua Tạo hình ảnh) cũng được gọi tên: 1 ảnh thì clip mở ra đúng từ ảnh đó. Bắt buộc đọc và làm theo các bước, nhất là BƯỚC 2.",
            "steps": [
                "BƯỚC 1 — Cài bản mới và mở app. Không cần bật gì: mọi prompt có ảnh đính kèm sẽ tự có thêm câu «References: @Image1: … @Image2: …» ở CUỐI prompt khi gửi Muse (phần đầu prompt giữ nguyên chữ của bạn).",
                "BƯỚC 2 — QUAN TRỌNG: ảnh cảnh đã duyệt từ bản cũ là ảnh LƯỚI nhiều khung, vẫn dùng được nhưng KÉM giống. Mở trang «Tạo hình ảnh», chọn dự án, ở từng cảnh bấm «Tạo lại» để Muse vẽ lại thành MỘT khung hình mở đầu, xem ảnh rồi duyệt. Cảnh nào quan trọng thì làm trước.",
                "BƯỚC 3 — Kiểm tra ảnh Master (sheet nhân vật) trước: mỗi sheet phải là CÙNG một con ở nhiều góc, rõ màu lông, hoa văn, tỉ lệ. Hướng dẫn của Meta ghi rõ: ảnh có sức nặng hơn chữ — một ảnh sai sẽ kéo cả video sai. Sheet nào lệch thì «Tạo lại» trước khi tạo ảnh cảnh.",
                "BƯỚC 4 — Ở mục «Gán ảnh vào Prompt» bấm «Gán lại ngay». Thứ tự ảnh gửi Muse luôn là: ảnh cảnh (@Image1) → các sheet nhân vật (@Image2, @Image3…) → ảnh bạn tự gắn thêm. Đừng thay đổi thứ tự bằng tay.",
                "BƯỚC 5 — Mỗi cảnh nên khoảng 10 giây và một hành động chính (Meta: khoảng 10 giây cho chất lượng và độ bám prompt tốt nhất). Cảnh nhiều tình tiết hãy tách làm 2 cảnh. Cảnh nhiều con vật: ghi rõ con nào ở bên trái / phải / làm gì, nếu không chúng sẽ đứng thành hàng.",
                "BƯỚC 6 — Cảnh tối / ngược sáng: Muse hay tự thêm đèn. Cách giữ đúng là ảnh cảnh (khung mở đầu) phải tối sẵn — viết rõ «at night» / «backlit» trong prompt cảnh rồi tạo lại ảnh cảnh.",
                "BƯỚC 7 — Kết quả mỗi lần tạo có thể khác nhau. Một video chưa giống thì bấm tạo lại 1–2 lần trước khi kết luận prompt sai. Chưa kiểm chứng trên Muse thật — chạy thử 2–3 cảnh và báo lại.",
            ],
            "action_page": "references",
            "action_label": "Mở Tạo hình ảnh",
        },
        {
            "badge": "Sửa lỗi",
            "title": "ĐỌC KỸ: Tải video Muse quay về đúng cách bản đầu — chuột phải → Tải xuống, chờ file về, bỏ tải từ link",
            "summary": "Bản trước tải bằng «công nghệ mới» (tải thẳng từ link) và cứ 10 giây chưa xong lại tải lại trang rồi bấm lại — tải lại trang làm Chrome HỦY file đang tải dở nên video chờ mãi. Bản này làm đúng như bản đầu: đợi video phát được, chuột phải vào video → «Tải xuống» (không có thì ··· → «Lưu»), bấm MỘT lần rồi kiên nhẫn chờ file về tối đa 10 phút, không tải lại trang giữa chừng. Đã BỎ HẲN tải thẳng từ link. Đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Cài bản mới và mở app. Không cần chỉnh gì: tool chỉ còn một cách tải là chuột phải vào video → Tải xuống, giống hệt bạn tự làm.",
                "BƯỚC 2 — Kiểm tra thư mục lưu video (trang Tạo video hàng loạt) còn chỗ trống và không bị phần mềm diệt virus chặn — Chrome tải file vào đó.",
                "BƯỚC 3 — Chạy kịch bản. Nhật ký mỗi video sẽ ghi lần lượt: «Đã có video; chuột phải vào video → Tải xuống» → «Đã chuột phải vào video → bấm Tải xuống» → «Đã bấm Lưu; đang tải MP4…». Video nặng / mạng chậm có thể mất vài phút: CỨ ĐỂ tool chờ, đừng bấm vào cửa sổ Chrome của tool.",
                "BƯỚC 4 — Nếu sau 10 phút file vẫn chưa về, tool tự mở lại trang và chuột phải → Tải xuống thêm một lần nữa. Vẫn không được thì thẻ tác vụ báo lỗi: bấm «⇩ Lấy video» (không gửi lại prompt, không tốn lượt).",
                "BƯỚC 5 — Nhiều video liền không về: mở «Tài khoản Muse» xem nhãn «Tải: …». Đỏ «Không tải được» thì đăng nhập lại tài khoản đó hoặc đổi proxy (proxy chậm làm Chrome tải rất lâu).",
            ],
            "action_page": "studio",
            "action_label": "Mở Tạo video hàng loạt",
        },
        {
            "badge": "Mới",
            "title": "ĐỌC KỸ: Chạy theo lượt — chỉ 5 tài khoản chạy, hết hạn mức thì proxy tự chuyển sang tài khoản kế tiếp",
            "summary": "Bỏ Tự xoay Pool. Giờ bạn chọn N proxy (hoặc N tài khoản): chỉ N tài khoản chạy cùng lúc, mỗi cái giữ 1 proxy. Tài khoản nào Muse báo hết hạn mức thì NGAY LẬP TỨC nhường lượt và proxy cho tài khoản kế tiếp còn hạn mức, cứ thế tới hết danh sách (còn 1–5 tài khoản thì chỉ chừng đó cái chạy). Prompt của kịch bản đang chạy được chia lại cho tài khoản vừa vào lượt nên một kịch bản chạy liền mạch. Có thể bật Huấn luyện kịch bản: mọi tài khoản vào lượt (kể cả tài khoản vào thay) phải được Muse huấn luyện kịch bản xong mới tạo video. Bảng còn hiện số video 7 ngày qua và ước lượng video/tuần. Làm đủ từng bước bên dưới, không bỏ bước nào.",
            "steps": [
                "BƯỚC 1 — Mở «Tài khoản Muse». Kiểm tra mọi tài khoản cần chạy đã BẬT và đã đăng nhập (bấm «Kiểm tra tất cả», đợi cột Tình trạng hết «Đang kiểm tra»). Tài khoản cần đăng nhập sẽ không được vào lượt.",
                "BƯỚC 2 — Thứ tự vào lượt (thuật toán chấm điểm từ dữ liệu chạy thật): tài khoản ở ĐẦU bảng vào trước, NHƯNG app tự đẩy xuống cuối hàng những tài khoản đang «Không tải được» video, đã dùng hết ước lượng video/TUẦN (vd ~15/tuần) dù Muse đã mở lại theo ngày, hoặc đã hết ước lượng video hôm nay. Nhờ vậy lượt không bị phí vào nick vừa vào đã hết hạn mức. Cột «Chờ lượt #n» là thứ tự thật sẽ vào.",
                "BƯỚC 3 — Nếu dùng proxy: bấm «Proxy hàng loạt», dán danh sách proxy (mỗi dòng 1 proxy) → «Nhập hàng loạt» → «Kiểm tra sống/chết tất cả» → «Xóa proxy chết». Chỉ giữ proxy SỐNG. Đóng hộp thoại.",
                "BƯỚC 4 — Bấm nút xanh «Chạy theo lượt». Tích «Bật Chạy theo lượt». Tích ĐÚNG số proxy bạn muốn dùng (tích 5 proxy = 5 tài khoản chạy cùng lúc). Không có proxy thì để trống phần proxy và nhập «Số tài khoản chạy cùng lúc» (ví dụ 5). Bấm «Lưu và chia lượt lại».",
                "BƯỚC 5 — HUẤN LUYỆN KỊCH BẢN (để cả nhóm bám sát một kịch bản): trước đó hãy chuyển kịch bản sang «Tạo video hàng loạt» (prompt đang chờ). Trong hộp «Chạy theo lượt» bấm «Lấy từ kịch bản đang chờ» — app soạn bản huấn luyện tiếng Anh gồm lời dẫn + toàn bộ cảnh đánh số. Đọc lại, sửa nếu cần, rồi bấm «Lưu và chia lượt lại». Từ đó MỖI tài khoản vào lượt — cả 5 cái đầu lẫn tài khoản vào thay khi có cái hết hạn mức — được Muse huấn luyện kịch bản này trước (cột PROXY hiện «⏳ Đang huấn luyện kịch bản … (chưa nhận prompt)»), học xong mới nhận prompt. Tài khoản đã học rồi thì vào chạy ngay. Chạy kịch bản MỚI thì bấm «Lấy từ kịch bản đang chờ» lại và Lưu. Để trống ô = không huấn luyện.",
                "BƯỚC 6 — Xem dòng tóm tắt phía trên bảng phải ghi «Chạy theo lượt: BẬT — 5 lượt · đang chạy 5 · chờ lượt …». Cột PROXY / IP: tài khoản đang chạy ghi «▶ Đang chạy lượt · tên proxy», các tài khoản khác ghi «Chờ lượt #1, #2, …» theo thứ tự sẽ vào.",
                "BƯỚC 7 — Sang «Tạo video hàng loạt» chạy kịch bản như bình thường. KHÔNG cần làm gì thêm: khi một tài khoản bị Muse báo hết hạn mức, nó chuyển sang «Chờ lượt (hết hạn mức…)» và tài khoản «Chờ lượt #1» nhận proxy của nó ngay, nhận luôn các prompt còn chờ của kịch bản.",
                "BƯỚC 8 — Làm tay khi cần: tài khoản đang chờ có nút «Vào lượt» (cho chạy ngay). Muốn nó lấy proxy của một tài khoản cụ thể thì TÍCH ô chọn của đúng 1 tài khoản đang chạy trước, rồi bấm «Vào lượt» ở tài khoản chờ. Tài khoản đang chạy có nút «Nhường lượt» để đưa về hàng chờ và giao proxy cho tài khoản kế tiếp. Tài khoản đang chạy dở 1 video thì phải đợi xong mới chuyển được.",
                "BƯỚC 9 — Đọc số liệu: cột «Hạn mức» có «tuần: 9/~15» = 7 ngày qua tạo 9 video, ước lượng mỗi tuần làm được ~15 (học từ các lần Muse báo hết hạn mức). Dòng tóm tắt ghi tổng video 7 ngày của cả nhóm và trung bình video/tuần mỗi tài khoản. Chưa chạm hạn mức lần nào thì chỉ hiện «7 ngày: N video».",
                "BƯỚC 10 — Muốn tắt: bấm «Chạy theo lượt», bỏ tích «Bật Chạy theo lượt», Lưu. Mọi tài khoản bật lại chạy cùng lúc như cũ. Tài khoản từng ở chế độ Tự xoay Pool nên bật Chạy theo lượt để app gán proxy lại.",
            ],
            "action_page": "accounts",
            "action_label": "Mở Tài khoản Muse",
        },
        {
            "badge": "Mới",
            "title": "Tài khoản Muse: biết mỗi nick tạo được bao nhiêu video/ngày và còn tải được video không",
            "summary": "App tự học từ dữ liệu chạy thật, không gửi gì lên Muse, không tốn lượt. Mỗi lần Muse báo hết hạn mức, app ghi lại và đếm số video thật sự tải xong trong ngày đó (kể cả video Muse vẫn tạo SAU khi báo hết). Số video/ngày = trung vị các ngày chạm hạn mức. Cột Tải kiểm tra 10 lượt gần nhất: video báo xong phải có tệp thật trên máy. Hãy đọc và làm theo các bước.",
            "steps": [
                "BƯỚC 1 — Mở «Tài khoản Muse». Cột «Lượt tạo» giờ hiện «Hôm nay X / ~Y»: X là số video tải xong hôm nay, Y là số ước lượng mỗi ngày. Có dấu «≥» nghĩa là tài khoản chưa từng chạm hạn mức nên app mới biết cận dưới.",
                "BƯỚC 2 — Dưới đó có nhãn «Tải: …»: xanh «Tải được» = tải bình thường; vàng «Chập chờn»; đỏ «Không tải được» = hai lượt gần nhất đều hỏng, hãy bấm «Chi tiết» và kiểm tra thư mục lưu / đăng nhập lại trước khi giao thêm việc. Di chuột vào nhãn để xem lỗi gần nhất.",
                "BƯỚC 3 — Cột «Hạn mức» hiện số theo dữ liệu thật trước (ví dụ «~25/ngày · còn 7»), dòng dưới là số «Muse báo». Nếu thấy «vẫn tạo được N sau khi báo hết» nghĩa là hạn mức của Muse là mềm: tài khoản vẫn dùng được nhưng nên theo dõi nhãn Tải.",
                "BƯỚC 4 — Con số chính xác dần khi chạy nhiều ngày (độ tin cậy hiện trong chú thích khi di chuột). Ngày đầu chưa có dữ liệu sẽ ghi «Chưa đủ dữ liệu».",
            ],
            "action_page": "accounts",
            "action_label": "Mở Tài khoản Muse",
        },
        {
            "badge": "Sửa lỗi",
            "title": "Chuyển kịch bản sang Veo 3 đã vào đúng hàng đợi Veo · Bỏ Thoại phim và AI Voice",
            "summary": "Trước đây bấm «Duyệt và chuyển sang Tạo video hàng loạt» luôn đưa prompt vào hàng đợi Muse, nên khi đang dùng Veo 3 thì hàng đợi Veo trống. Giờ app gửi theo nơi đang chọn ở trang Tạo video (Muse hoặc Veo 3, kèm mô hình, tỉ lệ và Google Flow / API). Trang Thoại phim và AI Voice đã bỏ khỏi app. Hãy đọc và làm đủ các bước dưới đây.",
            "steps": [
                "BƯỚC 1 — Mở «Tạo video hàng loạt», bấm «Veo 3» ở góc trên (hoặc «Muse» nếu muốn chạy Muse). Chọn mô hình Veo và tỉ lệ khung TRƯỚC khi chuyển.",
                "BƯỚC 2 — Quay lại «Viết kịch bản» → bước 04 → bấm «Duyệt và chuyển sang Tạo video hàng loạt». Prompt sẽ vào đúng hàng đợi vừa chọn ở bước 1.",
                "BƯỚC 3 — Mở lại «Tạo video hàng loạt» → tab Veo 3: kiểm tra các prompt đã hiện trong hàng đợi rồi tự bấm «Chạy». App không tự chạy.",
                "BƯỚC 4 — Lời thoại vẫn xuất được ở bước 05 bằng «Thoại TXT» / «Chép Thoại»; không còn nút chuyển sang AI Voice.",
            ],
            "action_page": "studio",
            "action_label": "Mở Tạo video hàng loạt",
        },
        {
            "badge": "Thay đổi",
            "title": "Hướng dẫn theo ngách viết lại theo quy trình mới",
            "summary": "Các bước trong popup hướng dẫn theo ngách (NotebookLM → sườn → kịch bản) đã viết lại cho đúng giao diện hiện tại: tách sườn bằng nút «Tách sườn từ kịch bản» ở bước 01, viết kịch bản bằng «Chạy tự động», duyệt ở bước 04. Không còn đi qua AI Skill Center.",
            "steps": [
                "Mở hướng dẫn ngách, đọc hết từng bước trước khi làm.",
                "Làm đúng thứ tự: NotebookLM → «Tách sườn từ kịch bản» → lưu sườn → chọn sườn + chủ đề + Agent → «Chạy tự động» → duyệt ở bước 04.",
            ],
            "action_page": "agents",
            "action_label": "Mở Viết kịch bản",
        },
        {
            "badge": "Thay đổi",
            "title": "Giao diện gọn hơn: bỏ Trang chủ, Tạo video về bố cục cũ, bỏ ô thống kê ở bước Kiểm duyệt",
            "summary": "Hãy đọc và làm theo từng bước để quen giao diện mới. App giờ mở thẳng vào «Viết kịch bản» (không còn Trang chủ). Trang Tạo video không còn thanh 4 mục ngang mà trở lại bố cục cũ: hàng đợi bên trái, khung tạo video bên phải. Bước 04 Kiểm duyệt bỏ hàng ô «Số prompt / Có ảnh tham chiếu / Phiên bản».",
            "steps": [
                "BƯỚC 1 — Mở app: bạn sẽ vào thẳng «Viết kịch bản». Muốn tới trang khác, bấm tên trang ở thanh bên trái (không còn mục Trang chủ).",
                "BƯỚC 2 — Mở «Tạo video hàng loạt»: nhập prompt và thiết lập ở khung bên phải như trước, hàng đợi hiển thị bên trái. Kiểm tra lại các thiết lập (tỉ lệ, thời lượng, engine) trước khi bấm «Chạy ngay» hoặc «Chỉ thêm vào hàng đợi».",
                "BƯỚC 3 — Mở Viết kịch bản → bước 04 «Kiểm duyệt»: đọc danh sách kiểm tra bên dưới (số prompt, ảnh tham chiếu vẫn xem được ở bảng cảnh), sửa lỗi bắt buộc rồi mới duyệt.",
                "BƯỚC 4 — Nếu bạn từng bấm vào Trang chủ để xem hoạt động gần đây, hãy dùng trang «Lịch sử» thay thế.",
            ],
            "action_page": "agents",
            "action_label": "Mở Viết kịch bản",
        },
        {
            "badge": "Mới",
            "title": "Viết kịch bản tự động từ sườn: ĐỌC KỸ rồi làm đủ từng bước",
            "summary": "Quy trình mới chỉ cần một nút nhưng vẫn có những bước bạn bắt buộc phải tự làm: chọn sườn, nhập chủ đề, chọn Agent, rồi tự xem và tự duyệt. Hãy đọc hết các bước bên dưới và làm lần lượt, đừng bỏ bước nào. App KHÔNG tự duyệt kịch bản và KHÔNG tự chạy video; hai việc đó luôn do bạn bấm. Lưu ý: chưa kiểm chứng trên Windows / Claude Code / Codex / Gemini thật, nên nếu Agent báo lỗi hãy làm theo bước 9.",
            "steps": [
                "BƯỚC 1 — Kiểm tra Agent: cài ít nhất một trong Claude Code, Codex hoặc Gemini CLI trên máy và đăng nhập sẵn. Nếu chưa có, bước 01 sẽ báo «Chưa thấy Claude Code / Codex / Gemini CLI» và nút chạy không làm được gì.",
                "BƯỚC 2 — Mở «Viết kịch bản» → bước 01 «Sườn kịch bản». Nếu chưa có sườn nào: bấm «Thêm sườn mới», điền các hồi rồi bấm Lưu; hoặc bấm «Tách sườn từ kịch bản» (cửa sổ nhỏ hiện ra) → dán câu chuyện hoặc chọn file trong input/ → chọn Agent → bấm «Chạy tách sườn» và chờ bản «Chờ lưu» xuất hiện trong thư viện, mở ra kiểm tra rồi bấm «Lưu vào thư viện».",
                "BƯỚC 3 — Bấm đúng MỘT sườn trong cột thư viện bên trái (sườn được chọn sẽ sáng lên và tên nó hiện trong khối «Viết kịch bản tự động»). Nếu tên sườn trong khối đó chưa đúng thì chưa được bấm chạy.",
                "BƯỚC 4 — Trong khối «Viết kịch bản tự động»: gõ chủ đề / ý tưởng câu chuyện vào ô «Chủ đề» (bắt buộc, để trống app sẽ không chạy). Nếu cần, mở mục «Nhân vật và thời lượng» để ghi nhân vật chính và số giây mong muốn.",
                "BƯỚC 5 — Ở ô «Agent» cạnh nút chạy, chọn Agent bạn muốn dùng (chỉ hiện các Agent đã cài). Muốn đổi Agent thì đổi ở đây trước khi bấm chạy; đang chạy thì không đổi được, hãy bấm Dừng rồi chạy lại.",
                "BƯỚC 6 — Bấm «Chạy tự động». Trang tự chuyển sang bước 02 và đầu trang hiện «Bước i/n: tên phần đang chạy · %». Hãy để app mở, không đóng cửa sổ Agent nếu nó bật lên; chỉ bấm Dừng khi muốn hủy.",
                "BƯỚC 7 — Chờ đến khi app tự mở bước 04 «Kiểm duyệt». Nếu thanh % dừng lâu hoặc có thông báo «Agent dừng giữa chừng», mở nhật ký ở bước 02 để xem lỗi, sửa chủ đề / sườn rồi chạy lại.",
                "BƯỚC 8 — Ở bước 04: đọc từng cảnh, xem danh sách lỗi bắt buộc / cảnh báo (lỗi bắt buộc phải sửa hết mới duyệt được), sửa ở bước 03 «Viết Prompt» nếu cần. Chỉ khi bạn hài lòng mới bấm «Duyệt và chuyển sang Tạo video hàng loạt». Sang đó vẫn phải tự bấm bắt đầu thì video mới chạy.",
                "BƯỚC 9 — Nếu có sự cố: chụp màn hình bước 02 (nhật ký) và báo lại, đừng bấm chạy liên tục vì mỗi lần chạy tốn lượt của Agent. Đã bỏ khỏi trang: Tóm tắt kịch bản, thẻ % cũ, khối Workflow Claude / Codex ở cuối trang, nút Lưu và nút «Tiếp tục viết Prompt».",
            ],
            "action_page": "agents",
            "action_label": "Mở Viết kịch bản",
        },
        {
            "badge": "Mới",
            "title": "Viết kịch bản: một không gian 5 bước, không còn nhảy sang AI Skill Center",
            "summary": "Thanh bước ngang 01 Sườn kịch bản · 02 Viết kịch bản · 03 Viết Prompt · 04 Kiểm duyệt · 05 Xuất kết quả. Mỗi bước hiện trạng thái (xong / đang chạy / lỗi / cần duyệt), bạn bấm sang bước nào cũng được mà không mất dữ liệu. Phía trên có tên dự án, Nhân bản, trạng thái tự lưu và nút Dừng khi AI đang chạy.",
            "steps": [
                "Mở Viết kịch bản → bước 01 chọn sườn, nhập chủ đề rồi bấm «Chạy tự động» (xem mục trên).",
                "Bước 03 là bảng prompt theo cảnh: sửa, khóa cảnh, nhân bản, đổi thứ tự, viết lại cảnh đã chọn hoặc cả kịch bản (cảnh đã khóa được giữ nguyên).",
                "Bước 04 kiểm tra thiếu prompt, mã cảnh, thời lượng, ảnh tham chiếu… theo 4 mức (lỗi bắt buộc / cảnh báo / gợi ý / đạt) rồi duyệt; bước 05 xuất Prompt TXT (mỗi prompt một dòng), Thoại TXT, Kịch bản TXT, JSON hoặc chuyển thẳng sang module khác.",
            ],
            "action_page": "agents",
            "action_label": "Mở Viết kịch bản",
        },
        {
            "badge": "Mới",
            "title": "Tạo video hàng loạt: 4 mục ngang và nhận cảnh trực tiếp từ kịch bản",
            "summary": "Trang đổi tên thành «Tạo video hàng loạt» với 4 mục ngang: 01 Nhập dữ liệu · 02 Thiết lập · 03 Hàng đợi · 04 Kết quả. Bước Xuất kết quả của kịch bản chuyển cảnh sang hàng đợi, tự chia mỗi lượt tối đa 200 prompt, gửi lại sau khi gián đoạn không tạo trùng. Hàng đợi chỉ chạy khi bạn bấm bắt đầu.",
            "steps": [
                "Ở bước 05 của Viết kịch bản chọn phạm vi (cả dự án / chương / cảnh đã chọn / cảnh đã duyệt) → «→ Tạo video hàng loạt». Kịch bản phải được duyệt trước.",
                "Mở Tạo video hàng loạt → mục 03 Hàng đợi để xem các cảnh vừa nhận; kiểm tra mục 02 Thiết lập rồi bấm chạy.",
            ],
            "action_page": "studio",
            "action_label": "Mở Tạo video hàng loạt",
        },
        {
            "badge": "Mới",
            "title": "AI Skill Center gọn hơn: Thư viện Skill và Cài đặt Skill & hệ thống",
            "summary": "Bỏ thanh bên trong. Thư viện Skill hiện dạng thẻ (hoặc danh sách) có tìm kiếm, lọc theo nhóm / trạng thái, sắp xếp, ghim; bấm Chi tiết để xem thông tin, phiên bản & khôi phục, kiểm thử. Các cài đặt cũ nằm trong 6 nhóm A–F ở mục Cài đặt.",
            "steps": [
                "Mở AI Skill Center: mục THƯ VIỆN SKILL là mặc định; bấm «Chi tiết» trên một Skill để xem phiên bản và kiểm thử.",
                "Chuyển sang CÀI ĐẶT SKILL & HỆ THỐNG để dùng Engine, nhập Skill, GitHub & cập nhật, Agent & Workflow, Phân quyền, Chẩn đoán.",
            ],
            "action_page": "skills",
            "action_label": "Mở AI Skill Center",
        },
        {
            "badge": "Mới",
            "title": "App tự hỏi Muse hạn mức: token còn lại và số video còn tạo được hôm nay",
            "summary": "Muse không cho app đọc số dư trên giao diện, nên app hỏi thẳng trong khung chat bằng một câu cố định rồi đưa câu trả lời vào cột «Hạn mức (Muse báo)» của bảng Tài khoản Muse. App tự hỏi mỗi 6 giờ cho tài khoản LIVE đang rảnh (chỉ khi hàng đợi video trống, không giành tài khoản đang tạo video). Muse là AI trò chuyện nên số nó báo có thể sai: ô luôn ghi giờ hỏi, rê chuột vào để xem câu trả lời gốc và đối chiếu với giao diện Muse.",
            "steps": [
                "Mở Tài khoản Muse → bấm «Hỏi hạn mức Muse» (tick chọn dòng để chỉ hỏi những tài khoản đó, không chọn thì hỏi mọi tài khoản đang bật).",
                "Đợi Muse trả lời (vài chục giây mỗi tài khoản); cột «Hạn mức (Muse báo)» tự cập nhật.",
                "Rê chuột vào ô hạn mức để xem giờ hỏi và câu trả lời gốc. Số khác với giao diện Muse thì tin giao diện Muse.",
                "Không muốn tự hỏi nữa: tắt cài đặt auto_quota (mặc định bật, hỏi lại sau mỗi 6 giờ).",
            ],
            "action_page": "accounts",
            "action_label": "Mở Tài khoản Muse",
        },
        {
            "badge": "Mới",
            "title": "Bảng tài khoản Muse mới: nhìn là biết nick nào LIVE, LIMIT, DIE",
            "summary": "Trang Tài khoản Muse có bảng mới: ô chọn và số thứ tự, lượt tạo (hôm nay / tổng / chờ / lỗi), proxy, nhãn tình trạng LIVE · BẬN · LIMIT · DIE · CHẶN · MỚI · TẮT, giờ mở lại khi hết giới hạn và dòng trạng thái gần nhất. Các bước sau sẽ thêm bộ lọc theo nhãn và thao tác hàng loạt trên các dòng đã chọn.",
            "steps": [
                "Mở Tài khoản Muse: mỗi dòng có một nhãn tình trạng — LIVE là dùng được, LIMIT là hết giới hạn (xem cột Mở lại), DIE là cần đăng nhập lại.",
                "Cột Trạng thái gần nhất cho biết lỗi hoặc kết quả kiểm tra mới nhất của tài khoản đó.",
                "Tick ô vuông đầu dòng để chọn tài khoản; số tài khoản đã chọn hiện phía trên bảng và được giữ khi bảng làm mới.",
            ],
            "action_page": "accounts",
            "action_label": "Mở Tài khoản Muse",
        },
        {
            "badge": "Sửa lỗi",
            "title": "Tải video nhanh hơn: chờ file đang về, không bấm tải lại nên không bị trùng",
            "summary": "Khi mạng/proxy chậm, app từng tưởng Muse chưa xong nên tải lại trang và bấm Lưu thêm lần nữa — mỗi lần là một bản tải mới (video (1), (2)…) và phải tải lại từ đầu nên rất lâu. Từ bản này, nếu Chrome vẫn đang tải file về thì app chờ tiếp tới khi xong (tối đa 15 phút), còn nếu lần bấm trước đã tải xong thì lấy luôn file đó; chỉ khi không có file nào đang về mới tải lại trang như cũ.",
            "steps": [
                "Chạy tạo video như bình thường.",
                "Dòng trạng thái «Chrome vẫn đang tải video về… chờ tiếp» nghĩa là đang chờ file, không phải bị treo.",
                "Mỗi cảnh chỉ còn một file, không còn các bản «(1)», «(2)» sinh thêm.",
            ],
            "action_page": "studio",
            "action_label": "Mở Studio",
        },
        {
            "badge": "Sửa lỗi",
            "title": "Không còn sót video tải trùng «(1)», «(2)» ngoài thư mục lưu",
            "summary": "Đôi khi Muse / Chrome tải cùng một video 2–3 lần (tên tiếng Anh kèm «(1)», «(2)») vào thư mục lưu. App vẫn đưa một bản vào thư mục dự án (Cảnh 01.mp4, Cảnh 02.mp4…) nhưng các bản thừa bị bỏ lại bên ngoài. Từ bản này, sau khi đưa video vào thư mục dự án, app tự xóa các bản thừa giống hệt từng byte; file khác nội dung hoặc đang tải dở thì giữ nguyên.",
            "steps": [
                "Chạy tạo video như bình thường — video vào <thư mục lưu>\\<Tên dự án>\\Cảnh 01.mp4, Cảnh 02.mp4…",
                "Ngoài thư mục lưu không còn các file tên tiếng Anh tải trùng.",
                "Các file thừa từ những lần chạy trước bản này: mở thư mục dự án kiểm tra đủ cảnh rồi tự xóa các file tên tiếng Anh bên ngoài.",
            ],
            "action_page": "studio",
            "action_label": "Mở Studio",
        },
        {
            "badge": "Sửa lỗi",
            "title": "Codex không còn bị «approval request failed» / «blocked by policy» khi chạy ngầm",
            "summary": "Trước đây nếu Codex trên máy đang bật chế độ hỏi quyền, mọi lệnh (kể cả đọc file) bị từ chối vì chạy ngầm không có ai bấm đồng ý — nhật ký báo lỗi nhưng app vẫn hiện «Thành công». Từ bản này app tắt hỏi quyền khi gọi Codex chạy ngầm và trên Windows tự bật sandbox của Codex (không cần quyền quản trị; vẫn chỉ ghi được trong thư mục HanaMedia), và nếu vẫn bị chặn thì báo lỗi rõ ràng thay vì «Thành công».",
            "steps": [
                "Cập nhật xong, chạy lại việc vừa bị chặn (ví dụ «Kịch bản theo sườn») bằng Codex — không cần cài đặt gì thêm.",
                "Nhật ký không còn dòng «approval request failed» và kết quả được ghi vào output\\<tên dự án>\\.",
                "Nếu vẫn thấy báo «Codex bị chặn quyền chạy lệnh»: mở C:\\Users\\<tên bạn>\\.codex\\config.toml bằng Notepad, thêm ở cuối file hai dòng: [windows] và sandbox = \"unelevated\", lưu lại rồi chạy lại.",
                "Nếu trước đây bạn đã thêm dòng approval_policy = \"never\" vào config.toml: giữ cũng được khi đã có [windows] sandbox ở trên; hoặc xóa đi để Codex hỏi quyền như cũ khi bạn tự dùng.",
            ],
            "action_page": "agents",
            "action_label": "Mở Viết kịch bản",
        },
        {
            "badge": "Mới",
            "title": "Tự chọn số tài khoản Muse chạy cùng lúc · Tài khoản mới không cần bấm Đăng nhập",
            "summary": "Trước đây app tự giới hạn số tài khoản chạy cùng lúc theo RAM / CPU (nhiều máy chỉ được 5), các tài khoản còn lại phải chờ. Giờ bạn tự chọn tới 20 tài khoản trong Cài đặt, áp dụng ngay cả khi đang chạy. Tài khoản «Chưa kiểm tra» không cần bấm Đăng nhập: tới lượt, app tự mở Chrome đăng nhập.",
            "steps": [
                "Vào «Cài đặt» → khung «Thư mục & hiệu năng» → ô «Số tài khoản chạy cùng lúc».",
                "Chọn số tài khoản muốn chạy (ví dụ 8 hoặc 10) rồi bấm ra ngoài ô — app báo «Đã cho … tài khoản chạy cùng lúc».",
                "Để «Theo máy» nếu muốn app tự chọn theo RAM / CPU như cũ.",
                "Chọn cao hơn số khuyến nghị: nếu máy chậm hoặc Chrome treo thì hạ số xuống.",
                "Ở «Tài khoản Muse», tài khoản «Chưa kiểm tra» giờ hiện nút mờ «Đăng nhập trước» — không cần bấm, tới lượt app tự đăng nhập.",
            ],
            "action_page": "settings",
            "action_label": "Mở Cài đặt",
        },
        {
            "badge": "Mới",
            "title": "Chạy tự động xong → tự tách sườn theo hồi (không cần NotebookLM)",
            "summary": "Giờ hai cách làm nối liền nhau: hàng đợi tự động vẫn viết prompt và đưa vào Studio như cũ, đồng thời Claude / Codex tự phân tích kịch bản theo từng hồi giống câu lệnh mẫu NotebookLM, rồi để bản sườn nháp trong thư viện sườn. Bạn duyệt sườn đó và dùng lại để viết kịch bản mới với bối cảnh / nhân vật khác.",
            "steps": [
                "Gửi video vào hàng đợi chạy tự động như mọi khi.",
                "Khi video xong, dòng kết quả trong hàng đợi báo «Đang tự tách sườn theo hồi».",
                "Đợi vài phút rồi vào «AI Skill Center» → tab «Sườn kịch bản»: bản nháp mới nằm đầu danh sách → xem, sửa nếu cần → bấm lưu vào thư viện.",
                "Vào «Viết kịch bản» → chọn workflow «Kịch bản theo sườn» → chọn sườn vừa lưu → ghi ý tưởng mới → chạy Claude / Codex.",
                "Vẫn muốn dùng NotebookLM? Cách làm tay trong «Hướng dẫn theo ngách» vẫn giữ nguyên.",
            ],
            "action_page": "skills",
            "action_label": "Mở AI Skill Center",
        },
        {
            "badge": "Sửa lỗi",
            "title": "Workflow chỉ viết prompt — không tự tạo ảnh, không tiêu credit vidIQ / ElevenLabs / Canva",
            "summary": "Trước đây khi chạy workflow, Claude Code có thể tự gọi công cụ tạo ảnh trong tài khoản claude.ai của bạn. Từ bản này, mọi lần app gọi Claude (chạy nền, cửa sổ trò chuyện, Skill Center, QC ảnh) đều tắt các công cụ đó. Ảnh tham chiếu nhân vật bạn tự tạo trong Reference Studio như bình thường.",
            "steps": [
                "Gửi video / bấm chạy workflow như mọi khi — không cần cài đặt gì thêm.",
                "Workflow phân tích, viết prompt rồi ghi kết quả vào output\\<tên>\\; app tự nhập prompt vào hàng đợi Studio.",
                "Cần ảnh tham chiếu nhân vật thì vào «Reference Studio» để tạo; workflow không tự làm ảnh nữa.",
                "Nếu bạn từng tự sửa kỹ năng Universal thì bản của bạn được giữ nguyên; bản chưa sửa được tự thay bằng bản mới.",
            ],
            "action_page": "agents",
            "action_label": "Mở không gian AI Agent",
        },
        {
            "badge": "Dễ dùng hơn",
            "title": "Thông báo lỗi dễ hiểu · Bấm để đóng · Hỏi lại trước khi xóa",
            "summary": "Khi mất kết nối hay bộ chạy gặp lỗi, thông báo nói rõ chuyện gì xảy ra và nên làm gì (không còn chữ kỹ thuật như «urlopen error» hay «Lỗi 500»). Nút «Xóa proxy chết» và «Xóa khóa đã lưu» (khóa Google Veo) giờ hỏi lại trước khi xóa.",
            "steps": [
                "Thấy thông báo lỗi ở góc dưới: đọc phần gợi ý cách xử lý (thường là đợi vài giây rồi bấm lại, hoặc đóng và mở lại app).",
                "Bấm vào thông báo để đóng ngay; bôi đen chữ trong thông báo để sao chép khi cần gửi hỗ trợ.",
                "Câu thông báo dài sẽ hiện lâu hơn để kịp đọc (tối đa 30 giây).",
                "Bấm «Xóa proxy chết» hoặc «Xóa khóa đã lưu» sẽ có hộp hỏi lại — chọn «Yes» mới xóa, «No» để giữ nguyên.",
            ],
            "action_page": "accounts",
            "action_label": "Mở Tài khoản Muse",
        },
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
