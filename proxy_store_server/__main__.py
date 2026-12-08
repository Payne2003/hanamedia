"""python -m proxy_store_server — chạy máy chủ bán proxy. Cấu hình qua biến môi trường (xem docs/proxy-store/SELLER-SETUP.md).

Bắt buộc: HANA_STORE_TOKEN_SECRET (≥32), HANA_STORE_ADMIN_TOKEN_SHA256, HANA_STORE_LICENSE_KEYS (kid=base64,…),
HANA_STORE_SECRET_KEY (Fernet). Sandbox: HANA_STORE_ENV=sandbox + HANA_STORE_SANDBOX_SECRET (≥16).
Cổng thanh toán thật: CHƯA CÓ adapter → nếu HANA_STORE_ENV=live máy chủ từ chối khởi động (không bán giả).
"""
import base64
import os
import sys
import threading
import time

from cryptography.fernet import Fernet

from .auth import Tokens
from .db import Database
from .gateway import MockGateway
from .http import StoreApp
from .service import StoreService


def config_from_env(env=os.environ):
    missing = [k for k in ("HANA_STORE_TOKEN_SECRET", "HANA_STORE_ADMIN_TOKEN_SHA256", "HANA_STORE_LICENSE_KEYS",
                           "HANA_STORE_SECRET_KEY") if not env.get(k)]
    if missing:
        raise SystemExit("Thiếu cấu hình: " + ", ".join(missing))
    mode = env.get("HANA_STORE_ENV", "sandbox")
    if mode != "sandbox":
        raise SystemExit("Chưa có adapter cổng thanh toán thật. Chỉ chạy được HANA_STORE_ENV=sandbox (BLOCKED: chờ chủ "
                         "cửa hàng chọn cổng + cung cấp tài liệu/khóa merchant).")
    trusted = {}
    for part in env["HANA_STORE_LICENSE_KEYS"].split(","):
        kid, _, raw = part.strip().partition("=")
        trusted[kid] = base64.b64decode(raw)
    database = Database(env.get("HANA_STORE_DB", "data/proxy_store.sqlite3"))
    gateway = MockGateway(env.get("HANA_STORE_SANDBOX_SECRET", ""), base_url=env.get("HANA_STORE_PUBLIC_URL", ""))
    service = StoreService(database, gateway, Fernet(env["HANA_STORE_SECRET_KEY"].encode()))
    raw_proxies = env.get("HANA_STORE_TRUSTED_PROXIES", "127.0.0.1,::1")
    trusted_proxies = tuple(p.strip() for p in raw_proxies.split(",") if p.strip())
    rev_file = env.get("HANA_STORE_REVOCATIONS_FILE", "").strip()
    from .auth import load_revoked_from_file
    revoked_provider = (lambda: load_revoked_from_file(rev_file, trusted)) if rev_file else None
    return StoreApp(service, Tokens(env["HANA_STORE_TOKEN_SECRET"]), trusted, env["HANA_STORE_ADMIN_TOKEN_SHA256"],
                    sandbox=True, trusted_proxies=trusted_proxies, revoked_ids=revoked_provider)


def main():
    app = config_from_env()
    host, port = os.environ.get("HANA_STORE_HOST", "127.0.0.1"), int(os.environ.get("HANA_STORE_PORT", "8790"))
    server = app.server(host, port)

    def sweeper():
        while True:
            time.sleep(60)
            try:
                app.service.expire_reservations()
            except Exception:
                pass
    threading.Thread(target=sweeper, daemon=True).start()
    print(f"Proxy Store (SANDBOX) nghe http://{host}:{port} — đặt sau reverse proxy HTTPS.", file=sys.stderr)
    server.serve_forever()


if __name__ == "__main__":
    main()
