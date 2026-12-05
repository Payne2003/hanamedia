# Proxy Store — hướng dẫn dựng máy chủ bán hàng (chủ cửa hàng)

> **Trạng thái:** chỉ chạy được **SANDBOX** (cổng thanh toán giả lập, không có tiền thật).
> Bán thật **BLOCKED** cho tới khi chủ cửa hàng chọn cổng thanh toán và cung cấp tài liệu + khóa merchant
> (xem «Thông tin còn thiếu» cuối trang). Không quảng bá là «đã bán» khi chưa nối và đối soát với cổng thật.

## 1. Kiến trúc

```
App HanaMedia (máy khách)                Máy chủ của chủ cửa hàng (VPS)
  Qt  ──►  app.py (127.0.0.1)  ──HTTPS──►  reverse proxy (Caddy/nginx, TLS)  ──►  python -m proxy_store_server (127.0.0.1:8790)
           /api/proxy-store/*                                                            │
           /api/proxies/*                                                                ├─ SQLite (WAL): products, stock, orders,
           (KeyVault: token phiên,                                                       │  payments, payment_events, entitlements, audit
            mật khẩu proxy)                                                              └─ Cổng thanh toán ──webhook có chữ ký──► /v1/payments/webhook
```

* `app.py` vẫn chỉ nghe loopback; không bao giờ mở ra Internet.
* Giá, tồn kho, trạng thái đơn, quyền seller: **chỉ máy chủ** quyết định.
* Đơn chỉ thành `PAID` khi webhook có chữ ký hợp lệ + đúng số tiền / tiền tệ / mã tham chiếu / merchant. Sự kiện trùng bị bỏ qua.

## 2. Cài đặt (sandbox)

Yêu cầu: Python 3.11+, `pip install cryptography`. Chép thư mục `proxy_store_server/` và `runner/license.py`
(dùng để kiểm chữ ký key bản quyền) lên máy chủ (hoặc clone repo).

Tạo bí mật (chạy trên máy chủ, **không** dán vào chat / git):

```bash
python3 -c "import secrets;print(secrets.token_urlsafe(48))"            # HANA_STORE_TOKEN_SECRET
python3 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"  # HANA_STORE_SECRET_KEY
python3 -c "import secrets;print(secrets.token_urlsafe(32))"            # token quản trị — GIỮ RIÊNG, chỉ nhập trong app
python3 -c "import hashlib,sys;print(hashlib.sha256(sys.argv[1].encode()).hexdigest())" '<token quản trị>'  # HANA_STORE_ADMIN_TOKEN_SHA256
python3 -c "import secrets;print(secrets.token_urlsafe(24))"            # HANA_STORE_SANDBOX_SECRET
```

`HANA_STORE_LICENSE_KEYS`: khóa **công khai** Super Admin dạng `kid=base64` (lấy ở app máy Super Admin › Bản quyền,
mục khóa công khai). Nhiều khóa cách nhau bằng dấu phẩy.

File môi trường `/etc/hana-store.env` (quyền 600):

```
HANA_STORE_ENV=sandbox
HANA_STORE_DB=/var/lib/hana-store/proxy_store.sqlite3
HANA_STORE_PUBLIC_URL=https://proxy.ten-mien.vn
HANA_STORE_TOKEN_SECRET=...
HANA_STORE_SECRET_KEY=...
HANA_STORE_ADMIN_TOKEN_SHA256=...
HANA_STORE_LICENSE_KEYS=kid=base64
HANA_STORE_SANDBOX_SECRET=...
```

Chạy (systemd hoặc tương đương):

```bash
set -a; . /etc/hana-store.env; set +a; python3 -m proxy_store_server
```

Reverse proxy (Caddy, tự cấp TLS):

```
proxy.ten-mien.vn {
    reverse_proxy 127.0.0.1:8790
}
```

`HANA_STORE_ENV=live` hiện bị **từ chối khởi động** (chưa có adapter cổng thật) — cố ý, để không bán giả.

## 3. Vận hành trong app

1. Mọi máy: Proxy Store › Cửa hàng › nhập `https://proxy.ten-mien.vn` › Lưu & kết nối.
2. Chủ cửa hàng: nút **Quản trị** › dán token quản trị → tab «Quản trị bán hàng» hiện ra (máy chủ xác nhận, không dựa vào vai trò trên máy).
3. Thêm sản phẩm (SKU, quốc gia, giao thức, loại, thời hạn, giá VND) → **Nhập kho**: mỗi dòng `host:port:user:pass` hoặc `http://host:port`.
   Máy chủ kiểm định dạng, bỏ trùng, mã hóa mật khẩu (Fernet).
4. Khách mua: Cửa hàng › Mua proxy → Tạo đơn & thanh toán → (sandbox) mở trang thanh toán giả lập → «Giả lập thanh toán thành công»
   → app đồng bộ proxy vào «Proxy của tôi» → **Áp dụng cho Muse** → mở lại app.
5. Đơn lỗi / đối soát: tab Quản trị › «Đơn hàng cần theo dõi»: Bàn giao lại (FULFILLMENT_FAILED), Hoàn tiền (ghi nhận REFUND_PENDING;
   thành REFUNDED khi cổng gửi webhook `refund.succeeded`).

## 4. API máy chủ (`/v1`)

| Phương thức | Đường dẫn | Quyền |
|---|---|---|
| GET | `/v1/health`, `/v1/catalog` | công khai |
| POST | `/v1/auth/license` `{license}` → token khách | key bản quyền hợp lệ, còn hạn |
| POST | `/v1/auth/seller` `{admin_token}` → token seller | token quản trị (so SHA-256) |
| GET/POST | `/v1/me/orders`, `/v1/me/orders/{id}`, `…/pay`, `…/cancel` | khách (chỉ đơn của mình) |
| GET | `/v1/me/entitlements`; POST `/v1/me/entitlements/{id}/credentials` | khách (chỉ proxy của mình, còn hạn) |
| POST | `/v1/payments/webhook` | chữ ký cổng thanh toán |
| GET | `/v1/admin/report`, `/v1/admin/orders`, `/v1/admin/stock`, `/v1/admin/audit` | seller |
| POST | `/v1/admin/products`, `/v1/admin/stock/import`, `/v1/admin/stock/status`, `/v1/admin/orders/{id}/retry`, `…/refund` | seller |
| GET/POST | `/sandbox/pay/{ref}` (+`/confirm`, `/fail`) | chỉ khi `HANA_STORE_ENV=sandbox` |

Giới hạn: 120 yêu cầu/phút/IP, đăng nhập 10 lần/phút/IP. Token phiên HMAC, hạn 12 giờ.

## 5. Thông tin còn thiếu (chủ cửa hàng cần cung cấp để bán thật)

1. **Cổng thanh toán** chọn dùng (VNPay / MoMo / PayOS / Stripe …) + tài liệu webhook chính thức, merchant ID, khóa ký webhook,
   môi trường test của cổng. → viết adapter `create_session` / `parse_webhook` + test đối soát.
2. **Tên miền + VPS** cho máy chủ bán hàng (TLS).
3. **Chính sách**: hoàn tiền, gia hạn, thời gian giữ hàng (mặc định 15 phút), điều khoản sử dụng hiển thị trong hộp thoại thanh toán.
4. **Nguồn proxy** (nhà cung cấp, định dạng giao nhận) và có cần kiểm tra sống trước khi bàn giao không.
5. **Hóa đơn / email**: có cần gửi email xác nhận không (hiện proxy chỉ bàn giao trong app; ô email đang tắt).
6. **Thu hồi key**: máy chủ hiện kiểm chữ ký + hạn key; chưa đọc danh sách thu hồi (revocations) — cần quyết định có bật không.
