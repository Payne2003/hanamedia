# HanaMedia / Reelix AI Video Studio

Ứng dụng Desktop **Python + PySide6** giúp tự động hóa quy trình sản xuất video AI trên **Muse** và **Google Flow / Veo 3**, tích hợp **AI Skill Center** (Claude Code / Codex / Gemini CLI), **Reference Studio**, **Thư viện Video & Ảnh**, **AI Voice (F5-TTS cục bộ)**, **Thoại phim (Narration)**, **AI Video Editor** và **Proxy Store**.

> **Lưu ý kiến trúc:** Giao diện duy nhất hiện tại là **Desktop GUI PySide6 (`hanaqt/`)** kết nối tới backend HTTP loopback nội bộ (`127.0.0.1`, yêu cầu `Origin` + `X-Runner-Key`). Giao diện Web UI cũ (`web/`) đã bị loại bỏ.

---

## 1. Tính năng chính

| Phân hệ | Mô tả |
|---|---|
| **Studio Video Queue** | Hàng đợi tạo video hàng loạt trên nhiều tài khoản Muse (xoay vòng nick, ảnh nhân vật cố định, tối đa 10 ảnh/prompt, tự ghép video, nâng 4K) và Google Flow / Veo 3 (Chrome hoặc Google API). |
| **Prompt Studio** | Chỉnh sửa chi tiết từng cảnh (prompt, góc máy, bối cảnh, hành động, thời lượng, tỉ lệ, ảnh tham chiếu) ngay trong cửa sổ Desktop. |
| **Không gian Agent** | Gửi video mẫu vào thư mục làm việc chung, tự cắt cảnh & trích tờ ảnh cho Claude Code / Codex / Gemini CLI phân tích, theo dõi tiến độ từng bước và tự đưa kết quả vào Studio. |
| **Reference Studio** | Tạo, kiểm duyệt (Agent QC qua Claude Code / Codex / Gemini CLI hoặc API) và phê duyệt ảnh Master nhân vật & ảnh tham chiếu cảnh (Muse / Google Flow / Google API), tự động ánh xạ vào prompt Studio. |
| **AI Skill Center & Engine V3.0** | Quản lý vòng đời kỹ năng (`Draft → Testing → Approved → Published / Disabled`), **Skill Engine V3.0** (17 skill modular 18 trường, Progressive Disclosure L1/L2/L3), **Prompt Engineering V4.0** (Rubric 100 điểm, 7 Model Skills, bảo vệ prompt khóa/ChatGPT), **14-Agent Orchestrator**, **GitHub Skill Update Engine** (24 nguồn xác minh, kiểm tra License & Security, Diff Preview, Rollback) và đồng bộ `.claude/skills`, `.agents/skills`, `.gemini/skills`, `~/.codex/skills`. |
| **AI Video Editor** | Trình dựng video đa track thực tế (`V1/V2/A1/A2/T1/FX1` + lane Ghi chú) ngay trong HanaMedia: thư viện Phương tiện / Âm thanh / Văn bản / Hiệu ứng / Trực tuyến (Wikimedia Commons & GitHub có giấy phép SPDX), xem trước `16:9 / 9:16 / 1:1` kéo chữ trực tiếp, kéo thả/trim/split/copy/paste/undo/redo bằng chuột & phím tắt an toàn, bộ lệnh chỉnh sửa dùng chung cho UI & AI CLI (**Claude Code** / **Codex CLI**) theo luồng **Chat → Bản nháp có phiên bản → Ghi chú theo timecode → Duyệt (có cảnh báo xung đột)**, tự chuyển đổi dự án cũ `hanamedia.timeline.v1`, và xuất MP4 bằng FFmpeg kèm kiểm chứng sau xuất. |
| **Thư viện Video & Ảnh** | Lưu trữ tập trung ảnh & video với cơ chế bảo vệ tham chiếu (`jobs`, `character_assets`, `scene_refs`, `reference_tasks`, `reference_qc`), xóa an toàn (soft-hide + khôi phục) và kiểm tra toàn vẹn. |
| **AI Voice & Thoại phim** | Tạo giọng nói tiếng Việt cục bộ bằng F5-TTS, nhân bản giọng có xác nhận quyền, ghép thoại tự động vào video. |
| **Proxy Store & Quản lý Proxy** | Quản lý nhiều proxy (mật khẩu mã hóa trong `KeyVault`), gắn proxy riêng cho từng tài khoản Muse, kiểm tra kết nối, mua/gia hạn qua dịch vụ Proxy Store độc lập (`proxy_store_server/`). |
| **Bản quyền & Phân quyền** | Chữ ký số **Ed25519**, kiểm soát truy cập tập trung (`runner/authz.py`), kênh tự cập nhật v2 tách biệt khỏi `license_id` (`keys/v2-*`), thu hồi online, theo dõi máy khách mã hóa (`runner/beacon.py`), cập nhật app bắt buộc xác minh **SHA-256**. |

---

## 2. Yêu cầu hệ thống & Cài đặt (Chạy từ mã nguồn)

- **Hệ điều hành:** Windows 10 / Windows 11 (64-bit), macOS 12+, hoặc Linux (chủ yếu cho phát triển/CI).
- **Python:** 3.11 hoặc 3.12 (khuyến nghị 3.12).
- **Trình duyệt:** Google Chrome bản mới nhất (dùng cho tự động hóa Muse / Google Flow).

### Trên Windows (từ mã nguồn)

1. Chạy **`CAI_DAT_WINDOWS.cmd`** — tự kiểm tra Python 3.11+, nâng cấp `pip` và cài đủ thư viện từ `requirements.txt` (bao gồm `PySide6`, `selenium`, `cryptography`, `certifi`, `imageio-ffmpeg`, `openpyxl`, `yt-dlp`).
2. Chạy **`CHAY_WINDOWS.cmd`** — kiểm tra nhanh phụ thuộc và khởi động giao diện Desktop PySide6 qua `desktop.py`.
3. (Tùy chọn) Chạy **`DONG_GOI_WINDOWS.cmd`** để đóng gói `dist\HanaMedia\HanaMedia.exe`, chạy `--self-check`, build bộ cài Inno Setup và sinh file `.sha256`.

### Chạy thủ công bằng dòng lệnh

```bash
python -m pip install -r requirements.txt
python desktop.py
```

Các cờ dòng lệnh hỗ trợ:
- `python desktop.py --server-only` (hoặc `python app.py --server-only`): chỉ khởi chạy backend loopback phục vụ kiểm thử / CI, không mở cửa sổ GUI.
- `python desktop.py --self-check [output.txt]`: kiểm tra toàn bộ thư viện runtime (`PySide6`, `selenium`, `certifi`, `ffmpeg`, `Ed25519`, `openpyxl`, `yt_dlp`).

---

## 3. Cấu trúc mã nguồn chính

- `desktop.py` — Điểm khởi chạy Desktop chính: kiểm tra phụ thuộc GUI, khởi động backend loopback ở luồng nền, mở `hanaqt.app.run()`, tắt sạch máy chủ và trình duyệt khi đóng cửa sổ.
- `app.py` — Backend HTTP loopback (`AppServer` + `Handler`, `127.0.0.1`, bảo vệ `Origin` + `X-Runner-Key`, khóa đơn phiên `InstanceLock`).
- `hanaqt/` — Giao diện PySide6 native (`app.py`, `api.py`, `base.py`, `widgets.py`, `visuals.py`, `theme.py`, và 12 trang trong `hanaqt/pages/`, bao gồm `editor.py` và `skills.py` nâng cấp).
- `runner/` — Lõi nghiệp vụ, điều phối Selenium, SQLite, **Skill Engine V3.0** (`runner/skillcenter/v3/`), **AI Video Editor** (`runner/editor/`), `store.py`, `db_schema.py`, `media.py`, `characters.py`, `references.py`, `license.py`, `authz.py`, `beacon.py`, `updater.py`, `net.py`, `proxy_profiles.py`, `veo_batch.py`, `voice.py`, `video_review.py`, `hana_short/`.
- `proxy_store_server/` — Dịch vụ Proxy Store độc lập (SQLite WAL, rate limiting sau trusted proxy, atomic fulfillment, xác thực bản quyền & thu hồi).
- `packaging/` — Cấu hình PyInstaller (`HanaMedia.spec`), Inno Setup (`HanaMedia.iss`), biểu tượng và script xác minh không nhúng bí mật (`write_support_key.py`).
- `docs/` — Tài liệu kiến trúc ([`ARCHITECTURE.md`](docs/ARCHITECTURE.md)), bảo mật ([`SECURITY_ARCHITECTURE.md`](docs/SECURITY_ARCHITECTURE.md), [`docs/security/SECURITY_REPORT.md`](docs/security/SECURITY_REPORT.md)), Skill Engine V3 (`docs/skills/`), Multi-Agent (`docs/agents/`), AI Video Editor (`docs/editor/`), Kiểm thử (`docs/testing/TEST_REPORT.md`) và Báo cáo kiểm toán (`docs/audit/`).

---

## 4. Kiểm thử & Chất lượng mã nguồn

Cài thêm công cụ kiểm thử & phân tích tĩnh:

```bash
python -m pip install -r requirements-dev.txt
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests
bandit -r runner hanaqt proxy_store_server app.py desktop.py -lll
```

Xem thêm tài liệu chi tiết tại:
- [`docs/skills/SKILL_ARCHITECTURE_V3.md`](docs/skills/SKILL_ARCHITECTURE_V3.md) · [`docs/skills/PROMPT_ENGINEERING_V4.md`](docs/skills/PROMPT_ENGINEERING_V4.md) · [`docs/skills/SKILL_BENCHMARK_REPORT.md`](docs/skills/SKILL_BENCHMARK_REPORT.md)
- [`docs/skills/GITHUB_SOURCE_REGISTRY.md`](docs/skills/GITHUB_SOURCE_REGISTRY.md) · [`docs/agents/AGENT_ARCHITECTURE.md`](docs/agents/AGENT_ARCHITECTURE.md)
- [`docs/editor/AI_VIDEO_EDITOR_ARCHITECTURE.md`](docs/editor/AI_VIDEO_EDITOR_ARCHITECTURE.md) · [`docs/testing/TEST_REPORT.md`](docs/testing/TEST_REPORT.md)
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/SECURITY_ARCHITECTURE.md`](docs/SECURITY_ARCHITECTURE.md) · [`docs/PERMISSION_MATRIX.md`](docs/PERMISSION_MATRIX.md)
