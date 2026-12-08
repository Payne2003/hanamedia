"""HIGH-15 Security Hardening: KHÔNG nhúng API key bí mật vào bản phát hành (client binary).

Trước đây script này ghi SUPPORT_GEMINI_API_KEY (che bằng XOR) vào runner/support_key.py lúc build.
XOR / Base64 không phải cơ chế bảo mật: bất kỳ ai cũng có thể trích xuất khóa từ .exe / .app.

Cơ chế an toàn mới:
- Không ghi runner/support_key.py vào gói cài đặt (nếu tồn tại file cũ trên máy build thì xóa bỏ).
- Để bật trợ lý AI hỗ trợ cho khách hàng, triển khai Support Gateway phía server và cấu hình
  biến môi trường HANAMEDIA_SUPPORT_GATEWAY_URL (HTTPS), giữ API key hoàn toàn trên máy chủ.
- Khóa Gemini cũ từng nhúng trong các bản build trước cần được Super Admin thu hồi và xoay vòng
  trên Google AI Studio.
"""
import sys
from pathlib import Path

target = Path(__file__).resolve().parents[1] / "runner" / "support_key.py"
if target.exists():
    target.unlink()
    print("Removed legacy embedded runner/support_key.py.")
print("Embedded API keys in client binaries are disabled (HIGH-15). Use HANAMEDIA_SUPPORT_GATEWAY_URL on server.")
sys.exit(0)
