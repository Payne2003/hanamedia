"""Cổng thanh toán. Hiện chỉ có MockGateway (SANDBOX): không nhận tiền thật, có nhãn rõ trên giao diện.

Cổng thật (VNPay / MoMo / PayOS / Stripe …) phải viết thành adapter riêng THEO TÀI LIỆU CHÍNH THỨC của cổng mà chủ cửa hàng
chọn, cùng giao diện: create_session(order_id, amount_vnd, currency, expires) và parse_webhook(body, headers). Server chỉ
đánh dấu đã trả tiền khi webhook có chữ ký hợp lệ (hoặc đối soát chính thức) — không bao giờ dựa vào client.
"""
import hashlib
import hmac
import json
import secrets


class GatewayError(ValueError):
    pass


class MockGateway:
    name = "sandbox"
    live = False

    def __init__(self, secret, merchant="HANA-SANDBOX", base_url=""):
        if not secret or len(secret) < 16:
            raise GatewayError("Thiếu khóa ký webhook sandbox (HANA_STORE_SANDBOX_SECRET).")
        self.secret = secret.encode() if isinstance(secret, str) else secret
        self.merchant = merchant
        self.base_url = base_url.rstrip("/")

    def create_session(self, order_id, amount_vnd, currency, expires):
        reference = "SBX-" + secrets.token_hex(8).upper()
        return {"reference": reference, "checkout_url": f"{self.base_url}/sandbox/pay/{reference}", "expires": expires,
                "instructions": "Môi trường SANDBOX: không có giao dịch thật."}

    def sign(self, body):
        return hmac.new(self.secret, body, hashlib.sha256).hexdigest()

    def event(self, reference, amount_vnd, currency="VND", kind="payment.succeeded", event_id=None, merchant=None):
        """Tạo webhook giả lập (dùng cho trang /sandbox/pay và test). Trả (body bytes, headers)."""
        body = json.dumps({"id": event_id or "evt_" + secrets.token_hex(8), "type": kind, "reference": reference,
                           "amount": amount_vnd, "currency": currency, "merchant": merchant or self.merchant},
                          separators=(",", ":")).encode()
        return body, {"X-Sandbox-Signature": self.sign(body)}

    def parse_webhook(self, body, headers):
        """Kiểm chữ ký rồi trả {"event_id", "kind", "reference", "amount", "currency"}. Sai chữ ký / merchant → GatewayError."""
        signature = (headers.get("X-Sandbox-Signature") or headers.get("x-sandbox-signature") or "").strip()
        if not signature or not hmac.compare_digest(signature, self.sign(body)):
            raise GatewayError("Chữ ký webhook không hợp lệ.")
        try:
            data = json.loads(body)
        except ValueError:
            raise GatewayError("Webhook không phải JSON.") from None
        if data.get("merchant") != self.merchant:
            raise GatewayError("Webhook không thuộc cửa hàng này.")
        if data.get("type") not in ("payment.succeeded", "payment.failed", "refund.succeeded"):
            raise GatewayError("Loại sự kiện không hỗ trợ.")
        amount = data.get("amount")
        if type(amount) is not int or not str(data.get("id") or "") or not str(data.get("reference") or ""):
            raise GatewayError("Webhook thiếu trường bắt buộc.")
        return {"event_id": str(data["id"])[:80], "kind": data["type"], "reference": str(data["reference"])[:80],
                "amount": amount, "currency": str(data.get("currency") or "")[:8]}
