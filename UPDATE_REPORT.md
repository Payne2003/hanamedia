# BÁO CÁO CẬP NHẬT & SỬA LỖI TOÀN DIỆN HANAMEDIA (`UPDATE_REPORT.md`)

- **Nhánh làm việc:** `fix/hanamedia-full-update` (tạo từ `main` tại `7a151e5`, có tag dự phòng `backup-before-full-update`)
- **Phiên bản ứng dụng:** `1.0.1` (`runner/version.py`)
- **Môi trường kiểm chứng:** Linux x86_64 · Python `3.12.16` · PySide6 `6.12.1` (`QT_QPA_PLATFORM=offscreen`) · FFmpeg (`imageio-ffmpeg` `ffmpeg-linux-x86_64-v9.0.2`)
- **Trạng thái phát hành:** Chỉ commit cục bộ theo từng nhóm trên nhánh `fix/hanamedia-full-update`. **Chưa** push lên `main`, **chưa** merge PR và **chưa** phát hành bản cài theo đúng quy tắc chờ duyệt.

---

## 1. Lịch sử Commit theo từng nhóm ưu tiên

| Nhóm | Commit | Tóm tắt nội dung |
|---|---|---|
| **P0** | `41f3c82` | Bảo toàn kỹ năng đã ghim (`pinned`) khi đồng bộ `Disabled`, xác thực đích quản lý & sao lưu nguyên tử có rollback |
| **AI Voice** | `08040fc` | Hoàn thiện xuất `001_<slug>.mp3` từng dòng, `voice_manifest.json`, retry 3 lần, resume & test 3 / 10 / 100 / 500 dòng |
| **P1** | `4def6ec` | Sửa trùng tên nhập nhiều video, kiểm tra đủ cảnh & chống ghi đè khi ghép, list prompt Veo & chống trùng batch, chặn retry `POST` trả phí qua proxy fallback, khóa dùng chung `KeyVault` & bảo vệ migrate dữ liệu cũ |
| **P2** | `c22d7fd` | Ép tổng timeout FFmpeg + kiểm tra tờ ảnh, retry hữu hạn `Retry-After` cho Veo `GET`, khóa thư mục tạm mux thoại theo lượt & kiểm tra 1–500 dòng, UTF-8 nghiêm ngặt, đồng bộ timeout chọn thư mục, sửa `ResourceWarning` đóng pipe/log & log luồng nền |
| **P3** | `db68b03` | Dọn 25 cảnh báo Ruff `F401`/`F841`, tách helper `sqlite_transaction`, bổ sung `.env.example`, cập nhật `.gitignore`, `README.md`, `CHANGELOG.md` |
| **P3 (hotfix lint)** | `eb8e715` | Bổ sung `from pathlib import Path` trong `StudioPage.import_file` (sửa lỗi Ruff `F821`) |

---

## 2. Chi tiết các lỗi đã sửa & Tệp đã thay đổi (48 tệp + báo cáo)

### 2.1. P0 — Bảo toàn dữ liệu Skill Center (`runner/skillcenter/installer.py`, `tests/test_skill_installer.py`)
- Kiểm tra `record.get("pinned")` **trước** nhánh `if disabled:` để kỹ năng người dùng tự giữ (`keep_mine` / đã ghim) không bao giờ bị xóa khi nguồn chuyển sang `Disabled`.
- Thêm `_sync_lock`, xác thực `_is_managed_target()` ngăn ghi/xóa ngoài thư mục quản lý, tách thư mục tạm duy nhất trong `_copy` & `SyncState.save()`, sao lưu bản cũ trước khi thay/xóa và tự rollback nếu bước thay thế gặp lỗi.

### 2.2. AI Voice per-line & tải lớn (`runner/voice.py`, `app.py`, `hanaqt/pages/voice.py`, `tests/test_voice.py`)
- Mỗi dòng sinh đúng một tệp theo mẫu `001_<slug>.mp3` qua `voice_slug()` và `line_filename()` (an toàn trước tên dành riêng trên Windows như `CON`).
- Retry `LINE_RETRIES = 3` (`RETRY_DELAYS = (1, 2, 4)`), tự bỏ qua dòng lỗi sau khi hết retry mà không làm dừng cả batch; lưu `raw_text`/`full_text`, ghi log từng lần thử (`voice.log`).
- `start_group()` bỏ qua các dòng `done` có tệp hợp lệ (resume) và tự vô hiệu hóa chunk cũ khi người dùng đổi giọng đọc, tốc độ, NFE hoặc định dạng xuất.
- `save_group()` xuất thư mục dự án kèm `voice_manifest.json` (chặn xuất trong lúc nhóm đang chạy/chờ).
- Escaping dấu `'` và dùng đường dẫn tương đối cho FFmpeg concat; giới hạn cứng `split_text` theo `limit - 1`; `/api/voice/status` trả đủ nhóm lên tới 500 dòng; `/api/voice/normalize` từ chối chuỗi `>200_000` ký tự trước khi cắt.
- **Lưu ý môi trường F5-TTS:** Máy chủ Linux hiện không cài gói `f5_tts` (`importlib.util.find_spec('f5_tts') -> None`), do đó kịch bản kiểm thử 3, 10, 100 và 500 dòng chạy qua `FakeStudio` kết hợp mã hóa MP3 bằng **FFmpeg thật** (không dùng khóa API trả phí).

### 2.3. P1 — Mức cao (`runner/{claude_bridge,engine,video_tools,veo_batch,net,ai_api,gemini_api,openai_api,paths}.py`, `app.py`, `hanaqt/pages/studio.py`)
1. **Chống ghi đè video trùng slug khi nhập hàng loạt (`runner/claude_bridge.py`, `app.py`):** Thêm `plan_input_names()` và cơ chế tự đánh hậu tố `-2`, `-3` trong `send()` (vd. `Đảo.mp4` + `Dao.mp4` → `dao` và `dao-2`), truyền `target_name` qua cả `start_prepare_background()` và `/api/claude/send` multi.
2. **Sửa ghép video thiếu cảnh & ghi đè file ghép cũ (`runner/engine.py`, `runner/video_tools.py`):**
   - `stitch_batch()` tự động kiểm tra toàn bộ cảnh (ưu tiên `upscaled_output`, fallback về `output` gốc nếu bản nâng bị thiếu), báo lỗi rõ danh sách cảnh thiếu thay vì âm thầm bỏ qua (vẫn giữ hành vi bỏ qua cảnh đã `error` khi người dùng chủ động bấm ghép thủ công `manual=True`, miễn các cảnh `done` còn đủ tệp).
   - Đặt tên đầu ra có mã `[batch]` và tăng hậu tố chống ghi đè lượt trước; `upscale()`/`stitch()` dùng tên tạm `.part.<hex>.mp4` duy nhất và dọn trong `finally:`.
3. **Sửa Veo tách sai prompt nhiều dòng & gửi trùng batch (`runner/veo_batch.py`, `app.py`, `hanaqt/pages/studio.py`):**
   - `VeoBatch.enqueue()` nhận mảng `prompts` có cấu trúc, kiểm tra `expected_count` và chống trùng theo cột `batch`.
   - `StudioPage` gửi `prompts` trực tiếp thay vì nối `\n`, giữ `pending_batch` / `_veo_pending_batch` đến khi cả bước `/api/jobs` (hoặc `/api/veo/enqueue`) lẫn `/api/start` (hoặc `/api/veo/start`) hoàn tất để không chèn trùng tác vụ nếu bước bật chạy bị lỗi.
4. **Ngăn gửi lại API trả phí khi proxy timeout (`runner/net.py`, `runner/ai_api.py`, `runner/gemini_api.py`, `runner/openai_api.py`):**
   - Bổ sung `allow_proxy_fallback` & cờ `_hana_allow_proxy_fallback` trên `Request`: các request không lũy đẳng (`POST` của `APIClients._post`, `gemini_api`, `openai_api`, hoặc `urlopen_retry(..., idempotent=False)`) không bao giờ tự thử lại qua đường trực tiếp sau khi proxy timeout.
5. **Sửa race condition `KeyVault` (`runner/ai_api.py`, `runner/engine.py`):**
   - Thay `RLock()` theo instance bằng kho lock cấp module `_vault_lock(path)` theo đường dẫn đã chuẩn hóa; `private_write()` dùng `tempfile.mkstemp` + `chmod 0o600` + `os.replace()`.
   - `Engine.remove_account()` ghi log `_LOG.warning` thay vì nuốt lỗi im lặng khi dọn `KeyVault`.
6. **Bảo vệ chuyển dữ liệu cũ (`runner/paths.py`, `desktop.py`):**
   - `data_root()` dùng `XDG_DATA_HOME` (`~/.local/share`) khi chạy bản đóng gói trên Linux thay vì nhầm sang `AppData`; `old_data_candidates()` chỉ quét ổ `D:/C:/E:` trên Windows.
   - `import_old_data()` khóa cả thư mục nguồn và đích, chép qua thư mục staging tạm, chạy `PRAGMA integrity_check` SQLite trước khi dời sang thư mục đích và không để lại `runner.lock` dư.
7. **Mục Proxy Store trong `QC_REPORT.md`:** Toàn bộ `proxy_store_server/` và `runner/proxy_store_client.py` đã bị gỡ vĩnh viễn ở PR #231 trước đợt cập nhật này theo chỉ thị trước đó của người dùng, nên đánh dấu **Đã loại bỏ / Không áp dụng (N/A)**.

### 2.4. P2 — Độ ổn định, FFmpeg, Retry & Tài nguyên
- **FFmpeg deadline & kiểm tra tờ ảnh (`runner/reverse_engineer.py`, `runner/claude_bridge.py`):** `_frame_differences()` đặt tổng hạn thời gian bằng watchdog killing `process` nếu `stdout.read()` bị treo và join `reader` trước khi đóng pipes; `contact_sheets()` & `build_pack()` kiểm tra mã thoát FFmpeg và kích thước tệp ảnh `> 0` trước khi xóa khung tạm.
- **Veo API GET Retry-After (`runner/veo_api.py`, `runner/veo_batch.py`):** Thêm `VeoAPIError(code, retry_after)` dùng `urlopen_retry` có giới hạn cho các lệnh `GET` (tuyệt đối không tự gửi lại `POST`), và poll loop trong `run_api()` tự retry tối đa 5 lần với HTTP `429/5xx` (tôn trọng `Retry-After`) mà giữ nguyên `operation` ID.
- **Thoại phim & tệp prompt (`runner/narration.py`, `hanaqt/pages/studio.py`, `hanaqt/pages/settings.py`, `runner/claude_bridge.py`):** `mux()` tạo thư mục `.thoai-mux-*` và `.part.mp4` riêng biệt dọn trong `finally:`; `to_voice()` kiểm tra chặt `1 <= số dòng <= 500`; `StudioPage.import_file()` từ chối tệp >2 MB thay vì cắt xén âm thầm; `SettingsPage` nâng timeout `/api/folder` lên `320s` khớp picker `180s`; `claude_bridge.parse()` đọc `utf-8-sig` với `errors="strict"`.
- **Sửa `ResourceWarning` subprocess & log nền (`runner/workflows.py`, `runner/skillcenter/engine_runner.py`, `app.py`):** Join luồng `reader` trước khi đóng `log` và luôn đóng `process.stdout` trong `finally:`; bổ sung `_LOG.warning` + thông báo `background_error` nếu `review_loop` / `narration_auto_loop` / `license_watch` lặp lỗi.

### 2.5. P3 — Dọn mã, cấu hình & tài liệu
- Dọn sạch **25/25** lỗi Ruff `F401`/`F841` (19 import thừa + 5 biến thừa + biến `port` xác thực) và sửa **1/1** lỗi `F821` (`Path` trong `StudioPage.import_file`).
- Giữ `runner/production_media.py` vì vẫn có caller hợp lệ (`Stopped` trong `runner/reverse_engineer.py`), giữ `_cell` duy nhất trong `hanaqt/pages/accounts.py`.
- Tách context manager giao dịch SQLite dùng chung `sqlite_transaction` vào `runner/db_schema.py` cho `runner/skillcenter/registry.py` và `runner/skillcenter/workflow.py`.
- Cập nhật `.gitignore` (bỏ qua `.env`, `.env.*`, giữ `!.env.example`), tạo `.env.example` (chỉ liệt kê tên biến, không có khóa thật), đồng bộ `README.md` (gỡ mô tả lỗi thời về AI Video Editor & Proxy Store) và cập nhật `CHANGELOG.md`.

---

## 3. Kết quả kiểm thử & kiểm tra chất lượng (chạy sau commit code cuối `eb8e715`)

| Hạng mục kiểm tra | Lệnh thực tế | Kết quả xác minh |
|---|---|---|
| **Syntax / Bytecode** | `python3 -m compileall -q app.py desktop.py runner hanaqt tests` | **PASS** (`COMPILEALL_OK`) |
| **Runtime Self-Check** | `QT_QPA_PLATFORM=offscreen python3 desktop.py --self-check` | **PASS** (`ok`) |
| **Dependencies** | `python3 -m pip check` | **PASS** (`No broken requirements found.`) |
| **Ruff (Lỗi nghiêm trọng & mã chết)** | `ruff check . --select E9,F401,F821,F841` | **PASS** (`All checks passed!` — 0 lỗi) |
| **Ruff (Toàn bộ rule phong cách)** | `ruff check . --statistics` | Còn `940` cảnh báo phong cách không chặn (chủ yếu `275 BLE001`, `136 I001`, `135 S110`, `54 C408`) |
| **Bandit Security (`-lll` High)** | `bandit -q -r runner hanaqt app.py desktop.py -lll` | **PASS** (Exit `0` · **0 issues mức High**, quét 58.315 dòng) |
| **Bandit Security (`-ll` Medium+)** | `bandit -q -r runner hanaqt app.py desktop.py -ll` | `43` cảnh báo Medium (phần lớn là `B608` truy vấn SQLite parameterized dạng `IN (?,?...)` và `B314` XML nội bộ `.xlsx`) |
| **Full Test Suite (Phần 1/2)** | `QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -v` *(từ `test_accounts` tới `test_threads` line 703)* | **`684 PASS`, `0 FAIL`, `0 ERROR`, `5 SKIP`** trước khi shell chạm giới hạn 10 phút khi đang chạy `test_threads` |
| **Full Test Suite (Phần 2/2 — 9 module cuối)** | `QT_QPA_PLATFORM=offscreen python3 -m unittest -v tests/test_threads.py tests/test_turbo_batch_download.py tests/test_universal.py tests/test_updater.py tests/test_veo_batch.py tests/test_video_review.py tests/test_voice.py tests/test_workflow_access.py tests/test_workflows.py` | **`141 PASS` trong `108.230s` — `OK`** (`0 FAIL`, `0 ERROR`, `0 SKIP`) |
| **Tổng hợp toàn bộ 74 tệp test** | Gộp Phần 1 (65 module) + Phần 2 (9 module, trừ 3 case trùng ở `test_threads`) | **Toàn bộ `0 FAIL`, `0 ERROR`** (không có lỗi hồi quy nào) |

### Danh sách 5 test `SKIP` do thiếu Chromium/Playwright độc lập trên VM
1. `test_real_chromium_pages` (`tests/test_health_browser.py`) — `cần Playwright và Chromium`
2. `test_clicks_the_new_chat_button` (`tests/test_muse_newchat_browser.py`) — `Cần Playwright + Chromium`
3. `test_interleaved_replies_follow_the_echoed_task_code` (`tests/test_muse_segment_browser.py`) — `Cần Playwright + Chromium`
4. `test_prompt_marker_finds_the_video_of_that_prompt` (`tests/test_muse_segment_browser.py`) — `Cần Playwright + Chromium`
5. `test_without_echo_position_rule_still_applies` (`tests/test_muse_segment_browser.py`) — `Cần Playwright + Chromium`

---

## 4. Khả năng đóng gói Windows & Tồn tại còn lại
- **Khả năng đóng gói Windows:** Đã kiểm tra [`packaging/HanaMedia.spec`](packaging/HanaMedia.spec), [`packaging/HanaMedia.iss`](packaging/HanaMedia.iss), [`packaging/write_support_key.py`](packaging/write_support_key.py), [`DONG_GOI_WINDOWS.cmd`](DONG_GOI_WINDOWS.cmd) và pipeline [`.github/workflows/windows-app.yml`](.github/workflows/windows-app.yml). Do VM hiện tại là Linux nên không build trực tiếp `.exe` / Inno Setup tại chỗ; khi người dùng duyệt push/release, workflow GitHub Actions trên `windows-latest` sẽ tự chạy test, đóng gói `HanaMedia-Setup-*.exe` kèm `.sha256`.
- **Tồn tại nhẹ còn lại (không chặn vận hành):**
  1. `ruff check .` vẫn còn `940` cảnh báo style/heuristic (`BLE001`, `I001`, `S110`...) rải rác ở mã nền cũ; nên dọn dần ở các đợt bảo trì tiếp theo.
  2. Thư viện `f5_tts` thật và phần cứng Windows GPU (NVENC) chưa có trong container Linux CI, cần kiểm thử thực nghiệm nhanh trên máy Windows đóng gói cuối.

---

## 5. Chấm điểm chất lượng sau cập nhật

| Tiêu chí | Điểm | Nhận xét |
|---|---|---|
| **An toàn dữ liệu & chống mất dữ liệu (P0, KeyVault, Migration, Stitch)** | `9.0 / 10` | Đã khóa chặt race condition, kiểm integrity SQLite, bảo vệ skill ghim, không ghi đè hoặc mất cảnh |
| **Độ tin cậy API & tự động hóa (P1/P2)** | `8.5 / 10` | Chặn gửi trùng `POST` trả phí, có `Retry-After` hữu hạn, watchdog FFmpeg & đóng pipe sạch |
| **AI Voice & Thoại phim** | `8.5 / 10` | Xuất từng dòng `001_<slug>.mp3` + manifest + 3x retry + resume xác minh tới 500 dòng; chưa test trực tiếp model `f5_tts` GPU thật trên VM này |
| **Bảo mật & kiểm thử tĩnh** | `8.5 / 10` | Bandit High = 0, Ruff critical/unused = 0, DPAPI/Fernet `0o600`, không nhúng bí mật trong `.env.example` / binary |
| **Tài liệu & bảo trì mã nguồn** | `8.5 / 10` | `README.md`, `CHANGELOG.md`, `.env.example` đồng bộ thực tế; còn tồn style lint (`BLE001`/`S110`) |
| **ĐIỂM TỔNG THỂ** | **`8.6 / 10`** | Đạt chuẩn ổn định, an toàn dữ liệu và sẵn sàng kiểm thử/đóng gói trên Windows khi được duyệt |
