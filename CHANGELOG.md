# Changelog

Mọi thay đổi quan trọng của **HanaMedia** được ghi nhận theo chuẩn [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased] — Per-Account Proxy for Muse Accounts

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
