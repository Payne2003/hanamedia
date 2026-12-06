# Reference Studio

Mục tiêu: đưa kịch bản vào HanaMedia, bật **Tự động tạo & gán**. Sau đó app tự làm các bước sau:

1. Tạo **một ảnh Master** cho mỗi nhân vật. Mỗi nhân vật chỉ tạo một lần, mọi cảnh dùng chung ảnh này.
2. Tạo **một ảnh mở đầu cho từng cảnh**. Muse nhận kèm ảnh Master của các nhân vật có trong cảnh đó.
3. Gắn các ảnh này vào prompt video của từng cảnh và chuyển prompt sang chế độ **Ảnh → Video**.
4. **Không gửi** prompt nào đi khi còn thiếu ảnh, ảnh đã cũ hoặc có quá 10 ảnh.

## Cấp chức năng cho khách

Reference Studio (tạo ảnh Master, ảnh cảnh, Agent QC) là **chức năng riêng**, giống AI Voice, Thoại phim và Universal:

- Máy Super Admin luôn dùng được.
- Khách chỉ thấy mục **Reference Studio** khi Super Admin tick quyền **Reference Studio** cho tài khoản bản quyền của họ: trang **Bản quyền › tài khoản › Quyền**, rồi gia hạn hoặc đăng lại key. Máy khách tự nhận key mới.
- Khách chưa được cấp thì:
  - menu bị ẩn và API `/api/references/*` trả 403;
  - bộ chạy nền không tạo ảnh, không chạy QC;
  - nhập kịch bản không tự bật tạo ảnh.

## Cách dùng

1. Nhập kết quả workflow kịch bản ở **Không gian Agent** như trước. Mỗi kết quả là một dự án.
   - Cảnh được nhận diện theo mã cảnh `SCENE_001`…, nên nhập lại bản đã sửa cũng không bị lệch.
2. Mở **Reference Studio** (menu trái, ngay dưới Không gian Agent) và chọn dự án.
3. Ở tab **Tổng quan**:
   - Chọn tỉ lệ ảnh và số ảnh tối đa mỗi lượt.
   - Nếu muốn, bật *Tự duyệt ảnh vừa tạo*.
   - Bật công tắc **Tự động tạo & gán**. App hỏi xác nhận kèm số ảnh dự kiến, vì mỗi ảnh tốn một lượt Muse.
   - Muốn kịch bản nhập sau này tự chạy luôn thì bật *Tự bật cho kịch bản nhập sau này*.
   - Ở khối **Tài khoản tạo ảnh**, tắt *Dùng mọi tài khoản đang bật* rồi tick các tài khoản Muse muốn dùng để tạo ảnh. Ảnh chỉ được tạo bằng những tài khoản này; nếu chúng đang bận, tác vụ ảnh sẽ chờ chứ không lấy tài khoản khác.
4. Ở tab **Nhân vật**, xem và **Duyệt** ảnh Master.
   - Ảnh cảnh có nhân vật chỉ được tạo sau khi Master của nhân vật đó đã duyệt.
   - Nếu bật tự duyệt thì bước này tự chạy.
5. Ở tab **Ảnh từng cảnh**, mỗi cảnh có các thao tác:
   - Duyệt, Tạo lại.
   - Trong menu ⋯: Chọn ảnh (từ thư viện hoặc tải từ máy), Sửa mô tả.
   - Lọc nhanh theo *Cần xử lý*.
6. Tab **Gán vào Prompt** cho biết từng prompt đã nhận ảnh nào:
   - Thứ tự ảnh: ảnh cảnh → Master → ảnh bạn tự thêm.
   - Mỗi prompt có trạng thái *Sẵn sàng* hoặc *Chặn: lý do*.
7. Bấm **Chạy** ở Studio như bình thường. Prompt chưa đủ ảnh hiện nhãn **Chờ ảnh** cùng lý do, ví dụ "Chờ ảnh cảnh" hoặc "Chờ Master: A". Bộ chạy bỏ qua các prompt này cho đến khi đủ ảnh.

### Prompt tạo ảnh

- **Ảnh Master nhân vật** là **một tấm turnaround sheet**: chính diện toàn thân, góc 3/4, góc nghiêng, sau lưng và một ảnh cận mặt. Tất cả nằm trong cùng một ảnh, cùng một người, cùng trang phục, nền trơn.
- **Ảnh cảnh** là **một tấm storyboard**. Hành động của cảnh được chia thành các khoảnh khắc liên tiếp, đọc từ trái sang phải, trên xuống dưới:
  - Cảnh ≤ 4 giây: 2 khung.
  - Cảnh dài hơn: lưới 2×2 (4 khung).
  - Nhân vật giữ y hệt ảnh Master gửi kèm.
- Nếu Muse vẫn trả về nhiều ảnh rời, app tự ghép tối đa 6 ảnh thành một tấm lưới.

### Agent QC ảnh

Ở tab **Tổng quan**, khối **Agent QC ảnh**:

1. Bật QC.
2. Chọn AI dùng để kiểm tra:
   - Mặc định: **Claude Code / Codex đã cài và đăng nhập trên máy**. App giao cho CLI kỹ năng `reference-image-qc` (SKILL.md) và các ảnh; CLI chỉ được đọc, không sửa gì. Không cần khóa API. Cài và đăng nhập ở *Không gian Agent › Kiểm tra máy*.
   - Hoặc Gemini / ChatGPT / Claude qua khóa API ở *Cài đặt › Kết nối AI*.
3. Đặt điểm tối thiểu (mặc định 75).

Mỗi ảnh vừa tạo được gửi cho Agent QC kèm prompt tạo ảnh và ảnh Master. Agent chấm theo checklist:

- giải phẫu (tay, ngón, mặt, khớp)
- đồng nhất nhân vật với Master
- đủ số khung / đủ góc, đúng thứ tự hành động
- bố cục, ánh sáng, chữ / watermark lạ, khớp mô tả cảnh

Kết quả là **Đạt / Cảnh báo / Không đạt** kèm điểm, danh sách lỗi (mức độ, vị trí) và gợi ý sửa.

- Có lỗi *nghiêm trọng* thì luôn là Không đạt. Có lỗi *lớn* thì tối đa là Cảnh báo.
- Khi bật *Tự duyệt*, ảnh **chỉ được tự duyệt khi QC Đạt**. Ảnh Cảnh báo / Không đạt chờ bạn xem.
- Trên thẻ ảnh có thể chọn **Báo cáo QC**, **Kiểm tra QC** (chạy lại) và **Tạo lại theo gợi ý QC**. Thao tác tạo lại tốn một lượt Muse nên app hỏi xác nhận.
- Lỗi gọi AI (hết hạn mức, sai khóa) không tự chạy lại và không tự tạo ảnh mới.

### Khi tác vụ báo "Chưa rõ kết quả"

Trường hợp này là tác vụ đã gửi sang Muse nhưng app không lấy được ảnh về, chẳng hạn do mất mạng hoặc tắt máy giữa chừng. App **không tự gửi lại** vì sẽ tốn thêm lượt. Cách xử lý:

1. Mở cuộc trò chuyện Muse để xem kết quả.
2. Bấm **Lấy lại kết quả**: app mở lại đúng cuộc trò chuyện đó và tải ảnh về, không gửi yêu cầu mới.
3. Nếu Muse thật sự chưa tạo được ảnh, bấm **Tạo lại**. App hỏi xác nhận trước khi gửi.

## Thay đổi kỹ thuật chính

| Phần | File |
|---|---|
| Dữ liệu (ảnh cảnh, tác vụ ảnh, lượt chạy; cột mới cho cảnh/dự án/prompt), lập kế hoạch, Auto Mapper, chặn chạy, khôi phục | `runner/references.py` |
| Bước chặn nằm **trong** giao dịch nhận prompt; `claim_reference`; khôi phục sau khi khởi động lại | `runner/store.py` |
| Luồng tạo ảnh (Master trước, ảnh cảnh sau) chạy song song với bộ chạy video | `runner/engine.py` |
| Gửi yêu cầu tạo ảnh lên Muse và tải ảnh (bytes thật, kiểm tra định dạng) | `runner/muse_image.py` |
| API `/api/references/*` (quyền `create_jobs`, cần xác nhận khi tốn lượt) | `app.py` |
| Agent QC ảnh (hàng đợi, chấm điểm, tự duyệt khi đạt) | `runner/reference_qc.py` |
| Giao diện 4 tab | `hanaqt/pages/references.py` |
| Nhãn Chờ ảnh / Đủ ảnh trên thẻ Studio | `hanaqt/pages/studio.py` |
| Menu trái cuộn được khi cửa sổ thấp | `hanaqt/app.py` |

## Kết quả kiểm thử

Kiểm thử chỉ dùng ảnh PNG tạo tại chỗ và trình duyệt giả, **không gọi Muse thật** và không tốn lượt.

| Tiêu chí | Kết quả | Kiểm thử |
|---|---|---|
| 12 cảnh, 3 nhân vật: đúng 3 Master, ảnh cảnh nhận đúng Master của cảnh, không tạo trùng | PASS (giả lập) | `test_one_master_per_character…` |
| Ảnh tải về hỏng, quá nhỏ hoặc không phải ảnh thì bị từ chối, tác vụ không bị coi là xong | PASS | `test_invalid_or_tiny_download…` |
| Khởi động lại: tác vụ chưa gửi chạy lại; tác vụ đã gửi chuyển sang *chưa rõ* và chỉ gửi lại khi người dùng xác nhận | PASS | `test_restart_recovers…`, `test_failure_before_submit…` |
| Prompt bị chặn cho tới khi đủ ảnh; ảnh được gắn đúng thứ tự; chuyển sang Ảnh → Video | PASS | `test_jobs_blocked_until…` |
| Ảnh mới chưa duyệt hoặc Master đổi làm ảnh cảnh cũ thì chặn đúng các cảnh liên quan | PASS | `test_candidate_only_or_stale…` |
| Giữ ảnh người dùng tự thêm; quá 10 ảnh thì chặn và báo tên prompt, không tự cắt ảnh | PASS | `test_manual_images_kept…` |
| Không sửa prompt đang chạy; nhập lại cùng nhóm prompt không tạo trùng | PASS | `test_running_job…`, `test_replaying…` |
| Gắn ảnh chạy song song với bộ nhận prompt: không giao prompt thiếu ảnh | PASS | `test_race_mapper_and_claim…` |
| Nhập lại kịch bản đổi thứ tự hoặc sửa cảnh: giữ ID; chỉ cảnh bị sửa thành ảnh cũ; cảnh bị xóa được gỡ | PASS | `test_reorder_and_edit…` |
| Ảnh workflow nằm trong thư mục kết quả được nhập; đường dẫn `../` bị từ chối | PASS | `test_workflow_scene_image…` |
| Dọn ảnh không xóa ảnh cảnh | PASS | `test_scene_reference_images_survive_cleanup` |
| Bộ chạy ảnh (trình duyệt giả): lưu ảnh và trả tài khoản; lỗi sau khi gửi thành *chưa rõ*; lỗi trước khi gửi thì chờ chạy lại | PASS (giả lập) | `EngineWorkerTests` |
| Chỉ tạo ảnh bằng tài khoản đã chọn; không chọn = mọi tài khoản; id lạ bị từ chối | PASS | `AccountChoiceTests`, `test_choose_accounts_via_api` |
| Prompt Master là turnaround sheet nhiều góc; prompt cảnh là storyboard 2 hoặc 4 khung theo độ dài cảnh | PASS | `PromptAndQCTests` |
| Agent QC: đọc báo cáo JSON, lỗi nghiêm trọng thì Không đạt; tự duyệt chỉ khi Đạt; Không đạt thì giữ ảnh, tạo lại theo gợi ý phải xác nhận; lỗi AI không tự chạy lại; khởi động lại không gửi lại | PASS (AI giả lập) | `PromptAndQCTests`, `test_qc_settings_validated` |
| Agent QC bằng CLI: lệnh Codex (chỉ đọc, gửi ảnh, đọc câu trả lời cuối) và Claude Code (chỉ công cụ Read); CLI chưa cài, chưa đăng nhập hoặc quá giờ báo lỗi rõ, không tự chạy lại; cấu hình cũ chuyển sang CLI | PASS (CLI giả lập) | `test_cli_runner_commands_and_errors`, `test_default_qc_uses_cli…` |
| **Agent QC với AI thật** (Gemini / ChatGPT / Claude) | **Chưa kiểm chứng** | Môi trường phát triển không có khóa AI. |
| Khách không có quyền Reference Studio: API trả 403, không bắt đầu lượt tạo ảnh, `/api/features` báo tắt; khách được tick thì dùng được | PASS | `test_customer_without_reference_feature_is_refused`, `test_feature_permissions_ai_voice_and_narration` |
| API: thiếu khóa phiên trả 403; tạo thêm phải xác nhận | PASS | `ReferenceHTTPTests` |
| Giao diện 4 tab ở 1600×1000, 1366×768, 960×640, sáng và tối | PASS | Ảnh trong `screenshots/` (dữ liệu mẫu), smoke Qt |
| Bộ chọn ảnh kết quả và file chẩn đoán (chạy trên Chromium với trang mẫu kiểu Muse): chỉ lấy ảnh lớn trong lượt trả lời của đúng prompt; file chẩn đoán không còn chữ | PASS (trang mẫu, không phải Muse thật) | Chạy tay bằng Playwright |
| **Tạo ảnh thật trên Muse** (gửi kèm Master, đợi ảnh, tải bytes) | **BLOCKED — chưa kiểm chứng** | Môi trường phát triển không có phiên Muse đăng nhập. Cần chạy thử lần đầu trên máy thật. Nếu Muse đổi giao diện, app ghi trang lỗi vào `data/logs/muse-image-debug.html` (chỉ cấu trúc trang, đã xóa mọi chữ và ảnh) để sửa bộ chọn. |
| Cập nhật Skill workflow để tự xuất `scene_code` / `scene_ref` | Chưa làm | Bộ đọc đã hiểu hai trường này. Kịch bản chưa có thì app tự đặt mã `SCENE_###` và lấy prompt cảnh làm mô tả ảnh. |

## Giới hạn đã biết

- Muse là trang chat, nên app phải điều khiển trình duyệt. Mỗi tài khoản Muse chỉ chạy một việc tại một thời điểm: tạo ảnh hoặc tạo video.
- Mặc định có 1 luồng tạo ảnh (`reference_threads`), để chừa tài khoản cho việc tạo video.
- Ảnh Master và ảnh cảnh vẫn nằm trong Thư viện Video & Ảnh (nhóm *Tham chiếu*), dùng lại được như ảnh thường.
