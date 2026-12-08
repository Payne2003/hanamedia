"""Nghiệp vụ bán proxy: danh mục, giữ kho, đơn, thanh toán (webhook), bàn giao, gia hạn, hủy, hoàn tiền, quản trị.

Bất biến:
* Giá, tồn kho, trạng thái đơn, ngày hết hạn: chỉ server quyết định (giá client gửi lên chỉ để so «giá đã đổi»).
* Giữ kho nguyên tử trong BEGIN IMMEDIATE + khóa ghi; entitlements.stock_item_id UNIQUE → một IP không cấp cho hai đơn.
* Chỉ webhook đã kiểm chữ ký + đúng số tiền / tiền tệ / mã tham chiếu mới chuyển đơn sang PAID. Sự kiện trùng bị bỏ qua.
* Mật khẩu proxy mã hóa (Fernet); không có trong danh sách, báo cáo, audit; chỉ chủ entitlement lấy được.
"""
import hashlib
import json
import re
import secrets
import time
from urllib.parse import urlsplit

from .gateway import GatewayError

STATUSES = ("CREATED", "PAYMENT_PENDING", "PAID", "FULFILLING", "DELIVERED", "EXPIRED", "CANCELLED", "PAYMENT_REVIEW",
            "FULFILLMENT_FAILED", "REFUND_PENDING", "REFUNDED")
OPEN = ("CREATED", "PAYMENT_PENDING")
CONFIRMED = ("PAID", "FULFILLING", "DELIVERED", "FULFILLMENT_FAILED", "REFUND_PENDING")
PROTOCOLS = ("http", "https", "socks5")
KINDS = {"static": "IP tĩnh", "datacenter": "Datacenter", "residential": "Residential"}
MAX_QTY = 20


class StoreError(ValueError):
    code = 400


class NotFound(StoreError):
    code = 404


class Conflict(StoreError):
    code = 409

    def __init__(self, message, **extra):
        super().__init__(message)
        self.extra = extra


def _id(prefix):
    return prefix + secrets.token_hex(6).upper()


def parse_stock_line(line):
    """'host:port:user:pass', 'http://user:pass@host:port', hoặc 'http://host:port' / 'socks5://host:port'.
    Trả (endpoint, username, password)."""
    from urllib.parse import unquote
    line = str(line or "").strip()
    if not line:
        raise StoreError("Định dạng proxy không hợp lệ.")
    username = password = ""
    if "://" not in line:
        parts = line.split(":", 3)
        if len(parts) == 4:
            host, port_s, username, password = parts
            endpoint = f"http://{host}:{port_s}"
        elif len(parts) == 2:
            endpoint = f"http://{parts[0]}:{parts[1]}"
        else:
            raise StoreError("Định dạng proxy không hợp lệ.")
    else:
        try:
            parsed_in = urlsplit(line)
            port_in = parsed_in.port
        except ValueError:
            raise StoreError("Cổng proxy không hợp lệ.") from None
        if parsed_in.username is not None or parsed_in.password is not None:
            username = unquote(parsed_in.username or "")
            password = unquote(parsed_in.password or "")
            host = f"[{parsed_in.hostname}]" if parsed_in.hostname and ":" in parsed_in.hostname else (parsed_in.hostname or "")
            endpoint = f"{parsed_in.scheme}://{host}:{port_in}" if port_in else ""
        else:
            endpoint = line
    try:
        parsed = urlsplit(endpoint)
        port = parsed.port
    except ValueError:
        raise StoreError("Cổng proxy không hợp lệ.") from None
    if (parsed.scheme not in PROTOCOLS or not parsed.hostname or not port or parsed.username or parsed.path
            or parsed.query or parsed.fragment or any(c.isspace() for c in endpoint)):
        raise StoreError("Định dạng proxy không hợp lệ.")
    if any(ord(c) < 33 or ord(c) > 126 for c in username + password):
        raise StoreError("Tên đăng nhập / mật khẩu proxy chứa ký tự không hợp lệ.")
    if username and not password:
        raise StoreError("Proxy có tên đăng nhập phải có mật khẩu.")
    if username and parsed.scheme != "http":
        raise StoreError("Proxy có mật khẩu phải là HTTP (app dùng cầu nối HTTP cho Chrome).")
    return endpoint, username, password


class StoreService:
    def __init__(self, database, gateway, cipher, clock=time.time, reserve_seconds=15 * 60):
        self.database, self.gateway, self.cipher, self.clock = database, gateway, cipher, clock
        self.reserve_seconds = reserve_seconds

    # ---- tiện ích ----
    def _write(self):
        return _Write(self.database)

    def audit(self, db, actor, action, target="", detail=""):
        db.execute("INSERT INTO audit_events(at,actor,action,target,detail) VALUES(?,?,?,?,?)",
                   (self.clock(), str(actor)[:80], action, str(target)[:80], str(detail)[:400]))

    def _event(self, db, order_id, status, note=""):
        db.execute("UPDATE orders SET status=?,updated=? WHERE id=?", (status, self.clock(), order_id))
        db.execute("INSERT INTO order_events(order_id,at,status,note) VALUES(?,?,?,?)", (order_id, self.clock(), status, note[:300]))

    def _release(self, db, order_id):
        db.execute("UPDATE stock_items SET status='available',reserved_order=NULL,updated=? WHERE reserved_order=? "
                   "AND status='reserved'", (self.clock(), order_id))

    def expire_reservations(self):
        """Đơn chưa trả tiền quá hạn giữ kho → EXPIRED, nhả kho. Gọi định kỳ và trước mỗi lần đọc / đặt đơn."""
        now = self.clock()
        with self._write() as db:
            rows = db.execute(f"SELECT id FROM orders WHERE status IN ({','.join('?' * len(OPEN))}) AND reserve_until<?",
                              (*OPEN, now)).fetchall()
            for row in rows:
                self._release(db, row["id"])
                self._event(db, row["id"], "EXPIRED", "Hết thời gian giữ hàng, chưa nhận được thanh toán.")
        return len(rows)

    # ---- khách: danh mục ----
    def catalog(self):
        self.expire_reservations()
        with self.database.connect() as db:
            rows = db.execute("""SELECT p.*, (SELECT count(*) FROM stock_items s WHERE s.sku=p.sku AND s.status='available')
                                 AS stock FROM products p WHERE p.visible=1 ORDER BY p.featured DESC, p.price_vnd, p.sku""")
            return [self._product(r) for r in rows]

    @staticmethod
    def _product(r):
        return {"sku": r["sku"], "name": r["name"], "country": r["country"], "country_name": r["country_name"],
                "protocol": r["protocol"], "kind": r["kind"], "kind_name": KINDS.get(r["kind"], r["kind"]),
                "duration_days": r["duration_days"], "price_vnd": r["price_vnd"], "currency": "VND",
                "description": r["description"], "renew_policy": r["renew_policy"], "featured": bool(r["featured"]),
                "visible": bool(r["visible"]), "stock": r["stock"] if "stock" in r.keys() else None}

    def ensure_customer(self, customer_id, name=""):
        with self._write() as db:
            db.execute("INSERT INTO customers(id,name,created) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
                       (customer_id, name, self.clock()))

    # ---- khách: đơn ----
    def create_order(self, customer_id, items, idem_key, expected_total=None, renew_of=None):
        idem_key = str(idem_key or "")
        if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", idem_key):
            raise StoreError("Thiếu mã chống trùng đơn.")
        self.expire_reservations()
        with self._write() as db:
            existing = db.execute("SELECT id FROM orders WHERE customer_id=? AND idem_key=?", (customer_id, idem_key)).fetchone()
            if existing:  # gửi lại do mạng lỗi: trả đúng đơn cũ, không tạo đơn / giữ kho lần hai
                return self._order(db, existing["id"])
            if renew_of:
                ent = db.execute("SELECT * FROM entitlements WHERE id=? AND customer_id=?", (renew_of, customer_id)).fetchone()
                if not ent or ent["status"] != "active":
                    raise NotFound("Không tìm thấy proxy cần gia hạn.")
                items = [{"sku": ent["sku"], "quantity": 1}]
            if not isinstance(items, list) or not 1 <= len(items) <= 5:
                raise StoreError("Đơn cần từ 1 đến 5 sản phẩm.")
            # Gộp SKU trùng để chống vượt giới hạn MAX_QTY bằng cách lặp cùng SKU nhiều dòng
            merged_qty = {}
            for item in items:
                if not isinstance(item, dict):
                    raise StoreError("Mục đơn hàng không hợp lệ.")
                sku, qty = str(item.get("sku") or "").strip().upper(), item.get("quantity")
                if type(qty) is not int or not 1 <= qty <= MAX_QTY:
                    raise StoreError(f"Số lượng phải từ 1 đến {MAX_QTY}.")
                merged_qty[sku] = merged_qty.get(sku, 0) + qty
                if merged_qty[sku] > MAX_QTY:
                    raise StoreError(f"Tổng số lượng cho mỗi sản phẩm tối đa là {MAX_QTY}.")
            lines, total = [], 0
            for sku, qty in merged_qty.items():
                product = db.execute("SELECT * FROM products WHERE sku=?", (sku,)).fetchone()
                if not product or (not product["visible"] and not renew_of):
                    raise NotFound("Sản phẩm không còn bán.")
                lines.append((product, qty))
                total += product["price_vnd"] * qty
            if expected_total is not None and expected_total != total:
                raise Conflict("Giá đã thay đổi. Xác nhận giá mới trước khi đặt.", total_vnd=total)
            order_id = _id("PX-")
            now = self.clock()
            db.execute("""INSERT INTO orders(id,customer_id,idem_key,status,total_vnd,currency,reserve_until,renew_of,created,updated)
                          VALUES(?,?,?,?,?,?,?,?,?,?)""", (order_id, customer_id, idem_key, "CREATED", total, "VND",
                                                          now + self.reserve_seconds, renew_of, now, now))
            for product, qty in lines:
                db.execute("INSERT INTO order_items(order_id,sku,name,quantity,unit_price_vnd,duration_days) VALUES(?,?,?,?,?,?)",
                           (order_id, product["sku"], product["name"], qty, product["price_vnd"], product["duration_days"]))
                if not renew_of:
                    ids = [r["id"] for r in db.execute("SELECT id FROM stock_items WHERE sku=? AND status='available' "
                                                       "ORDER BY created LIMIT ?", (product["sku"], qty))]
                    if len(ids) < qty:
                        raise Conflict(f"«{product['name']}» chỉ còn {len(ids)} proxy.", available=len(ids))
                    for sid in ids:
                        changed = db.execute("UPDATE stock_items SET status='reserved',reserved_order=?,updated=? "
                                             "WHERE id=? AND status='available'", (order_id, now, sid)).rowcount
                        if changed != 1:
                            raise Conflict("Kho vừa thay đổi. Thử lại.")
            db.execute("INSERT INTO order_events(order_id,at,status,note) VALUES(?,?,?,?)",
                       (order_id, now, "CREATED", "Gia hạn" if renew_of else "Đã giữ hàng"))
            self.audit(db, customer_id, "order.create", order_id, f"{total} VND")
            return self._order(db, order_id)

    def _order(self, db, order_id, customer_id=None):
        order = db.execute("SELECT * FROM orders WHERE id=?" + (" AND customer_id=?" if customer_id else ""),
                           (order_id, customer_id) if customer_id else (order_id,)).fetchone()
        if not order:
            raise NotFound("Không tìm thấy đơn.")
        items = [dict(r) for r in db.execute("SELECT sku,name,quantity,unit_price_vnd,duration_days FROM order_items "
                                             "WHERE order_id=?", (order_id,))]
        events = [dict(r) for r in db.execute("SELECT at,status,note FROM order_events WHERE order_id=? ORDER BY at,rowid",
                                              (order_id,))]
        pay = db.execute("SELECT provider,reference,status,checkout_url,expires FROM payments WHERE order_id=? "
                         "ORDER BY created DESC LIMIT 1", (order_id,)).fetchone()
        return {"id": order["id"], "status": order["status"], "total_vnd": order["total_vnd"], "currency": order["currency"],
                "created": order["created"], "updated": order["updated"], "reserve_until": order["reserve_until"],
                "renew_of": order["renew_of"], "items": items, "events": events, "customer": order["customer_id"],
                "payment": dict(pay) if pay else None, "sandbox": not getattr(self.gateway, "live", False)}

    def orders(self, customer_id):
        self.expire_reservations()
        with self.database.connect() as db:
            ids = [r["id"] for r in db.execute("SELECT id FROM orders WHERE customer_id=? ORDER BY created DESC LIMIT 200",
                                               (customer_id,))]
            return [self._order(db, i) for i in ids]

    def order(self, customer_id, order_id):
        self.expire_reservations()
        with self.database.connect() as db:
            return self._order(db, order_id, customer_id)

    def payment_session(self, customer_id, order_id):
        self.expire_reservations()
        with self._write() as db:
            order = db.execute("SELECT * FROM orders WHERE id=? AND customer_id=?", (order_id, customer_id)).fetchone()
            if not order:
                raise NotFound("Không tìm thấy đơn.")
            if order["status"] not in OPEN:
                raise StoreError("Đơn này không còn chờ thanh toán.")
            pay = db.execute("SELECT * FROM payments WHERE order_id=? AND status='pending' AND expires>? ORDER BY created DESC",
                             (order_id, self.clock())).fetchone()
            if not pay:
                session = self.gateway.create_session(order_id, order["total_vnd"], order["currency"], order["reserve_until"])
                db.execute("""INSERT INTO payments(id,order_id,provider,reference,amount_vnd,currency,status,checkout_url,
                              expires,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                           (_id("PAY-"), order_id, self.gateway.name, session["reference"], order["total_vnd"], order["currency"],
                            "pending", session["checkout_url"], session["expires"], self.clock(), self.clock()))
            if order["status"] == "CREATED":
                self._event(db, order_id, "PAYMENT_PENDING", "Đang chờ thanh toán")
            return self._order(db, order_id)

    def cancel(self, customer_id, order_id):
        with self._write() as db:
            order = db.execute("SELECT * FROM orders WHERE id=? AND customer_id=?", (order_id, customer_id)).fetchone()
            if not order:
                raise NotFound("Không tìm thấy đơn.")
            if order["status"] not in OPEN:
                raise StoreError("Chỉ hủy được đơn chưa thanh toán. Đơn đã trả tiền: liên hệ hỗ trợ.")
            self._release(db, order_id)
            db.execute("UPDATE payments SET status='cancelled',updated=? WHERE order_id=? AND status='pending'",
                       (self.clock(), order_id))
            self._event(db, order_id, "CANCELLED", "Khách hủy đơn")
            self.audit(db, customer_id, "order.cancel", order_id)
            return self._order(db, order_id)

    # ---- thanh toán: webhook ----
    def webhook(self, body, headers):
        """Trả {"outcome": …}. Không đổi trạng thái khi chữ ký sai (GatewayError → 400)."""
        event = self.gateway.parse_webhook(body, headers)
        with self._write() as db:
            if db.execute("SELECT 1 FROM payment_events WHERE event_id=?", (event["event_id"],)).fetchone():
                return {"outcome": "duplicate"}
            pay = db.execute("SELECT * FROM payments WHERE reference=?", (event["reference"],)).fetchone()
            outcome = self._apply_event(db, event, pay)
            db.execute("INSERT INTO payment_events(event_id,provider,reference,kind,outcome,at) VALUES(?,?,?,?,?,?)",
                       (event["event_id"], self.gateway.name, event["reference"], event["kind"], outcome, self.clock()))
            self.audit(db, "gateway", "webhook." + event["kind"], pay["order_id"] if pay else event["reference"], outcome)
            return {"outcome": outcome}

    def _apply_event(self, db, event, pay):
        if not pay:
            return "unknown_reference"
        order = db.execute("SELECT * FROM orders WHERE id=?", (pay["order_id"],)).fetchone()
        if event["kind"] == "payment.failed":
            if pay["status"] == "pending":
                db.execute("UPDATE payments SET status='failed',updated=? WHERE id=?", (self.clock(), pay["id"]))
            return "payment_failed"
        if event["kind"] == "refund.succeeded":
            if order["status"] != "REFUND_PENDING":
                return "ignored_refund"
            db.execute("UPDATE payments SET status='refunded',updated=? WHERE id=?", (self.clock(), pay["id"]))
            db.execute("UPDATE entitlements SET status='revoked' WHERE order_id=?", (order["id"],))
            self._event(db, order["id"], "REFUNDED", "Cổng thanh toán xác nhận đã hoàn tiền")
            return "refunded"
        # payment.succeeded
        if event["amount"] != pay["amount_vnd"] or event["currency"] != pay["currency"]:
            if order["status"] in OPEN + ("EXPIRED", "CANCELLED"):
                self._event(db, order["id"], "PAYMENT_REVIEW", "Số tiền / tiền tệ không khớp đơn: cần đối soát")
            return "amount_mismatch"
        if pay["status"] == "succeeded" or order["status"] in CONFIRMED + ("REFUNDED",):
            return "already_paid"
        db.execute("UPDATE payments SET status='succeeded',updated=? WHERE id=?", (self.clock(), pay["id"]))
        if order["status"] in ("EXPIRED", "CANCELLED"):
            # trả tiền muộn: chỉ cấp nếu giữ lại được đủ kho còn trống; không thì chờ đối soát / hoàn tiền (không cấp trùng)
            if not order["renew_of"] and not self._rereserve(db, order["id"]):
                self._event(db, order["id"], "PAYMENT_REVIEW", "Đã nhận tiền sau khi đơn hết hạn và hết hàng: cần đối soát")
                return "late_payment_review"
        self._event(db, order["id"], "PAID", "Cổng thanh toán xác nhận")
        return self._fulfill(db, order["id"])

    def _rereserve(self, db, order_id):
        for item in db.execute("SELECT sku,quantity FROM order_items WHERE order_id=?", (order_id,)).fetchall():
            ids = [r["id"] for r in db.execute("SELECT id FROM stock_items WHERE sku=? AND status='available' LIMIT ?",
                                               (item["sku"], item["quantity"]))]
            if len(ids) < item["quantity"]:
                self._release(db, order_id)
                return False
            for sid in ids:
                db.execute("UPDATE stock_items SET status='reserved',reserved_order=?,updated=? WHERE id=? AND status='available'",
                           (order_id, self.clock(), sid))
        return True

    def _fulfill(self, db, order_id, allow_topup=False):
        """Bàn giao nguyên tử (SAVEPOINT): hoặc cấp đủ toàn bộ đơn, hoặc hoàn tác toàn bộ phân bổ dở và đánh dấu
        FULFILLMENT_FAILED. Idempotent: đơn đã DELIVERED hoặc đã cấp đủ entitlement không bao giờ cấp trùng."""
        order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not order:
            raise NotFound("Không tìm thấy đơn.")
        if order["status"] == "DELIVERED":
            return "delivered"
        self._event(db, order_id, "FULFILLING", "Đang bàn giao")
        now = self.clock()
        items = db.execute("SELECT * FROM order_items WHERE order_id=?", (order_id,)).fetchall()
        if order["renew_of"]:
            ent = db.execute("SELECT * FROM entitlements WHERE id=?", (order["renew_of"],)).fetchone()
            if not ent or ent["status"] != "active":
                self._event(db, order_id, "FULFILLMENT_FAILED", "Không tìm thấy proxy cần gia hạn")
                return "fulfillment_failed"
            days = items[0]["duration_days"]
            db.execute("UPDATE entitlements SET expires=? WHERE id=?", (max(now, ent["expires"]) + days * 86400, ent["id"]))
            self._event(db, order_id, "DELIVERED", f"Đã gia hạn thêm {days} ngày")
            return "delivered"
        # Đếm entitlement đã cấp cho đơn này (chống cấp trùng nếu retry sau lỗi một phần cũ)
        existing_counts = {
            r["sku"]: r["n"]
            for r in db.execute("SELECT sku, count(*) AS n FROM entitlements WHERE order_id=? GROUP BY sku", (order_id,))
        }
        db.execute("SAVEPOINT fulfill_sp")
        try:
            allocations = []
            for item in items:
                sku = item["sku"]
                need = max(0, int(item["quantity"]) - int(existing_counts.get(sku, 0)))
                if need == 0:
                    continue
                reserved = db.execute(
                    "SELECT id FROM stock_items WHERE reserved_order=? AND sku=? AND status='reserved' ORDER BY created LIMIT ?",
                    (order_id, sku, need),
                ).fetchall()
                chosen = [r["id"] for r in reserved]
                if len(chosen) < need and allow_topup:
                    deficit = need - len(chosen)
                    extra = db.execute(
                        "SELECT id FROM stock_items WHERE sku=? AND status='available' ORDER BY created LIMIT ?",
                        (sku, deficit),
                    ).fetchall()
                    for r in extra:
                        if db.execute(
                            "UPDATE stock_items SET status='reserved',reserved_order=?,updated=? WHERE id=? AND status='available'",
                            (order_id, now, r["id"]),
                        ).rowcount == 1:
                            chosen.append(r["id"])
                if len(chosen) < need:
                    db.execute("ROLLBACK TO SAVEPOINT fulfill_sp")
                    db.execute("RELEASE SAVEPOINT fulfill_sp")
                    self._event(db, order_id, "FULFILLMENT_FAILED",
                                f"Thiếu kho cho {sku} (cần {need}, có {len(chosen)}): cần nạp kho và bàn giao lại")
                    return "fulfillment_failed"
                allocations.append((item, chosen))
            for item, stock_ids in allocations:
                for sid in stock_ids:
                    changed = db.execute(
                        "UPDATE stock_items SET status='allocated',reserved_order=?,updated=? WHERE id=? AND status='reserved' AND reserved_order=?",
                        (order_id, now, sid, order_id),
                    ).rowcount
                    if changed != 1:
                        raise Conflict("Trạng thái kho thay đổi trong khi bàn giao.")
                    db.execute(
                        """INSERT INTO entitlements(id,order_id,customer_id,stock_item_id,sku,starts,expires,status,created)
                           VALUES(?,?,?,?,?,?,?,?,?)""",
                        (_id("ENT-"), order_id, order["customer_id"], sid, item["sku"],
                         now, now + item["duration_days"] * 86400, "active", now),
                    )
            db.execute("RELEASE SAVEPOINT fulfill_sp")
        except Exception:
            db.execute("ROLLBACK TO SAVEPOINT fulfill_sp")
            db.execute("RELEASE SAVEPOINT fulfill_sp")
            self._event(db, order_id, "FULFILLMENT_FAILED", "Lỗi phân bổ kho nguyên tử: đã hoàn tác, cần thử lại")
            return "fulfillment_failed"
        self._event(db, order_id, "DELIVERED", "Proxy đã bàn giao")
        return "delivered"

    # ---- khách: proxy đã mua ----
    def entitlements(self, customer_id):
        with self.database.connect() as db:
            rows = db.execute("""SELECT e.*, p.name, p.country, p.country_name, p.protocol, s.endpoint FROM entitlements e
                                 JOIN stock_items s ON s.id=e.stock_item_id LEFT JOIN products p ON p.sku=e.sku
                                 WHERE e.customer_id=? ORDER BY e.created DESC""", (customer_id,)).fetchall()
            now = self.clock()
            return [{"id": r["id"], "order_id": r["order_id"], "sku": r["sku"], "name": r["name"], "country": r["country"],
                     "country_name": r["country_name"], "protocol": r["protocol"], "endpoint": r["endpoint"],
                     "starts": r["starts"], "expires": r["expires"],
                     "status": "expired" if r["status"] == "active" and r["expires"] < now else r["status"]} for r in rows]

    def credentials(self, customer_id, entitlement_id):
        """Thông tin đăng nhập proxy — CHỈ chủ entitlement, khi còn hiệu lực."""
        with self.database.connect() as db:
            row = db.execute("""SELECT e.*, s.endpoint, s.secret_enc FROM entitlements e JOIN stock_items s ON s.id=e.stock_item_id
                                WHERE e.id=? AND e.customer_id=?""", (entitlement_id, customer_id)).fetchone()
        if not row:
            raise NotFound("Không tìm thấy proxy.")
        if row["status"] != "active" or row["expires"] < self.clock():
            raise StoreError("Proxy đã hết hạn hoặc bị thu hồi.")
        secret = json.loads(self.cipher.decrypt(row["secret_enc"].encode())) if row["secret_enc"] else {}
        return {"endpoint": row["endpoint"], "username": secret.get("username", ""), "password": secret.get("password", ""),
                "expires": row["expires"]}

    # ---- quản trị ----
    def save_product(self, actor, data):
        data = data if isinstance(data, dict) else {}
        sku = str(data.get("sku") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9-]{3,32}", sku):
            raise StoreError("SKU chỉ gồm chữ hoa, số, dấu gạch (3–32 ký tự).")
        country = str(data.get("country") or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise StoreError("Mã quốc gia 2 chữ cái (ISO 3166-1), vd VN, SG, JP.")
        protocol, kind = data.get("protocol"), data.get("kind")
        if protocol not in PROTOCOLS or kind not in KINDS:
            raise StoreError("Giao thức / loại proxy không hợp lệ.")
        price, days = data.get("price_vnd"), data.get("duration_days")
        if type(price) is not int or not 0 < price <= 100_000_000 or type(days) is not int or not 1 <= days <= 3650:
            raise StoreError("Giá (VND, số nguyên) hoặc thời hạn không hợp lệ.")
        name = re.sub(r"\s+", " ", str(data.get("name") or "")).strip()[:80]
        country_name = re.sub(r"\s+", " ", str(data.get("country_name") or "")).strip()[:40]
        if not name or not country_name:
            raise StoreError("Nhập tên sản phẩm và tên khu vực.")
        now = self.clock()
        with self._write() as db:
            db.execute("""INSERT INTO products(sku,name,country,country_name,protocol,kind,duration_days,price_vnd,description,
                          renew_policy,visible,featured,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(sku) DO UPDATE SET name=excluded.name,country=excluded.country,
                          country_name=excluded.country_name,protocol=excluded.protocol,kind=excluded.kind,
                          duration_days=excluded.duration_days,price_vnd=excluded.price_vnd,description=excluded.description,
                          renew_policy=excluded.renew_policy,visible=excluded.visible,featured=excluded.featured,updated=excluded.updated""",
                       (sku, name, country, country_name, protocol, kind, days, price,
                        str(data.get("description") or "")[:500], str(data.get("renew_policy") or "")[:300],
                        int(data.get("visible", True) is not False), int(bool(data.get("featured"))), now, now))
            self.audit(db, actor, "product.save", sku, f"{price} VND / {days} ngày")
        return sku

    def import_stock(self, actor, sku, text):
        lines = [l for l in str(text or "").splitlines() if l.strip() and not l.strip().startswith("#")]
        if not 1 <= len(lines) <= 5000:
            raise StoreError("Nhập từ 1 đến 5000 dòng proxy.")
        added, duplicates, errors = 0, 0, []
        with self._write() as db:
            product = db.execute("SELECT * FROM products WHERE sku=?", (sku,)).fetchone()
            if not product:
                raise NotFound("Không có sản phẩm này.")
            for n, line in enumerate(lines, 1):
                try:
                    endpoint, username, password = parse_stock_line(line)
                except StoreError as error:
                    errors.append(f"Dòng {n}: {error}")
                    continue
                if urlsplit(endpoint).scheme != product["protocol"]:
                    errors.append(f"Dòng {n}: giao thức khác sản phẩm ({product['protocol']}).")
                    continue
                fingerprint = hashlib.sha256(f"{endpoint}|{username}".encode()).hexdigest()
                secret = self.cipher.encrypt(json.dumps({"username": username, "password": password}).encode()).decode() \
                    if username else ""
                cur = db.execute("""INSERT OR IGNORE INTO stock_items(id,sku,endpoint,secret_enc,fingerprint,status,created,updated)
                                    VALUES(?,?,?,?,?,'available',?,?)""",
                                 (_id("STK-"), sku, endpoint, secret, fingerprint, self.clock(), self.clock()))
                added += cur.rowcount
                duplicates += 1 - cur.rowcount
            self.audit(db, actor, "stock.import", sku, f"thêm {added}, trùng {duplicates}, lỗi {len(errors)}")
        return {"added": added, "duplicates": duplicates, "errors": errors[:50]}

    def stock(self, sku=None):
        with self.database.connect() as db:
            rows = db.execute("SELECT id,sku,endpoint,status,reserved_order,created,secret_enc!='' AS auth FROM stock_items"
                              + (" WHERE sku=?" if sku else "") + " ORDER BY created DESC LIMIT 1000", (sku,) if sku else ())
            return [dict(r) for r in rows]  # không có tên đăng nhập / mật khẩu

    def set_stock_status(self, actor, stock_id, status):
        if status not in ("available", "disabled"):
            raise StoreError("Chỉ khóa / mở khóa được proxy chưa bán.")
        with self._write() as db:
            row = db.execute("SELECT status FROM stock_items WHERE id=?", (stock_id,)).fetchone()
            if not row:
                raise NotFound("Không tìm thấy proxy trong kho.")
            if row["status"] not in ("available", "disabled"):
                raise StoreError("Proxy đang giữ / đã bán: không đổi được.")
            db.execute("UPDATE stock_items SET status=?,updated=? WHERE id=?", (status, self.clock(), stock_id))
            self.audit(db, actor, "stock." + status, stock_id)

    def admin_orders(self, status=None, query=""):
        self.expire_reservations()
        with self.database.connect() as db:
            sql, args = "SELECT id FROM orders WHERE 1=1", []
            if status in STATUSES:
                sql += " AND status=?"
                args.append(status)
            if query:
                sql += " AND id LIKE ?"
                args.append("%" + re.sub(r"[%_]", "", str(query))[:40] + "%")
            ids = [r["id"] for r in db.execute(sql + " ORDER BY created DESC LIMIT 300", args)]
            return [self._order(db, i) for i in ids]

    def report(self):
        self.expire_reservations()
        with self.database.connect() as db:
            marks = ",".join("?" * len(CONFIRMED))
            revenue = db.execute(f"SELECT COALESCE(SUM(total_vnd),0) FROM orders WHERE status IN ({marks})", CONFIRMED).fetchone()[0]
            counts = {r[0]: r[1] for r in db.execute("SELECT status,count(*) FROM orders GROUP BY status")}
            stock = {r[0]: r[1] for r in db.execute("SELECT status,count(*) FROM stock_items GROUP BY status")}
            regions = [dict(r) for r in db.execute("""SELECT p.country, p.country_name, count(s.id) AS available
                       FROM products p LEFT JOIN stock_items s ON s.sku=p.sku AND s.status='available'
                       GROUP BY p.country, p.country_name ORDER BY available DESC""")]
            products = [self._product(r) for r in db.execute(
                "SELECT p.*, (SELECT count(*) FROM stock_items s WHERE s.sku=p.sku AND s.status='available') AS stock "
                "FROM products p ORDER BY p.sku")]
        return {"revenue_vnd": revenue, "orders": sum(counts.values()), "by_status": counts, "stock": stock,
                "pending": sum(counts.get(s, 0) for s in ("PAYMENT_REVIEW", "FULFILLMENT_FAILED", "REFUND_PENDING")),
                "regions": regions, "products": products, "sandbox": not getattr(self.gateway, "live", False)}

    def retry_fulfillment(self, actor, order_id):
        with self._write() as db:
            order = db.execute("SELECT status FROM orders WHERE id=?", (order_id,)).fetchone()
            if not order:
                raise NotFound("Không tìm thấy đơn.")
            if order["status"] != "FULFILLMENT_FAILED":
                raise StoreError("Chỉ bàn giao lại đơn bàn giao lỗi.")
            self.audit(db, actor, "order.retry", order_id)
            return {"outcome": self._fulfill(db, order_id, allow_topup=True)}

    def request_refund(self, actor, order_id, reason):
        """Ghi nhận yêu cầu hoàn tiền (REFUND_PENDING). Đơn chỉ thành REFUNDED khi cổng xác nhận qua webhook."""
        reason = str(reason or "").strip()[:200]
        if not reason:
            raise StoreError("Nhập lý do hoàn tiền.")
        with self._write() as db:
            order = db.execute("SELECT status FROM orders WHERE id=?", (order_id,)).fetchone()
            if not order:
                raise NotFound("Không tìm thấy đơn.")
            if order["status"] not in ("PAID", "DELIVERED", "PAYMENT_REVIEW", "FULFILLMENT_FAILED"):
                raise StoreError("Đơn này không ở trạng thái hoàn tiền được.")
            self._event(db, order_id, "REFUND_PENDING", reason)
            self.audit(db, actor, "order.refund_request", order_id, reason)

    def audit_log(self, limit=200):
        with self.database.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM audit_events ORDER BY id DESC LIMIT ?", (int(limit),))]


class _Write:
    """Một giao dịch ghi: khóa luồng + BEGIN IMMEDIATE (chống bán trùng khi nhiều khách mua cùng lúc)."""
    def __init__(self, database):
        self.database = database

    def __enter__(self):
        self.database.write_lock.acquire()
        self.ctx = self.database.connect()
        self.db = self.ctx.__enter__()
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, kind, value, tb):
        try:
            self.ctx.__exit__(kind, value, tb)
        finally:
            self.database.write_lock.release()


__all__ = ["StoreService", "StoreError", "NotFound", "Conflict", "GatewayError", "STATUSES", "KINDS"]
