# Kiểm kê GUI cho migration PySide6 (M0)

- **Baseline:** `main` tại commit `cb60f1c` (merge PR #171). Mọi số dòng dưới đây đã đối chiếu trực tiếp với source ở commit này, không chép từ tài liệu kiểm kê đính kèm.
- **Phạm vi M0:** chỉ đọc và lập tài liệu. Không sửa `web/`, `app.py`, `runner/`, không đổi dữ liệu người dùng, không gọi AI/Muse thật.
- **Cách sinh bảng route:** script đọc `app.py` bằng `ast` (để biết hàm chứa) và regex trên `web/*.js`. Kết quả nằm ở `docs/GUI_API_CONTRACTS.md`.

## 1. Kiến trúc hiện tại

| Lớp | File | Ghi chú đã xác minh |
|---|---|---|
| Launcher desktop | `desktop.py` (146 dòng) | Chạy `AppServer.serve_forever` ở luồng nền (`desktop.py:113`), sau đó mở `webview.create_window(title, server.origin, ...)` (`desktop.py:133`). Nếu không có pywebview thì mở trình duyệt (`desktop.py:117`). Không dùng `js_api`: GUI chỉ nói chuyện với backend qua HTTP. |
| Backend | `app.py` (2263 dòng) | `ThreadingHTTPServer` + `Handler(BaseHTTPRequestHandler)` trên loopback. `do_PATCH` `:661`, `do_DELETE` `:668`, `do_GET` `:692`, `do_POST` `:1493`. |
| Cổng bảo mật | `app.py:680` `Handler.allowed()` | GET: kiểm `Host` khớp `server.origin` và `Sec-Fetch-Site`. Mutate (POST/PATCH/DELETE): thêm `Origin == server.origin` và `X-Runner-Key` (so bằng `hmac.compare_digest`). |
| Khóa phiên | `app.py:264` `self.secret = secrets.token_urlsafe(32)` | Trả cho UI ở `GET /api/state` (`app.py:736`, `data["key"]`). Mỗi lần khởi động lại sẽ có khóa mới. |
| Cổng bản quyền | `app.py:592` `required_permission`, `:602` `license_blocked` | `JOB_PATHS` → `create_jobs`, `MEDIA_PATHS` / PATCH-DELETE `/api/media/item/` → `upload_media`, `/api/content/*` (trừ web-settings, web-stop) → `create_jobs`. |
| Frontend | `web/index.html` (748), `web/app.js` (2493), `web/skill-center.js` (532), `web/production.js` (87), `web/production-agents.js`, `web/style.css` (1444), `web/skill-center.css` | ES module, CSP `script-src 'self'`. Điểm vào: `<script type="module" src="/app.js">` (`index.html:746`). `app.js` import `production.js` và `skill-center.js` (`app.js:1-2`). |

## 2. File giao diện: đang dùng hay legacy

| File | Trạng thái | Bằng chứng |
|---|---|---|
| `web/app.js` | Đang dùng | Module gốc |
| `web/skill-center.js`, `web/skill-center.css` | Đang dùng | `app.js:2` |
| `web/production.js`, `web/production-agents.js` | Đang dùng một phần (khối production nằm trong Agent view) | `app.js:1`, `production.js:1` |
| `web/hq3d.js` (899 dòng), `web/three.module.min.js`, `web/addons/*` | **Không còn được tham chiếu** | Không có `import`/`<script>` nào trỏ tới (grep `hq3d`, `three.module` trên `web/*.js` và `index.html`). Phần mô phỏng 3D đã bỏ ở PR #171. **Không port sang Qt.** |

## 3. Màn hình (view) và điều hướng

Menu trái: `index.html:16-31`. Chuyển màn hình: `showView(view)` tại `app.js:405`.

| Nav (id) | View | Trạng thái | Bằng chứng | Port Qt? |
|---|---|---|---|---|
| `navStudio` | `studioView` (Muse queue) | Hiện | `index.html:17,43` | **Có (P0)** |
| `navAgents` | `agentsView` (Không gian Agent) | Hiện | `index.html:18,242` | **Có (P0)** |
| `navVeo` | `veoView` | Nút nav bị `hidden` cứng, nhưng vẫn mở được bằng `showView('veo')` (từ Studio khi `studioProvider==='veo'`) | `index.html:21,96`, `app.js:412`, `app.js:1582` | Có (P1), vào từ Studio |
| `navNarration` | Thoại phim (khối trong Agent) | Ẩn hoặc hiện theo `features.narration` | `app.js:1123` | Có (P1), có feature flag |
| `navVoice` | `voiceView` (AI Voice) | Ẩn hoặc hiện theo `features.ai_voice` | `app.js:1123`, `index.html:162` | Có (P1), có feature flag |
| `openLibrary` | `mediaView` | Hiện | `index.html:25,365` | **Có (P0)** |
| `accountsButton` | Hộp thoại tài khoản Muse | Hiện | `index.html:26` | **Có (P0)** |
| `navSkills` | `skillsView` (AI Skill Center, 12 tab) | Hiện | `index.html:27,381` | **Có (P0)** |
| `navLicense` | `licenseView` | Hiện | `index.html:28,382` | **Có (P0)** |
| `navSettings` | `settingsView` | Hiện | `index.html:30,468` | **Có (P0)** |
| `navProduction` | `productionView` | **Đã bỏ**: `showView('production')` chuyển sang `agents` | `app.js:408` | **Không** |
| `navShort` | `shortView` | **Đã bỏ** (`data-removed="1"`, `$('navShort').hidden=true`); backend trả 404 "đã bỏ" | `index.html:20`, `app.js:407,1123`, `app.py:973,1526` | **Không** |
| `openContent` | `contentView` (Content Studio) | **Đã bỏ**: chuyển sang `studio` | `app.js:407` | **Không** |
| `navCommunity` | `communityView` | **Đã bỏ**: chuyển sang `studio` | `app.js:406` | **Không** |
| — | `jobView` (chi tiết job) | Mở từ Studio | `index.html:340` | Có (P0) |
| — | `supportPanel` (hỗ trợ / chat) | Nổi | `index.html:737` | Có (P1) |
| — | Banner cập nhật / bản quyền | Thanh trên cùng | `index.html:41-42` | Có (P0) |

Placeholder `data-coming`: có đúng 1 chỗ, nút "Chọn nhanh…" ở `index.html:54`. **Không hồi sinh.**

### AI Skill Center: 12 tab

Danh sách `TABS` ở `web/skill-center.js:6-9`: overview, library, installer, agents, board, outlines, reviews, logs, versions, testing, errors, permissions. Tất cả thao tác đi qua `POST /api/skills/<action>` (`app.py:1025` → `SkillCenter.handle`, `runner/skillcenter/center.py`). Bảng quyền theo từng action là `NEEDS` (`center.py:18-41`). Các action tốn lượt AI nằm trong `ENGINE_ACTIONS` (`center.py:43`) và cần thêm quyền `run_workflow`.

## 4. Trạng thái phía UI

### Timer (polling)

Tất cả nằm trong `web/app.js`. Qt sẽ thay bằng `QTimer`, và chỉ chạy timer khi trang tương ứng đang hiện.

| Dòng | Hàm | Chu kỳ |
|---|---|---|
| 1582 | `refresh` (`GET /api/state`) | 2 s |
| 1582 | Veo load khi đang ở Studio/Veo | — |
| 414 | `loadVeo` | 2.5 s |
| 511 | `pollAuto` | 1 s |
| 600 | `pollChat` | 1 s |
| 901 | `pollClaude` | 6 s |
| 999 | `pollAgents` | 3 s |
| 1113 | `loadNarration` (khi Agent view hiện) | — |
| 1124 | `checkVoiceOwner` | 60 s |
| 1131 | `loadVoice` (khi Voice view hiện) | — |
| 1533 | Hiển thị phiên bản | — |
| 1574 | `renderSettings(false)` | — |
| 1891 | `updateReportButton` | 1.5 s |
| 1968 | `renderSupport` | 1 s |
| 2016 / 2031 / 2048 | Banner bản quyền / license gate / cập nhật | 1.5 s |
| 2054 | Theme | — |

### Khóa `localStorage` (cần migrate sang `QSettings` ở M2)

| Khóa | Đọc/ghi tại | Còn dùng? |
|---|---|---|
| `huy-runner-draft`, `huy-runner-pending` | `app.js:44,179,1351` | Có (bản nháp Studio) |
| `hana-auto-start` | `app.js:762` | Có |
| `hana-prompt-scenes`, `hana-prompt-sources` | `app.js:785-786` | Có |
| `hq.workflow` | `app.js:1003,1058` | Có (workflow đang chọn ở Agent) |
| `va.settings` | `app.js:1119-1120` | Có (AI Voice) |
| `hana-characters` | `app.js:1375-1376` | Có |
| `hana-hide-stitch` | `app.js:1945,1950` | Có |
| `hana-content`, `hana-step`, `hana-english-angles-v2` | `app.js:274-277,1509-1514,608-609` | Thuộc Content Studio đã bỏ. **Không migrate.** |
| `short.pairs` | `app.js:2385-2389` | Thuộc Short Veo đã bỏ. **Không migrate.** |

**Không có khóa nào chứa API key hoặc `X-Runner-Key`.** Khóa phiên chỉ nằm trong biến `key` ở bộ nhớ (`app.js:8,40,149`). Qt cũng phải giữ nguyên nguyên tắc này: không ghi khóa phiên vào `QSettings`.

## 5. Phát hiện cần người dùng quyết định (không tự sửa)

1. **`/api/chatgpt-api/settings` không có ở backend.** UI gọi ở `web/app.js:2271` (radio chọn OpenAI/Gemini để viết prompt). `do_POST` không có nhánh nào cho route này, nên sẽ rơi vào `404 "Không tìm thấy thao tác."` (`app.py:2169`). Qt **sẽ không** sao chép lời gọi này. Cần quyết định: bỏ radio này, hoặc thêm route backend ở một PR riêng.
2. **`web/hq3d.js` + `three.module.min.js` + `web/addons/` là code chết** sau PR #171. Chưa xóa (quy tắc: không xóa `web/` khi chưa được duyệt).
3. **26 route backend không có literal tương ứng trong `web/`** (xem cột "—" ở `GUI_API_CONTRACTS.md`). Phần lớn là prefix động (`/api/skills/`, `/api/workflows/`…) hoặc thuộc phần production/short đã bỏ. Qt chỉ port những route mà màn hình P0/P1 thật sự gọi.

## 6. Kiểm thử baseline

- Lệnh chạy: `python3 -m unittest discover -s tests -p "test_*.py"`. Có 57 file test trong `tests/`.
- Kết quả trên baseline `cb60f1c` được ghi ở phần cuối `GUI_FEATURE_PARITY.md`.
