"""Chatbot hỗ trợ khách hàng trong Reelix (HanaMedia Desktop PySide6).

Thứ tự trả lời (FAQ ưu tiên → Quota Manager → AI Gateway / biến môi trường → Zalo):
1. FAQ & Knowledge Base có sẵn trong app: khớp câu hỏi thường gặp thì trả lời ngay, không tốn lượt, không gọi API.
2. Quota Manager: mỗi máy được DAILY_LIMIT câu hỏi AI mỗi ngày; chưa có bản quyền, hết lượt, hoặc chưa cấu hình
   AI hỗ trợ → chuyển khách sang Zalo hỗ trợ.
3. Còn lượt → gọi HTTPS Gateway (`HANAMEDIA_SUPPORT_GATEWAY_URL`) hoặc biến môi trường (`HANAMEDIA_SUPPORT_KEY`).
   Bản cài đặt KHÔNG nhúng API key bí mật trong binary (HIGH-15).
"""
import base64
import hashlib
import os
import re
import threading
import time
import unicodedata

ZALO = "0983105651"
ZALO_LINK = f"https://zalo.me/{ZALO}"
DAILY_LIMIT = 20
MODELS = ("gemini-flash-lite-latest", "gemini-flash-latest")  # Flash-Lite trả lời nhanh nhất, hạn mức miễn phí cao: thử trước
TIMEOUT = 20  # giây chờ mỗi model; quá thì thử model khác / chuyển Zalo, không để khách chờ lâu
GREETING = re.compile(r"^(xin chao|chao|hello|hi|hey|alo|a lo|helo|chao ban|chao shop|cam on|thanks|thank you|ok|oke)\b[\s!.?]*\w{0,12}[\s!.?]*$")
MAX_MESSAGE = 1000
SALT = b"hanamedia-support-v1"

ZALO_TEXT = (f"Bạn liên hệ Zalo hỗ trợ {ZALO} để được nhân viên hướng dẫn trực tiếp nhé.")

# (cụm từ khóa không dấu, câu trả lời). Khớp nhiều cụm nhất thì dùng câu đó.
FAQ = (
    (("cap nhat", "update", "phien ban moi", "ban moi"),
     "Khi có bản mới, app hiện thanh “⟳ Cập nhật ngay”; hoặc vào Cài đặt → Kiểm tra cập nhật. App xác minh SHA-256 trước "
     "khi cài; cập nhật xong tự mở lại. Bản cài mới nhất (Windows .exe, Mac .dmg) cũng có ở trang Releases của tool."),
    (("lay api key", "api key gemini", "khoa gemini", "google ai studio", "veo 3"),
     "Vào Cài đặt → thẻ Veo 3 & Google Flow → chọn phương thức “API key Google” → dán API key Google AI Studio → bấm "
     "“Lưu thiết lập”. Khóa được mã hóa cục bộ trong KeyVault trên máy."),
    (("429", "qua nhieu yeu cau", "gioi han toc do", "rate limit"),
     "Lỗi 429 là gửi nhanh hơn giới hạn/phút của API key. Giảm Số yêu cầu tối đa mỗi phút hoặc đợi vài phút rồi thử lại; "
     "tool sẽ tự giãn cách giữa các lần gửi."),
    (("exceeded your current quota", "het han muc", "quota"),
     "Hết hạn mức ngày của khóa API miễn phí. Đợi đặt lại hạn mức (khoảng 14–15 giờ chiều giờ Việt Nam), đổi model, hoặc "
     "bật thanh toán cho API key ở Google AI Studio."),
    (("them tai khoan muse", "tai khoan muse", "otp", "dang nhap muse"),
     "Vào mục Tài khoản Muse trên thanh bên trái → bấm Thêm tài khoản → dán email (mỗi dòng một email), đặt ngân sách credit "
     "→ bấm Đăng nhập. Tool tự lấy OTP từ hộp thư; nếu lỗi thì nhập mã trực tiếp trên cửa sổ Muse."),
    (("proxy", "proxy store", "them proxy"),
     "Vào Cài đặt → Tài khoản Muse & Proxy (hoặc mở trang Proxy Store) → nhập định dạng IP:cổng:user:mật-khẩu hoặc "
     "http://host:cổng → Lưu proxy rồi đóng và mở lại app để áp dụng."),
    (("skill", "skill center", "claude code", "codex", "agent"),
     "Vào AI Skill Center hoặc Không gian Agent ở thanh bên trái để kiểm tra Claude Code / Codex, quản lý bản nháp kỹ năng "
     "(Draft → Testing → Approved → Published), sườn kịch bản và duyệt kịch bản trước khi đưa vào Studio."),
    (("thu muc", "luu video", "video o dau", "khong thay video", "lay video"),
     "Video tải về thư mục lưu chọn ở thanh trên cùng của Studio (hoặc Cài đặt → Thư mục & hiệu năng). Video đã tạo mà "
     "không thấy: mở tác vụ trong hàng đợi, bấm “⇩ Lấy video”."),
    (("so luong chay", "bao nhieu luong", "luong chay", "chay nhieu tai khoan", "chay cung luc"),
     "Số luồng = số tài khoản Muse chạy cùng lúc; mỗi luồng là 1 Chrome, cần khoảng 1,5 GB RAM. Tool tự tính mức tối đa "
     "theo RAM và CPU (8 GB → 2 luồng; 16 GB/8 nhân → 4 luồng)."),
    (("ban quyen", "license", "key ban quyen", "ma may", "gia han"),
     "Vào trang Bản quyền trên thanh bên trái: bấm “Sao chép mã máy” để gửi khi mua/gia hạn, dán mã kích hoạt HANA-XXXX-… "
     "hoặc key HANA1.… rồi bấm Kích hoạt. Sau khi gia hạn, bấm “Kiểm tra & cập nhật key”. Cần mua hoặc gia hạn: " + ZALO_TEXT),
)

KNOWLEDGE = """Bạn là trợ lý hỗ trợ khách hàng của phần mềm Reelix (Windows/Mac, ứng dụng Desktop PySide6). Trả lời bằng tiếng Việt, \
ngắn gọn, từng bước, dùng đúng tên nút trong app. Chỉ trả lời về Reelix. Không bịa tính năng. Không hỏi hay nhận mật khẩu, \
mã OTP, API key của khách. Nếu không chắc hoặc cần xử lý tài khoản/bản quyền/thanh toán, nói khách liên hệ Zalo {zalo}.

KIẾN THỨC VỀ Reelix (tên kỹ thuật / tên cũ: HANA MEDIA, khách có thể vẫn gọi tên cũ):
- Kiến trúc hiện tại: Ứng dụng Desktop PySide6 (`hanaqt/`) kết nối backend nội bộ loopback `127.0.0.1` (`app.py`), không còn dùng Web UI trình duyệt.
- Thanh điều hướng bên trái gồm 3 nhóm:
  1. SẢN XUẤT: Studio Video Queue (Muse & Veo 3), Không gian Agent (Claude Code / Codex workflow), Reference Studio (tạo & duyệt ảnh nhân vật/cảnh), Thoại phim (Narration), AI Voice (F5-TTS cục bộ).
  2. TÀI NGUYÊN: Thư viện Video & Ảnh (Media Library có bảo vệ tham chiếu), Tài khoản Muse (email + OTP, kiểm tra sức khỏe phiên), Proxy Store (quản lý proxy cục bộ & cửa hàng proxy), AI Skill Center (quản lý kỹ năng, bản nháp, duyệt kịch bản, đồng bộ).
  3. QUẢN TRỊ: Bản quyền (kích hoạt key, mã ngắn, kiểm tra cập nhật key, quản trị Super Admin), Cài đặt (Veo 3 & Google Flow, Proxy Muse, Thư mục & GPU, Agent kiểm duyệt video, Giao diện sáng/tối, Nhật ký lỗi, Cập nhật).
- Studio Video Queue: dán prompt hoặc nhập .txt; hỗ trợ ảnh nhân vật cố định và tối đa 10 ảnh tham chiếu/prompt; chọn tỉ lệ khung, thời lượng, độ phân giải, xoay vòng nick, tự ghép video; nhấn vào cảnh mở Prompt Studio để sửa chi tiết.
- Proxy cho Muse: định dạng chuẩn `IP:cổng:user:mật-khẩu` (mật khẩu lưu mã hóa trong KeyVault) hoặc `http://host:cổng`; đổi proxy cần đóng và mở lại app.
- Cập nhật: thanh “⟳ Cập nhật ngay” hoặc Cài đặt → Kiểm tra cập nhật; bộ cài bắt buộc khớp mã kiểm tra SHA-256 trước khi chạy.
- Gửi hỗ trợ khi gặp lỗi: Cài đặt → Sao chép nhật ký lỗi rồi gửi Zalo {zalo}."""


def plain(text):
    """Chữ thường, bỏ dấu tiếng Việt, gộp khoảng trắng."""
    text = unicodedata.normalize("NFD", str(text or "").lower().replace("đ", "d"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text).strip()


def faq_answer(message):
    words = plain(message)
    best, score = None, 0
    for phrases, answer in FAQ:
        hits = sum(1 for phrase in phrases if phrase in words)
        if hits > score:
            best, score = answer, hits
    return best


def unmask(blob):
    """Deprecated (HIGH-15): giữ tương thích kiểm thử cũ; KHÔNG dùng để nhúng khóa vào binary."""
    data = base64.b64decode(blob)
    pad = hashlib.sha256(SALT).digest()
    return bytes(b ^ pad[i % len(pad)] for i, b in enumerate(data)).decode()


def mask(key):
    """Deprecated (HIGH-15): giữ tương thích kiểm thử cũ; KHÔNG dùng để nhúng khóa vào binary."""
    pad = hashlib.sha256(SALT).digest()
    return base64.b64encode(bytes(b ^ pad[i % len(pad)] for i, b in enumerate(key.encode()))).decode()


def built_key():
    """Chỉ đọc khóa cục bộ từ biến môi trường HANAMEDIA_SUPPORT_KEY (máy chủ / phát triển).
    KHÔNG đọc khóa nhúng trong binary phát hành (HIGH-15)."""
    return os.environ.get("HANAMEDIA_SUPPORT_KEY", "").strip()


def gateway_url():
    """Địa chỉ HTTPS của Support Gateway phía máy chủ (nếu triển khai) để không lộ API key ra client."""
    url = os.environ.get("HANAMEDIA_SUPPORT_GATEWAY_URL", "").strip().rstrip("/")
    return url if url.startswith("https://") else ""


class SupportChat:
    def __init__(self, store, key_source=built_key, allowed=lambda: True, gateway_source=gateway_url):
        self.store, self.key_source, self.allowed = store, key_source, allowed
        self.gateway_source = gateway_source
        self.lock = threading.Lock()
        self.last_error = ""

    def today(self):
        return time.strftime("%Y-%m-%d")

    def used(self):
        usage = self.store.setting("support_chat_usage") or {}
        return int(usage.get("count", 0)) if usage.get("day") == self.today() else 0

    def status(self):
        ai = bool(self.gateway_source() or self.key_source())
        return {"ai": ai, "limit": DAILY_LIMIT, "remaining": max(0, DAILY_LIMIT - self.used()) if ai else 0,
                "zalo": ZALO, "zalo_link": ZALO_LINK}

    def zalo(self, text):
        return {"answer": text, "source": "zalo", "zalo": ZALO, "zalo_link": ZALO_LINK, **self.status()}

    def ask(self, message, history=()):
        message = re.sub(r"\s+", " ", str(message or "")).strip()
        if not message:
            raise ValueError("Nhập câu hỏi trước.")
        if len(message) > MAX_MESSAGE:
            raise ValueError(f"Câu hỏi tối đa {MAX_MESSAGE} ký tự.")
        if GREETING.match(plain(message)):  # chào / cảm ơn: trả lời ngay, không gọi AI
            text = ("Không có gì ạ! Bạn cần hỏi thêm gì về Reelix cứ nhắn nhé." if plain(message).startswith(("cam on", "thank"))
                    else "Chào bạn! Bạn đang cần giúp phần nào: tài khoản Muse, Proxy Store, Reference Studio, Skill Center hay tạo video "
                         "hàng loạt? Cứ mô tả vấn đề, mình hướng dẫn ngay.")
            return {"answer": text, "source": "faq", **self.status()}
        answer = faq_answer(message)
        if answer:  # FAQ trả lời miễn phí, không tính lượt
            return {"answer": answer, "source": "faq", **self.status()}
        gw = self.gateway_source()
        key = self.key_source()
        if not gw and not key:
            return self.zalo("Trợ lý AI chưa được bật trên bản cài này. " + ZALO_TEXT)
        if not self.allowed():
            return self.zalo("Trợ lý AI dành cho tài khoản có bản quyền còn hạn. " + ZALO_TEXT)
        with self.lock:
            if self.used() >= DAILY_LIMIT:
                return self.zalo(f"Bạn đã dùng hết {DAILY_LIMIT} lượt hỏi trợ lý AI hôm nay. " + ZALO_TEXT)
            text = self.generate_via_gateway(gw, message, history) if gw else self.generate(key, message, history)
            if text is None:
                import logging
                logging.getLogger("hanamedia.support").warning("Chatbot hỗ trợ: AI lỗi — %s", self.last_error)
                code = re.search(r"HTTP (\d+)", self.last_error or "")
                reason = {"400": "yêu cầu không hợp lệ", "401": "API key không hợp lệ", "403": "API key không có quyền",
                          "404": "không tìm thấy model", "429": "hết lượt chung", "500": "máy chủ lỗi",
                          "503": "máy chủ quá tải"}.get(code.group(1) if code else "", "không kết nối được")
                return self.zalo(f"Trợ lý AI tạm thời không trả lời được ({reason}"
                                 + (f", mã {code.group(1)}" if code else "") + "). " + ZALO_TEXT)
            self.store.save_setting("support_chat_usage", {"day": self.today(), "count": self.used() + 1})
        return {"answer": text, "source": "ai", **self.status()}

    def generate_via_gateway(self, url, message, history):
        """Gọi Support Gateway phía server qua HTTPS (API key giữ hoàn toàn trên server)."""
        import json
        import urllib.error
        import urllib.request
        from .net import urlopen
        self.last_error = ""
        clean_history = [
            {"role": t["role"], "text": t["text"][:2000]}
            for t in list(history or [])[-6:]
            if isinstance(t, dict) and t.get("role") in ("user", "model") and isinstance(t.get("text"), str)
        ]
        headers = {"Content-Type": "application/json", "User-Agent": "HanaMedia-Support"}
        lic = self.store.setting("license_token") or ""
        if lic:
            headers["X-Hana-License"] = str(lic)[:4000]
        body = json.dumps({"message": message, "history": clean_history}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url + "/v1/support/chat", data=body, headers=headers, method="POST")
        try:
            with urlopen(req, timeout=TIMEOUT) as resp:
                data = json.loads(resp.read(200_000).decode("utf-8", "replace"))
            text = str((data or {}).get("answer") or "").strip()
            return text[:4000] if text else None
        except urllib.error.HTTPError as error:
            self.last_error = f"HTTP {error.code}"
            return None
        except Exception as error:
            self.last_error = type(error).__name__
            return None

    def generate(self, key, message, history):
        """Gọi Gemini; lỗi/hết hạn mức thì trả None (giao diện chuyển khách sang Zalo, không tính lượt).
        self.last_error giữ mã lỗi ngắn để hiện cho khách và ghi nhật ký (không bao giờ chứa khóa)."""
        from . import gemini_api
        self.last_error = ""
        contents = []
        for turn in list(history or [])[-6:]:
            if isinstance(turn, dict) and turn.get("role") in ("user", "model") and isinstance(turn.get("text"), str):
                contents.append({"role": turn["role"], "parts": [{"text": turn["text"][:2000]}]})
        contents.append({"role": "user", "parts": [{"text": message}]})
        base = {"system_instruction": {"parts": [{"text": KNOWLEDGE.format(zalo=ZALO)}]}, "contents": contents}
        quick = {"maxOutputTokens": 800, "temperature": 0.3, "thinkingConfig": {"thinkingBudget": 0}}  # không "suy nghĩ": nhanh
        normal = {"maxOutputTokens": 800, "temperature": 0.3}
        bearer = False  # khóa dạng mới không nhận qua x-goog-api-key: thử gửi dạng Bearer một lần
        for model in MODELS:
            config, result = quick, None
            for _ in range(4):
                url = f"{gemini_api.BASE}/v1beta/models/{model}:generateContent"
                try:
                    if bearer:
                        result = gemini_api.http("POST", url, "", payload=dict(base, generationConfig=config), timeout=TIMEOUT,
                                                 headers={"Authorization": "Bearer " + key})
                    else:
                        result = gemini_api.http("POST", url, key, payload=dict(base, generationConfig=config), timeout=TIMEOUT)
                    break
                except gemini_api.HTTPFailure as error:
                    self.last_error = f"HTTP {error.code}: {error.detail[:160]}"
                    if error.code == 400 and config is quick:
                        config = normal  # model không nhận tắt suy nghĩ: hỏi lại cấu hình thường
                        continue
                    if error.code in (401, 403) and not bearer:
                        bearer = True
                        continue
                    break  # 429 / 404 / 5xx…: thử model dự phòng
                except Exception as error:
                    self.last_error = type(error).__name__ + (": " + str(error)[:120] if str(error) else "")
                    break  # quá thời gian / mạng: thử model kế tiếp
            if result is None:
                continue
            parts = ((result.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            if text:
                return text[:4000]
            self.last_error = "Gemini không trả nội dung"
        return None
