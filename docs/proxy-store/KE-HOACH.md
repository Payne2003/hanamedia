# Proxy Store & Manager — kế hoạch triển khai

Baseline: `main` @ a4484320. Trước phân hệ này app chỉ có **một proxy Muse dùng chung** (Cài đặt › Proxy cho Muse):
`muse_proxy` (endpoint, trong Store), `_muse_proxy` (username/password, trong KeyVault đã mã hóa), `muse_proxy_revision`;
engine nạp proxy MỘT lần lúc khởi động (`runner/engine.py`), proxy có mật khẩu đi qua `ProxyBridge` 127.0.0.1 (chỉ HTTP).
Không có bán hàng, kho, đơn, thanh toán. GUI hiện tại là **PySide6 native (`hanaqt/`)** (bản Web UI cũ `web/` đã được loại bỏ).

## Kiến trúc

```
HanaMedia (Qt)  ──loopback──►  app.py (127.0.0.1, Host/Origin/X-Runner-Key)
   trang Proxy Store              ├─ /api/proxies/*       quản lý proxy CỤC BỘ (tự nhập + đã mua), kiểm tra, áp dụng
                                  └─ /api/proxy-store/*   facade → StoreClient ──HTTPS──► Proxy Store Server (riêng)
                                                                                           ├─ catalog, kho, đơn, entitlement
                                                                                           ├─ payment adapter + webhook ký
                                                                                           └─ seller admin (token riêng)
```

* `app.py` KHÔNG mở ra Internet, không nhận webhook. Webhook thanh toán chỉ đến **Proxy Store Server** (`proxy_store_server/`),
  một dịch vụ riêng chạy trên máy chủ của chủ cửa hàng (HTTPS do reverse proxy cấp). Reverse proxy tin cậy khai báo qua
  `HANA_STORE_TRUSTED_PROXIES` (mặc định `127.0.0.1,::1`) để rate limit nhận diện đúng IP khách, không bị giả mạo `X-Forwarded-For`.
* Server là nguồn duy nhất cho giá, tồn kho, trạng thái đơn, ngày hết hạn. Client chỉ gửi `sku`, `quantity`, khóa idempotency.
* Định danh khách: client gửi key bản quyền (đã ký Ed25519 bởi Super Admin, bắt buộc có ngày hết hạn ISO hợp lệ và chưa bị thu hồi)
  tới `POST /v1/auth/license`; server kiểm chữ ký + danh sách thu hồi (`HANA_STORE_REVOCATIONS_FILE`) → cấp token phiên có hạn
  (HMAC, scope `customer`). Không gửi khóa ký, OTP hay mật khẩu. Token lưu trong KeyVault.
* Seller/admin: token riêng do chủ cửa hàng tạo trên server (`HANA_STORE_ADMIN_TOKEN_SHA256`), scope `seller`. Super Admin cục bộ
  KHÔNG tự động là seller. Tab «Quản trị bán hàng» chỉ hiện khi `GET /v1/me` trả `seller`; mọi API seller kiểm lại token.

## Mô hình dữ liệu (server, SQLite, schema_version + migration trong transaction)

products(sku PK, name, country, protocol, kind, duration_days, price_vnd INT, description, visible, featured, renew_policy, created, updated)
stock_items(id, sku, endpoint, secret_enc, status available|reserved|allocated|disabled|expired, reserved_order, fingerprint UNIQUE)
customers(id = license id, name, created)  ·  sessions qua token HMAC (không lưu)
orders(id, customer_id, idem_key UNIQUE(customer,key), status, total_vnd, currency, reserve_until, renew_of, created, updated)
order_items(order_id, sku, quantity, unit_price_vnd, duration_days, name_snapshot)
payments(id, order_id, provider, provider_ref, amount_vnd, currency, status, created)  ·  payment_events(event_id UNIQUE, …)
entitlements(id, order_id, customer_id, stock_item_id UNIQUE, sku, starts, expires, status)
audit_events(id, at, actor, action, target, detail đã che)

Trạng thái đơn: `pending_payment` → `paid` → `fulfilled`; nhánh `expired`, `cancelled`, `paid_pending_fulfillment`, `payment_review`.
Giao hàng (`_fulfill`) chạy nguyên tử trong `SAVEPOINT` + kiểm đếm idempotent: thiếu kho sẽ rollback hoàn toàn (không giao hàng một phần)
và chuyển `paid_pending_fulfillment` để retry an toàn khi đã bổ sung kho. Webhook: kiểm chữ ký HMAC, dedupe `event_id`, kiểm amount/currency/order.

Cổng thanh toán: API `/v1/health` và `/v1/catalog` trả rõ danh sách `payment_methods` phân tách **Sandbox** (`sandbox_mock`) và
**Production** (`available` / `unconfigured` / `disabled`). Cổng thật không bao giờ tự bật nếu chưa cấu hình hợp lệ và kiểm chứng bằng sandbox.

## Cục bộ (client)

* `runner/proxy_profiles.py`: danh sách proxy (tự nhập / đã mua / chuyển từ cấu hình cũ). Metadata trong Store, mật khẩu trong
  KeyVault (`_proxy_profiles`). Danh sách công khai chỉ có endpoint + tên đăng nhập che bớt; mật khẩu không bao giờ ra JSON.
* Áp dụng = ghi đúng 3 khóa cũ (`muse_proxy`, `_muse_proxy`, `muse_proxy_revision`) → giữ nguyên ngữ nghĩa «đóng/mở lại app».
  Không tự khởi động lại; không đổi proxy giữa lúc đang chạy.
* Kiểm tra kết nối: chạy nền, URL HTTPS cố định (`PROXY_CHECK_URL`), xác minh TLS, timeout 15s; HTTP (có/không xác thực) kiểm
  được; HTTPS/SOCKS5 ghi «chưa kiểm tra được» (không báo live khi chưa kiểm tra thật).
* `runner/proxy_store_client.py`: HTTPS tới server (http chỉ cho 127.0.0.1 ở sandbox), timeout, không retry thao tác ghi
  (trừ tạo đơn có idempotency key), lỗi server không ảnh hưởng Muse.

## File

Mới: `runner/proxy_profiles.py`, `runner/proxy_store_client.py`, `hanaqt/pages/proxy.py`, `proxy_store_server/{__init__,db,service,gateway,http}.py`,
`tests/test_proxy_profiles.py`, `tests/test_proxy_store_server.py`, `docs/proxy-store/*.md`.
Sửa: `app.py` (route mới, tách hàm áp dụng proxy dùng chung), `hanaqt/app.py` (menu Proxy Store trong Tài nguyên),
`hanaqt/pages/settings.py` (card Proxy: thêm lối tắt sang Proxy Store), `hanaqt/icons.py` (icon nếu thiếu).

## Thứ tự

A. Quản lý proxy cục bộ + trang Qt (4 tab, tab bán hàng hiện trạng thái «chưa kết nối máy chủ bán hàng» khi chưa cấu hình).
B. Proxy Store Server + MockGateway + test đồng thời / webhook / quyền.
C. Nối Cửa hàng / Thanh toán / Đơn hàng / Quản trị với server; nhận proxy đã mua vào «Proxy của tôi».
D. Gia hạn / hủy / hỗ trợ, tài liệu cấu hình seller, ảnh chụp từng màn, test hồi quy.

## Rủi ro

* Bán hàng thật cần máy chủ công khai + cổng thanh toán + nguồn proxy hợp pháp: chưa có → phần live BLOCKED, chỉ sandbox.
* Oversell khi nhiều khách mua cùng lúc → khóa ghi SQLite + UNIQUE(stock_item_id) ở entitlements; có test đồng thời.
* Lộ mật khẩu proxy → mã hóa (KeyVault phía client, Fernet với khóa trong env phía server), không log, không qua GET công khai.
* Đổi proxy giữa lúc chạy → chỉ ghi cấu hình chờ, áp dụng khi mở lại app như cũ.
* Thiếu lối thoát khi server lỗi → Muse và proxy tự nhập vẫn hoạt động độc lập với server bán hàng.
