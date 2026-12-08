# HANAMEDIA — FINAL REMEDIATION REPORT (21-SECTION COMPLETE SUMMARY)

> **Dự án**: `Payne2003/hanamedia`
> **Commit tham chiếu kiểm toán**: `a6fe0c4`
> **Nhánh khắc phục**: `fix/full-system-remediation` (chỉ thay đổi cục bộ, **chưa push / chưa release / chưa deploy production**)
> **Ngày hoàn thành**: 2026-12-07

---

## 1. Tóm tắt điều hành (Executive Summary)

Toàn bộ chương trình sửa lỗi, tái cấu trúc, tăng cường bảo mật và nâng cấp hệ thống **HanaMedia** (Phases 0–12) đã được thực hiện trực tiếp trên mã nguồn:
- **4/4 lỗi CRITICAL** (`CRITICAL-01..04`) đã được sửa triệt để và kiểm chứng bằng test tự động.
- **12/12 lỗi HIGH** (`HIGH-05..16`) đã được sửa triệt để và kiểm chứng bằng test tự động.
- **Toàn bộ nhóm lỗi MEDIUM** (Backend/Core `MED-B01..B13` và toàn bộ 11 trang PySide6 GUI `MED-G01..G03`) đã được khắc phục.
- **Bảo mật tĩnh (Bandit)**: Giảm số lỗi **HIGH từ 9 xuống 0**.
- **Kiểm thử tự động (`unittest`)**: Tăng từ 706 ca (12 skipped) lên **732 ca trên 66 file test — 0 FAIL, 0 ERROR** (chỉ còn 5 ca skipped do thiếu Playwright trên Linux VM).
- **Build native Windows/macOS**: Được ghi nhận trung thực là **`BLOCKED`** trên môi trường Linux VM, đã đồng bộ đầy đủ `.github/workflows/windows-app.yml`, `packaging/HanaMedia.spec` và các script `.cmd` để chạy trên GitHub Actions `windows-latest` / `macos-latest`.

---

## 2. So sánh chỉ số Trước & Sau (Baseline vs Post-Remediation)

| Chỉ số | Baseline (`a6fe0c4`) | Sau khắc phục (`fix/full-system-remediation`) | Ghi chú |
|---|---|---|---|
| Lỗi `CRITICAL` mở | 4 | **0** | Tất cả `TESTED` |
| Lỗi `HIGH` mở | 12 | **0** | Tất cả `TESTED` |
| Bandit `HIGH` | 9 | **0** | Xóa `shell=True` (B602) & cố định 8 hash B324 |
| Bandit `MEDIUM` | 32 | 37 | 100% `B608` (SQLite đã tham số hóa `?`) |
| Undefined names (`ruff F821..F823`) | Không kiểm tra | **0** | Quét toàn bộ repo |
| Tổng số ca `unittest` | 706 (12 skipped) | **732 (5 skipped, 0 FAIL, 0 ERROR)** | +26 ca hồi quy/bảo mật/GUI; mở khóa 7 ca Chromium |
| `desktop.py --self-check` | Thiếu trường `expires` | **`ok` (exit code 0)** | Đã xác minh thực tế |
| Bí mật nhúng trong binary | Có (`runner/support_key.py` XOR) | **Không còn** | Đã gỡ khỏi build & CI |
| Schema SQLite version tracking | Không có | **Có (`schema_versions` + downgrade guard)** | `studio` v2, `skill_registry` v1, `skill_workflow` v1 |

---

## 3. Khắc phục nhóm CRITICAL (Phase 1)

1. **`CRITICAL-01` — Skill Center GUI ([`hanaqt/pages/skills.py`](file:///home/antigravity/Payne2003/hanamedia/hanaqt/pages/skills.py))**: Triển khai đầy đủ `candidate_view()`, `_candidate_new()`, `_skill_state()` với toàn bộ luồng xem/tạo/sửa/kiểm thử/duyệt/publish/bật-tắt Skill, sửa thứ tự tham số `confirm()`, chặn race chuyển tab và dọn nút header qua `set_actions()`.
2. **`CRITICAL-02` — Rò rỉ thông tin License ([`runner/license.py`](file:///home/antigravity/Payne2003/hanamedia/runner/license.py))**: Tách `update_token` (`utok`) 256-bit ngẫu nhiên khỏi `license_id` công khai; chuyển kênh cập nhật v2 sang `keys/v2-<hash(utok)>.txt`, thêm `rotate_update_token()`, xóa/ghi đè tệp kênh khi khóa/xóa tài khoản, duy trì fallback tương thích ngược và viết Runbook dọn lịch sử Git cho Super Admin.
3. **`CRITICAL-03` — Hệ thống khởi chạy & tắt ứng dụng ([`CHAY_WINDOWS.cmd`](file:///home/antigravity/Payne2003/hanamedia/CHAY_WINDOWS.cmd), [`CAI_DAT_WINDOWS.cmd`](file:///home/antigravity/Payne2003/hanamedia/CAI_DAT_WINDOWS.cmd), [`desktop.py`](file:///home/antigravity/Payne2003/hanamedia/desktop.py), [`app.py`](file:///home/antigravity/Payne2003/hanamedia/app.py), [`requirements.txt`](file:///home/antigravity/Payne2003/hanamedia/requirements.txt))**: Đồng bộ cài đặt & khởi chạy sang PySide6 (`desktop.py`), loại bỏ lời mở Web UI cũ trả 404, sửa `stop_runner()` đóng sạch toàn bộ worker và Chrome.
4. **`CRITICAL-04` — Chống mất dữ liệu Media Library ([`runner/media.py`](file:///home/antigravity/Payne2003/hanamedia/runner/media.py), [`runner/store.py`](file:///home/antigravity/Payne2003/hanamedia/runner/store.py))**: Kiểm tra tham chiếu nguyên tử bằng `BEGIN IMMEDIATE` trên toàn bộ `jobs.images`, `jobs.ref_images`, `character_assets.image_token`, `scene_refs.image_token`, `reference_tasks.inputs/result_token`, `reference_qc.image_token`, `support_bar.qr`; chặn xóa phá hủy (`MediaInUse`), hỗ trợ ẩn mềm (soft-hide), `restore()` và `integrity_check()`.

---

## 4. Khắc phục nhóm HIGH (Phase 2)

- **`HIGH-05`** ([`runner/authz.py`](file:///home/antigravity/Payne2003/hanamedia/runner/authz.py), [`app.py`](file:///home/antigravity/Payne2003/hanamedia/app.py)): Tập trung hóa RBAC & kiểm tra bản quyền cho toàn bộ Local API (gồm `/api/claude/{install,login,send,open-chat}`, `OWNER_ONLY_PATHS`, `ISSUER_ONLY_PATHS`).
- **`HIGH-06`** ([`proxy_store_server/http.py`](file:///home/antigravity/Payne2003/hanamedia/proxy_store_server/http.py)): Nhận diện IP khách hàng qua `trusted_proxies` (`HANA_STORE_TRUSTED_PROXIES`), duyệt phải-sang-trái chống giả mạo `X-Forwarded-For`.
- **`HIGH-07`** ([`proxy_store_server/service.py`](file:///home/antigravity/Payne2003/hanamedia/proxy_store_server/service.py)): Gộp SKU trùng, cấp phát kho nguyên tử bằng `SAVEPOINT`, rollback sạch về `FULFILLMENT_FAILED`, chống trùng lặp trên retry và webhook.
- **`HIGH-08`** ([`runner/license.py`](file:///home/antigravity/Payne2003/hanamedia/runner/license.py), [`proxy_store_server/auth.py`](file:///home/antigravity/Payne2003/hanamedia/proxy_store_server/auth.py)): Bắt buộc trường `expires` ISO hợp lệ trên cả `verify()` / `status()` / `activate()` và tích hợp kiểm tra `revoked_ids` cho Proxy Store.
- **`HIGH-09`** ([`proxy_store_server/http.py`](file:///home/antigravity/Payne2003/hanamedia/proxy_store_server/http.py), [`hanaqt/pages/proxy.py`](file:///home/antigravity/Payne2003/hanamedia/hanaqt/pages/proxy.py)): Tách bạch cổng thanh toán Sandbox vs Production (`available` / `unconfigured`).
- **`HIGH-10`** ([`runner/beacon.py`](file:///home/antigravity/Payne2003/hanamedia/runner/beacon.py)): Bắt `InvalidTag` từng bản tin, giới hạn kích thước body/payload/dòng, làm sạch trường và log.
- **`HIGH-11`** ([`runner/license.py`](file:///home/antigravity/Payne2003/hanamedia/runner/license.py)): Ghi mốc kích hoạt đầu tiên theo `license_id` (`license_activations`) chống reset cửa sổ offline 3 ngày.
- **`HIGH-12`** ([`runner/updater.py`](file:///home/antigravity/Payne2003/hanamedia/runner/updater.py), [`.github/workflows/windows-app.yml`](file:///home/antigravity/Payne2003/hanamedia/.github/workflows/windows-app.yml)): Bắt buộc SHA-256 64-hex (fail-closed), thêm hook `verify_signature()` Ed25519, xuất `.sha256` trên mọi build & release tag.
- **`HIGH-13`** ([`runner/net.py`](file:///home/antigravity/Payne2003/hanamedia/runner/net.py)): Chuẩn hóa `urlopen_retry()` với `TRANSIENT_ERRORS`, stream rewind (`tell()`/`seek()`), backoff+jitter+`Retry-After`, `cancel`, `idempotent`.
- **`HIGH-14`** ([`runner/proxy_profiles.py`](file:///home/antigravity/Payne2003/hanamedia/runner/proxy_profiles.py), [`hanaqt/pages/settings.py`](file:///home/antigravity/Payne2003/hanamedia/hanaqt/pages/settings.py)): Thống nhất `parse_proxy()` (hỗ trợ `:` trong password), `redact_proxy_text()` che cả URL lẫn `IP:port:user:pass`, sửa placeholder giao diện.
- **`HIGH-15`** ([`packaging/write_support_key.py`](file:///home/antigravity/Payne2003/hanamedia/packaging/write_support_key.py), [`runner/support_chat.py`](file:///home/antigravity/Payne2003/hanamedia/runner/support_chat.py)): Xóa nhúng XOR khóa API khỏi binary/CI; hỗ trợ `HANAMEDIA_SUPPORT_GATEWAY_URL` hoặc biến môi trường cục bộ.
- **`HIGH-16`** ([`runner/engine.py`](file:///home/antigravity/Payne2003/hanamedia/runner/engine.py)): Chỉ cache browser trong `self.browsers` sau khi `login()` thành công; đóng sạch khi lỗi/shutdown.

---

## 5. Khắc phục nhóm MEDIUM — Backend & Core (Phase 3A)

Đã khắc phục toàn bộ `MED-B01..B13`:
- `Store.enqueue()` kiểm tra lệch số lượng prompt; `VeoBatch.stop()` & xử lý `paused` khi poll (`MED-B05`).
- `muse_image.py` khôi phục `script_timeout` trong `finally`; `references.py` & `characters.py` hỗ trợ `origin` `"flow"`/`"google"` và truyền đúng `engine` (`MED-B06`).
- `scene_review.py` không ghi cache `index.json`/`frame_pts.json`/`review_status.json` khi bị hủy (`MED-B07`).
- `openai_api.py` bảo toàn `pending_files` khi fallback sang Gemini API (`MED-B09`).
- `license.py:machine_code()` đa nền tảng không gọi `os.uname()` trên Windows (`MED-B10`).
- `agent_cli.py` loại bỏ hoàn toàn `shell=True` (`MED-B11`).
- `skillcenter/{workflow,registry,installer}.py`: lan truyền `Failed`/`Cancelled` -> `Blocked`, khóa luồng & kiểm tra drift `base_version` khi publish, kiểm tra byte giải nén thực tế chống ZIP Slip/Bomb (`MED-B12`).
- `power.py`, `tabs.py`, `video_review.py`, `voice.py`: sửa lifecycle `KeepAwake`, dọn `TabRouter`, sửa bộ đếm retry `video_review`, đóng sạch pipe `EngineWorker` (hết `ResourceWarning`) & chống trùng tên ZIP export; đánh dấu `usedforsecurity=False` cho 8 hash B324 (`MED-B13`).

---

## 6. Khắc phục nhóm MEDIUM — PySide6 GUI (Phase 3B)

Đã rà soát và sửa trên toàn bộ 11 trang `hanaqt/pages/` cùng `hanaqt/app.py`, `hanaqt/widgets.py`, `hanaqt/visuals.py`:
- `hanaqt/app.py`: Không tự ghi đè clipboard người dùng; phản ứng tức thời khi thu hồi `ai_voice` / `reference_studio`; chặn chồng lấn `load_features()`; dừng timer & gọi `on_hide()` trong `closeEvent()`.
- `hanaqt/widgets.py`: `fill()` dọn sạch `cellWidget`/item cũ và tắt sort tạm thời khi nạp bảng.
- `hanaqt/pages/media.py`: Chuyển thumbnail sang cache LRU 400 ảnh ở luồng nền (`visuals.load_pixmap()`); hiển thị phụ thuộc `scenes` & `reference_tasks`.
- `hanaqt/pages/license.py`: Thay `QTimer.singleShot(400)` racy bằng `self._pending_key` xác định; chống chồng lấn `load_clients()` / `_poll_beacon()`.
- `hanaqt/pages/voice.py`: Dừng `QMediaPlayer` trong `on_hide()`; chống crash `apply_preset()` khi thiếu trường; bỏ `QTimer.singleShot(400)` racy.
- `hanaqt/pages/studio.py`: Thêm xác nhận trước khi xóa Veo job; reset `keep_images` khi `load()`; tính đúng `mode` từ `chosen_images` khi `save()`.
- `hanaqt/pages/references.py`: Đổi tên `RefCard.show(...)` -> `RefCard.set_card(...)` tương thích `QWidget.show()`.
- `hanaqt/pages/proxy.py`, `agents.py`, `settings.py`: Sửa `unpolish()`/`polish()`, chặn chồng lấn poll, gỡ bỏ khối UI `_retired` chết.

---

## 7. Dọn dẹp Dead Code (Phase 4)

Chi tiết đầy đủ trong [`docs/audit/DEAD_CODE_REPORT.md`](file:///home/antigravity/Payne2003/hanamedia/docs/audit/DEAD_CODE_REPORT.md):
- Đã xóa: `runner/claude_web.py`, `deploy/gateway/hanamedia-gateway.service`, `deploy/gateway/Caddyfile`, `tests/hana_fake_agent.py`, các hàm dead trong `runner/production_media.py` & `runner/reverse_engineer.py`, và UI `_retired` trong `hanaqt/pages/settings.py`.
- Giữ nguyên không phá hủy: `runner/characters.py` (`image_tasks` legacy) và `runner/hana_short/` (active).

---

## 8. Cải tiến Kiến trúc & Modular Monolith (Phase 5)

Chi tiết trong [`docs/ARCHITECTURE.md`](file:///home/antigravity/Payne2003/hanamedia/docs/ARCHITECTURE.md):
- Tách bạch rõ lớp hiển thị (`hanaqt/`), lớp API loopback (`app.py`), lớp phân quyền (`runner/authz.py`), lớp thương hiệu (`runner/branding.py`), lớp schema DB (`runner/db_schema.py`) và dịch vụ Proxy Store độc lập (`proxy_store_server/`).

---

## 9. Kiến trúc Bảo mật & Ma trận Phân quyền (Phase 6)

- Tài liệu bảo mật & Runbook vận hành: [`docs/SECURITY_ARCHITECTURE.md`](file:///home/antigravity/Payne2003/hanamedia/docs/SECURITY_ARCHITECTURE.md).
- Ma trận phân quyền đầy đủ: [`docs/PERMISSION_MATRIX.md`](file:///home/antigravity/Payne2003/hanamedia/docs/PERMISSION_MATRIX.md).

---

## 10. Cơ sở dữ liệu SQLite, Migration & Toàn vẹn (Phase 7)

- Tạo [`runner/db_schema.py`](file:///home/antigravity/Payne2003/hanamedia/runner/db_schema.py) quản lý bảng `schema_versions`, chống mở ngược phiên bản (downgrade guard) và `integrity_check()`.
- Tích hợp vào `runner/store.py` (`studio` v2 + `Store.integrity(full=True)`), `runner/skillcenter/registry.py` (`skill_registry` v1), `runner/skillcenter/workflow.py` (`skill_workflow` v1).
- Toàn bộ nâng cấp chỉ bổ sung bảng/cột an toàn, **không xóa bảng hoặc dữ liệu người dùng hiện có**.

---

## 11. Đồng bộ Tài liệu & Thương hiệu (Phase 8)

- Tạo [`runner/branding.py`](file:///home/antigravity/Payne2003/hanamedia/runner/branding.py) tách tên hiển thị khỏi tên kỹ thuật (`HanaMedia` / `HANA MEDIA`) và thư mục dữ liệu người dùng.
- Đồng bộ `README.md`, `docs/proxy-store/KE-HOACH.md`, `docs/skill-center/README.md`, `docs/skill-center/super-admin.md`, `runner/support_chat.py` (FAQ/KNOWLEDGE).

---

## 12. Đo đạc Hiệu năng & Độ ổn định thực tế (Phase 9)

Kết quả đo đạc thực tế trên môi trường Linux VM (Python 3.12, SQLite WAL, PySide6 offscreen):
- Nạp module lõi (`app`, `desktop`, `store`, `authz`, `license`, `media`): **69.49 ms**
- Khởi tạo `Store` mới (WAL + migration + `schema_versions`): **1,228.75 ms**
- Kiểm tra toàn vẹn `Store.integrity(full=True)`: **2.48 ms** (`ok: true`)
- Truy vấn `Store.snapshot()` trung bình (50 lượt): **7.24 ms**
- Khởi động backend `app.start_runner(0)`: **1,684.93 ms**
- Phản hồi loopback `GET /api/state` trung bình (20 lượt): **50.14 ms**
- Tắt sạch backend `server.shutdown()` + `app.stop_runner()`: **444.81 ms**
- Cache thumbnail `hanaqt/visuals.py`: giới hạn cứng **400 ảnh LRU** (`OrderedDict`), luồng giải mã nền giới hạn **3 thread**.

---

## 13. Hệ thống Kiểm thử tự động (Phase 10)

- Sửa 3 file test sẵn có gặp lỗi môi trường/cấu trúc: `tests/test_qt_gui.py`, `tests/test_gemini_state_browser.py`, `tests/test_hana_short.py`.
- Bổ sung bộ kiểm thử hồi quy, bảo mật, RBAC, đồng thời, DB & PySide6 GUI mới:
  - [`tests/test_remediation_security.py`](file:///home/antigravity/Payne2003/hanamedia/tests/test_remediation_security.py) (16 ca)
  - [`tests/test_skill_center_ui.py`](file:///home/antigravity/Payne2003/hanamedia/tests/test_skill_center_ui.py) (5 ca Qt GUI hành vi)
  - 6 ca bảo mật mới trong [`tests/test_license.py`](file:///home/antigravity/Payne2003/hanamedia/tests/test_license.py)
- **Kết quả chạy toàn bộ 66 file test (732 ca)**: **0 FAIL, 0 ERROR** (5 ca skipped do chưa cài Playwright trên Linux VM).

---

## 14. CI/CD & Đóng gói (Phase 11)

- Cập nhật [`.github/workflows/windows-app.yml`](file:///home/antigravity/Payne2003/hanamedia/.github/workflows/windows-app.yml): thêm job `quality` (Linux: Bandit HIGH=0 gate + unittest), loại bỏ `SUPPORT_GEMINI_API_KEY`, xuất tệp `.sha256` kèm cả build artifact lẫn GitHub Tag Release.
- Cập nhật [`packaging/HanaMedia.spec`](file:///home/antigravity/Payne2003/hanamedia/packaging/HanaMedia.spec): thêm `runner.authz`, `runner.branding`, `runner.db_schema` vào `hiddenimports`.
- Đồng bộ `requirements.txt`, `requirements-app.txt`, thêm `requirements-dev.txt`, cập nhật `CAI_DAT_WINDOWS.cmd`, `CHAY_WINDOWS.cmd`, `DONG_GOI_WINDOWS.cmd`.

---

## 15. Kết quả Kiểm toán vòng 3 độc lập (Phase 12)

Xem chi tiết tại [`docs/audit/THIRD_PASS_AUDIT.md`](file:///home/antigravity/Payne2003/hanamedia/docs/audit/THIRD_PASS_AUDIT.md). Kiểm toán vòng 3 đã chủ động phát hiện và khắc phục 3 vấn đề trước khi hoàn tất (`import statistics` trong `reverse_engineer.py`, redaction `IP:port:user:pass` trong `proxy_profiles.py`, và kiểm tra `expires` trực tiếp trong `license.verify()`).

---

## 16. Danh sách file thay đổi & tạo mới

- **Tổng quy mô**: 68 file chỉnh sửa (`+2059 / -1496` dòng), 4 file dead code đã xóa (`git rm`), và các file mới: `runner/authz.py`, `runner/branding.py`, `runner/db_schema.py`, `requirements-dev.txt`, `tests/test_remediation_security.py`, `tests/test_skill_center_ui.py`, `CHANGELOG.md`, `docs/ARCHITECTURE.md`, `docs/SECURITY_ARCHITECTURE.md`, `docs/PERMISSION_MATRIX.md`, `docs/audit/{BASELINE_REPORT,REMEDIATION_TRACKER,DEAD_CODE_REPORT,THIRD_PASS_AUDIT,FINAL_REMEDIATION_REPORT}.md`.

---

## 17. Hạng mục bị chặn (`BLOCKED`) & Hướng dẫn xác minh trên CI

- **Build & chạy thử bản đóng gói native Windows (`.exe`, Inno Setup) và macOS (`.app`, `.dmg`)**: **`BLOCKED`** trên VM Linux hiện tại vì thiếu môi trường Windows/macOS và `ISCC.exe`.
- **Cách xác minh**: Sau khi chủ dự án duyệt và push nhánh `fix/full-system-remediation` (hoặc tạo Pull Request), kích hoạt workflow `.github/workflows/windows-app.yml` trên GitHub Actions (`windows-latest`) để xác nhận build PyInstaller, chạy `HanaMedia.exe --self-check` và kiểm tra file `.sha256` sinh ra.

---

## 18. Thao tác vận hành bắt buộc cần Super Admin phê duyệt

Chi tiết từng bước tại mục 3 của [`docs/SECURITY_ARCHITECTURE.md`](file:///home/antigravity/Payne2003/hanamedia/docs/SECURITY_ARCHITECTURE.md):
1. Thu hồi ngay khóa `SUPPORT_GEMINI_API_KEY` cũ từng được nhúng trong các bản build trước.
2. Triển khai bản app mới hỗ trợ kênh `v2` -> phát hành lại / xoay vòng `update_token` cho khách hàng -> dọn tệp `keys/u-*.txt` cũ (và chạy `git filter-repo` trên kho license chỉ sau khi sao lưu & phê duyệt).
3. Cấu hình `HANA_STORE_TRUSTED_PROXIES` và nguồn danh sách thu hồi `revoked_ids` trên máy chủ Proxy Store trước khi bật chế độ Production.

---

## 19. Kế hoạch Migration & Rollback dữ liệu

- **Migration**: Tự động, tăng dần (`CREATE TABLE IF NOT EXISTS` / `ALTER TABLE ADD COLUMN`), bảo vệ bằng `schema_versions` (downgrade guard).
- **Rollback**:
  1. Dừng ứng dụng hoàn toàn (đóng toàn bộ tiến trình và file `-wal`/`-shm`).
  2. Sao lưu thư mục `%LOCALAPPDATA%\HanaMedia\data` trước khi nâng cấp.
  3. Nếu cần quay về commit `a6fe0c4`, khôi phục bản sao lưu `data/` tương ứng (không mở DB đã nâng lên `studio` v2 bằng bản cũ nếu bản cũ không tương thích).

---

## 20. Quản lý tiến độ & Tài liệu liên quan

- [`docs/audit/BASELINE_REPORT.md`](file:///home/antigravity/Payne2003/hanamedia/docs/audit/BASELINE_REPORT.md)
- [`docs/audit/REMEDIATION_TRACKER.md`](file:///home/antigravity/Payne2003/hanamedia/docs/audit/REMEDIATION_TRACKER.md)
- [`docs/audit/DEAD_CODE_REPORT.md`](file:///home/antigravity/Payne2003/hanamedia/docs/audit/DEAD_CODE_REPORT.md)
- [`docs/audit/THIRD_PASS_AUDIT.md`](file:///home/antigravity/Payne2003/hanamedia/docs/audit/THIRD_PASS_AUDIT.md)
- [`docs/ARCHITECTURE.md`](file:///home/antigravity/Payne2003/hanamedia/docs/ARCHITECTURE.md)
- [`docs/SECURITY_ARCHITECTURE.md`](file:///home/antigravity/Payne2003/hanamedia/docs/SECURITY_ARCHITECTURE.md)
- [`docs/PERMISSION_MATRIX.md`](file:///home/antigravity/Payne2003/hanamedia/docs/PERMISSION_MATRIX.md)
- [`CHANGELOG.md`](file:///home/antigravity/Payne2003/hanamedia/CHANGELOG.md)

---

## 21. Khuyến nghị bước tiếp theo cho chủ dự án

1. Xem lại `git diff` / `git status` trên nhánh `fix/full-system-remediation` và thực hiện `git commit` (các thay đổi hiện được giữ sạch trên nhánh cục bộ, chưa tự ý push).
2. Mở Pull Request để chạy CI `.github/workflows/windows-app.yml` (Linux quality gate + Windows build + `.sha256`).
3. Thực hiện 3 Runbook vận hành của Super Admin (thu hồi khóa support cũ, nâng cấp kênh license v2, cấu hình Proxy Store trusted proxies) trước khi phát hành bản chính thức.
