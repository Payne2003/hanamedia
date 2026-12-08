# HANAMEDIA — FEATURE & API PERMISSION MATRIX

> Nguồn sự thật duy nhất (Single Source of Truth):
> - Local HTTP API: [`runner/authz.py`](file:///home/antigravity/Payne2003/hanamedia/runner/authz.py) + [`app.py`](file:///home/antigravity/Payne2003/hanamedia/app.py)
> - Bản quyền & Vai trò: [`runner/license.py`](file:///home/antigravity/Payne2003/hanamedia/runner/license.py)
> - Quyền Skill Center: [`runner/skillcenter/permissions.py`](file:///home/antigravity/Payne2003/hanamedia/runner/skillcenter/permissions.py)
> - Proxy Store API: [`proxy_store_server/auth.py`](file:///home/antigravity/Payne2003/hanamedia/proxy_store_server/auth.py) & [`proxy_store_server/http.py`](file:///home/antigravity/Payne2003/hanamedia/proxy_store_server/http.py)

---

## 1. Ma trận phân quyền Local HTTP API (`runner/authz.py`)

Mọi yêu cầu tới `app.py` đều bắt buộc có header `X-Runner-Key` hợp lệ (khóa ngẫu nhiên sinh mỗi phiên). Khi bản quyền được kích hoạt (`enforced=True`), lớp `authz.authorize(license_manager, method, path, is_owner)` kiểm tra quyền **tại backend** trước khi gọi handler:

| Nhóm API / Route | Quyền yêu cầu (`authz.py`) | Viewer (`view_jobs`) | User cơ bản (`create_jobs`, `upload_media`) | User có Add-on (`ai_voice`, `narration`, `reference_studio`) | Đại lý cấp key (`issuer`) | Super Admin (`is_owner=True`) |
|---|---|---|---|---|---|---|
| `GET /api/state`, `POST /api/features`, `/api/license/{activate,deactivate,check}` | Công khai nội bộ (`PUBLIC_READ_OR_ACTIVATE`) | Cho phép | Cho phép | Cho phép | Cho phép | Cho phép |
| `/api/jobs*`, `/api/start`, `/api/retry`, `/api/login`, `/api/accounts*` | `create_jobs` | Chặn (403) | Cho phép | Cho phép (nếu có `create_jobs`) | Theo quyền key | Cho phép |
| `/api/veo/{enqueue,start,retry,delete,login,settings}` | `create_jobs` | Chặn (403) | Cho phép | Cho phép (nếu có `create_jobs`) | Theo quyền key | Cho phép |
| `POST /api/muse-training/*`, `POST /api/content/*`, `POST /api/workflows/{run,outline-run,sync}` | `create_jobs` | Chặn (403) | Cho phép | Cho phép (nếu có `create_jobs`) | Theo quyền key | Cho phép |
| `/api/media/{upload,delete-batch,restore}`, `/api/image-upload`, `PATCH\|DELETE /api/media/item/*` | `upload_media` | Chặn (403) | Cho phép | Cho phép (nếu có `upload_media`) | Theo quyền key | Cho phép |
| `/api/claude/{send,open-chat,unqueue,characters}` | `create_jobs` | Chặn (403) | Cho phép | Cho phép (nếu có `create_jobs`) | Theo quyền key | Cho phép |
| `/api/claude/{install,login}` | `engine_login` (hoặc role `super_admin`/`admin`/`manager` có license hợp lệ) | Chặn (403) | Chặn (403) | Chặn (403) | Chặn trừ khi có quyền | Cho phép |
| `/api/voice/*` | `ai_voice` | Chặn (403) | Chặn (403) | Cho phép (có `ai_voice`) | Theo quyền key | Cho phép |
| `/api/narration/*` | `narration` | Chặn (403) | Chặn (403) | Cho phép (có `narration`) | Theo quyền key | Cho phép |
| `/api/references/*` | `reference_studio` | Chặn (403) | Chặn (403) | Cho phép (có `reference_studio`) | Theo quyền key | Cho phép |
| `/api/license/{accounts,renew,lock,delete}` | `ISSUER_ONLY_PATHS` (`issuer_context()`) | Chặn (403) | Chặn (403) | Chặn (403) | Cho phép (trong phạm vi ủy quyền) | Cho phép |
| `/api/license/{init-signing,publisher,publish,clients,beacon,beacon-status,rotate}` | `OWNER_ONLY_PATHS` (`is_owner=True`*) | Chặn (403) | Chặn (403) | Chặn (403) | Chặn (403) | Cho phép |
| `/api/workflows/{save,delete,import,remove-skill,report-error}` | `OWNER_ONLY_PATHS` (`is_owner=True`) | Chặn (403) | Chặn (403) | Chặn (403) | Chặn (403) | Cho phép |

*\*Ngoại lệ khởi tạo ban đầu*: `/api/license/init-signing` chỉ cho phép chạy khi hệ thống chưa bật khóa bản quyền (`not license_manager.enforced()`).

---

## 2. Ma trận phân quyền Skill Center (`runner/skillcenter/permissions.py`)

Kiểm tra song song ở cả backend (`runner/skillcenter/`) và giao diện (`hanaqt/pages/skills.py`):

| Thao tác Skill Center | Quyền yêu cầu | Viewer | Editor / Creator | Reviewer / Manager | Super Admin |
|---|---|---|---|---|---|
| Xem danh sách & chi tiết Skill / Candidate | `view` | Có | Có | Có | Có |
| Tạo bản nháp mới (`_candidate_new`), chỉnh sửa `SKILL.md` | `edit` | Không | Có | Có | Có |
| Chạy kiểm thử Skill (`simulated` / `real`) | `test` | Không | Có | Có | Có |
| Duyệt / Từ chối bản nháp (`approve` / `reject`) | `approve` | Không | Không | Có | Có |
| Publish bản nháp lên Live, Bật / Tắt / Rollback Skill (`_skill_state`) | `publish` | Không | Không | Không | Có |

---

## 3. Ma trận truy cập giao diện PySide6 (`hanaqt/app.py`)

- Khi `/api/features` trả về cờ tính năng thay đổi (bao gồm khi Super Admin cập nhật hoặc thu hồi quyền từ xa):
  - `ai_voice == False` -> ẩn mục **AI Voice** trên sidebar và tự động chuyển người dùng về trang `studio` nếu đang đứng trên `voice`.
  - `reference_studio == False` -> ẩn mục **Reference Studio** trên sidebar và tự động chuyển về `studio` nếu đang đứng trên `references`.
- Ẩn nút trên GUI chỉ nhằm cải thiện trải nghiệm; **mọi giới hạn bảo mật đều được cưỡng chế bắt buộc ở backend (`runner/authz.py`)**.

---

## 4. Ma trận phân quyền Proxy Store Server (`proxy_store_server/`)

| Nhóm Endpoint | Xác thực | Ghi chú bảo mật |
|---|---|---|
| `GET /v1/health`, `GET /v1/catalog` | Công khai (có rate limit theo IP thật) | Trả `payment_methods` tách rõ Sandbox/Production và trạng thái khả dụng. |
| `POST /v1/auth/license` | License Ed25519 hợp lệ (`expires` hợp lệ & không nằm trong `revoked_ids`) | Rate limit riêng `10 req/phút` theo IP thật (`auth_rate`). |
| `GET/POST /v1/orders*`, `GET /v1/entitlements*` | `Authorization: Bearer <customer_token>` | Chỉ xem/mua/lấy thông tin proxy thuộc `customer_id` của chính mình. |
| `POST /v1/webhooks/*` | Chữ ký HMAC webhook của cổng thanh toán | Chống phát lại theo `event_id`; giao hàng nguyên tử `SAVEPOINT`. |
| `POST /v1/auth/seller`, `/v1/admin/*` | `Authorization: Bearer <seller_token>` (đối chiếu SHA-256 trên server) | Quản lý sản phẩm, nhập kho, xem audit log, retry fulfillment, hoàn tiền. |
