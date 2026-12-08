# HANAMEDIA — SECURITY ARCHITECTURE & OPERATIONAL RUNBOOKS

## 1. Mô hình đe dọa & Phòng thủ theo lớp (Defense in Depth)

| Bề mặt tấn công | Biện pháp bảo vệ hiện tại | Module thực thi |
|---|---|---|
| **Local HTTP API (`127.0.0.1`)** | Chỉ bind loopback; yêu cầu header `X-Runner-Key` ngẫu nhiên mỗi phiên và kiểm tra `Origin` chống CSRF/DNS rebinding; toàn bộ route đột biến & nhạy cảm đi qua lớp phân quyền tập trung `authz.authorize()`. | `app.py`, `runner/authz.py` |
| **Bản quyền & Kênh cập nhật (`CRITICAL-02`, `HIGH-08`, `HIGH-11`)** | Ký Ed25519; tách `update_token` (`utok`) ngẫu nhiên 256-bit độc lập khỏi `license_id` công khai; lưu kênh cập nhật v2 tại `keys/v2-<hash(utok)>.txt`; hỗ trợ xoay vòng `rotate_update_token()`; xóa/ghi đè sạch tệp `keys/*` khi khóa hoặc xóa tài khoản; bắt buộc trường `expires` ISO hợp lệ trên mọi đường dẫn `verify()` / `status()` / `activate()`; lưu mốc kích hoạt đầu tiên theo từng `license_id` (`license_activations`) để ngăn reset cửa sổ offline 3 ngày. | `runner/license.py`, `proxy_store_server/auth.py` |
| **Thu thập Beacon (`HIGH-10`)** | Mã hóa đầu-cuối ECDH (X25519) + AES-256-GCM; xử lý an toàn `InvalidTag` và mọi ngoại lệ giải mã ở cấp từng bản tin; giới hạn kích thước payload/body/số dòng và chuẩn hóa trường dữ liệu trước khi ghi log/hiển thị. | `runner/beacon.py` |
| **Tự cập nhật ứng dụng (`HIGH-12`)** | Chỉ tải từ kho GitHub cấu hình qua HTTPS có xác minh TLS (`certifi`); **bắt buộc mã SHA-256 64 ký tự hex hợp lệ** (fail-closed — từ chối cài đặt nếu thiếu hoặc lệch SHA-256); hỗ trợ hook xác minh chữ ký số Ed25519 `verify_signature()`; CI xuất tệp `.sha256` cho cả build thường và bản phát hành tag. | `runner/updater.py`, `.github/workflows/windows-app.yml` |
| **Proxy & Thông tin đăng nhập (`HIGH-14`)** | Parser thống nhất (`parse_proxy`) hỗ trợ mật khẩu chứa dấu `:`; lưu mật khẩu mã hóa trong `KeyVault` (không bao giờ trả về plaintext ra JSON API hay tham số dòng lệnh); `redact_proxy_text()` che tự động cả `scheme://user:pass@host` lẫn `IP:port:user:pass` trong thông báo lỗi và log. | `runner/proxy_profiles.py`, `runner/vault.py` |
| **Chatbot Hỗ trợ (`HIGH-15`)** | Loại bỏ hoàn toàn cơ chế nhúng XOR `SUPPORT_GEMINI_API_KEY` vào binary phân phối (`runner/support_key.py` bị loại bỏ khỏi quy trình build); hỗ trợ cấu hình gateway HTTPS phía máy chủ (`HANAMEDIA_SUPPORT_GATEWAY_URL`) hoặc biến môi trường cục bộ `HANAMEDIA_SUPPORT_KEY`. | `runner/support_chat.py`, `packaging/write_support_key.py`, `.github/workflows/windows-app.yml` |
| **Thực thi lệnh hệ thống (`MED-B11`)** | Loại bỏ hoàn toàn `subprocess(..., shell=True)` trong `runner/agent_cli.py`; dùng mảng đối số tường minh (`cmd.exe /k` + `CREATE_NEW_CONSOLE` trên Windows, trích dẫn an toàn trên POSIX). | `runner/agent_cli.py` |
| **Cài đặt gói Skill ZIP (`MED-B12`)** | Chống ZIP Slip (chuẩn hóa đường dẫn & từ chối path thoát thư mục đích, từ chối ký tự NUL), chống ZIP Bomb bằng kiểm tra **tổng dung lượng thực đã giải nén theo luồng** (`MAX_TOTAL`) và tỷ lệ nén thực tế, không tin metadata `file_size` trong header ZIP. | `runner/skillcenter/installer.py` |
| **Proxy Store Server (`HIGH-06..09`)** | Rate limiting theo IP thật chỉ tin `X-Forwarded-For`/`X-Real-IP` khi kết nối từ `trusted_proxies` (duyệt từ phải sang trái chống IP spoofing); giao dịch giao hàng nguyên tử `SAVEPOINT` + chống trùng lặp webhook/retry; kiểm tra danh sách thu hồi & hạn `expires` của license; tách biệt rõ phương thức thanh toán Sandbox vs Production (`available` / `unconfigured`). | `proxy_store_server/{http,auth,service,__main__}.py` |
| **Kiểm soát mật mã & tĩnh (Bandit)** | `Bandit HIGH = 0` (giảm từ 9 HIGH xuống 0); mọi hash không mật mã (`md5`/`sha1` dùng cho cache key/fingerprint) đều đánh dấu rõ `usedforsecurity=False`. | Toàn bộ `runner/`, `hanaqt/`, `proxy_store_server/`, `app.py`, `desktop.py` |

---

## 2. Kết quả quét bảo mật tĩnh (Bandit)

- **Baseline (`a6fe0c4`)**: `HIGH = 9`, `MEDIUM = 32`
- **Sau khắc phục (`fix/full-system-remediation`)**: **`HIGH = 0`**, `MEDIUM = 37` (toàn bộ 37 cảnh báo MEDIUM là `B608` — câu truy vấn SQLite đã tham số hóa `?` với mệnh đề `IN (?,?,...)` hoặc mảnh `WHERE` tĩnh nội bộ, không có dữ liệu người dùng nối chuỗi).

---

## 3. Quy trình vận hành cần Super Admin phê duyệt (Operational Runbooks)

> **LƯU Ý QUAN TRỌNG**: Các thao tác dưới đây tác động trực tiếp đến hạ tầng production hoặc lịch sử Git công khai, vì vậy **chưa được thực thi tự động** và cần Super Admin phê duyệt trước khi chạy.

### Runbook A — Thu hồi & thay thế khóa Gemini Support cũ (`HIGH-15`)
1. Vào Google AI Studio / Google Cloud Console và **thu hồi (revoke) ngay lập tức** khóa `SUPPORT_GEMINI_API_KEY` từng được sử dụng trong các bản build Windows/macOS trước commit này (vì các bản cũ chứa khóa dạng XOR trong binary).
2. Xóa secret `SUPPORT_GEMINI_API_KEY` khỏi GitHub Repository Secrets nếu không còn dùng trên máy chủ riêng.
3. Nếu tiếp tục cung cấp AI Support Chat cho khách hàng, triển khai một HTTPS backend proxy (có rate limit + xác thực license) và cấu hình biến môi trường `HANAMEDIA_SUPPORT_GATEWAY_URL=https://...` cho app.

### Runbook B — Xoay vòng kênh cập nhật License v2 & Xử lý dữ liệu lịch sử Git (`CRITICAL-02`)
1. **Triển khai bản cập nhật ứng dụng mới trước** cho toàn bộ khách hàng để client hỗ trợ đọc kênh `keys/v2-<hash(utok)>.txt` song song với fallback tương thích.
2. Trên máy Super Admin, phát hành lại (republish) gói bản quyền với `update_token` mới cho từng khách hàng đang hoạt động và chạy `rotate_update_token()` đối với các tài khoản có nguy cơ lộ thông tin.
3. **Dọn dẹp tệp cũ `keys/u-*.txt` trên kho license công khai**:
   - Trước tiên kiểm tra kho `license-channel` (nếu nằm ở repo công khai), chuyển sang kho riêng tư hoặc xóa các tệp `keys/u-*.txt` cũ sau khi toàn bộ khách hàng đã nâng cấp lên bản hỗ trợ v2.
   - Nếu cần tẩy sạch hoàn toàn dữ liệu khách hàng cũ trong lịch sử Git của kho chứa `keys/u-*.txt`, thực hiện ngoài giờ làm việc sau khi sao lưu toàn bộ kho:
     ```bash
     # CHỈ CHẠY KHI SUPER ADMIN ĐÃ SAO LƯU VÀ PHÊ DUYỆT
     git filter-repo --path-glob 'keys/u-*.txt' --invert-paths
     git push --force --all
     ```
   - Thông báo cho các cộng tác viên clone lại kho sau khi viết lại lịch sử.

### Runbook C — Cấu hình Proxy Store Production (`HIGH-06`, `HIGH-08`, `HIGH-09`)
1. Cấu hình biến môi trường trên máy chủ Proxy Store:
   - `HANA_STORE_TRUSTED_PROXIES=127.0.0.1,::1` (hoặc dải CIDR reverse proxy Caddy/nginx tin cậy).
   - `HANA_STORE_REVOKED_URL` / nguồn danh sách thu hồi `HANAREV1` để chặn tức thời license đã thu hồi.
2. Chỉ tắt chế độ Sandbox (`--live` / cổng thanh toán thật) sau khi cấu hình đủ secret cổng thanh toán và kiểm chứng thành công giao dịch đầu-cuối trên môi trường Sandbox.
