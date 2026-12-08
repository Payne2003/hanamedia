# HANAMEDIA — SYSTEM ARCHITECTURE

## 1. Tổng quan kiến trúc (Modular Monolith)

HanaMedia được thiết kế theo mô hình **Desktop Modular Monolith** gồm 2 tiến trình/tầng rõ ràng trên máy người dùng (và 1 dịch vụ máy chủ độc lập tùy chọn cho Proxy Store):

```mermaid
flowchart LR
    subgraph Desktop["Ứng dụng Desktop (desktop.py)"]
        UI["PySide6 GUI (hanaqt/)<br/>11 trang chức năng + visuals LRU cache"]
        API["Local Loopback HTTP Server (app.py)<br/>127.0.0.1 + X-Runner-Key + Origin check"]
        AUTHZ["Centralized AuthZ (runner/authz.py)"]
        CORE["Core Services (runner/)<br/>Engine, Store, Media, License, Voice,<br/>Characters, References, SkillCenter, Updater"]
        DB[("SQLite WAL Databases<br/>studio.sqlite3, skill_registry.sqlite3,<br/>skill_workflow.sqlite3 + KeyVault")]
    end

    subgraph External["Dịch vụ bên ngoài"]
        PS["Proxy Store Server (proxy_store_server/)<br/>sau Reverse Proxy (Caddy/nginx)"]
        GH["GitHub Releases / License Channel<br/>(HTTPS + SHA-256 + Ed25519)"]
        AI["Muse / Veo / Gemini / OpenAI / Claude CLI"]
    end

    UI -->|"HTTP loopback + X-Runner-Key"| API
    API --> AUTHZ --> CORE
    CORE --> DB
    CORE -->|"HTTPS (runner/net.py)"| PS
    CORE -->|"HTTPS (runner/net.py)"| GH
    CORE -->|"Selenium / API / CLI"| AI
```

---

## 2. Phân lớp thành phần

### 2.1. Entrypoint & Lifecycle (`desktop.py`, `app.py`, `CHAY_WINDOWS.cmd`, `CAI_DAT_WINDOWS.cmd`)
- **`desktop.py`**: Điểm khởi chạy chính duy nhất cho cả mã nguồn và bản đóng gói (`HanaMedia.exe` / `HanaMedia.app`).
  - Hỗ trợ `--self-check` kiểm tra toàn bộ dependency lõi (`PySide6`, `selenium`, `certifi`, `ffmpeg`, `Ed25519`, `openpyxl`, `yt_dlp`).
  - Hỗ trợ `--server-only` cho môi trường CI/headless kiểm tra khởi động backend.
  - Khởi động `app.start_runner(port)` trên luồng nền, bảo vệ đơn tiến trình (`SingleInstance`), mở giao diện `hanaqt.app.run(...)`, và gọi `app.stop_runner(...)` có kiểm soát trong `finally` để tắt sạch mọi worker (`engine`, `veo`, `voice`, `autorun`, `license_watch`, Chrome browsers) và giải phóng `KeepAwake`.
- **`app.py`**: Loopback HTTP API server (`127.0.0.1`), không còn mở trình duyệt Web UI cũ (đã loại bỏ hoàn toàn).
- **`runner/branding.py`**: Tập trung hóa thông tin thương hiệu hiển thị (`DISPLAY_NAME`) tách biệt với tên kỹ thuật nội bộ (`APP_NAME = "HanaMedia"`, `QT_APP_NAME = "HANA MEDIA"`, thư mục dữ liệu và Windows AppUserModelID) nhằm tránh vỡ cấu hình/dữ liệu người dùng khi đổi tên hiển thị.

### 2.2. Lớp giao diện PySide6 (`hanaqt/`)
- **`hanaqt/app.py`**: `MainWindow` quản lý sidebar, thanh điều hướng 11 trang, kiểm tra trạng thái kết nối định kỳ, kích hoạt/thu hồi động tính năng (`ai_voice`, `reference_studio`), hộp thoại bản quyền (không tự ghi đè clipboard) và dọn dẹp timer/page khi đóng (`closeEvent`).
- **`hanaqt/visuals.py`**: Bộ tải và giải mã ảnh bất đồng bộ trên `QThreadPool(maxThreadCount=3)` với bộ nhớ đệm **LRU giới hạn cứng 400 ảnh** (`PIXMAP_CACHE = 400`, `OrderedDict`), loại bỏ hoàn toàn tình trạng giải mã ảnh 2K trên luồng UI hoặc phình RAM không giới hạn.
- **`hanaqt/widgets.py`**: Các widget dùng chung (bảng `fill()` tự xóa sạch cellWidget cũ và tạm tắt sort khi nạp dữ liệu, hộp thoại xác nhận chuẩn thứ tự tham số `confirm(parent, text, title)`).
- **`hanaqt/pages/`**: 11 trang độc lập (`studio`, `accounts`, `media`, `voice`, `references`, `narration`, `skills`, `agents`, `proxy`, `license`, `settings`), mỗi trang có guard chống gọi chồng lấn timer (`_loading_*`) và dọn dẹp tài nguyên trong `on_hide()`.

### 2.3. Lớp dịch vụ nghiệp vụ (`runner/`)
| Nhóm nghiệp vụ | Module chính | Vai trò |
|---|---|---|
| Phân quyền & Bản quyền | `runner/authz.py`, `runner/license.py`, `runner/beacon.py`, `runner/vault.py` | Kiểm soát truy cập tập trung, ký/xác minh Ed25519, kênh cập nhật v2 theo `update_token` độc lập, Beacon mã hóa ECDH+AES-GCM, KeyVault mã hóa cục bộ. |
| Lưu trữ & Schema | `runner/store.py`, `runner/db_schema.py` | SQLite WAL, bảng `schema_versions` theo dõi phiên bản & chống downgrade, kiểm tra toàn vẹn `integrity(full=True)`. |
| Media & Reference Studio | `runner/media.py`, `runner/characters.py`, `runner/references.py` | Kiểm tra tham chiếu nguyên tử (`BEGIN IMMEDIATE`) trên toàn bộ bảng phụ thuộc, ẩn mềm (soft-hide), khôi phục (`restore`), kiểm tra toàn vẹn file. |
| Video & AI Engines | `runner/engine.py`, `runner/muse.py`, `runner/muse_image.py`, `runner/veo_batch.py`, `runner/hana_short/*`, `runner/video_review.py`, `runner/scene_review.py` | Điều phối hàng đợi đa luồng, quản lý Chrome/Selenium an toàn (chỉ cache browser sau khi đăng nhập thành công), review video/scene có hủy an toàn. |
| AI Voice & Narration | `runner/voice.py`, `runner/narration.py` | Quản lý worker F5-TTS/chỉnh âm thanh với dọn dẹp pipe chuẩn và đặt tên file ZIP không trùng lặp. |
| Skill Center | `runner/skillcenter/{registry,workflow,installer,permissions,runtime,tester}.py` | Quản lý vòng đời bản nháp Skill (Draft -> Tested -> Approved -> Published), bảng Workflow lan truyền trạng thái `Failed`/`Cancelled` -> `Blocked`, giải nén ZIP chống ZIP Slip/ZIP Bomb. |
| Mạng, Proxy & Cập nhật | `runner/net.py`, `runner/proxy_profiles.py`, `runner/updater.py`, `runner/support_chat.py`, `runner/agent_cli.py`, `runner/power.py`, `runner/tabs.py` | Retry mạng có giới hạn backoff + jitter + rewind stream, parser/redactor proxy thống nhất, tự cập nhật bắt buộc SHA-256, chạy CLI không dùng `shell=True`. |

### 2.4. Dịch vụ Proxy Store độc lập (`proxy_store_server/`)
- Chạy độc lập phía sau reverse proxy HTTPS (Caddy/nginx) với cấu hình `HANA_STORE_TRUSTED_PROXIES`.
- Xác thực khách hàng bằng license Ed25519 đã kiểm tra hạn `expires` và danh sách thu hồi (`revoked_ids`).
- Giao hàng (fulfillment) nguyên tử bằng SQLite `SAVEPOINT`, rollback hoàn toàn khi thiếu kho giữa đơn và đảm bảo idempotency khi retry hoặc nhận trùng webhook.

---

## 3. Kiến trúc Cơ sở dữ liệu & Migration (Phase 7)

Tất cả cơ sở dữ liệu SQLite chính đều chạy chế độ **WAL (`PRAGMA journal_mode=WAL`)**, `foreign_keys=ON`, và được quản lý phiên bản thống nhất thông qua [`runner/db_schema.py`](file:///home/antigravity/Payne2003/hanamedia/runner/db_schema.py):

| Cơ sở dữ liệu | Component | Phiên bản hiện tại | Bảo vệ & Toàn vẹn |
|---|---|---|---|
| `data/studio.sqlite3` | `studio` | `v3` | Chống mở ngược phiên bản cũ hơn (downgrade guard); `Store.integrity(full=True)` chạy `PRAGMA integrity_check` + `PRAGMA foreign_key_check`; bảng `jobs`, `accounts` (kèm cấu hình proxy riêng từng tài khoản), `media_items`, `characters`, `character_assets`, `scenes`, `scene_refs`, `reference_tasks`, `reference_qc`, `settings`, `license_activations`, `schema_versions`. |
| `data/skillcenter/registry.sqlite3` | `skill_registry` | `v1` | Khóa luồng `self.lock` cho `publish()` / `set_live_state()`, kiểm tra lệch `base_version` trước khi ghi đè live skill, bảo toàn `changelog`. |
| `data/skillcenter/workflow.sqlite3` | `skill_workflow` | `v1` | Lan truyền trạng thái `Failed` / `Cancelled` -> `Blocked` theo vòng lặp điểm bất động trên đồ thị phụ thuộc. |
| `proxy_store.sqlite3` | Proxy Store | Managed | `SAVEPOINT` atomic fulfillment, unique constraint trên `idempotency_key` và webhook `event_id`, mật khẩu proxy mã hóa Fernet (`secret_enc`). |

### Quy tắc Migration & Rollback
1. Mọi nâng cấp schema đều mang tính bổ sung (`CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ADD COLUMN` có kiểm tra cột) — **không xóa bảng hoặc dữ liệu người dùng hiện có**.
2. Trước khi chạy migration trên môi trường production, sao lưu trực tiếp file `.sqlite3` (cùng `-wal`/`-shm` sau khi đóng app).
3. Nếu phát hiện DB có phiên bản `schema_versions.version` mới hơn mã nguồn đang chạy, `ensure_version()` từ chối mở với `RuntimeError` thay vì ghi hỏng dữ liệu.
