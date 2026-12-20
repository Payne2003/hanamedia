# Changelog

Mọi thay đổi quan trọng của **HanaMedia** được ghi nhận theo chuẩn [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased] — Quy trình sản xuất thống nhất

### Changed
- **Viết kịch bản**: một không gian 5 bước (Sườn → Viết kịch bản → Prompt → Kiểm duyệt → Xuất kết quả), nhảy bước tự do, tự lưu trạng thái dự án, nhân bản dự án. Xem `docs/PRODUCTION_WORKFLOW.md`.
- **Tạo video AI → Tạo video hàng loạt**: 4 mục ngang (Nhập dữ liệu, Thiết lập, Hàng đợi, Kết quả); chuyển cảnh qua một dịch vụ chung (`services/studio_transfer.py`), chia nhóm ≤ 200 và tiếp tục được sau khi bị ngắt, không tạo job trùng.
- **AI Skill Center**: bỏ thanh bên trong trang; 2 mục ngang "Thư viện Skill" và "Cài đặt Skill & Hệ thống" (nhóm A–F).

### Added
- **Viết kịch bản tự động**: chọn sườn + chủ đề → «Chạy tự động» → Agent viết kịch bản + prompt → tự mở bước Kiểm duyệt (không tự duyệt, không tự chạy video); thanh % «Bước i/n · %» ở đầu trang. Bỏ Tóm tắt kịch bản, thẻ % cũ, khối Workflow Claude/Codex, nút Lưu và các nút lặp.
- Xuất Prompt TXT / Thoại TXT / Kịch bản TXT / Dự án JSON theo phạm vi; kiểm tra kịch bản theo mức độ; `ScriptReview.duplicate`; `tests/test_unified_workflow.py`.

## [Unreleased] — Kiểm toán & Nâng cấp toàn diện (P0, AI Voice, P1, P2, P3)

### Fixed & Hardened
- **P0 — Bảo toàn kỹ năng đã ghim & sao lưu an toàn (`runner/skillcenter/installer.py`)**:
  - Kiểm tra cờ `pinned` trước trạng thái `disabled` khi đồng bộ kỹ năng, ngăn xóa nhầm kỹ năng giữ bản riêng (`keep_mine`).
  - Khóa đồng thời (`_sync_lock`), xác thực đường dẫn đích thuộc thư mục quản lý, staging tệp tạm duy nhất, sao lưu trước khi ghi đè/xóa và rollback khi lỗi.
- **AI Voice mỗi dòng một tệp MP3 & khả năng mở rộng (`runner/voice.py`, `app.py`, `hanaqt/pages/voice.py`)**:
  - Xuất đúng một MP3 mỗi dòng (`001_<slug>.mp3`) kèm `voice_manifest.json` khi lưu dự án; tự động thử lại tối đa 3 lần trước khi bỏ qua dòng lỗi và resume thông minh (bỏ qua dòng `done` có tệp hợp lệ, tự chạy lại khi đổi giọng/tốc độ/NFE/định dạng).
  - Kiểm chứng tải cao 3, 10, 100 và 500 dòng (`/api/voice/status`, `utf-8-sig`, giới hạn `/api/voice/normalize`).
- **P1 — Toàn vẹn dữ liệu & API (`runner/{claude_bridge,engine,video_tools,veo_batch,net,ai_api,gemini_api,openai_api,paths}.py`, `app.py`, `hanaqt/pages/studio.py`)**:
  - Chống trùng tên khi nhập nhiều video cùng slug chuẩn hóa (`Đảo.mp4` / `Dao.mp4` → `dao` / `dao-2`).
  - Kiểm tra đủ cảnh trước khi ghép (`stitch_batch` không tự ý bỏ qua cảnh mất tệp khi ghép tự động, không ghi đè video ghép cũ).
  - Truyền danh sách `prompts` có cấu trúc + `expected_count` + `batch` chống gửi trùng cho Veo và hàng đợi Studio khi `/api/start` lỗi sau `/api/jobs`.
  - Tắt fallback proxy → kết nối trực tiếp (`allow_proxy_fallback=False`) cho mọi `POST` AI trả phí chưa rõ kết quả timeout; dùng `mkstemp` + khóa chia sẻ theo đường dẫn trong `KeyVault`.
  - Bảo vệ quá trình chuyển dữ liệu cũ `import_old_data`: khóa đích, chép qua thư mục staging, kiểm tra `PRAGMA integrity_check` SQLite trước khi chốt, tách đúng thư mục dữ liệu Linux XDG vs Windows.
- **P2 — Độ ổn định, FFmpeg & Tài nguyên (`runner/{reverse_engineer,claude_bridge,veo_api,veo_batch,narration,workflows,skillcenter/engine_runner}.py`, `hanaqt/pages/{studio,settings}.py`, `app.py`)**:
  - Ép tổng thời hạn FFmpeg kèm watchdog cho `_frame_differences`, kiểm tra mã thoát + kích thước tờ ảnh trước khi xóa khung tạm.
  - Thử lại hữu hạn (`Retry-After`) cho `GET` poll Veo API trên HTTP 429/5xx mà không mất `operation` ID hay làm dừng hàng đợi.
  - Thư mục `.thoai-mux-*` & `.part.mp4` riêng biệt cho `narration.mux`, kiểm tra giới hạn 1–500 dòng, đọc `utf-8-sig` nghiêm ngặt trong `claude_bridge.parse`, từ chối tệp prompt >2 MB thay vì cắt ngầm, đồng bộ timeout hộp chọn thư mục (`320s`) và đóng pipe/thread trước `log.close()` (xóa `ResourceWarning`).
- **P3 — Dọn mã, dùng chung & Tài liệu (`runner/db_schema.py`, `.gitignore`, `.env.example`, `README.md`, `CHANGELOG.md`)**:
  - Xử lý toàn bộ 25 cảnh báo Ruff `F401`/`F841`, gom helper `sqlite_transaction`, bổ sung `.env.example` và cập nhật tài liệu kiến trúc khớp codebase hiện hành.

## [Previous Unreleased] — Sửa lỗi phát video, giao diện AI Video Editor theo mẫu, thu gọn thanh chức năng & nâng cấp Chat AI (chọn model + đính kèm tệp)

### Fixed & Improved
- **Sửa triệt để lỗi bật cửa sổ trắng `ffmpeg.exe` & nâng cấp phát video mượt (`runner/editor/{media_library,exporter,commands}.py`, `hanaqt/pages/{editor,editor_widgets}.py`)**:
  - Bổ sung `CREATE_NO_WINDOW` cho toàn bộ lệnh `subprocess.run` FFmpeg (dò media, sóng âm, thumbnail, dò khoảng lặng, khung xem trước).
  - Nâng cấp trình phát xem trước sang **`QMediaPlayer` + `QVideoSink` + `QAudioOutput`** nội bộ trong tiến trình Qt (phát mượt 30–60fps đồng bộ hình & tiếng, có chọn tốc độ `0.5× / 1× / 1.5× / 2×`, không gọi `ffmpeg.exe` từng khung hình khi đang phát).
- **Chỉnh giao diện AI Video Editor giống hình mẫu (`hanaqt/pages/{editor,editor_widgets}.py`)**:
  - Áp dụng bảng QSS tối đồng nhất riêng cho `EditorPage#editorRoot` (chặn hoàn toàn lỗi rò nút trắng hoặc chữ mờ từ giao diện sáng toàn cục).
  - Bố cục 2 cột chuẩn mẫu: **Cột trái toàn chiều cao** (*Trò chuyện · Ghi chú · Bản ghi · Tiến độ*) với bong bóng chat phải, dòng bước hoàn thành, mốc timecode bấm nhảy xanh dương, thẻ Ghi chú vàng + nút `✓ Phê duyệt bản nháp này` nổi bật; **Bên phải** gồm màn hình xem trước có nút Play tròn giữa khung, thanh điều khiển tối, nút `📝 Lưu ý` viền vàng và timeline đa track header gọn sạch (`Ghi chú`, `Hình ảnh`, `Video 2`, `Âm thanh`, `Âm nhạc`, `Văn bản`, `Hiệu ứng`).
- **Thu gọn / mở rộng thanh chức năng chính của ứng dụng (`hanaqt/app.py`)**:
  - Thêm nút `«` / `»` ngay đầu thanh trên để thu gọn thanh menu trái từ `236px` xuống dải biểu tượng `64px` (có tooltip tên đầy đủ khi di chuột) và tự nhớ trạng thái qua `prefs`.
- **Nâng cấp khung Chat với AI Agent (`runner/editor/{ai_adapters,service}.py`, `app.py`, `hanaqt/pages/editor.py`)**:
  - Hỗ trợ **chọn Agent** (`Claude Code`, `Codex`, `Gemini CLI`) và **chọn/nhập Model** riêng trực tiếp trong khung chat (có xác thực tên model an toàn).
  - Hỗ trợ **đính kèm tệp (`+`)**: media (video/ảnh/âm thanh tự nạp vào thư viện dự án kèm `asset_id`) và kịch bản/phụ đề (`.txt`, `.md`, `.srt`, `.vtt`, `.json`, `.csv`) truyền thẳng vào ngữ cảnh AI; nút **`🕒`** chèn nhanh mốc timecode playhead, hỗ trợ `Enter` để gửi / `Shift+Enter` xuống dòng.

## [1.1.453] — Dựng lại toàn bộ AI Video Editor (Timeline đa track, AI CLI Draft & Review, Thư viện trực tuyến, Xuất MP4 FFmpeg)

### Changed & Added
- **Thay thế hoàn toàn trình dựng cũ bằng AI Video Editor mới (`runner/editor/{schema,commands,media_library,ai_adapters,exporter,service}.py`, `hanaqt/pages/{editor,editor_widgets}.py`, `app.py`)**:
  - **Thư viện tài nguyên cục bộ & trực tuyến**: Các tab *Phương tiện*, *Âm thanh*, *Văn bản*, *Hiệu ứng*, *Trực tuyến*; nhập tệp, chọn thư mục, dán đường dẫn thư mục; dò thông số bằng FFmpeg, tạo thumbnail và sóng âm thật; tìm kiếm và kéo thả xuống timeline. Nguồn trực tuyến qua Wikimedia Commons và kho GitHub có giấy phép SPDX rõ ràng, hiển thị loại/tác giả/nguồn/giấy phép, xem thử trước khi nhập, chỉ nạp media hoặc preset hiệu ứng đã kiểm tra tham số (tuyệt đối không tải hay chạy mã bên ngoài); thư viện cục bộ hoạt động độc lập khi mất mạng.
  - **Màn hình xem trước & Timeline đa track tương tác**: Hỗ trợ tỷ lệ `16:9`, `9:16`, `1:1`, play/pause, tua, timecode, âm lượng, kéo văn bản trực tiếp trên khung hình; timeline gồm lane Ghi chú + các track `V1/V2/A1/A2/T1/FX1` với thumbnail video, sóng âm, chọn đơn/nhiều clip, kéo đổi vị trí/track, trim hai đầu, split tại playhead, xóa, sao chép, dán, nhân bản, zoom, snap, khóa track, tắt tiếng, undo/redo và bảng Thuộc tính chi tiết.
  - **Phím tắt an toàn & bố cục linh hoạt**: `Space`, phím mũi tên, `Delete`, `Ctrl+Z`, `Ctrl+Shift+Z`, `Ctrl+C`, `Ctrl+V`, `Ctrl+D`, `S` / `Ctrl+B` tách clip — tự động bỏ qua khi con trỏ đang trong ô nhập chat/tìm kiếm/văn bản; ẩn/hiện AI Chat, Thư viện, Thuộc tính, Thanh công cụ và ghi nhớ bố cục người dùng.
  - **Bộ lệnh chỉnh sửa dùng chung & luồng AI CLI Draft → Ghi chú → Duyệt**: Tích hợp adapter thay thế được cho **Claude Code** và **Codex CLI** (chế độ đọc-chỉ, không chạy shell tùy ý); mọi thao tác của cả UI và AI đi qua cùng bộ lệnh kiểm tra ID, thời gian, giới hạn nguồn và khóa track; tạo Bản nháp có phiên bản, hỗ trợ nhảy mốc highlight, ghi chú theo timecode, phát hiện xung đột phiên bản trước khi Duyệt hoặc Bỏ bản nháp.
  - **Tương thích dự án cũ & Xuất MP4 thật**: Tự động chuyển đổi dự án định dạng `hanamedia.timeline.v1` sang `hanamedia.editor.v3` (sao lưu `.v1.bak`); xuất MP4 đa track bằng FFmpeg (chữ Unicode tiếng Việt, hiệu ứng đã kiểm chứng, trộn âm thanh, kiểm tra sau xuất, không bao giờ ghi đè media nguồn).
- **Dọn mã nguồn cũ & tách dùng chung**: Tách `ProviderAdapterRegistry` sang `runner/ai_providers.py` cho `runner/sheet_matrix.py`; gỡ bỏ toàn bộ module trình dựng cũ không còn caller (`runner/editor/studio_v2/*`, các file editor cũ trong `runner/editor/`, `hanaqt/pages/editor_studio_v2.py`, `hanaqt/cursor_overlay.py`, các route `/api/editor/v2/*`).

## [1.1.450] — Contact Sheet Matrix Prompt Engine (3 Ảnh = 1 Prompt) & Real CapCut Desktop Import / Draft Generator

### Added
- **Chế độ Tờ ảnh → Prompt theo Ma trận 3 ảnh + Tự lấy ảnh tham chiếu (`runner/sheet_matrix.py`, `app.py`, `hanaqt/pages/{agents,skills}.py`, `runner/claude_bridge.py`, `runner/agent_rules.py`, `runner/skillcenter/v3/skills_catalog.py`)**:
  - Phân tích chuyên sâu 3 khung liên tiếp (`đầu · giữa · cuối`) theo đúng ma trận trái → phải, trên → dưới (Ô 1–3 → Prompt 1, Ô 4–6 → Prompt 2…) để sinh đủ 100% prompt video chuẩn kiểu đơn giản (`runner/simple_prompt.py`), đồng thời để Vision AI chọn **khung ảnh nét nhất (`best_ref_frame`: 1/2/3)** tự lưu vào `output/<ten>/anh-tham-chieu/scene_NNN.jpg` và gắn thẳng vào trường `images` của từng cảnh (hiển thị ảnh thật ngay trên **Trang Duyệt Kịch Bản** và tự đính kèm khi vào Studio).
  - Giao diện trực tiếp trong **Không gian Agent** (`hanaqt/pages/agents.py`): chọn tờ ảnh hoặc thư mục `_pack`, quét ma trận trong bộ nhớ (không sinh thư mục rác), tạo hết prompt, nút 1 chạm **Mở trang Duyệt kịch bản** và **Đưa vào Hàng đợi Studio**.
  - **Dọn gọn thư mục Workspace & Bắt buộc Duyệt kịch bản**:
    - `input/`: khi dự án hoàn thành hoặc có video mới thay thế, tool **xóa hẳn** khỏi `input/` — **không còn tạo thư mục `input-done/`**; xóa sạch thư mục tạm `slices/` ngay sau khi xuất.
    - `output/`: mọi dự án Agent/Ma trận Tờ ảnh bắt buộc ghi vào `output/<ten>/` và mặc định ở trạng thái **Chưa duyệt (`Reviewing`)** (`review_required = True`) để đi qua **Trang Duyệt Kịch Bản** trước khi vào Studio.
  - **Samwise Sweep Cleanup**: đóng `log` file handle khi `subprocess.Popen` lỗi (`runner/workflows.py`, `runner/editor/agent.py`), bổ sung quyền RBAC cho `/api/settings/muse-proxy` & `/api/video-review/settings` (`runner/authz.py`), dọn toàn bộ import/biến chết trên các module đang hoạt động.
- **HANA AI Editing Studio V2.0 — Nhập nguồn thật vào CapCut Desktop & Tạo CapCut Draft không phá dữ liệu (`runner/editor/studio_v2/{capcut_draft,computer_use,agents}.py`, `hanaqt/pages/editor_studio_v2.py`)**:
  - **A09 nhập nguồn thật**: chuyển đúng tab `Tệp phương tiện`, bấm `Ctrl+I` (dự phòng click vùng Nhập), nhận diện hộp thoại hệ thống tiếng Việt/Anh (`Mở` / `Open`), dán đường dẫn & tên file Unicode qua Win32 Clipboard (`CF_UNICODETEXT`), bấm `Ctrl+A` và kéo thả từ Media Bin xuống Timeline V1 + `Ctrl+B` cắt theo cảnh.
  - **A18 xuất CapCut Draft hoàn chỉnh**: tự tạo thư mục dự án mới `<tên>_hana_<YYYYMMDD_HHMMSS>` trong thư mục `CapCut Drafts` (tự dò `D:/Capcut/CapCut Drafts` & `%LOCALAPPDATA%\CapCut\...`, không bao giờ sửa dự án đang mở) chứa đủ `draft_content.json` (V1 video, A1 voice, A2 nhạc ducking, T1 phụ đề chuẩn microsecond), `draft_meta_info.json` và `subtitles.srt`.
  - Đảo thứ tự **6. Action Queue** hiển thị thao tác mới nhất lên đầu và hiện đường dẫn `CapCut Draft` ngay trên thanh Timeline.

## [1.1.446] — Samwise Audit Fixes (Studio V2.0 Agent Chat, Retry/Re-run CapCut & Provider Persistence)

### Fixed
- **HANA AI Editing Studio V2.0 — Sửa toàn bộ 5 phát hiện từ kiểm toán Samwise (`runner/editor/studio_v2/{providers,agents,service}.py`, `hanaqt/pages/editor_studio_v2.py`, `hanaqt/cursor_overlay.py`, `app.py`)**:
  - **Sửa chế độ chạy lại / Retry bị kẹt `PLANNED_WAIT_CAPCUT`**: `retry_failed_tasks()` nay kiểm tra `EmergencyStop`, reset `RecoveryManager` circuit breaker và giữ đúng cờ `execute_capcut_desktop`; bấm **Start** lại trên dự án đã hoàn thành (hoặc sau khi tick *Điều khiển CapCut Desktop thật*) tự reset hàng đợi tác vụ để chạy lại thật và áp dụng cấu hình thư mục mới nhất từ tab *Project Setup*.
  - **Sửa Agent Chat (20 Agent) & Provider Adapter**: `chat_with_agent()` nay gọi đúng AI provider đã cấu hình (`gemini_cli`, `cli`, `openai`, `claude`, `gemini`, `local_vision`), parse JSON/text thống nhất và ghi nhận `tokens_used` thật thay vì rơi về chuỗi mẫu cố định.
  - **An toàn CLI trên Windows**: `_invoke_cli()` truyền prompt qua `stdin` thay vì argv (`-p ""` cho Gemini, `-p` cho Claude, `exec -` cho Codex), áp dụng `CREATE_NO_WINDOW`, dùng model đã lưu trong `agent_cli.model_for()` và bắt `OSError`.
  - **Lưu bền vững phân tuyến AI Provider**: `set_group_routing()` lưu ra `editor_v2/provider_routing.json` không bị mất khi khởi động lại app; nối điều khiển `Zoom` với tỉ lệ hiển thị con trỏ ảo trên `VirtualCursorOverlay`.

## [1.1.444] — Google Gemini CLI Integration (`@google/gemini-cli`) & CapCut Live Desktop Fix

### Added
- **Tích hợp Google Gemini CLI (`gemini`) ngang hàng Claude Code & Codex trên toàn hệ thống**:
  - **Core CLI & Phát hiện tự động (`runner/agent_cli.py`, `runner/autorun.py`)**: Hỗ trợ tìm kiếm `gemini` trên Windows (`%APPDATA%\npm\gemini.cmd`, `.exe`, `~/.local/bin`) và macOS/Linux, kiểm tra trạng thái đăng nhập (Google OAuth `~/.gemini/oauth_creds.json` / `GEMINI_API_KEY`), nút cài đặt 1 chạm (`npm install -g @google/gemini-cli`), đăng nhập qua cửa sổ terminal, chọn model (`gemini-2.5-pro`, `gemini-2.5-flash` hoặc nhập tự do) và biến môi trường `HANAMEDIA_ENGINE=gemini`.
  - **Workflow & Skill Sync (`.gemini/skills`) (`runner/workflows.py`, `runner/skillcenter/`)**: Tự động đồng bộ bảo vệ kỹ năng sang `<HanaMedia>/.gemini/skills`, parser `stream-json` thời gian thực (`gemini_line`), hỗ trợ chạy tự động (`gemini -p "" --output-format stream-json --approval-mode auto_edit`) và mở cửa sổ chat tương tác (`gemini --approval-mode auto_edit`).
  - **Kiểm duyệt Ảnh & Video đọc-chỉ (`runner/qc_cli.py`, `runner/reference_qc.py`, `runner/video_review.py`)**: Thêm provider `gemini_cli` chạy chế độ read-only (`--approval-mode plan --output-format json`) để kiểm duyệt ảnh tham chiếu và kiểm duyệt video Muse mà không cần dán API key.
  - **AI Video Editor & Studio V2.0 (`runner/editor/agent.py`, `runner/editor/studio_v2/providers.py`)**: Tự tạo file ngữ cảnh `GEMINI.md` bên cạnh `AGENTS.md`/`CLAUDE.md`, thêm `Gemini CLI` vào thanh chọn Agent sửa dựng cục bộ và thêm provider `gemini_cli` (ngữ cảnh 1M token) vào bảng phân tuyến 20 Agent Studio V2.0.
  - **Giao diện Desktop PySide6 (`hanaqt/pages/{agents,skills,editor,editor_studio_v2,references,settings,narration}.py`)**: Đầy đủ nút cài/đăng nhập/chọn model Gemini CLI trong Skill Center & Không gian Agent, nút viết kịch bản / chạy workflow bằng Gemini CLI, cùng tùy chọn `Gemini CLI` ở Reference QC, Kiểm duyệt Video, Thoại phim và AI Video Editor.

### Fixed
- **HANA AI Editing Studio V2.0 — Sửa lỗi chạy CapCut Desktop trực tiếp trên Windows (`runner/editor/studio_v2/computer_use.py`, `runner/editor/studio_v2/agents.py`)**:
  - Sửa lỗi `ScreenStateManager.refresh() got an unexpected keyword argument 'window'` bằng cách hỗ trợ tham số `window` và truyền đúng `roi=capcut.rect`.
  - Sửa khóa payload `element_anchor` / `element` và chặn click khi chưa xác định được tọa độ (ngăn click nhầm về `(0, 0)`), lọc bỏ cửa sổ ẩn/thu nhỏ của CapCut & tự động đưa CapCut lên nền trước khi thao tác.

## [1.1.442] — HANA AI EDITING STUDIO V2.0 (20-Agent Multi-Agent Visual CapCut Editing System)

### Added
- **HANA AI EDITING STUDIO V2.0 (`runner/editor/studio_v2/`, `hanaqt/pages/editor_studio_v2.py`, `hanaqt/cursor_overlay.py`)**:
  - **20 AI Agents chuyên môn hóa (`A01`–`A20`)** & `MasterOrchestrator` hỗ trợ cấu hình `1 / 3 / 5 / 10 / 20` worker hoạt động, phân tích song song (`ThreadPoolExecutor`), thực thi desktop tuần tự, lập lịch DAG có phát hiện deadlock & xung đột, retry giới hạn, checkpoint/resume và **20 luồng chat độc lập** dùng chung bộ nhớ SQLite WAL.
  - **Visual Computer Use Engine (15 thành phần, 16 action, pipeline 12 bước)**: `ScreenCaptureService`, `DesktopVisionService`, `CapCutWindowDetector`, `UIElementDetector`, `TimelineVisualDetector`, `MouseController`, `KeyboardController`, `DragAndDropController`, `DesktopActionExecutor`, `ActionValidator`, `ScreenStateManager`, `ActionVerificationEngine`, `MouseOwnershipManager`, `RecoveryManager`, `EmergencyStopController` (tự nhả phím/chuột, chặn lệnh shell & nút CapCut Pro, phát hiện physical takeover).
  - **20 Con trỏ AI ảo (`hanaqt/cursor_overlay.py`)**: Overlay PySide6 trong suốt click-through, `WDA_EXCLUDEFROMCAPTURE` trên Windows, nội suy chuyển động mượt, hiển thị 10 trạng thái thật và vòng khóa chuột vật lý (không tạo chuyển động giả khi rảnh).
  - **Reference Video Style Learning (`style_learning.py`)**: Học Style Profile JSON 17 trường từ 1 hoặc nhiều video mẫu bằng FFmpeg/PIL, tách bạch số liệu đo được và suy luận, hỗ trợ học từ feedback & quản lý phiên bản.
  - **Frame-Accurate Timeline Planner (`timeline_planner.py`)**: Tính mốc thời gian bằng số nguyên frame (`fractions.Fraction`), triệt tiêu trôi float qua hàng trăm cảnh, kiểm tra 9 bất biến EDL, ưu tiên tuyệt đối lời thoại & nhạc có sẵn.
  - **Persistent Skill Library V2 (`capcut_skills.py`)**: 10 CapCut Visual Skills tích hợp, bảng 30 thao tác CapCut, 10 nguồn GitHub tự động hóa đã xác minh thực tế, chu trình học từ chỉnh sửa của người dùng (`Observe → Candidate → Validate → Test → Approve → Version → Activate` + Rollback).
  - **AI Quality Control (`quality_control.py`)**: A19 kiểm định 16 tiêu chí + công thức Style Similarity minh bạch + vòng sửa lỗi có giới hạn + A20 Final Reviewer.
  - **PySide6 10-Panel Workspace (`hanaqt/pages/editor_studio_v2.py`)**: Tích hợp trực tiếp vào trang `AI Video Editor` song song với `Local FFmpeg Editor`, bổ sung nhóm API `/api/editor/v2/*` được bảo vệ bởi `runner/authz.py`.

## [1.1.433] — Auto-Upgrade Workflow Skills (1.0.0 → 3.0.0/4.0.0) & Auto-Sync V3 to Claude Code / Codex

### Added
- **Cầu nối nâng cấp kỹ năng Workflow tự động (`runner/skillcenter/v3/workflow_bridge.py`)**:
  - Tự động nâng cấp toàn bộ kỹ năng đang chạy của các workflow (`Kịch bản theo sườn`, `Thoại phim`, `Universal`, `Wildlife` và workflow tùy chỉnh) từ `1.0.0` lên **`3.0.0`** (phân tích, kịch bản, nhân vật, điều phối, QC) và **`4.0.0`** (viết prompt: `universal-prompt-generator`, `story-outline-writer`, `wildlife-motion-prompt-meta`) ngay khi khách hàng mở app (`Workflows.refresh_all()`).
  - Tự động sao lưu bản `1.0.0` vào lịch sử phiên bản (`Registry.snapshot`) trước khi ghi để Super Admin có thể xem diff hoặc rollback bất cứ lúc nào.
  - Tự động xuất và đồng bộ bảo vệ toàn bộ **17 Skill Engine V3.0/V4.0** cùng các skill workflow đã nâng cấp sang `.claude/skills`, `.agents/skills` và `~/.codex/skills` (không ghi đè bản sửa tay của người dùng).

## [1.1.429] — Master Skill Engine V3.0, Prompt Engineering V4.0 & AI Video Editing Agent

### Added
- **Skill Engine V3.0 (`runner/skillcenter/v3/`)**:
  - Chuẩn Skill 18 trường (`schema.py`) với cơ chế **Progressive Disclosure 3 tầng** (Level 1 Metadata / Level 2 Instructions / Level 3 Resources) và bộ quét bảo mật chống prompt-injection + rò rỉ khóa bí mật (`scan_security`).
  - **17 kỹ năng V3.0/V4.0 tích hợp sẵn** (`skills_catalog.py`): `video-analysis-v3` (0.5s–8s + shot boundary), `action-analysis-v3` (15 trường + 16 action primitives), `cinematography-v3` (69 thuật ngữ chuẩn), `script-writing-v3` (10 thể loại), `prompt-engineering-v4` (26 chiều, pipeline 10 bước), `continuity-bible-v3` (Global Production Bible 11 mục), 7 Model Skills (`veo`, `flow`, `muse`, `seedance`, `kling`, `hailuo`, `image_gen`), 3 Mode Skills (`text_to_video`, `image_to_video`, `reference_to_video`) và `video-editing-v3`.
  - **Prompt Quality Evaluator & Optimizer (`prompt_engine.py`)**: thang điểm rubric 100 điểm (10 hạng mục), giới hạn tối đa 2 vòng chỉnh sửa tự động, bảo vệ nguyên vẹn 100% prompt đã khóa hoặc nhập từ ChatGPT.
  - **Multi-Agent Orchestrator (`orchestrator.py`)**: 14 vai trò Agent chuyên biệt với định tuyến chọn lọc theo loại tác vụ (`TASK_AGENT_ROUTES`).
  - **GitHub Skill Update Engine (`github_updater.py`)**: danh bạ 24 repository GitHub đã xác minh trực tiếp qua `gh api`, kiểm tra giấy phép SPDX (chặn GPL-3.0), quét bảo mật, diff preview, yêu cầu phê duyệt Super Admin và hỗ trợ rollback tức thời.
  - **Bộ Benchmark nội bộ 200 prompt** (`benchmark.py`): Legacy `64.07/100` (406 lỗi) → V4.0 **`95.73/100`** (`+31.66` điểm, 200/200 cải thiện, 0 suy giảm).
  - **Skill Center UI nâng cấp (`hanaqt/pages/skills.py`)**: bổ sung tab **Skill Engine V3 & GitHub** với tìm kiếm/lọc, preview/edit/compare/import/export, bộ chấm điểm & tối ưu prompt inline và 4 nút `CHECK GITHUB UPDATES`, `UPDATE ALL SKILLS`, `RUN SKILL QUALITY TEST`, `ROLLBACK SKILL VERSION`.
- **AI Video Editing Agent (`runner/editor/` & `hanaqt/pages/editor.py`)**:
  - Hỗ trợ nhập trực tiếp kịch bản (TXT, MD, JSON, DOCX, Clipboard/ChatGPT), thư mục Video, thư mục Lời thoại có sẵn, thư mục Nhạc nền có sẵn, thư mục SFX và thư mục Xuất — **không bắt buộc TTS hay AI Music**.
  - `VoiceAnalysisService` (FFmpeg `silencedetect`/`volumedetect`/`ebur128`, cache SHA-256, sidecar SRT/TXT, tùy chọn local Whisper) và `align_script_and_voice` (đối chiếu ngữ nghĩa + phát hiện thiếu/thừa/sai thứ tự).
  - `MusicAnalysisService` (giải mã PCM 8kHz tính BPM, beat grid, onset, RMS, LUFS, dynamic range, intro/outro, mood suy luận gắn nhãn rõ ràng).
  - `VideoAssetCatalogService` (FFprobe metadata, shot boundary, PIL dHash phát hiện clip trùng & file lỗi) và `match_videos_to_scenes` (trọng số mặc định 40/20/15/10/10/5, tìm B-roll, đánh dấu `MISSING ASSET` không tốn quota).
  - `generate_edl` (17 trường EDL, 5 chế độ dựng với Hard Cut mặc định cho Documentary, preset Muse 10s→8s / Flow-Veo 8s / Custom) và `MultitrackTimeline` (7 track `V1–V3`, `A1–A4`, Trim/Split/Replace/Reorder/Delete/Mute/Solo/Volume, Undo/Redo, xuất OTIO JSON).
  - `mix_timeline_audio` (sidechain ducking nhạc dưới lời thoại + two-pass FFmpeg `loudnorm` `-14 LUFS / -1 dBTP`), `render_timeline_video` (720p–4K, 16:9/9:16/1:1/21:9, H.264/H.265/AAC, dò HW encoder, hủy nền, chống ghi đè file gốc) và `run_video_qc` (QC 4 lớp chặn hoàn thành khi có lỗi CRITICAL).
  - Trang giao diện Desktop mới **AI Video Editor** (`hanaqt/pages/editor.py`, `/api/editor/*` được bảo vệ bởi `runner/authz.py`).

## [1.1.425] — Per-Account Proxy for Muse Accounts

### Added
- **Proxy riêng cho từng tài khoản Muse**: Hỗ trợ gắn proxy độc lập theo từng tài khoản Muse (`default` / `direct` / `profile` từ *Proxy của tôi* hoặc *Proxy đã mua* / `custom` nhập riêng `IP:port:user:pass` hoặc `http://` / `socks5://`).
  - Nâng cấp schema SQLite `studio` lên `v3` (`accounts.proxy_mode`, `proxy_profile_id`, `proxy_endpoint`) tương thích ngược 100%.
  - Mật khẩu proxy riêng mã hóa trong `KeyVault` (`_account_proxies`), không lưu plaintext vào SQLite hay xuất ra `/api/state`.
  - `Engine` tạo & quản lý `ProxyBridge` riêng theo từng tài khoản, áp dụng cho cả chạy tác vụ (`root_session`), đăng nhập (`login_worker`) và kiểm tra phiên (`HealthMonitor`), tự đóng Chrome đang rảnh của tài khoản khi đổi proxy để áp dụng ngay không cần khởi động lại app.
  - Chặn xóa proxy trong *Proxy của tôi* nếu đang được gắn cho tài khoản Muse.
  - Bổ sung cột **PROXY**, nút **Chi tiết** luôn truy cập được trước khi đăng nhập, và khung chọn/nhập proxy riêng trong `AccountDialog` (`hanaqt/pages/accounts.py`).

## [1.1.423] — Full System Remediation & Security Hardening (`a4eeae3`, base `a6fe0c4`)

### Security
- **CRITICAL-02 (License Privacy & Key Separation)**: Tách `update_token` (`utok`) ngẫu nhiên 256-bit độc lập khỏi `license_id` công khai; chuyển kênh cập nhật sang `keys/v2-<hash(utok)>.txt`, thêm `rotate_update_token()`, xóa/ghi đè tệp kênh khi khóa/xóa tài khoản và giữ fallback tương thích ngược có kiểm soát.
- **HIGH-05 (Centralized RBAC & License Enforcement)**: Tạo [`runner/authz.py`](file:///home/antigravity/Payne2003/hanamedia/runner/authz.py) làm nguồn sự thật duy nhất về phân quyền backend cho toàn bộ Local API (bao gồm `/api/claude/{install,login,send,open-chat}`, các endpoint chỉ dành cho Super Admin và Đại lý).
- **HIGH-06 (Proxy Store Rate Limiting)**: Chỉ tin `X-Forwarded-For` / `X-Real-IP` từ danh sách `trusted_proxies` (`HANA_STORE_TRUSTED_PROXIES`, duyệt phải-sang-trái chống giả mạo IP).
- **HIGH-08 (License Expiry & Revocation Enforcement)**: Bắt buộc `expires` định dạng ISO hợp lệ ở cả `runner/license.py` (`verify()`, `status()`, `activate()`) và `proxy_store_server/auth.py` (kèm kiểm tra danh sách thu hồi `revoked_ids`).
- **HIGH-10 (Beacon Security)**: Xử lý an toàn `InvalidTag` và mọi lỗi giải mã/định dạng theo từng bản tin trong `runner/beacon.py`, giới hạn kích thước body/payload/dòng và làm sạch log.
- **HIGH-11 (Offline License Grace Window)**: Lưu mốc kích hoạt đầu tiên theo từng `license_id` trong `license_activations`, ngăn việc kích hoạt lại offline để reset cửa sổ 3 ngày.
- **HIGH-12 (Mandatory Update Integrity)**: Bắt buộc mã SHA-256 64 ký tự hex hợp lệ (fail-closed) trước khi cho phép cài bản cập nhật trong `runner/updater.py`, thêm hook xác minh chữ ký Ed25519 và xuất tệp `.sha256` trên mọi build/tag release CI.
- **HIGH-14 (Proxy Credential Redaction)**: Thống nhất parser `parse_proxy()` (hỗ trợ mật khẩu chứa dấu `:`), bổ sung `redact_proxy_text()` che cả `scheme://user:pass@host` lẫn `IP:port:user:pass`.
- **HIGH-15 (No Embedded Support API Key)**: Loại bỏ hoàn toàn cơ chế nhúng XOR `SUPPORT_GEMINI_API_KEY` khỏi `packaging/write_support_key.py` và CI; chỉ dùng `HANAMEDIA_SUPPORT_KEY` từ môi trường hoặc gateway HTTPS `HANAMEDIA_SUPPORT_GATEWAY_URL`.
- **MED-B11 & Bandit Hardening**: Loại bỏ hoàn toàn `shell=True` trong `runner/agent_cli.py`; đánh dấu `usedforsecurity=False` cho toàn bộ hash không mật mã (`md5`/`sha1`), đưa số cảnh báo **Bandit HIGH về 0** (từ 9 xuống 0).
- **MED-B12 (Skill ZIP Installer)**: Chống ZIP Slip (chuẩn hóa đường dẫn & chặn ký tự NUL) và chống ZIP Bomb bằng kiểm tra tổng byte giải nén thực tế theo luồng.

### Fixed
- **CRITICAL-01 (Skill Center GUI)**: Hoàn thiện đầy đủ `candidate_view()`, `_candidate_new()`, `_skill_state()` trong `hanaqt/pages/skills.py`; sửa thứ tự tham số `confirm()`, chặn race condition khi chuyển tab và chống rò rỉ nút header giữa các tab.
- **CRITICAL-03 (Windows Launchers & Shutdown)**: Đồng bộ `CAI_DAT_WINDOWS.cmd`, `CHAY_WINDOWS.cmd`, `DONG_GOI_WINDOWS.cmd`, `requirements.txt`, `requirements-app.txt`, `desktop.py`, `app.py` theo kiến trúc PySide6; gỡ bỏ lời mở Web UI cũ 404 và sửa quy trình đóng sạch mọi worker/Chrome trong `stop_runner()`.
- **CRITICAL-04 (Media Library Data Protection)**: Kiểm tra tham chiếu nguyên tử (`BEGIN IMMEDIATE`) trên toàn bộ bảng phụ thuộc (`jobs.images`, `jobs.ref_images`, `character_assets`, `scene_refs`, `reference_tasks`, `reference_qc`, `support_bar.qr`); chặn xóa phá hủy ảnh đang dùng, ẩn mềm (soft-hide), hỗ trợ `restore()` và `integrity_check()`.
- **HIGH-07 (Proxy Store Atomic Fulfillment)**: Gộp SKU trùng, giao hàng nguyên tử bằng `SAVEPOINT` (rollback sạch khi thiếu kho giữa đơn), đảm bảo idempotency cho webhook và `retry_fulfillment()`.
- **HIGH-09 (Payment Method Separation)**: Tách bạch Sandbox vs Production và trạng thái khả dụng / chưa cấu hình trên cả server (`payment_methods()`) lẫn giao diện `hanaqt/pages/proxy.py`.
- **HIGH-13 (Network Retry Policy)**: Chuẩn hóa `urlopen_retry()` trong `runner/net.py` với backoff + jitter, xử lý `Retry-After`, hỗ trợ hủy (`cancel`) và rewind stream body (`tell()`/`seek()`) trước khi thử lại.
- **HIGH-16 (Browser Lifecycle)**: Chỉ lưu `self.browsers[account_id]` sau khi `login()` thành công trong `runner/engine.py`; đóng sạch trình duyệt khi lỗi đăng nhập hoặc tắt app.
- **Phase 3 Backend & Core**: Sửa lệch số lượng prompt trong `Store.enqueue()`, thêm `VeoBatch.stop()`, khôi phục Selenium `script_timeout` trong `muse_image.py`, giữ đúng `engine`/`origin` ở Reference Studio, tránh ghi cache hỏng khi hủy `scene_review.py`, giữ đính kèm ảnh khi OpenAI fallback sang Gemini, lan truyền `Failed`/`Cancelled` -> `Blocked` trong Skill Workflow, khóa luồng + kiểm tra drift `base_version` khi publish Skill, dọn pipe worker + tránh trùng tên ZIP ở `runner/voice.py`, sửa `machine_code()` trên Windows (không dùng `os.uname()`), sửa `KeepAwake`, `TabRouter`, `video_review.py`.
- **Phase 3 PySide6 GUI (11 trang)**: Không tự ghi đè clipboard ở hộp thoại bản quyền; phản ứng ngay khi thu hồi `ai_voice` / `reference_studio`; chuyển Media thumbnails sang cache LRU 400 ảnh ở luồng nền (`hanaqt/visuals.py`); dừng `QMediaPlayer` khi rời trang Voice; chống crash `apply_preset()` khi thiếu trường; thêm xác nhận trước khi xóa Veo job; đổi tên `RefCard.show()` -> `RefCard.set_card()`; sửa `widgets.fill()` dọn cellWidget cũ; loại bỏ `QTimer.singleShot(400)` racy ở License/Voice; chặn polling chồng lấn trên toàn bộ trang.
- **Tests**: Sửa `tests/test_qt_gui.py`, `tests/test_gemini_state_browser.py`, `tests/test_hana_short.py`; bổ sung `tests/test_remediation_security.py`, `tests/test_skill_center_ui.py` và các ca hồi quy trong `tests/test_license.py`.

### Added
- [`runner/db_schema.py`](file:///home/antigravity/Payne2003/hanamedia/runner/db_schema.py): Quản lý phiên bản schema SQLite (`schema_versions`), bảo vệ chống mở ngược phiên bản (downgrade guard) và kiểm tra toàn vẹn `integrity_check()`.
- [`runner/branding.py`](file:///home/antigravity/Payne2003/hanamedia/runner/branding.py): Tập trung hóa tên hiển thị tách biệt với tên kỹ thuật & đường dẫn dữ liệu.
- `requirements-dev.txt` và job `quality` (Bandit HIGH=0 gate + unittest) trong `.github/workflows/windows-app.yml`.
- Tài liệu mới & đồng bộ: `README.md`, `docs/ARCHITECTURE.md`, `docs/SECURITY_ARCHITECTURE.md`, `docs/PERMISSION_MATRIX.md`, `docs/audit/{BASELINE_REPORT,REMEDIATION_TRACKER,DEAD_CODE_REPORT,THIRD_PASS_AUDIT,FINAL_REMEDIATION_REPORT}.md`.

### Removed (Dead Code Cleanup — Phase 4)
- Đã xóa: `runner/claude_web.py`, `deploy/gateway/hanamedia-gateway.service`, `deploy/gateway/Caddyfile`, `tests/hana_fake_agent.py`, các hàm không còn người gọi trong `runner/production_media.py` & `runner/reverse_engineer.py`, và khối UI `_retired` chết trong `hanaqt/pages/settings.py`.
