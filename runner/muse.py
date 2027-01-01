"""Muse UI adapter. Selectors observed on muse.ai, 2026-11-02.

No private endpoints, shared Chrome profile, OTP logs or stealth flags.
Each driver is created/used/closed by exactly one worker thread.
"""
import re
import struct
import sys
import time
from pathlib import Path
from urllib.parse import urlparse
# Phím tắt dán / chọn tất cả: Cmd trên macOS, Ctrl trên Windows (giá trị phím của Selenium).
MOD_KEY = "\ue03d" if sys.platform == "darwin" else "\ue009"


def validate_proxy(value):
    """Accept a Chrome proxy endpoint without embedding credentials in browser arguments."""
    if not isinstance(value, str):
        raise ValueError("Địa chỉ proxy không hợp lệ.")
    value = value.strip()
    if not value:
        return ""
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError:
        raise ValueError("Địa chỉ hoặc cổng proxy không hợp lệ.") from None
    if (parsed.scheme not in ("http", "https", "socks5") or not parsed.hostname or not port
            or parsed.username is not None or parsed.password is not None or parsed.path
            or parsed.params or parsed.query or parsed.fragment
            or any(char.isspace() or ord(char) < 32 for char in value)):
        raise ValueError("Dùng proxy không có mật khẩu dạng http://host:port, https://host:port hoặc socks5://host:port.")
    return value


class MuseFailure(Exception):
    def __init__(self, message, state="ready", pending=False, region=False, unsent=False, kind="", until=0.0):
        super().__init__(message)
        self.state = state
        self.kind = kind  # "quota": tài khoản hết hạn mức · "server": Muse lỗi, không tạo video · "refusal": Muse từ chối nội dung
        self.until = until  # hết hạn mức tới lúc này (giờ máy, giây) — 0 nếu Muse không nói ngày đặt lại
        self.unsent = unsent  # prompt CHƯA gửi: bộ chạy tự đưa lại hàng đợi
        self.region = region  # Muse chặn tính năng tạo video ở khu vực của tài khoản
        self.pending = pending  # đã gửi, Muse có thể vẫn đang tạo: lấy video sau bằng "Lấy video", không gửi lại


# Tiêu đề thư OTP của Meta (tiếng Anh, tiếng Việt, hoặc bản Google Dịch); không bắt số 6 chữ số tùy ý.
OTP_SUBJECT = r"(?:Use (?:the )?code|Dùng mã|Sử dụng mã|Login code|Mã đăng nhập(?: của bạn)?(?: là)?)\s*:?\s*(\d{6})\b"
OTP_STAMP = r"(\d{4}-\d{2}-\d{2}[\sT]+\d{1,2}:\d{2}(?::\d{2})?)"


def otp_codes(text):
    return set(re.findall(OTP_SUBJECT, text, re.I))


def otp_messages(text):
    """Các thư OTP trong hộp thư, mỗi thư là (thời gian, mã). Meta có thể gửi lại CÙNG một mã trong thư mới,
    nên nhận biết thư mới theo thời gian chứ không theo mã. Hộp thư không hiện giờ thì đánh số thư từ cũ đến mới."""
    stamped = {(re.sub(r"[\sT]+", " ", stamp), code)
               for stamp, code in re.findall(OTP_STAMP + r"\D{0,200}?" + OTP_SUBJECT, text, re.I)}
    if stamped:
        return stamped
    codes = re.findall(OTP_SUBJECT, text, re.I)  # thư mới nằm trên cùng
    return {(f"#{index:04d}", code) for index, code in enumerate(reversed(codes))}


def stamp_time(stamp):
    from datetime import datetime
    try:
        return datetime.fromisoformat(stamp.replace(" ", "T"))
    except ValueError:
        return None


def recent_messages(messages, since, before=2, after=10):
    """Thư có giờ nhận sau thời điểm bấm Tiếp tục (dùng khi không đọc được hộp thư trước đó).
    Hộp thư có thể hiện giờ máy hoặc giờ UTC nên chấp nhận cả hai; chỉ lấy thư từ `before` phút trước đến `after` phút sau."""
    from datetime import datetime, timedelta, timezone
    utc_offset = datetime.now(timezone.utc).replace(tzinfo=None) - datetime.now()
    found = set()
    for stamp, code in messages:
        moment = stamp_time(stamp)
        if moment is None:
            continue
        for clock in (since, since + utc_offset):
            if clock - timedelta(minutes=before) <= moment <= clock + timedelta(minutes=after):
                found.add((stamp, code))
    return found


def mask_codes(text):
    return re.sub(r"\b\d{6}\b", "******", text)


def newest_otp(messages):
    return max(messages)[1] if messages else None


# Ô nhập mã OTP: 6 ô một chữ số (giao diện 2026) hoặc một ô 6 chữ số (bản cũ).
JS_OTP_BOXES = r"""
const visible = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !e.disabled &&
  getComputedStyle(e).visibility !== 'hidden'; };
const skip = ['checkbox', 'radio', 'hidden', 'email', 'password', 'submit', 'button', 'search'];
const all = [...document.querySelectorAll('input')].filter(e => !skip.includes((e.type || '').toLowerCase()));
const isOtp = e => e.maxLength === 1 || e.maxLength === 6 || /one-time-code/i.test(e.autocomplete || '') ||
  /numeric/i.test(e.inputMode || '') || /mã|code|chữ số|digit|otp/i.test((e.getAttribute('aria-label') || '') + ' ' +
  (e.name || '') + ' ' + (e.id || '') + ' ' + (e.placeholder || ''));
let boxes = all.filter(e => visible(e) && isOtp(e));
// Trang "Nhập mã để đăng nhập" nhưng ô không có dấu hiệu trên: lấy mọi ô chữ đang hiện (trừ ô email).
const page = ((document.body && document.body.innerText) || '').slice(0, 3000);
if (!boxes.length && /nhập mã|enter (the )?code|mã bảo mật|security code|gửi lại mã|resend code/i.test(page))
  boxes = all.filter(e => visible(e) && !/email|di động/i.test(e.getAttribute('aria-label') || ''));
// Ô thật bị ẩn (opacity 0) phía sau 6 ô vẽ bằng div.
if (!boxes.length) boxes = all.filter(e => (/one-time-code/i.test(e.autocomplete || '') || e.maxLength === 6) && !e.disabled);
return boxes;
"""

JS_OTP_PAGE = r"""
const page = ((document.body && document.body.innerText) || '').slice(0, 3000);
return /nhập mã để đăng nhập|nhập mã|enter (the )?code|mã bảo mật|gửi lại mã|resend code/i.test(page);
"""

# Mô tả các ô nhập (không có giá trị) cho file chẩn đoán.
JS_DESCRIBE_INPUTS = r"""
return [...document.querySelectorAll('input')].map(e => { const r = e.getBoundingClientRect();
  return `type=${e.type} maxlength=${e.maxLength} inputmode=${e.inputMode} autocomplete=${e.autocomplete} ` +
    `aria-label=${e.getAttribute('aria-label')} name=${e.name} id=${e.id} size=${Math.round(r.width)}x${Math.round(r.height)} ` +
    `opacity=${getComputedStyle(e).opacity} filled=${e.value ? e.value.length : 0}`; }).join('\n');
"""

JS_OPEN_INBOX = r"""
const email = arguments[0];
const box = [...document.querySelectorAll('input')].find(e => e.type !== 'hidden' && e.getBoundingClientRect().width > 0);
if (box && box.value.toLowerCase() !== email.toLowerCase()) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  setter.call(box, email); box.dispatchEvent(new Event('input', {bubbles: true})); box.dispatchEvent(new Event('change', {bubbles: true}));
}
const button = [...document.querySelectorAll('button, a, [role="button"]')].find(b => /open inbox|mở hộp thư|xem hộp thư/i.test(b.innerText || ''));
if (button) { button.click(); return true; }
return false;
"""

JS_REFRESH_INBOX = r"""
const button = [...document.querySelectorAll('button, a, [role="button"]')].find(b => /^\W*(refresh|làm mới|tải lại)/i.test((b.innerText || '').trim()));
if (button) { button.click(); return true; }
return false;
"""


INDEPENDENT = ("Đây là yêu cầu độc lập: chỉ làm đúng nội dung tin nhắn này, không dùng nhân vật, bối cảnh hay nội dung "
               "của các tin nhắn trước, không đề xuất cảnh tiếp theo. Khi trả video, ghi lại dòng mã tác vụ bên dưới.")
MARKER_CHARS = 80


def prompt_marker(prompt):
    """Dấu nhận dạng tin nhắn của tác vụ trong cuộc trò chuyện Muse: đoạn đầu của chính prompt (không còn gửi kèm
    "Mã tác vụ")."""
    return re.sub(r"\s+", " ", str(prompt or "")).strip()[:MARKER_CHARS].strip()


def full_marker(prompt):
    """Cả đoạn đầu của prompt: phân biệt được các prompt mở đầu giống nhau mà `prompt_marker` (80 ký tự) coi là một."""
    return next((line for line in (re.sub(r"\s+", " ", x).strip() for x in str(prompt or "").split("\n")) if line), "")


def compose_request(prompt, job_id="", use_images=False, spec="", refs=""):
    """Tin nhắn gửi Muse: prompt + một câu dặn tiếng Anh (ảnh nhân vật đính kèm riêng). Không thêm thông số hay mã tác vụ.
    Phần đầu kỹ thuật «SCENE 001 | Duration 8 seconds |» (tool dùng để quản lý số giây) bị bỏ: Muse làm tốt hơn với câu tự nhiên.
    job_id/use_images/spec giữ để tương thích lời gọi cũ."""
    from .simple_prompt import apply_style, english, strip_header, unfield
    # bỏ cả trường có nhãn (ENVIRONMENT / CAMERA / RENDERING RULES…) của prompt cũ; thêm nhịp độ đúng kiểu của CHÍNH prompt này
    # (đánh nhau / săn mồi / rượt đuổi); luôn dặn video nói tiếng Anh
    request = english(apply_style(unfield(strip_header(prompt))))
    # refs: câu gọi tên ảnh đính kèm @Image1… (khung mở đầu / sheet nhân vật) — đặt CUỐI để dấu nhận dạng đầu prompt không đổi
    refs = str(refs or "").strip()
    if refs and request and refs not in request:
        request = request + ("" if request.endswith((".", "!", "?")) else ".") + " " + refs
    return request


# Muse trả lời bằng chữ thay vì tạo video. Chỉ đọc câu trả lời NẰM SAU mã tác vụ của chính prompt vừa gửi.
REGION_BLOCK = ("quốc gia/khu vực của bạn", "quốc gia/ khu vực của bạn", "quốc gia hoặc khu vực của bạn",
                "khu vực của bạn", "not available in your country", "not available in your region",
                "isn't available in your country", "isn't available in your region", "not available for your account",
                "không khả dụng với tài khoản")
VIDEO_REFUSAL = ("không tạo được video", "không thể tạo video", "không tạo được đoạn video", "chưa thể tạo video",
                 "can't create this video", "cannot create this video", "can't generate this video",
                 "unable to create this video", "can't make this video", "can't create that video")


REGION_WORDS = re.compile(r"quốc gia|khu vực|country|region|territor")
UNAVAILABLE = re.compile(r"không khả dụng|chưa khả dụng|không hỗ trợ|chưa hỗ trợ|not available|isn't available|unavailable|"
                         r"not supported|isn't supported")
REFUSAL = re.compile(r"(không|chưa)\s+(thể\s+)?(tiếp tục\s+)?tạo\s+(được\s+)?(đoạn\s+)?video|"
                     r"(can't|cannot|can not|unable to|won't)\s+(continue\s+)?(create|generate|make|produce)\s+(this|that|the|a)?\s*video")


QUOTA = re.compile(r"hết (?:hạn mức|lượt|tín dụng|credit)|đã dùng hết|đạt (?:tới )?giới hạn|vượt (?:quá )?giới hạn|giới hạn (?:hàng|mỗi) "
                   r"(?:tuần|ngày|tháng)|giới hạn (?:24\s*(?:h|giờ)|tạo video)|hạn mức (?:hàng|mỗi) (?:tuần|ngày)|đã dùng 100|"
                   r"sẽ (?:được )?đặt lại|reached (?:your|the) (?:\w+ )?limit|usage limit|(?:weekly|daily|monthly|24[- ]?hour) limit|"
                   r"video (?:generation|creation) limit|out of credits|no (?:more )?credits|limit (?:will )?resets?|used 100%|quota", re.IGNORECASE)
SERVER_ERROR = re.compile(r"đã xảy ra lỗi|lỗi không mong muốn|có lỗi xảy ra|đã có lỗi|something went wrong|"
                          r"an unexpected error|error occurred|internal server error|\b50[023]\b|please try again|"
                          r"lỗi nội bộ|lỗi bất ngờ|lỗi (?:từ )?phía máy chủ|trục trặc|gặp sự cố|sự cố tạm thời|"
                          r"thử lại sau|quay lại sau|internal error|temporar(?:y|ily)", re.IGNORECASE)
# Muse tự nói lỗi hệ thống/máy chủ (kể cả khi câu có "chưa tạo được video"): là lỗi máy chủ, KHÔNG phải từ chối nội dung
SERVER_STRONG = re.compile(r"lỗi nội bộ|lỗi bất ngờ|lỗi (?:từ )?phía máy chủ|máy chủ tạo video|trục trặc|sự cố tạm thời|"
                           r"không phải do (?:nội dung )?prompt|internal (?:server )?error|server error", re.IGNORECASE)
# Muse hỏi lại thay vì tạo video ("Bạn muốn video dài bao lâu?", "Bạn có muốn mình tạo luôn không?"…): tool tự trả lời
# đồng ý để Muse tạo tiếp, không cần người trực Chrome. Câu trả lời có cụm cố định để nhận ra lượt của tool.
AUTO_REPLY_TAG = "Đồng ý, hãy tạo video ngay"
AUTO_REPLY = (AUTO_REPLY_TAG + " theo đúng mô tả ở trên. Phần nào chưa rõ thì bạn tự chọn phương án hợp lý nhất "
              "(giữ đúng thời lượng, tỉ lệ khung hình và phong cách đã ghi), không cần hỏi lại.")
AUTO_REPLY_MAX = 2
QUESTION = re.compile(r"\?|\b(?:bạn|anh|chị|em) (?:có )?muốn\b|bạn (?:thích|chọn|cần)\b|vui lòng (?:cho|xác nhận|chọn)|"
                      r"hãy cho (?:mình|tôi|em) biết|xác nhận giúp|mình nên|có nên|"
                      r"would you like|do you want|should i\b|shall i\b|let me know|which (?:one|option|style)|"
                      r"\bprefer\b|can you (?:confirm|clarify)|please (?:confirm|clarify|specify)", re.IGNORECASE)


def needs_answer(text):
    """True nếu đoạn trả lời mới nhất của Muse là câu HỎI (không phải lỗi / từ chối / hết hạn mức)."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if AUTO_REPLY_TAG in text:
        text = text.split(AUTO_REPLY_TAG)[-1]
        text = text.split("không cần hỏi lại.", 1)[-1].strip()
    if len(text) < 8 or reply_problem(text):
        return False
    return bool(QUESTION.search(text))


MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def quota_reset(text, now=None):
    """Thời điểm hạn mức đặt lại (giây) từ ngày cụ thể ('17/11', 'Nov 17') hoặc khoảng chờ ('sau 24 giờ', 'in 12 hours', 'ngày mai'); 0 nếu không có."""
    import datetime
    text = str(text or "").lower()
    base_ts = float(now if now is not None else time.time())
    day = month = None
    match = re.search(r"(?:đặt lại|reset\w*)[^0-9]{0,40}?(\d{1,2})\s*(?:tháng\s*|/|-)\s*(\d{1,2})", text)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
    else:
        match = re.search(r"reset\w*[^a-z0-9]{0,20}(?:on\s+)?([a-z]{3})[a-z]*\.?\s+(\d{1,2})", text)
        if match and match.group(1) in MONTHS:
            month, day = MONTHS[match.group(1)], int(match.group(2))
    if day and month and 1 <= month <= 12 and 1 <= day <= 31:
        today = datetime.datetime.fromtimestamp(base_ts)
        try:
            when = datetime.datetime(today.year, month, day)
            if when < today - datetime.timedelta(days=1):
                when = datetime.datetime(today.year + 1, month, day)
            return when.timestamp()
        except ValueError:
            return 0.0
    rel_hours = re.search(r"(?:sau|trong|in|after|wait)\s*(\d{1,3})\s*(?:giờ|tiếng|hours?|hrs?|h\b)", text)
    if rel_hours:
        hours = min(168, max(1, int(rel_hours.group(1))))
        return base_ts + hours * 3600
    rel_mins = re.search(r"(?:sau|trong|in|after|wait)\s*(\d{1,3})\s*(?:phút|minutes?|mins?)", text)
    if rel_mins:
        mins = min(24 * 60, max(1, int(rel_mins.group(1))))
        return base_ts + mins * 60
    if re.search(r"\b24\s*(?:h|giờ|hours?)\b|ngày mai|tomorrow|daily limit|giới hạn (?:hàng|mỗi) ngày", text):
        return base_ts + 24 * 3600
    return 0.0


def account_quota(text):
    """True nếu Muse nói CHÍNH tài khoản hết hạn mức. «Đệ 1 hết lượt thì tự chuyển đệ khác» là Muse vẫn đang làm video."""
    if not QUOTA.search(str(text or "")):
        return False
    from . import muse_network
    return muse_network.classify_network_quota_text(text) == "main_quota"


def reply_problem(text):
    """(thông báo, trạng thái tài khoản) nếu câu trả lời của Muse cho thấy không có video; None nếu chưa thấy."""
    original = text
    text = re.sub(r"\s+", " ", str(text or "")).lower()
    if not text:
        return None
    if "video" in text and (any(t in text for t in REGION_BLOCK)
                            or (REGION_WORDS.search(text) and UNAVAILABLE.search(text))):
        return ("Muse báo tài khoản này không dùng được tính năng tạo video ở quốc gia/khu vực của tài khoản. "
                "Đây là giới hạn của tài khoản, không phải do prompt; gửi lại cũng không được. Tài khoản đã tạm dừng — "
                "dùng tài khoản Muse khác có tính năng tạo video.", "attention", False, True)
    if account_quota(original):
        until = quota_reset(text)
        when = time.strftime("%d/%m", time.localtime(until)) if until else ""
        return (f"Tài khoản Muse hết hạn mức tạo video{f' (đặt lại {when})' if when else ''}. Tool chuyển prompt sang "
                "tài khoản khác và tạm dừng tài khoản này tới khi hạn mức đặt lại.", "limited", False, False, False, "quota",
                until)
    if SERVER_STRONG.search(text):
        return ("Muse báo lỗi máy chủ tạo video (không phải do prompt). Tool tự chạy lại, ưu tiên tài khoản khác.",
                "ready", False, False, False, "server")
    if any(t in text for t in VIDEO_REFUSAL) or REFUSAL.search(text):
        return ("Muse trả lời bằng chữ và không tạo video cho prompt này (xem câu trả lời trên Muse). "
                "Tool không tự gửi lại; sửa prompt rồi tạo lại.", "ready", False, False, False, "refusal")
    if SERVER_ERROR.search(text):
        return ("Muse báo lỗi và không tạo video cho prompt này. Tool tự chạy lại (có thể bằng tài khoản khác).",
                "ready", False, False, False, "server")
    return None


MENU_LABELS = {
    "Lựa chọn khác", "Tùy chọn khác", "Tuỳ chọn khác", "Thêm tùy chọn", "Thêm tuỳ chọn",
    "Xem thêm", "Thao tác khác", "Hành động khác", "Tùy chọn", "Tuỳ chọn", "Thêm",
    "More options", "More actions", "More", "Options", "Menu",
}
DOWNLOAD_LABELS = {
    "Lưu", "Lưu video", "Tải xuống", "Tải video", "Tải về",
    "Save", "Save video", "Download", "Download video",
}


def valid_mp4(path):
    """Require a complete ISO BMFF container, including media and metadata."""
    path = Path(path)
    if path.suffix.lower() != ".mp4" or path.stat().st_size < 1024:
        return False
    end, pos, boxes = path.stat().st_size, 0, set()
    with path.open("rb") as f:
        while pos < end:
            if end - pos < 8:
                return False
            f.seek(pos)
            size, kind = struct.unpack(">I4s", f.read(8))
            header = 8
            if size == 1:
                if end - pos < 16:
                    return False
                size = struct.unpack(">Q", f.read(8))[0]
                header = 16
            elif size == 0:
                size = end - pos
            if size < header or pos + size > end:
                return False
            boxes.add(kind)
            pos += size
    return {b"ftyp", b"moov", b"mdat"}.issubset(boxes)


def small_window_position(slot, total, width, height, size):
    """Góc trên trái của ô `slot`: chia đều màn hình, không đủ chỗ thì các cửa sổ chồng mép nhau."""
    columns = max(1, min(max(1, total), -(-width // size[0])))
    rows = max(1, -(-max(1, total) // columns))
    column, line = slot % columns, (slot // columns) % rows
    step_x = min(size[0], max(0, width - size[0]) // (columns - 1)) if columns > 1 else 0
    step_y = min(size[1], max(0, height - size[1]) // (rows - 1)) if rows > 1 else 0
    return column * step_x, line * step_y


class MuseBrowser:
    url_seen = staticmethod(lambda url: None)  # bộ chạy gắn hàm lưu địa chỉ cuộc trò chuyện của tác vụ
    router = None  # TabRouter khi tài khoản chạy nhiều luồng (nhiều tab trong cùng Chrome)

    def exclusive(self):
        """Giữ khóa ngắn (~0.15s) khi một tab mở menu nổi ··· → bấm Lưu hoặc gõ + Enter để tab khác cùng cửa sổ
        không cướp focus làm đóng menu; quá trình chờ tạo video và luồng tải file MP4 vẫn chạy song song ngoài khóa."""
        import contextlib
        return self.router.lock if self.router else contextlib.nullcontext()

    def _has_push_events(self):
        return self._is_playwright_driver() and hasattr(self.driver, "wait_for_page_push")

    def _clear_push(self):
        if self._has_push_events() and hasattr(self.driver, "clear_page_push"):
            self.driver.clear_page_push()

    def _wait_push(self, timeout_s):
        if self._has_push_events():
            return bool(self.driver.wait_for_page_push(timeout_s))
        time.sleep(max(0.01, float(timeout_s)))
        return False

    def __init__(self, profile, downloads, headless, phase=lambda value: None, proxy="", small=False):
        # Import lazily: the queue and HTTP server can be tested without a browser.
        from selenium import webdriver

        from .chrome_profile import short_error
        from .playwright_driver import launch_chrome_driver

        self.phase = phase
        self.headless = headless
        self.small = small = bool(small) and not headless
        size = self.SMALL_WINDOW if small else (1280, 900)
        self.downloads = Path(downloads).resolve()
        self.downloads.mkdir(parents=True, exist_ok=True)
        profile = Path(profile).resolve()
        profile.mkdir(parents=True, exist_ok=True)
        self.profile = profile

        def _build_selenium_options():
            options = webdriver.ChromeOptions()
            options.add_argument(f"--user-data-dir={profile}")
            if proxy:
                options.add_argument(f"--proxy-server={proxy}")
            options.add_argument("--lang=vi-VN")
            options.add_argument(f"--window-size={size[0]},{size[1]}")
            if small:
                options.add_argument(self.SMALL_SCALE)
            # Tab hộp thư nằm phía sau vẫn phải tự làm mới để thấy thư OTP mới.
            options.add_argument("--disable-background-timer-throttling")
            options.add_argument("--disable-renderer-backgrounding")
            options.add_argument("--disable-backgrounding-occluded-windows")
            # Chrome không được "ngủ": không giảm tốc tab nền, không tự xóa tab (Memory Saver), không bật Tiết kiệm pin.
            options.add_argument("--disable-features=IntensiveWakeUpThrottling,CalculateNativeWinOcclusion,"
                                 "HeuristicMemorySaver,BatterySaverModeAvailable")
            if headless:
                options.add_argument("--headless=new")
            prefs = {
                "intl.accept_languages": "vi-VN,vi,en",
                "translate": {"enabled": False},  # không để Google Dịch đổi chữ trong thư OTP
                "performance_tuning": {"high_efficiency_mode": {"state": 0}, "battery_saver_mode": {"state": 0}},
            }
            if self.downloads.parent.name != "login-downloads":
                prefs.update({
                    "download.default_directory": str(self.downloads),
                    "download.prompt_for_download": False,
                    "download.directory_upgrade": True,
                })
            options.add_experimental_option("prefs", prefs)
            return options

        try:
            self.driver = launch_chrome_driver(
                user_data_dir=profile,
                download_dir=self.downloads,
                headless=headless,
                proxy=proxy,
                window_size=size,
                extra_args=[self.SMALL_SCALE] if small else None,
                page_load_timeout_s=60.0,
                script_timeout_s=30.0,
                selenium_options_builder=_build_selenium_options,
            )
            self.engine_name = getattr(self.driver, "engine_id", "selenium")
        except Exception as error:
            raise MuseFailure("Không khởi động được Chrome (đã thử đóng Chrome cũ đang giữ hồ sơ tài khoản). "
                              f"Kiểm tra Chrome rồi khởi động lại app. Chi tiết: {short_error(error)}") from None

    def close(self):
        self.closed = True  # ô của cửa sổ này trên lưới màn hình trống lại
        try:
            self.driver.quit()
        except Exception:
            pass

    # Cửa sổ nhỏ: thu cả trang xuống 50% nên trên màn hình chỉ 500x440 điểm mà Muse vẫn có đủ chỗ như cửa sổ lớn. Chỉ bóp
    # cửa sổ thì trang còn cao 289 điểm: thanh trên và hình Muse che video dọc, không chuột phải / bấm ··· được.
    SMALL_WINDOW = (1000, 880)
    SMALL_SCALE = "--force-device-scale-factor=0.5"

    def place_window(self, slot, total):
        """Thu nhỏ cửa sổ và xếp vào ô `slot` trên màn hình, để thấy được mọi tài khoản đang chạy. Lỗi thì giữ cỡ cũ."""
        if not self.small:
            return False
        try:
            width, height = self.driver.execute_script("return [screen.availWidth, screen.availHeight]")
            left, top = small_window_position(slot, total, int(width), int(height), self.SMALL_WINDOW)
            window = self.driver.execute_cdp_cmd("Browser.getWindowForTarget", {})["windowId"]
            self.driver.execute_cdp_cmd("Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": "normal"}})
            self.driver.execute_cdp_cmd("Browser.setWindowBounds", {"windowId": window, "bounds": {
                "left": left, "top": top, "width": self.SMALL_WINDOW[0], "height": self.SMALL_WINDOW[1]}})
            return True
        except Exception:
            return False

    def set_download_directory(self, downloads):
        downloads = Path(downloads).resolve()
        downloads.mkdir(parents=True, exist_ok=True)
        self.driver.execute_cdp_cmd("Page.setDownloadBehavior", {
            "behavior": "allow",
            "downloadPath": str(downloads),
        })
        self.downloads = downloads

    def clear_download_directory(self):
        """Khôi phục hành vi tải thủ công về thư mục Tải xuống của Chrome khi kết thúc tác vụ tự động."""
        if hasattr(self.driver, "clear_page_download_directory"):
            self.driver.clear_page_download_directory()

    JS_NAMED_ELEMENT = r"""
const sel = arguments[0], want = new Set(arguments[1] || []);
const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const accName = el => {
  const aria = clean(el.getAttribute && el.getAttribute('aria-label'));
  if (aria) return aria;
  const lb = clean(el.getAttribute && el.getAttribute('aria-labelledby'));
  if (lb) {
    const joined = clean(lb.split(/\s+/).map(id => document.getElementById(id)).filter(Boolean).map(n => clean(n.innerText || n.textContent)).join(' '));
    if (joined) return joined;
  }
  if (el.labels && el.labels.length) {
    const lbl = clean([...el.labels].map(n => clean(n.innerText || n.textContent)).join(' '));
    if (lbl) return lbl;
  }
  const tag = (el.tagName || '').toLowerCase();
  const role = clean(el.getAttribute && el.getAttribute('role')).toLowerCase();
  if (tag === 'input' || tag === 'textarea' || role === 'textbox' || el.isContentEditable) {
    return clean((el.getAttribute && (el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || el.getAttribute('title'))) || '');
  }
  return clean(el.innerText || (el.getAttribute && (el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('placeholder'))) || el.textContent || '');
};
for (const e of document.querySelectorAll(sel)) {
  if (vis(e) && want.has(accName(e))) return e;
}
return null;
"""

    JS_DOWNLOAD_ITEM = r"""
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
const hasOtherMenuItem = low => /trả lời|chia sẻ|chuyển tiếp|xóa|xoá|báo cáo|reply|share|forward|delete|remove|report/.test(low);
const isExactSaveLabel = s => {
  const low = clean(s).toLowerCase();
  if (!low || /bỏ lưu|đã lưu|lưu nháp|unsave|saved|save draft/.test(low)) return false;
  return /^(lưu|save|lưu video|save video|lưu ảnh|save image|tải xuống|tải về|tải video|download|download video|download mp4)$/.test(low);
};
const isSaveLabel = s => {
  const low = clean(s).toLowerCase();
  if (!low || /bỏ lưu|đã lưu|lưu nháp|unsave|saved|save draft/.test(low)) return false;
  if (isExactSaveLabel(low)) return true;
  if (hasOtherMenuItem(low)) return false;
  return /tải xuống|tải về|tải video|lưu video|save video|download/.test(low);
};
for (const e of document.querySelectorAll("[role='menuitem'],[role='menuitemradio'],[role='option']")) {
  if (!vis(e)) continue;
  const aria = e.getAttribute('aria-label') || '';
  const txt = e.innerText || e.textContent || '';
  if (isSaveLabel(aria) || isSaveLabel(txt) || isSaveLabel(aria + ' ' + txt)) return e;
}
const inPopup = e => {
  if (e.closest('form,aside,nav')) return false;
  if (e.closest("[role='menu'],[role='dialog'],[role='listbox'],[data-radix-popper-content-wrapper],[data-floating-ui-portal]")) return true;
  let p = e;
  for (let i = 0; i < 14 && p && p !== document.body; i++) {
    const st = getComputedStyle(p);
    if (st.position === 'fixed' || st.position === 'absolute') {
      const r = p.getBoundingClientRect();
      const zi = parseInt(st.zIndex || '0', 10) || 0;
      const ptxt = clean(p.innerText || p.textContent || '').toLowerCase();
      const looksMenu = /trả lời|chia sẻ|reply|share/.test(ptxt) && r.width <= 460 && r.height <= 560;
      if (looksMenu || (zi >= 5 && r.width <= 460 && r.height <= 560)) {
        return true;
      }
    }
    p = p.parentElement;
  }
  return false;
};
const popupCandidates = [];
for (const e of document.querySelectorAll("button,a,[role='button'],[tabindex='0'],[tabindex='-1'],li,div,span")) {
  if (!vis(e) || !inPopup(e)) continue;
  const aria = e.getAttribute('aria-label') || '';
  const txt = clean(e.innerText || e.textContent || '');
  if (txt.length > 36 && !aria) continue;
  if (isSaveLabel(aria) || isSaveLabel(txt)) {
    const target = e.closest("button,a,[role='button'],[role='menuitem'],[tabindex='0'],li") || e;
    const targetTxt = clean(target.innerText || target.textContent || '').toLowerCase();
    if (vis(target) && !hasOtherMenuItem(targetTxt)) {
      const r = target.getBoundingClientRect();
      popupCandidates.push({
        el: target,
        exact: isExactSaveLabel(aria) || isExactSaveLabel(txt) || isExactSaveLabel(targetTxt) ? 1 : 0,
        area: r.width * r.height,
      });
    }
  }
}
if (popupCandidates.length) {
  popupCandidates.sort((a, b) => (b.exact - a.exact) || (a.area - b.area));
  return popupCandidates[0].el;
}
return null;
"""

    JS_GUARD_ALERTS = r"""
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
return [...document.querySelectorAll("[role='alert'],[role='status']")]
  .filter(vis)
  .map(e => e.innerText || e.textContent || '')
  .join(' ')
  .toLowerCase();
"""

    def _is_playwright_driver(self):
        return getattr(getattr(self, "driver", None), "engine_id", "") == "playwright"

    def elements(self, selector):
        return self.driver.find_elements("css selector", selector)

    def download_item(self):
        """Mục tải/lưu trong menu chuột phải hoặc menu ··· của Muse ("Tải xuống" / "Lưu" / "Download" / "Save")."""
        if self._is_playwright_driver():
            try:
                found = self.driver.execute_script(self.JS_DOWNLOAD_ITEM)
                if found:
                    return found
            except Exception:
                pass
        for e in self.elements("[role='menuitem'],[role='menuitemradio'],[role='option'],[role='menu'] button,[role='menu'] [role='button'],[role='dialog'] [role='button']"):
            try:
                acc = (e.accessible_name or "").strip().lower()
                txt = (e.text or "").strip().lower()
                combined = f"{acc} {txt}".strip()
                if (not e.is_displayed()
                        or re.search(r"bỏ lưu|đã lưu|lưu nháp|unsave|saved|trả lời|chia sẻ|reply|share", combined)):
                    continue
                if (acc in ("lưu", "save") or txt in ("lưu", "save")
                        or re.search(r"tải xuống|tải về|tải video|lưu video|save video|download", combined)):
                    return e
            except Exception:
                continue
        return None

    def named(self, selector, names):
        if self._is_playwright_driver():
            try:
                return self.driver.execute_script(self.JS_NAMED_ELEMENT, selector, list(names))
            except Exception:
                pass
        for e in self.elements(selector):
            try:
                if e.is_displayed() and (e.accessible_name or "").strip() in names:
                    return e
            except Exception:
                continue
        return None

    def otp_boxes(self):
        try:
            return self.driver.execute_script(JS_OTP_BOXES) or []
        except Exception:
            return []

    def otp_value(self):
        return "".join((box.get_attribute("value") or "") for box in self.otp_boxes())

    def enter_otp(self, code):
        """Điền mã: (1) gõ từng chữ số vào 6 ô, (2) dán cả mã bằng Ctrl+V vào ô đầu, (3) gõ vào ô Muse đang chọn sẵn.
        Muse tự xác nhận khi đủ 6 số; nếu không thì bấm Tiếp. Trả về True khi đã điền đủ hoặc đã vào Muse."""
        from selenium.webdriver.common.keys import Keys

        from .playwright_driver import action_chains

        def done():
            return bool(self.composer()) or self.otp_value() == code or self.verifying()

        def clear(boxes):
            for box in reversed(boxes):
                try:
                    box.click()
                    box.send_keys(MOD_KEY, "a")
                    box.send_keys(Keys.BACKSPACE)
                except Exception:
                    pass

        boxes = self.otp_boxes()
        try:
            if len(boxes) >= len(code):
                for box, digit in zip(boxes, code):
                    box.click()
                    box.send_keys(MOD_KEY, "a")
                    box.send_keys(digit)
            elif boxes:
                boxes[0].click()
                boxes[0].send_keys(MOD_KEY, "a")
                boxes[0].send_keys(code)
        except Exception:
            pass
        time.sleep(0.5)
        if not done():
            boxes = self.otp_boxes()
            clear(boxes)
            try:
                self.driver.execute_cdp_cmd("Browser.grantPermissions", {
                    "permissions": ["clipboardReadWrite", "clipboardSanitizedWrite"],
                    "origin": self.driver.execute_script("return location.origin")})
                self.driver.execute_script("return navigator.clipboard.writeText(arguments[0])", code)
                if boxes:
                    boxes[0].click()
                action_chains(self.driver).key_down(MOD_KEY).send_keys("v").key_up(MOD_KEY).perform()
            except Exception:
                pass
            time.sleep(0.5)
        if not done():
            boxes = self.otp_boxes()
            clear(boxes)
            if boxes:
                try:
                    boxes[0].click()
                except Exception:
                    pass
            action_chains(self.driver).send_keys(code).perform()  # Muse thường chọn sẵn ô đầu tiên
            time.sleep(0.5)
        try:
            self.driver.execute_script("navigator.clipboard && navigator.clipboard.writeText('')")
        except Exception:
            pass
        filled = done()
        time.sleep(2)
        if filled and not self.composer() and not self.verifying():
            next_button = self.named("button,[role='button']", {"Tiếp", "Next", "Continue"})
            if next_button and next_button.is_enabled():
                next_button.click()
        return filled

    def verifying(self):
        try:
            return bool(self.driver.execute_script(
                "return /đang xác nhận|verifying|confirming/i.test(((document.body && document.body.innerText) || '').slice(0, 3000))"))
        except Exception:
            return False

    JS_FIND_COMPOSER = r"""
const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const labelOf = el => clean(
  (el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || el.getAttribute('title'))) || ''
);
const cands = [...document.querySelectorAll("textarea,[role='textbox'],[contenteditable='true']")].filter(vis);
const exact = cands.find(e => labelOf(e) === 'Nhắn tin');
if (exact) return exact;
const fuzzy = cands.find(e => /^(nhắn tin|nhập tin nhắn|hỏi bất cứ điều gì|message|ask anything|write a message)/i.test(labelOf(e)));
if (fuzzy) return fuzzy;
const inForm = cands.filter(e => !e.closest('[role="log"],aside,nav,[role="dialog"]') && (e.closest('form') || e.closest('main')));
return inForm.length === 1 ? inForm[0] : null;
"""

    def chat_window(self):
        """Tab (window handle) đang hiển thị đoạn chat của đợt hiện tại; None nếu không đọc được."""
        try:
            return self.driver.current_window_handle
        except Exception:
            return None

    def focus_chat_window(self, handle, need_thread=True):
        """Chuyển về đúng tab đoạn chat của đợt. Trả False nếu tab không còn hoặc (khi need_thread) không phải đoạn chat /thread/.
        Dùng trước mọi thao tác đọc kết quả hoặc gửi nhắc để không rơi nhầm sang đoạn chat chính."""
        if not handle:
            return False
        try:
            if self.driver.current_window_handle != handle:
                self.driver.switch_to.window(handle)
            url = self.driver.current_url or ""
        except Exception:
            return False
        if need_thread:
            return "/thread/" in url
        return True

    def composer(self):
        found = self.named("textarea,input,[role='textbox']", {"Nhắn tin"})
        if found or not self._is_playwright_driver():
            return found
        try:
            return self.driver.execute_script(self.JS_FIND_COMPOSER)
        except Exception:
            return None

    # Muse mở lại cuộc trò chuyện cũ khi vào muse.ai (mọi prompt dồn vào một cuộc trò chuyện dài, trang ngày càng nặng,
    # Muse còn chạy song song các yêu cầu cũ): bấm nút "Mới" / "New chat" để có cuộc trò chuyện trống.
    JS_NEW_CHAT = r"""
const names=/^(mới|new|new chat|chat mới|đoạn chat mới|cuộc trò chuyện mới|trò chuyện mới)$/i;
const labels=/new chat|chat mới|trò chuyện mới|đoạn chat mới|cuộc trò chuyện mới/i;
const items=[...document.querySelectorAll('button,a,[role="button"]')].filter(e => e.offsetParent!==null);
const hit=items.find(e => names.test((e.innerText||'').trim())) ||
          items.find(e => labels.test((e.getAttribute('aria-label')||'') + ' ' + (e.getAttribute('title')||'')));
if (!hit) return false;
hit.click();
return true;
"""

    # Muse có "Đoạn chat chính" và các "Đoạn chat phụ" (nút + cạnh tiêu đề): mỗi đoạn chat là một cuộc trò chuyện riêng,
    # tạo video độc lập. Luồng thứ 2, 3 của cùng tài khoản mở Đoạn chat phụ mới để không phải chờ video của Đoạn chat chính.
    JS_SIDE_CHAT = r"""
const visible=e => { if (!e) return false; const r=e.getBoundingClientRect(); return r.width>0 && r.height>0 &&
  getComputedStyle(e).visibility!=='hidden'; };
const text=e => (e.innerText||e.textContent||'').trim();
const label=e => ((e.getAttribute && (e.getAttribute('aria-label')||'') + ' ' + (e.getAttribute('title')||'')) || '').toLowerCase();
const press=e => { const r=e.getBoundingClientRect(), o={bubbles:true,cancelable:true,view:window,clientX:r.x+r.width/2,clientY:r.y+r.height/2};
  for (const t of ['pointerover','pointerenter','mouseover','pointerdown','mousedown','pointerup','mouseup','click'])
    e.dispatchEvent(new (t.startsWith('pointer')?PointerEvent:MouseEvent)(t,o)); };
const all=[...document.querySelectorAll('body *')].filter(visible);
const clickable=e => e.closest('button,[role="button"],a') || e;
// Chưa có đoạn chat phụ nào: khung trống "Bắt đầu đoạn chat phụ" có nút "Đoạn chat phụ mới".
const fresh=all.find(e => /^đoạn chat phụ mới$/i.test(text(e)) && e.closest('button,[role="button"],a'));
if (fresh) { press(clickable(fresh)); return 'row:empty-state'; }
const direct=all.find(e => /(đoạn chat phụ|chat phụ|side chat)/.test(label(e)) && /(mới|thêm|tạo|new|add|create|\+)/.test(label(e)));
if (direct) { press(direct); return 'aria:' + label(direct).trim(); }
const heads=all.filter(e => /^(đoạn chat phụ|side chats?)$/i.test(text(e)) &&
  ![...e.children].some(c => /^(đoạn chat phụ|side chats?)$/i.test(text(c))));
for (const head of heads) {
  let row=head;
  for (let i=0; i<4 && row.parentElement; i++) {
    row=row.parentElement;
    if (/đoạn chat chính/i.test(text(row))) break;  // đã ra tới cả danh sách: thôi
    const cands=[...row.querySelectorAll('button,[role="button"],a,svg,span,div,i')].filter(c => visible(c) && c!==head &&
      !c.contains(head) && !head.contains(c) && (text(c)==='' || text(c)==='+') &&
      (c.matches('button,[role="button"],a,svg') || getComputedStyle(c).cursor==='pointer'));
    const pick=cands.find(c => c.matches('button,[role="button"]')) || cands.find(c => c.matches('svg')) || cands[0];
    if (pick) { press(pick.closest('button,[role="button"]') || pick); return 'row:' + pick.tagName.toLowerCase(); }
  }
}
if (!heads.length) {
  // Cửa sổ hẹp: danh sách bị thu gọn thành nút "≡ Đoạn chat" — mở danh sách rồi tìm lại.
  const toggle=all.find(e => /^đoạn chat$/i.test(text(e)) && e.closest('button,[role="button"],a'));
  if (toggle) { press(clickable(toggle)); return 'toggle'; }
}
return heads.length ? 'no-plus' : 'no-header';
"""

    JS_SIDE_DIALOG = r"""
const d=[...document.querySelectorAll('[role="dialog"],dialog')].find(e => e.getBoundingClientRect().width>0);
if (!d) return false;
const b=[...d.querySelectorAll('button')].find(e => /^(tạo|ok|lưu|xác nhận|bắt đầu|create|save|start|done|xong)$/i.test((e.innerText||'').trim()));
if (b) { b.click(); return true; }
return false;
"""

    JS_PAGE_SIGNATURE = r"""
return location.href + '|' + [...document.querySelectorAll('[role="log"] [data-message-turn-id]')].slice(-3)
  .map(e => e.getAttribute('data-message-turn-id')).join(',');
"""

    def write_side_chat_debug(self, result):
        """Không mở được Đoạn chat phụ: lưu cấu trúc thanh bên trái (bỏ script/style/ảnh, không cookie) để sửa tool."""
        try:
            html = self.driver.execute_script("""
                const all=[...document.querySelectorAll('body *')];
                const head=all.find(e => /^(đoạn chat phụ|side chats?)$/i.test((e.innerText||'').trim()));
                let box=head||document.body;
                for (let i=0; head && i<6 && box.parentElement; i++) box=box.parentElement;
                const copy=box.cloneNode(true);
                copy.querySelectorAll('script,style,img,path').forEach(e=>e.remove());
                return copy.outerHTML.slice(0,150000);""")
            folder = self.profile.parent.parent / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "muse-side-chat-debug.html").write_text(
                f"<!-- kết quả: {result} · trang: {self.driver.current_url} -->\n{html or ''}", encoding="utf-8")
        except Exception:
            pass

    SIDE_CHAT_WAIT = 30
    SIDE_CHAT_URL = "https://muse.ai/thread/new"  # nút + cạnh "Đoạn chat phụ" mở đúng trang này

    def open_side_chat(self):
        """Mở một Đoạn chat phụ mới: trên Playwright đang mở sẵn Muse thì bấm + trực tiếp trên SPA (~0.2s, không tải lại trang);
        không được thì vào muse.ai/thread/new, và nếu bị chuyển về trang chính thì thoát ngay thay vì chờ đủ 30 giây."""
        is_pw = self._is_playwright_driver()
        if is_pw:
            try:
                if self.session_ready() and self.click_side_chat():
                    return True
            except Exception:
                pass
        already_on_main_composer = False
        try:
            self.driver.get(self.SIDE_CHAT_URL)
            until = time.monotonic() + self.SIDE_CHAT_WAIT
            non_thread_since = None
            while time.monotonic() < until:
                cur_url = self.driver.current_url or ""
                has_box = bool(self.composer())
                if "/thread/" in cur_url and has_box and not self.turn_count() and not self.named("button", {"Dừng"}):
                    self.side_chat_result = "thread/new"
                    return True
                if is_pw and has_box and "/thread/" not in cur_url:
                    non_thread_since = non_thread_since or time.monotonic()
                    if time.monotonic() - non_thread_since >= 1.2:
                        already_on_main_composer = True
                        break
                else:
                    non_thread_since = None
                time.sleep(0.15)
        except Exception:
            pass
        if not already_on_main_composer:
            try:
                self.driver.get("https://muse.ai")
                self.wait(lambda: self.composer(), 60, "Không mở được trang Muse.")
            except Exception:
                pass
        return self.click_side_chat()

    def click_side_chat(self):
        try:
            before = self.driver.execute_script(self.JS_PAGE_SIGNATURE)
        except Exception:
            before = ""
        clicked = ""
        for _ in range(3):  # "toggle": vừa mở danh sách đoạn chat bị thu gọn → tìm lại nút
            try:
                clicked = self.driver.execute_script(self.JS_SIDE_CHAT) or ""
            except Exception as error:
                clicked = f"lỗi {type(error).__name__}"
            if clicked != "toggle":
                break
            time.sleep(0.4)
        self.side_chat_result = clicked
        if not clicked.startswith(("aria", "row")):
            self.write_side_chat_debug(clicked)
            return False
        until = time.monotonic() + 20
        while time.monotonic() < until:
            self._clear_push()
            try:
                if self.driver.execute_script(self.JS_SIDE_DIALOG):
                    self._wait_push(0.15)
                    continue
                after = self.driver.execute_script(self.JS_PAGE_SIGNATURE)
            except Exception:
                after = before
            if (after != before or not self.turn_count()) and self.composer() and not self.named("button", {"Dừng"}):
                return True
            self._wait_push(0.15)
        self.side_chat_result = clicked + " · đã bấm nhưng trang không đổi"
        self.write_side_chat_debug(self.side_chat_result)
        return False

    def turn_count(self):
        try:
            return int(self.driver.execute_script(
                "return document.querySelectorAll('[role=\"log\"] [data-message-turn-id]').length") or 0)
        except Exception:
            return 0

    def new_chat(self):
        """Mở cuộc trò chuyện Muse mới cho mỗi prompt: ưu tiên tái sử dụng SPA đang mở để chuyển cảnh tức thì (~0.2s)."""
        self.close_promo()
        if getattr(self, "side_chat", False):
            if self.open_side_chat():
                self.phase("Đã mở Đoạn chat phụ mới cho luồng này (chạy song song với Đoạn chat chính)")
                return
        elif self._is_playwright_driver():
            try:
                if self.session_ready():
                    if not self.turn_count() and not self.named("button", {"Dừng"}):
                        return
                    self._clear_push()
                    if self.driver.execute_script(self.JS_NEW_CHAT):
                        until = time.monotonic() + 3.0
                        while time.monotonic() < until:
                            if not self.turn_count() and self.composer() and not self.named("button", {"Dừng"}):
                                return
                            self._wait_push(0.15)
            except Exception:
                pass
        self.driver.get("https://muse.ai")
        try:
            self.wait(lambda: self.composer(), 60, "Không mở được cuộc trò chuyện Muse mới. Kiểm tra phiên Muse.")
        except MuseFailure as error:  # prompt chưa gửi: bộ chạy tự đưa lại hàng đợi
            raise MuseFailure(str(error), unsent=True) from None
        if getattr(self, "side_chat", False):
            self.phase(f"Không mở được Đoạn chat phụ ({getattr(self, 'side_chat_result', '')}) · dùng Đoạn chat chính · "
                       "đã lưu data/logs/muse-side-chat-debug.html")
        if self.turn_count():  # trang hiện lại cuộc trò chuyện cũ: bấm "Mới"
            try:
                self._clear_push()
                clicked = self.driver.execute_script(self.JS_NEW_CHAT)
            except Exception:
                clicked = False
            if clicked:
                until = time.monotonic() + 15
                while time.monotonic() < until and self.turn_count():
                    self._wait_push(0.15)
                try:
                    self.wait(lambda: self.composer(), 30, "Không mở được cuộc trò chuyện Muse mới.")
                except MuseFailure as error:
                    raise MuseFailure(str(error), unsent=True) from None

    def session_ready(self):
        host = urlparse(self.driver.current_url).hostname or ""
        return (host == "muse.ai" or host.endswith(".muse.ai")) and self.composer() is not None

    def check_session(self, timeout=45):
        """Kiểm tra phiên & giới hạn mỗi ngày cho Account Health Monitor: chỉ mở trang chủ muse.ai và nhìn trang
        (không gọi API nội bộ, không gửi prompt, không bấm gì, không tốn credit). Trả về (health, thông báo).
        LIVE: thấy ô soạn tin và không có banner hết giới hạn. QUOTA_LIMITED: phiên còn sống nhưng Muse báo hết giới hạn ngày.
        LOGIN_REQUIRED: thấy ô email đăng nhập hoặc yêu cầu xác minh. RATE_LIMITED: 429. NETWORK_ERROR: lỗi mạng. UNKNOWN: còn lại."""
        self._last_quota_until = 0.0
        try:
            self.driver.get("https://muse.ai")
        except Exception as error:
            text = str(error).lower()
            if "net::" in text or "err_" in text or "disconnected" in text:
                return "NETWORK_ERROR", "Không tải được muse.ai (lỗi mạng). Chưa đổi trạng thái tài khoản."
            if "timeout" in text or "timed out" in text:
                return "NETWORK_ERROR", "muse.ai tải quá lâu. Chưa đổi trạng thái tài khoản."
            return "UNKNOWN", "Chrome không mở được muse.ai."
        deadline = time.monotonic() + timeout
        while True:
            try:
                url = self.driver.current_url or ""
                if url.startswith("chrome-error://"):
                    return "NETWORK_ERROR", "Không tải được muse.ai (lỗi mạng). Chưa đổi trạng thái tài khoản."
                if self.session_ready():
                    notice = self.quota_notice()
                    if notice is not None:
                        self._last_quota_until = float(getattr(notice, "until", 0.0) or 0.0)
                        return "QUOTA_LIMITED", str(notice)
                    return "LIVE", ""
                text = " ".join(e.text for e in self.elements("[role='alert'],[role='status'],h1,h2") if e.is_displayed()).lower()
                if any(t in text for t in ("too many requests", "rate limit", "quá nhiều yêu cầu", "429")):
                    return "RATE_LIMITED", "Muse báo quá nhiều yêu cầu (429). Sẽ kiểm tra lại sau."
                if any(t in text for t in ("captcha", "verify you are human", "xác minh bạn là con người")):
                    return "LOGIN_REQUIRED", "Muse yêu cầu xác minh. Bấm Mở phiên Muse và tự xử lý trên cửa sổ."
                if self.named("input", {"Số di động hoặc email"}):
                    return "LOGIN_REQUIRED", "Phiên Muse đã đăng xuất. Bấm Đăng nhập để nhập OTP."
            except Exception:
                return "UNKNOWN", "Chrome của lần kiểm tra bị đóng hoặc mất kết nối."
            if time.monotonic() >= deadline:
                return "UNKNOWN", "Không nhận diện được trang Muse sau khi tải. Thử lại sau."
            self._wait_push(0.4)

    def wait(self, action, timeout, error, step=0.15):
        deadline = time.monotonic() + timeout
        has_push = self._has_push_events()
        while time.monotonic() < deadline:
            if has_push:
                self._clear_push()
            value = action()
            if value:
                return value
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if has_push:
                self._wait_push(min(0.35, max(0.05, remaining)))
            else:
                time.sleep(min(step, remaining))
        raise MuseFailure(error)

    JS_CLOSE_PROMO = r"""
for (const d of document.querySelectorAll('[role="dialog"][data-slot="sheet-content"][data-state="open"]')) {
  const text=(d.innerText||'').toLowerCase();
  if (/captcha|xác minh|hạn mức|hết lượt|giới hạn|limit|quota|credit/.test(text)) continue;  // thông báo thật: để guard đọc
  const close=d.querySelector('button[data-slot="sheet-close"]');
  if (close) { close.click(); return true; }
}
return false;
"""

    def close_promo(self):
        """Đóng bảng giới thiệu của Muse («Kết nối với Muse để mua sắm…») đang che cả trang: có nó thì không gõ, không bấm được."""
        try:
            if self._is_playwright_driver() and self.driver.execute_script(self.JS_CLOSE_PROMO) is True:
                time.sleep(0.4)  # chờ bảng trượt xuống hết
                return True
        except Exception:
            pass
        return False

    def guard(self):
        # Only inspect visible alerts/status, never arbitrary user prompt text.
        if self._is_playwright_driver():
            try:
                text = str(self.driver.execute_script(self.JS_GUARD_ALERTS) or "")
            except Exception:
                text = ""
        else:
            parts = []
            for element in self.elements("[role='alert'],[role='status']"):
                try:  # phần tử có thể biến mất giữa chừng khi Muse vẽ lại trang
                    if element.is_displayed():
                        parts.append(element.text)
                except Exception:
                    continue
            text = " ".join(parts).lower()
        if any(t in text for t in ("captcha", "verify you are human", "xác minh bạn là con người")):
            raise MuseFailure("Muse yêu cầu xác minh. Mở phiên Muse để xử lý.", state="attention")
        if any(t in text for t in ("too many requests", "rate limit", "quá nhiều yêu cầu", "hết credit", "không đủ credit")):
            raise MuseFailure("Muse báo giới hạn hoặc hết credit. Tài khoản đã tạm dừng; kiểm tra trên Muse.")

    def mailbox_text(self, email):
        """Chữ của trang hộp thư; tự bấm Open Inbox nếu trang chưa mở đúng hộp thư."""
        body = self.driver.find_element("tag name", "body").text
        if email.lower() not in body.lower():
            try:
                self.driver.execute_script(JS_OPEN_INBOX, email)
            except Exception:
                pass
        return body

    def mailbox_ready(self, body, email):
        if "Đang kết nối hộp thư" in body:
            return False
        if email.lower() in body.lower():
            return True
        try:  # email chỉ nằm trong ô nhập, không nằm trong chữ trang
            return bool(self.driver.execute_script(
                "return [...document.querySelectorAll('input')].some(e => (e.value||'').toLowerCase() === arguments[0].toLowerCase())", email))
        except Exception:
            return False

    def otp_page(self):
        try:
            return bool(self.driver.execute_script(JS_OTP_PAGE))
        except Exception:
            return False

    def write_login_debug(self, account, steps, mailbox, main, reason):
        """data/profiles/<tài khoản>-login-debug.txt: các bước, chữ hộp thư (đã che mọi số 6 chữ số) và các ô nhập
        của trang OTP (không có giá trị). Không chứa mã OTP."""
        lines = [f"Lý do: {reason}", f"Email: {account['email']}", "Các bước:"] + [f"  {step}" for step in steps]
        try:
            if mailbox:
                self.driver.switch_to.window(mailbox)
                body = self.driver.find_element("tag name", "body").text
                lines += ["", f"Hộp thư: {self.driver.current_url}", f"Số thư OTP nhận ra: {len(otp_messages(body))}",
                          "Chữ trang hộp thư (đã che mã):", mask_codes(body[:4000])]
            self.driver.switch_to.window(main)
            lines += ["", f"Trang Muse: {self.driver.current_url}", "Ô nhập trên trang Muse:",
                      self.driver.execute_script(JS_DESCRIBE_INPUTS) or "(không có)",
                      "Chữ trang Muse:", mask_codes(self.driver.find_element("tag name", "body").text[:1500])]
        except Exception as error:
            lines.append(f"(không đọc thêm được trang: {type(error).__name__})")
        try:
            (self.profile.parent / f"{self.profile.name}-login-debug.txt").write_text("\n".join(lines), encoding="utf-8")
        except Exception:
            pass

    def login(self, account):
        from datetime import datetime
        steps = []

        def phase(text):
            steps.append(time.strftime("%H:%M:%S ") + text)
            self.phase(text)

        phase("Kiểm tra phiên Muse")
        self.driver.get("https://muse.ai")
        main = self.driver.current_window_handle
        self.wait(lambda: self.composer() or self.named("input", {"Số di động hoặc email"}), 60,
                  "Không nhận diện được trang đăng nhập Muse. Giao diện có thể đã thay đổi.")
        if self.composer():
            return
        email = account["email"]
        mailbox, baseline, baseline_ok = None, set(), False
        if account["mailbox"]:
            phase("Mở hộp thư, ghi nhận các thư OTP cũ")
            try:
                self.driver.switch_to.new_window("tab")
                mailbox = self.driver.current_window_handle
                self.driver.get(account["mailbox"])
                until = time.monotonic() + (30 if self.headless else 0)  # có cửa sổ: người dùng tự lấy mã
                while time.monotonic() < until:
                    body = self.mailbox_text(email)
                    if self.mailbox_ready(body, email):
                        time.sleep(2)  # đợi danh sách thư tải xong
                        baseline, baseline_ok = otp_messages(self.mailbox_text(email)), True
                        break
                    time.sleep(2)
            except Exception:
                baseline_ok = False
            finally:
                self.driver.switch_to.window(main)
            if self.headless:
                phase(f"Hộp thư sẵn sàng, đã có {len(baseline)} thư OTP cũ (sẽ bỏ qua)" if baseline_ok
                      else "Chưa đọc được hộp thư; chỉ dùng thư có giờ nhận sau khi bấm Tiếp tục")
            else:
                phase("Đã mở hộp thư Tuan89 ở tab bên cạnh")
        email_box = self.named("input", {"Số di động hoặc email"})
        if not email_box:
            raise MuseFailure("Không tìm thấy ô email Muse.")
        email_box.clear()
        email_box.send_keys(email)
        button = self.named("button,[role='button']", {"Tiếp tục"})
        if not button:
            raise MuseFailure("Không tìm thấy nút Tiếp tục của Muse.")
        clicked = datetime.now()
        button.click()
        phase("Đã bấm Tiếp tục; chờ trang nhập mã")
        try:
            self.wait(lambda: self.composer() or self.otp_boxes() or self.otp_page(), 60,
                      "Muse chưa hiển thị ô OTP. Kiểm tra tài khoản hoặc yêu cầu xác minh.")
        except MuseFailure as error:
            self.write_login_debug(account, steps, mailbox, main, str(error))
            raise
        if self.composer():
            return
        if not self.headless:
            # Có cửa sổ: người dùng tự dán OTP. Không chuyển tab qua lại để khỏi làm gián đoạn khi đang dán mã.
            self.driver.switch_to.window(main)
            phase("Mở tab hộp thư Tuan89, bấm Copy OTP rồi dán vào ô mã trên Muse" if mailbox
                  else "Nhập mã OTP trực tiếp trên cửa sổ Muse")
            until = time.monotonic() + 300
            while time.monotonic() < until:
                if self.composer():
                    if mailbox:
                        try:
                            self.driver.switch_to.window(mailbox)
                            self.driver.close()
                        except Exception:
                            pass
                        self.driver.switch_to.window(main)
                    return
                self.guard()
                time.sleep(2)
            raise MuseFailure("Hết 5 phút chờ nhập OTP. Bấm Đăng nhập để thử lại.")
        if not mailbox:
            if self.headless:
                raise MuseFailure("Tài khoản chưa có link hộp thư. Bấm Đăng nhập để mở Chrome và nhập OTP trực tiếp.")
            phase("Không có link hộp thư; nhập OTP trực tiếp trên cửa sổ Muse")
        else:
            phase("Chờ thư OTP mới trong hộp thư")
        attempts, resent, submitted_at, used = 0, False, None, set()
        started = time.monotonic()
        until = started + 180
        last_refresh = started
        while time.monotonic() < until:
            self.driver.switch_to.window(main)
            if self.composer():
                if mailbox:
                    self.driver.switch_to.window(mailbox)
                    self.driver.close()
                    self.driver.switch_to.window(main)
                return
            self.guard()
            waiting = submitted_at is None or time.monotonic() - submitted_at > 20  # mã vừa nhập: chờ Muse xác nhận
            if mailbox and waiting and attempts < 3:
                self.driver.switch_to.window(mailbox)
                try:
                    if time.monotonic() - last_refresh > 9:
                        if not self.driver.execute_script(JS_REFRESH_INBOX):
                            self.driver.refresh()
                        last_refresh = time.monotonic()
                        time.sleep(1)
                    messages = otp_messages(self.mailbox_text(email))
                except Exception:
                    messages = set()
                self.driver.switch_to.window(main)
                fresh = (messages - baseline) if baseline_ok else recent_messages(messages, clicked)
                fresh -= used
                if not fresh and resent and time.monotonic() - started > 90:
                    # Meta không gửi thư mới khi mã cũ còn hạn: dùng thư mới nhất nhận trong 10 phút trước, mỗi thư một lần.
                    recent = recent_messages(messages, clicked, before=10) - used
                    if recent:
                        fresh = {max(recent)}
                        phase("Không có thư mới; dùng mã trong thư gần nhất (còn hạn)")
                code = newest_otp(fresh)
                if code:
                    used |= fresh  # mỗi thư chỉ dùng một lần, không dùng lại mã cũ
                    attempts += 1
                    phase("Đã thấy thư OTP mới; đang dán mã vào Muse" if attempts == 1 else "Thử mã OTP mới hơn")
                    filled = self.enter_otp(code)
                    phase("Đã điền đủ 6 số; chờ Muse xác nhận" if filled else "Không điền được mã vào ô OTP của Muse")
                    if not filled:
                        self.write_login_debug(account, steps, mailbox, main, "Không điền được mã vào ô OTP")
                    submitted_at = time.monotonic()
                elif not resent and submitted_at is None and time.monotonic() - started > 60:
                    resend = self.named("a,button,[role='button'],span,div", {"Gửi lại mã", "Resend code"})
                    if resend:
                        resend.click()  # chưa thấy thư sau 60 giây: bấm Gửi lại mã một lần
                        phase("Chưa thấy thư sau 60 giây; đã bấm Gửi lại mã")
                    resent = True
            time.sleep(3)
        reason = ("Đã thử mã OTP nhưng Muse chưa cho vào." if attempts else
                  "Không thấy thư OTP mới trong hộp thư." if mailbox else "Hết thời gian chờ nhập OTP.")
        self.write_login_debug(account, steps, mailbox, main, reason)
        raise MuseFailure(reason + " Không lưu OTP; xem data/profiles/" + self.profile.name +
                          "-login-debug.txt rồi bấm Đăng nhập để thử lại.")

    def video_cards(self):
        """Khung video trong cuộc trò chuyện. Muse đổi giao diện thường xuyên (video do "tác vụ" của Muse đăng vào chat
        không còn data-testid cũ): không thấy kiểu cũ thì nhận mọi thẻ <video> trong cuộc trò chuyện."""
        cards = self.elements("[role='log'][aria-label='Tin nhắn chat'] [data-testid='hatch-chat-attachment-presentation-video']")
        return cards or self.elements("[role='log'] video") or self.elements("main video")

    # Vùng ô nhập (khung chứa ô "Nhắn tin"): đếm ảnh xem trước đã đính kèm và dấu hiệu đang tải lên.
    JS_ATTACHMENTS = r"""
const box = arguments[0];
let host = box.closest('form') || box.parentElement;
for (let i = 0; i < 4 && host.parentElement && !host.querySelector('img,[data-testid*="attachment"]'); i++) host = host.parentElement;
const visible = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
const previews = [...host.querySelectorAll('img')].filter(e => visible(e) && e.getBoundingClientRect().width >= 24);
const busy = [...host.querySelectorAll('[role="progressbar"],[aria-busy="true"],[class*="spinner"],[class*="loading"],[class*="upload"] progress')]
  .some(visible);
const removers = [...host.querySelectorAll('button,[role="button"]')].filter(b => visible(b) &&
  /xóa|xoá|bỏ|gỡ|remove|delete|clear/i.test((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '')));
return {count: previews.length, busy, removers: removers.length};
"""
    JS_REMOVE_ATTACHMENT = r"""
const box = arguments[0];
let host = box.closest('form') || box.parentElement;
for (let i = 0; i < 4 && host.parentElement && !host.querySelector('img,[data-testid*="attachment"]'); i++) host = host.parentElement;
const b = [...host.querySelectorAll('button,[role="button"]')].find(b => b.getBoundingClientRect().width > 0 &&
  /xóa|xoá|bỏ|gỡ|remove|delete|clear/i.test((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '')));
if (b) { b.click(); return true; }
return false;
"""

    def attachments(self, box=None):
        box = box or self.composer()
        if not box:
            return {"count": 0, "busy": False, "removers": 0}
        try:
            return self.driver.execute_script(self.JS_ATTACHMENTS, box) or {"count": 0, "busy": False, "removers": 0}
        except Exception:
            return {"count": 0, "busy": False, "removers": 0}

    def clear_attachments(self):
        """Bỏ ảnh còn sót trong ô nhập (từ một lần chạy lỗi trước). Không bỏ được thì dừng trước khi gửi."""
        for _ in range(12):
            box = self.composer()
            state = self.attachments(box)
            if not state["count"]:
                return
            if not box or not self.driver.execute_script(self.JS_REMOVE_ATTACHMENT, box):
                break
            time.sleep(0.15)
        if self.attachments()["count"]:
            raise MuseFailure("Ô nhập Muse còn ảnh đính kèm từ lần trước và tool không gỡ được. "
                              "Mở phiên Muse, xóa ảnh trong ô nhập rồi chạy lại. Chưa gửi prompt.")

    def attach_images(self, paths, timeout=120):
        """Đính kèm ảnh và CHỜ Muse tải lên xong (đủ ảnh xem trước, hết biểu tượng đang tải) rồi mới cho gửi prompt."""
        if not paths:
            return

        def image_file_inputs():
            candidates = self.elements("input[type='file']")
            image_inputs = [
                element for element in candidates
                if any(value in (element.get_attribute("accept") or "").lower()
                       for value in ("image", ".png", ".jpg", ".jpeg", ".gif", ".webp"))
            ]
            if not image_inputs and len(candidates) == 1 and not candidates[0].get_attribute("accept"):
                return candidates
            return image_inputs

        image_inputs = image_file_inputs()
        if not image_inputs:
            # Chỉ bấm nút ĐÍNH KÈM / TẢI LÊN; tránh nút chuyển chế độ "Tạo ảnh".
            for button in self.elements("button,[role='button']"):
                try:
                    label = " ".join((button.accessible_name or "", button.get_attribute("title") or "")).lower()
                    if (button.is_displayed() and re.search(r"đính kèm|attach|upload|tải lên|tải ảnh lên|thêm ảnh|thêm tệp|add (photo|image|file)", label)
                            and not re.search(r"tạo ảnh|create image|generate|imagine", label)):
                        button.click()
                        break
                except Exception:
                    continue
            image_inputs = self.wait(image_file_inputs, 10, "Không tìm thấy nút tải ảnh hoặc ô chọn ảnh trên Muse. Chưa gửi prompt.")
        box = self.composer()
        before = self.attachments(box)["count"]
        files = [str(Path(path).resolve()) for path in paths]
        if len(files) == 1 or image_inputs[0].get_attribute("multiple"):
            image_inputs[0].send_keys("\n".join(files))
        else:  # ô chọn ảnh không nhận nhiều file cùng lúc: tải từng ảnh
            for index, file in enumerate(files):
                inputs = image_inputs if index == 0 else self.wait(image_file_inputs, 10, "Không tìm lại được ô chọn ảnh trên Muse.")
                inputs[0].send_keys(file)
                time.sleep(0.4)
        self.phase(f"Đang chờ Muse tải lên {len(files)} ảnh")
        settle_target = 0.2 if self._is_playwright_driver() else 0.5
        deadline, settled_since = time.monotonic() + timeout, None
        while time.monotonic() < deadline:
            self._clear_push()
            self.guard()
            state = self.attachments(self.composer())
            added = state["count"] - before
            if added >= len(files) and not state["busy"]:
                settled_since = settled_since or time.monotonic()
                if time.monotonic() - settled_since >= settle_target:
                    return
                time.sleep(min(0.1, max(0.02, settle_target - (time.monotonic() - settled_since))))
                continue
            settled_since = None
            self._wait_push(0.15)
        state = self.attachments(self.composer())
        added = state["count"] - before
        raise MuseFailure(f"Muse chưa tải lên xong ảnh nhân vật ({max(added, 0)}/{len(files)} ảnh sau {timeout} giây"
                          f"{', vẫn đang tải' if state['busy'] else ''}). Chưa gửi prompt; có thể chạy lại.")

    def quota_notice(self):
        """Banner / hộp thoại / thông báo của Muse (ngoài cuộc trò chuyện) nói tài khoản hết hạn mức. None nếu không có."""
        try:
            text = self.driver.execute_script("""
                return [...document.querySelectorAll('[role="alert"],[role="dialog"],[role="status"],[aria-live="assertive"]')]
                  .filter(e=>!e.closest('[role="log"]')).map(e=>e.innerText||'').join(' ').slice(0,3000);""") or ""
        except Exception:
            return None
        if account_quota(text):
            until = quota_reset(text)
            when = time.strftime("%d/%m", time.localtime(until)) if until else ""
            return MuseFailure(f"Tài khoản Muse hết hạn mức tạo video{f' (đặt lại {when})' if when else ''}. Tool chuyển prompt "
                               "sang tài khoản khác.", "limited", kind="quota", until=until)
        return None

    def reply_text(self, marker):
        """Chữ Muse trả lời sau prompt có mã tác vụ này (không đọc prompt của người dùng)."""
        try:
            return self.driver.execute_script("""
                const marker=arguments[0];
                for (const log of document.querySelectorAll('[role="log"]')) {
                  const ps=[...log.querySelectorAll('p')];
                  let i=-1; ps.forEach((p,k)=>{ if (p.innerText.replace(/\\s+/g,' ').includes(marker)) i=k; });
                  if (i>=0) {
                    const rest=ps.slice(i+1), next=rest.findIndex(p=>p.innerText.includes('Mã tác vụ:'));
                    return (next>=0 ? rest.slice(0,next) : rest).map(p=>p.innerText).join(' ').slice(0,4000);
                  }
                }
                return '';
            """, marker) or ""
        except Exception:
            return ""

    def write_video_debug(self):
        """Lưu cấu trúc cuộc trò chuyện (bỏ script/style, không có cookie) để sửa tool khi Muse đổi giao diện."""
        try:
            html = self.driver.execute_script("""
                const log=document.querySelector('[role="log"]')||document.querySelector('main')||document.body;
                const copy=log.cloneNode(true);
                copy.querySelectorAll('script,style,svg,img').forEach(e=>e.remove());
                return copy.outerHTML.slice(-200000);""")
            folder = self.profile.parent.parent / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "muse-video-debug.html").write_text(html or "", encoding="utf-8")
        except Exception:
            pass

    def fetch_existing(self, job_id, url, timeout=90, prompt=None):
        """Mở lại cuộc trò chuyện đã gửi và tải video đã xong của tác vụ này. KHÔNG gửi lại prompt."""
        self.phase("Mở lại cuộc trò chuyện Muse của tác vụ")
        self.driver.get(url)
        code = "Mã tác vụ: " + job_id  # tác vụ gửi bằng bản cũ (có mã tác vụ)
        sent = compose_request(prompt) if prompt else ""
        # Tìm bằng cả đoạn đầu trước: nhiều prompt của một tài khoản mở đầu giống nhau thì 80 ký tự đầu lấy nhầm video.
        # Mã tác vụ chỉ có ở bản cũ nên tìm sau, khỏi cuộn hết cuộc trò chuyện dài rồi mới tìm prompt.
        exact = [m for m in (full_marker(sent), full_marker(prompt)) if len(m) > MARKER_CHARS] if prompt else []
        order = (*exact, code, prompt_marker(sent), prompt_marker(prompt)) if prompt else (code,)
        found = False
        for marker in dict.fromkeys(m for m in order if m):
            found = self.find_in_history(marker, timeout=60 if prompt else 180)
            if found:
                if (self.strict_match and exact and marker != code and marker not in exact
                        and self.same_start_count(marker) > 1):
                    raise MuseFailure("Cuộc trò chuyện có nhiều prompt mở đầu giống nhau, không chắc video nào của cảnh này "
                                      "nên tool không tải. Mở Muse để tự tải đúng video.")
                break
        if not found:
            raise MuseFailure("Không thấy prompt của tác vụ này trong cuộc trò chuyện Muse đã lưu.")
        files_before = set(self.downloads.iterdir())
        try:
            card = self.wait_for_card(marker, set(), timeout)
        except MuseFailure as error:
            if error.pending:
                raise MuseFailure("Muse vẫn chưa xong video này. Đợi thêm rồi bấm ⇩ Lấy video lần nữa.", pending=True) from None
            raise
        return self.download_card(card, files_before, True, marker)

    muse_said = ""  # câu trả lời / thông báo gần nhất của Muse khi đang chờ video
    strict_match = False  # nút ⇩ Lấy video: sau prompt này có thể đã có prompt khác mở đầu giống hệt, không được đoán

    def same_start_count(self, marker):
        """Số tin nhắn trong cuộc trò chuyện có chứa đoạn mở đầu này."""
        return int(self.driver.execute_script(r"""
const marker=arguments[0], log=document.querySelector('[role="log"]');
return log ? [...log.querySelectorAll('p,span,div')].filter(e=>e.childElementCount===0
  && (e.innerText||'').replace(/\s+/g,' ').includes(marker)).length : 0;
""", marker) or 0)

    # Cuộc trò chuyện Muse rất dài (mọi prompt của tài khoản nằm chung): tin nhắn cũ chỉ được tải khi cuộn lên.
    JS_FIND_OR_SCROLL = r"""
const marker=arguments[0];
const log=document.querySelector('[role="log"]');
if (!log) return 'wait';
if ([...log.querySelectorAll('p,span,div')].some(e=>e.childElementCount===0 && (e.innerText||'').replace(/\s+/g,' ').includes(marker))) return 'found';
let box=log;
while (box && box!==document.body && !(box.scrollHeight>box.clientHeight+20 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box=box.parentElement;
box=box && box!==document.body ? box : document.scrollingElement;
const before=box.scrollTop;
box.scrollTop=-1e7;  // khung chat Muse xếp ngược (đáy = 0, lên trên là số âm); khung thường thì trình duyệt tự dừng ở 0
return Math.abs(box.scrollTop-before)>1 ? 'scrolled' : 'top';
"""

    def find_in_history(self, marker, timeout=180):
        """Tìm prompt của tác vụ trong cuộc trò chuyện: cuộn dần lên để Muse tải tin nhắn cũ."""
        until, tops = time.monotonic() + timeout, 0
        while time.monotonic() < until:
            result = self.driver.execute_script(self.JS_FIND_OR_SCROLL, marker)
            if result == "found":
                return True
            tops = tops + 1 if result == "top" else 0
            if tops >= 6:  # đã ở đầu cuộc trò chuyện nhiều lần mà vẫn không có
                break
            time.sleep(1.5)
        return False

    JS_CARD_KEY = r"""
const c = arguments[0];
if (!c) return '';
const btns = c.querySelectorAll ? [...c.querySelectorAll("[role='button'][aria-label]")] : [];
for (const b of btns) {
  const lbl = (b.getAttribute('aria-label') || '').trim();
  if (/\.mp4($|[?#\s])/i.test(lbl)) return lbl;
}
const vids = (c.tagName && c.tagName.toLowerCase() === 'video') ? [c] : [...(c.querySelectorAll ? c.querySelectorAll('video') : [])];
for (const v of vids) {
  const s = v.currentSrc || v.getAttribute('src') || v.src || (v.querySelector('source[src]') && v.querySelector('source[src]').getAttribute('src')) || '';
  if (s) return s;
}
for (const b of btns) {
  const lbl = (b.getAttribute('aria-label') || '').trim();
  if (lbl && !/^(phát|play|tạm dừng|pause|tắt tiếng|bật tiếng|mute|unmute|toàn màn hình|fullscreen|trả lời|reply|chia sẻ|share|lưu|save|tùy chọn|tuỳ chọn|xem thêm|more)/i.test(lbl)) {
    return lbl;
  }
}
return '';
"""

    @staticmethod
    def card_key(card):
        """Định danh khung video: nhãn nút tải (thường chứa tên file .mp4), không có thì địa chỉ của video."""
        drv = getattr(card, "_driver", None)
        if getattr(drv, "engine_id", "") == "playwright":
            try:
                return drv.execute_script(MuseBrowser.JS_CARD_KEY, card) or ""
            except Exception:
                pass
        buttons = card.find_elements("css selector", "[role='button'][aria-label]")
        for b in buttons:
            lbl = (b.get_attribute("aria-label") or "").strip()
            if lbl.lower().endswith(".mp4"):
                return lbl
        videos = [card] if card.tag_name.lower() == "video" else card.find_elements("css selector", "video")
        for video in videos:
            source = video.get_attribute("currentSrc") or video.get_attribute("src") or ""
            if not source:
                inner = video.find_elements("css selector", "source[src]")
                source = inner[0].get_attribute("src") if inner else ""
            if source:
                return source
        if buttons and buttons[0].get_attribute("aria-label"):
            return buttons[0].get_attribute("aria-label")
        return ""

    BUSY_WAIT = 1800  # tối đa 30 phút chờ video trước của tài khoản xong
    BUSY_POLL = 1.0

    def wait_previous(self):
        """Muse chỉ nhận MỘT yêu cầu mỗi lúc trên một tài khoản (mọi prompt chung một cuộc trò chuyện): đang tạo video
        của prompt trước (nút Dừng) thì CHỜ xong rồi mới gửi, không báo lỗi. Quá lâu thì đưa prompt lại hàng đợi."""
        self.phase("Muse đang tạo video trước của tài khoản này · chờ xong rồi gửi prompt")
        until, refreshed = time.monotonic() + self.BUSY_WAIT, time.monotonic()
        while self.named("button", {"Dừng"}):
            if time.monotonic() >= until:
                raise MuseFailure("Muse vẫn đang tạo video trước của tài khoản này sau 30 phút; prompt chưa gửi, tool đưa lại "
                                  "hàng đợi.", unsent=True)
            self._wait_push(self.BUSY_POLL)
            if time.monotonic() - refreshed >= 60:  # tải lại trang để thấy trạng thái mới của cuộc trò chuyện
                refreshed = time.monotonic()
                try:
                    self.new_chat()
                except Exception:
                    pass
        self.phase("Chuẩn bị gửi prompt")

    JS_PREFLIGHT_STATE = r"""
const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const accName = el => {
  const aria = clean(el.getAttribute && el.getAttribute('aria-label'));
  if (aria) return aria;
  const lb = clean(el.getAttribute && el.getAttribute('aria-labelledby'));
  if (lb) {
    const joined = clean(lb.split(/\s+/).map(id => document.getElementById(id)).filter(Boolean).map(n => clean(n.innerText || n.textContent)).join(' '));
    if (joined) return joined;
  }
  if (el.labels && el.labels.length) {
    const lbl = clean([...el.labels].map(n => clean(n.innerText || n.textContent)).join(' '));
    if (lbl) return lbl;
  }
  const tag = (el.tagName || '').toLowerCase();
  const role = clean(el.getAttribute && el.getAttribute('role')).toLowerCase();
  if (tag === 'input' || tag === 'textarea' || role === 'textbox' || el.isContentEditable) {
    return clean((el.getAttribute && (el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || el.getAttribute('title'))) || '');
  }
  return clean(el.innerText || (el.getAttribute && (el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('placeholder'))) || el.textContent || '');
};
const alerts = [...document.querySelectorAll("[role='alert'],[role='status']")]
  .filter(vis).map(e => e.innerText || e.textContent || '').join(' ').toLowerCase();
const quotaText = [...document.querySelectorAll('[role="alert"],[role="dialog"],[role="status"],[aria-live="assertive"]')]
  .filter(e => !e.closest('[role="log"]')).map(e => e.innerText || '').join(' ').slice(0, 3000);
let hasStop = false;
for (const b of document.querySelectorAll('button')) {
  if (vis(b) && accName(b) === 'Dừng') { hasStop = true; break; }
}
let composer = null;
const boxCands = [...document.querySelectorAll("textarea,input:not([type='file']):not([type='hidden']):not([type='checkbox']):not([type='radio']),[role='textbox'],[contenteditable='true']")].filter(vis);
composer = boxCands.find(e => accName(e) === 'Nhắn tin') ||
           boxCands.find(e => /^(nhắn tin|nhập tin nhắn|hỏi bất cứ điều gì|message|ask anything|write a message)/i.test(accName(e))) || null;
if (!composer) {
  const formBoxes = boxCands.filter(e => (e.isContentEditable || (e.tagName || '').toLowerCase() === 'textarea') && !e.closest('[role="log"],aside,nav,[role="dialog"]') && (e.closest('form') || e.closest('main')));
  if (formBoxes.length === 1) composer = formBoxes[0];
}
let attCount = 0;
if (composer) {
  let host = composer.closest('form') || composer.parentElement;
  for (let i = 0; i < 4 && host && host.parentElement && !host.querySelector('img,[data-testid*="attachment"]'); i++) host = host.parentElement;
  if (host) {
    attCount = [...host.querySelectorAll('img')].filter(e => vis(e) && e.getBoundingClientRect().width >= 24).length;
  }
}
const cardKey = c => {
  if (!c) return '';
  const btns = c.querySelectorAll ? [...c.querySelectorAll("[role='button'][aria-label]")] : [];
  for (const b of btns) {
    const lbl = (b.getAttribute('aria-label') || '').trim();
    if (/\.mp4($|[?#\s])/i.test(lbl)) return lbl;
  }
  const vids = (c.tagName && c.tagName.toLowerCase() === 'video') ? [c] : [...(c.querySelectorAll ? c.querySelectorAll('video') : [])];
  for (const v of vids) {
    const s = v.currentSrc || v.getAttribute('src') || v.src || (v.querySelector('source[src]') && v.querySelector('source[src]').getAttribute('src')) || '';
    if (s) return s;
  }
  for (const b of btns) {
    const lbl = (b.getAttribute('aria-label') || '').trim();
    if (lbl && !/^(phát|play|tạm dừng|pause|tắt tiếng|bật tiếng|mute|unmute|toàn màn hình|fullscreen|trả lời|reply|chia sẻ|share|lưu|save|tùy chọn|tuỳ chọn|xem thêm|more)/i.test(lbl)) return lbl;
  }
  return '';
};
let cards = [...document.querySelectorAll("[role='log'][aria-label='Tin nhắn chat'] [data-testid='hatch-chat-attachment-presentation-video']")];
if (!cards.length) cards = [...document.querySelectorAll("[role='log'] video")];
if (!cards.length) cards = [...document.querySelectorAll("main video")];
const keys = cards.map(cardKey).filter(Boolean);
return [alerts, quotaText, hasStop, attCount, keys, composer];
"""

    def generate(self, prompt, job_id, before_submit, automatic=True, timeout=1800, images=None, spec="", refs=""):
        fast_preflight = self._is_playwright_driver() and not any(
            k in self.__dict__ for k in ("guard", "quota_notice", "named", "composer", "clear_attachments", "video_cards")
        )
        preflight_done = False
        box = None
        before = set()
        if fast_preflight:
            try:
                pf = self.driver.execute_script(self.JS_PREFLIGHT_STATE)
            except Exception:
                pf = None
            if isinstance(pf, list) and len(pf) == 6:
                alert_text, quota_text, has_stop, att_count, card_keys, box = pf
                alert_text = str(alert_text or "")
                if any(t in alert_text for t in ("captcha", "verify you are human", "xác minh bạn là con người")):
                    raise MuseFailure("Muse yêu cầu xác minh. Mở phiên Muse để xử lý.", state="attention")
                if any(t in alert_text for t in ("too many requests", "rate limit", "quá nhiều yêu cầu", "hết credit", "không đủ credit")):
                    raise MuseFailure("Muse báo giới hạn hoặc hết credit. Tài khoản đã tạm dừng; kiểm tra trên Muse.")
                quota_text = str(quota_text or "")
                if account_quota(quota_text):
                    q_until = quota_reset(quota_text)
                    when = time.strftime("%d/%m", time.localtime(q_until)) if q_until else ""
                    raise MuseFailure(
                        f"Tài khoản Muse hết hạn mức tạo video{f' (đặt lại {when})' if when else ''}. Tool chuyển prompt sang tài khoản khác.",
                        "limited",
                        kind="quota",
                        until=q_until,
                        unsent=True,
                    )
                if has_stop:
                    self.wait_previous()
                    box = self.composer()
                    card_keys = [self.card_key(c) for c in self.video_cards()]
                    att_count = self.attachments(box)["count"] if box else 0
                if not box:
                    raise MuseFailure("Phiên đăng nhập đã hết hạn hoặc ô prompt thay đổi.", state="attention")
                if att_count:
                    self.clear_attachments()
                    box = self.composer()
                    if not box:
                        raise MuseFailure("Phiên đăng nhập đã hết hạn hoặc ô prompt thay đổi.", state="attention")
                if images:
                    self.phase("Đang tải ảnh nhân vật lên Muse")
                    self.attach_images(images)
                    box = self.wait(self.composer, 10, "Ảnh đã chọn nhưng không tìm thấy lại ô prompt trên Muse.")
                    card_keys = [self.card_key(c) for c in self.video_cards()]
                before = {k for k in (card_keys or []) if k}
                preflight_done = True
        if not preflight_done:
            self.guard()
            notice = self.quota_notice()
            if notice:  # hết hạn mức trước khi gửi: prompt chưa tới Muse
                notice.unsent = True
                raise notice
            if self.named("button", {"Dừng"}):
                self.wait_previous()
            box = self.composer()
            if not box:
                raise MuseFailure("Phiên đăng nhập đã hết hạn hoặc ô prompt thay đổi.", state="attention")
            self.clear_attachments()  # không gửi kèm ảnh còn sót của prompt trước
            if images:
                self.phase("Đang tải ảnh nhân vật lên Muse")
                self.attach_images(images)
                box = self.wait(self.composer, 10, "Ảnh đã chọn nhưng không tìm thấy lại ô prompt trên Muse.")
            before = {self.card_key(c) for c in self.video_cards()}
        files_before = set(self.downloads.iterdir())
        if hasattr(self.driver, "mark_page_media_baseline"):
            self.driver.mark_page_media_baseline()
        # Dấu nhận dạng + kiểm tra ô nhập theo ĐÚNG chữ gửi đi: phần đầu «SCENE … | Duration …» đã bị bỏ khỏi tin nhắn,
        # so với prompt gốc thì không bao giờ khớp → tool tưởng Muse gõ thiếu và không bấm gửi.
        request = compose_request(prompt, refs=refs if images else "")
        marker = prompt_marker(request)
        with self.exclusive():  # tab khác không được chen vào giữa lúc gõ và gửi prompt
            self.type_and_send(box, request, request, marker, images, before_submit, automatic)
        return self.finish_generation(marker, before, files_before, automatic, timeout)

    JS_CHECK_PROMPT_SUBMITTED = r"""
const box = arguments[0], marker = String(arguments[1] || '').replace(/\s+/g, ' ').trim();
const shortMarker = marker.slice(0, 32);
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
for (const b of document.querySelectorAll("button,[role='button']")) {
  if (!vis(b)) continue;
  const lbl = ((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') + ' ' + (b.innerText || '')).replace(/\s+/g, ' ').trim();
  if (/(?:^|\b)(dừng|dừng tạo|dừng phản hồi|stop|stop generating|stop response)(?:\b|$)/i.test(lbl)) return true;
}
if (shortMarker) {
  for (const log of document.querySelectorAll('[role="log"]')) {
    const logTxt = (log.innerText || log.textContent || '').replace(/\s+/g, ' ');
    if (logTxt.includes(shortMarker)) return true;
  }
  const mainEl = document.querySelector('main');
  if (mainEl) {
    for (const turn of mainEl.querySelectorAll('[data-message-turn-id],[data-message-role],article,p')) {
      if (box && (turn === box || turn.contains(box) || box.contains(turn))) continue;
      if (turn.closest && turn.closest('form')) continue;
      const t = (turn.innerText || turn.textContent || '').replace(/\s+/g, ' ');
      if (t.includes(shortMarker)) return true;
    }
  }
}
if (!box || !box.isConnected) return true;
const boxTxt = ([box.value, box.innerText, box.textContent].filter(Boolean).join(' ')).replace(/\s+/g, ' ').trim();
if (!boxTxt) return true;
if (shortMarker && boxTxt.length < Math.min(32, shortMarker.length)) return true;
if (shortMarker && !boxTxt.includes(shortMarker)) return true;
return false;
"""

    JS_FIND_SEND_BUTTON = r"""
const box = arguments[0];
if (!box) return null;
const vis = e => {
  if (!e || e.disabled || e.getAttribute('aria-disabled') === 'true') return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
const partsOf = b => {
  const svgArias = [...b.querySelectorAll('[aria-label]')].map(n => clean(n.getAttribute('aria-label')));
  return [clean(b.getAttribute('aria-label')), clean(b.getAttribute('title')), ...svgArias, clean(b.innerText), clean(b.textContent)].filter(Boolean);
};
const labelOf = b => [...new Set(partsOf(b))].join(' ');
const isStopIcon = b => {
  const svg = b.querySelector && b.querySelector('svg');
  if (!svg) return false;
  const rects = [...svg.querySelectorAll('rect')];
  const paths = [...svg.querySelectorAll('path,polygon,polyline,line')];
  return rects.length === 1 && paths.length === 0;
};
const isExcluded = (lbl, b) => /đính kèm|attach|upload|tải lên|tải ảnh|thêm ảnh|thêm tệp|add (photo|image|file)|mic|thoại|voice|audio|emoji|biểu cảm|dừng|stop|hủy|huỷ|cancel|mới|new chat|xóa|xoá|remove|clear|tạo ảnh|imagine/i.test(lbl) || (b && isStopIcon(b));
const isSendPart = s => /^(gửi|gửi tin nhắn|send|send message|submit|enter)$/i.test(s) || /\b(gửi tin nhắn|send message)\b/i.test(s);
const isSendButton = b => {
  const full = labelOf(b);
  if (isExcluded(full, b)) return false;
  return partsOf(b).some(isSendPart) || /\b(gửi|send|submit)\b/i.test(full);
};

let host = box.closest('form');
if (!host) {
  host = box.parentElement;
  for (let i = 0; i < 6 && host && host.parentElement; i++) {
    if (host.querySelectorAll("button,[role='button']").length >= 1) {
      const r = host.getBoundingClientRect();
      if (r.height <= 360) break;
    }
    host = host.parentElement;
  }
}
const roots = [box.closest('form'), host, host && host.parentElement].filter(Boolean);
for (const root of roots) {
  if (root.getAttribute && root.getAttribute('role') === 'log') continue;
  const btns = [...root.querySelectorAll("button,[role='button']")].filter(b => vis(b) && b !== box && !box.contains(b));
  const byType = btns.find(b => (b.getAttribute('type') || '').toLowerCase() === 'submit' && !isExcluded(labelOf(b), b));
  if (byType) return byType;
  const byName = btns.find(isSendButton);
  if (byName) return byName;
}
if (host && (!host.getAttribute || host.getAttribute('role') !== 'log')) {
  const boxRect = box.getBoundingClientRect();
  const cands = [...host.querySelectorAll("button,[role='button']")]
    .filter(b => vis(b) && b !== box && !box.contains(b) && !isExcluded(labelOf(b), b))
    .filter(b => {
      const br = b.getBoundingClientRect();
      return br.left >= boxRect.left + Math.min(40, boxRect.width * 0.25) || br.top >= boxRect.bottom - 8;
    });
  if (cands.length) {
    cands.sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right);
    return cands[0];
  }
}
return null;
"""

    def _verify_prompt_submitted(self, box, marker, timeout_s=0.45):
        deadline = time.monotonic() + max(0.05, float(timeout_s))
        while True:
            self._clear_push()
            try:
                if self.driver.execute_script(self.JS_CHECK_PROMPT_SUBMITTED, box, marker):
                    return True
            except Exception:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self._wait_push(min(0.1, max(0.03, remaining)))

    def _click_composer_send_button(self, box):
        try:
            send_btn = self.driver.execute_script(self.JS_FIND_SEND_BUTTON, box)
        except Exception:
            send_btn = None
        if not send_btn:
            return False
        try:
            send_btn.click()
            return True
        except Exception:
            try:
                self.driver.execute_script("arguments[0].click();", send_btn)
                return True
            except Exception:
                return False

    def type_and_send(self, box, request, prompt, marker, images, before_submit, automatic):
        from selenium.webdriver.common.keys import Keys

        from .playwright_driver import action_chains

        is_pw = self._is_playwright_driver()
        self.close_promo()
        if is_pw and hasattr(self.driver, "bring_active_page_to_front"):
            try:
                self.driver.bring_active_page_to_front()
            except Exception:
                pass

        def type_into(box):
            box.clear()
            box.click()
            for index, line in enumerate(request.split("\n")):
                if index:
                    # Plain newlines in send_keys can trigger the chat's submit handler.
                    action_chains(self.driver).key_down(Keys.SHIFT).send_keys(Keys.ENTER).key_up(Keys.SHIFT).perform()
                if line:
                    box.send_keys(line)

        def read_entered(target_box):
            return self.driver.execute_script(
                "const e=arguments[0]; return [e.value,e.innerText,e.textContent].filter(Boolean).join('\\n')",
                target_box,
            )

        flat = lambda text: re.sub(r"\s+", " ", str(text or "")).strip()  # ô nhập có thể đổi cách xuống dòng
        fast_filled = False
        if is_pw and hasattr(self.driver, "fill_multiline_fast"):
            fast_filled = bool(self.driver.fill_multiline_fast(box, request))
        if not fast_filled:
            try:
                type_into(box)
            except Exception as error:  # Muse vẽ lại ô nhập giữa lúc gõ (stale element): lấy lại ô nhập, gõ lại từ đầu (chưa gửi)
                if "stale" not in f"{type(error).__name__} {error}".lower():
                    raise
                box = self.wait(self.composer, 10, "Muse vẽ lại ô nhập khi đang gõ prompt. Chưa gửi yêu cầu.")
                type_into(box)
        entered_text = read_entered(box)
        if fast_filled and (flat(marker) not in flat(entered_text) or flat(prompt) not in flat(entered_text)):
            # Nếu React/Lexical vẽ lại ô nhập khi điền nhanh thì gõ lại bằng đường truyền thống rồi kiểm tra lại.
            box = self.wait(self.composer, 10, "Muse vẽ lại ô nhập khi đang gõ prompt. Chưa gửi yêu cầu.")
            type_into(box)
            entered_text = read_entered(box)
        if flat(marker) not in flat(entered_text) or flat(prompt) not in flat(entered_text):
            raise MuseFailure("Muse không hiển thị đầy đủ prompt trong ô nhập. Chưa gửi yêu cầu.")
        attached = self.attachments(box)
        if attached["count"] != len(images or []) or attached["busy"]:
            raise MuseFailure(f"Ô nhập Muse có {attached['count']} ảnh đính kèm nhưng prompt cần {len(images or [])} ảnh"
                              f"{' (ảnh vẫn đang tải)' if attached['busy'] else ''}. Chưa gửi yêu cầu.")
        # Record intent only after verifying the text is present, immediately before it can be submitted.
        before_submit()
        if automatic:
            box.send_keys(Keys.ENTER)
            if is_pw and not self._verify_prompt_submitted(box, marker, timeout_s=2.5):
                # Dự phòng 1: bấm trực tiếp nút Gửi (Send) cạnh ô Nhắn tin nếu phím Enter bị chặn hoặc Lexical chưa gửi.
                self._click_composer_send_button(box)
                if not self._verify_prompt_submitted(box, marker, timeout_s=2.5):
                    # Dự phòng 2: focus lại đúng ô nhập hiện tại rồi gửi Enter + nút Gửi thêm một lần.
                    fresh_box = self.composer() or box
                    try:
                        fresh_box.click()
                        fresh_box.send_keys(Keys.ENTER)
                    except Exception:
                        pass
                    if not self._verify_prompt_submitted(fresh_box, marker, timeout_s=2.0):
                        self._click_composer_send_button(fresh_box)
                        if not self._verify_prompt_submitted(fresh_box, marker, timeout_s=3.0):
                            raise MuseFailure(
                                "Muse chưa nhận lệnh gửi prompt (ô nhập vẫn còn nguyên nội dung). Tool tự đưa lại hàng đợi để gửi lại.",
                                unsent=True,
                            )

    def answer_question(self):
        """Gõ câu trả lời đồng ý vào ô chat của Muse và gửi. True nếu đã gửi."""
        from selenium.webdriver.common.keys import Keys
        try:
            with self.exclusive():
                box = self.composer()
                if not box:
                    return False
                box.clear()
                box.click()
                box.send_keys(AUTO_REPLY)
                box.send_keys(Keys.ENTER)
                if self._is_playwright_driver() and not self._verify_prompt_submitted(box, AUTO_REPLY_TAG, timeout_s=0.4):
                    self._click_composer_send_button(box)
            return True
        except Exception:
            return False

    def finish_generation(self, marker, before, files_before, automatic, timeout):
        self.phase("Muse đang tạo video" if automatic else "Prompt đã điền; bấm Gửi trên cửa sổ Muse")
        new_card = self.wait_for_card(marker, before, timeout)
        return self.download_card(new_card, files_before, automatic, marker)

    # Phần cuộc trò chuyện THUỘC tác vụ này: sau dòng "Mã tác vụ: <id>" và trước "Mã tác vụ:" của tác vụ kế tiếp
    # (nhiều prompt có thể nằm chung một cuộc trò chuyện Muse).
    JS_IN_SEGMENT = r"""
const node=arguments[0], marker=arguments[1];
const root=node.closest('[role="log"]') || document;
const turn=node.closest('[data-message-turn-id]');
if (turn) {
  const id=turn.getAttribute('data-message-turn-id');
  const parts=[...root.querySelectorAll('[data-message-turn-id]')].filter(e=>e.getAttribute('data-message-turn-id')===id);
  const text=parts.map(e=>e.innerText||'').join('\n');
  if (marker.startsWith('Mã tác vụ:') && text.includes('Mã tác vụ:')) return text.includes(marker);
}
const leaves=[...root.querySelectorAll('p,div,span')].filter(e => e.childElementCount===0 && (e.innerText||'').includes('Mã tác vụ:'));
const follows=(a,b)=>Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
if (!marker.startsWith('Mã tác vụ:')) {
  const shortM = marker.slice(0, 48);
  let own=[...root.querySelectorAll('p,div,span')].filter(e => e.childElementCount===0 && (e.innerText||'').replace(/\s+/g,' ').includes(marker)).pop();
  if (!own && shortM) {
    own=[...root.querySelectorAll('[data-message-turn-id],p,div,span')].filter(e => !e.contains(node) && ((e.innerText||'').replace(/\s+/g,' ').includes(marker) || (e.innerText||'').replace(/\s+/g,' ').includes(shortM))).pop();
  }
  if (!own || !follows(own,node)) return false;
  const myTurn=own.closest('[data-message-turn-id]');
  if (myTurn) {
    const role=myTurn.getAttribute('data-message-role');
    const sameKind=t => role ? t.getAttribute('data-message-role')===role : t.className===myTurn.className;
    const later=[...root.querySelectorAll('[data-message-turn-id]')].filter(t => t!==myTurn && !t.contains(node)
      && sameKind(t) && t.getAttribute('data-message-turn-id')!==myTurn.getAttribute('data-message-turn-id')
      && !(t.innerText||'').includes('Đồng ý, hãy tạo video ngay')
      // câu nhắn tay ngắn («bạn tạo đi») không phải prompt mới; prompt tool gửi luôn dài hơn vì có câu dặn tiếng Anh
      && (t.innerText || '').replace(/^\s*(Bạn|You):/, '').replace(/\s+/g, ' ').trim().length >= 40
      && follows(myTurn,t) && follows(t,node));
    if (later.length) return false;
  }
  return !leaves.some(e => follows(own,e) && follows(e,node));
}
const mine=leaves.filter(e => e.innerText.includes(marker)).pop();
if (!mine || !(mine.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
return !leaves.some(e => e!==mine && !e.innerText.includes(marker)
  && (mine.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING)
  && (e.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING));
"""

    JS_POLL_WAIT_STATE = r"""
const marker = arguments[0], beforeSet = new Set(arguments[1] || []);
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const alerts = [...document.querySelectorAll("[role='alert'],[role='status']")]
  .filter(vis)
  .map(e => e.innerText || e.textContent || '')
  .join(' ')
  .toLowerCase();
const cardKey = c => {
  if (!c) return '';
  const btns = c.querySelectorAll ? [...c.querySelectorAll("[role='button'][aria-label]")] : [];
  for (const b of btns) {
    const lbl = (b.getAttribute('aria-label') || '').trim();
    if (/\.mp4($|[?#\s])/i.test(lbl)) return lbl;
  }
  const vids = (c.tagName && c.tagName.toLowerCase() === 'video') ? [c] : [...(c.querySelectorAll ? c.querySelectorAll('video') : [])];
  for (const v of vids) {
    const s = v.currentSrc || v.getAttribute('src') || v.src || (v.querySelector('source[src]') && v.querySelector('source[src]').getAttribute('src')) || '';
    if (s) return s;
  }
  const fkeys = /^(download_url|browser_native_hd_url|playable_url_quality_hd|hd_src_no_ratelimit|hd_src|video_delivery_url|original_url|playable_url|browser_native_sd_url|sd_src|video_url|progressive_url)$/i;
  let cur = c;
  for (let d = 0; d < 6 && cur; d++) {
    try {
      for (const rk of Object.keys(cur)) {
        if (!rk.startsWith('__reactProps$') && !rk.startsWith('__reactFiber$')) continue;
        const stack = [cur[rk]];
        const seen = new Set();
        let steps = 0;
        while (stack.length && steps < 80) {
          const obj = stack.pop();
          steps += 1;
          if (!obj || typeof obj !== 'object' || seen.has(obj)) continue;
          seen.add(obj);
          for (const fk of Object.keys(obj)) {
            const val = obj[fk];
            if (typeof val === 'string' && /^https?:\/\//i.test(val) && !/\/(sticker|emoji|avatar|onboarding)\b/i.test(val)
                && (fkeys.test(fk) || /\.(mp4|webm|m3u8)($|[?#])/i.test(val))) {
              return val;
            }
            if (val && typeof val === 'object' && steps < 60
                && (fk === 'videoData' || fk === 'video' || fk === 'attachment' || fk === 'media' || fk === 'memoizedProps' || fk === 'children' || Array.isArray(val))) {
              stack.push(val);
            }
          }
        }
      }
    } catch (_) {}
    cur = cur.parentElement;
  }
  for (const b of btns) {
    const lbl = (b.getAttribute('aria-label') || '').trim();
    if (lbl && !/^(phát|play|tạm dừng|pause|tắt tiếng|bật tiếng|mute|unmute|toàn màn hình|fullscreen|trả lời|reply|chia sẻ|share|lưu|save|tải xuống|download|tùy chọn|tuỳ chọn|xem thêm|more)/i.test(lbl)) return lbl;
  }
  return '';
};
const inSegment = node => {
  const root = node.closest('[role="log"]') || document;
  const turn = node.closest('[data-message-turn-id]');
  if (turn) {
    const id = turn.getAttribute('data-message-turn-id');
    const parts = [...root.querySelectorAll('[data-message-turn-id]')].filter(e => e.getAttribute('data-message-turn-id') === id);
    const text = parts.map(e => e.innerText || '').join('\n');
    if (marker.startsWith('Mã tác vụ:') && text.includes('Mã tác vụ:')) return text.includes(marker);
  }
  const leaves = [...root.querySelectorAll('p,div,span')].filter(e => e.childElementCount === 0 && (e.innerText || '').includes('Mã tác vụ:'));
  const follows = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  if (!marker.startsWith('Mã tác vụ:')) {
    const shortM = marker.slice(0, 48);
    let own = [...root.querySelectorAll('p,div,span')].filter(e => e.childElementCount === 0 && (e.innerText || '').replace(/\s+/g, ' ').includes(marker)).pop();
    if (!own && shortM) {
      own = [...root.querySelectorAll('[data-message-turn-id],p,div,span')].filter(e => !e.contains(node) && ((e.innerText || '').replace(/\s+/g, ' ').includes(marker) || (e.innerText || '').replace(/\s+/g, ' ').includes(shortM))).pop();
    }
    if (!own || !follows(own, node)) return false;
    const myTurn = own.closest('[data-message-turn-id]');
    if (myTurn) {
      const role = myTurn.getAttribute('data-message-role');
      const sameKind = t => role ? t.getAttribute('data-message-role') === role : t.className === myTurn.className;
      const later = [...root.querySelectorAll('[data-message-turn-id]')].filter(t => t !== myTurn && !t.contains(node)
        && sameKind(t) && t.getAttribute('data-message-turn-id') !== myTurn.getAttribute('data-message-turn-id')
        && !(t.innerText || '').includes('Đồng ý, hãy tạo video ngay')
        // câu nhắn tay ngắn («bạn tạo đi») không phải prompt mới; prompt tool gửi luôn dài hơn vì có câu dặn tiếng Anh
        && (t.innerText || '').replace(/^\s*(Bạn|You):/, '').replace(/\s+/g, ' ').trim().length >= 40
        && follows(myTurn, t) && follows(t, node));
      if (later.length) return false;
    }
    return !leaves.some(e => follows(own, e) && follows(e, node));
  }
  const mine = leaves.filter(e => e.innerText.includes(marker)).pop();
  if (!mine || !(mine.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
  return !leaves.some(e => e !== mine && !e.innerText.includes(marker)
    && (mine.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING)
    && (e.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING));
};
const cards = (() => {
  let list = [...document.querySelectorAll("[role='log'][aria-label='Tin nhắn chat'] [data-testid='hatch-chat-attachment-presentation-video']")];
  if (!list.length) list = [...document.querySelectorAll("[role='log'] video")];
  if (!list.length) list = [...document.querySelectorAll("main video")];
  return list;
})();
const hasNetMedia = Boolean(arguments[2]);
let found = null;
for (let idx = 0; idx < cards.length; idx++) {
  const c = cards[idx];
  try {
    let k = cardKey(c);
    if (!k && hasNetMedia) {
      const hasVideoTag = (c.tagName || '').toLowerCase() === 'video' || Boolean(c.querySelector && c.querySelector('video'));
      const rect = c.getBoundingClientRect ? c.getBoundingClientRect() : {width: 0, height: 0};
      if (hasVideoTag && rect.width >= 40 && rect.height >= 40) {
        const turn = c.closest && c.closest('[data-message-turn-id]');
        k = (turn && turn.getAttribute('data-message-turn-id')) || c.id || ('__net_mp4_ready_' + idx);
      }
    }
    if (k && !beforeSet.has(k) && inSegment(c)) { found = c; break; }
  } catch (e) {}
}
if (found) return [alerts, '', '', found];
let reply = '';
const shortReplyMarker = marker.slice(0, 48);
for (const log of document.querySelectorAll('[role="log"]')) {
  const ps = [...log.querySelectorAll('p,div[dir="auto"]')];
  let idx = -1;
  ps.forEach((p, k) => {
    const t = (p.innerText || '').replace(/\s+/g, ' ');
    if (t.includes(marker) || (shortReplyMarker && t.includes(shortReplyMarker))) idx = k;
  });
  if (idx >= 0) {
    const rest = ps.slice(idx + 1), next = rest.findIndex(p => (p.innerText || '').includes('Mã tác vụ:'));
    reply = (next >= 0 ? rest.slice(0, next) : rest).map(p => p.innerText || '').join(' ').slice(0, 4000);
    break;
  }
}
const quotaText = [...document.querySelectorAll('[role="alert"],[role="dialog"],[role="status"],[aria-live="assertive"]')]
  .filter(e => !e.closest('[role="log"]'))
  .map(e => e.innerText || '')
  .join(' ')
  .slice(0, 3000);
return [alerts, reply, quotaText, null];
"""

    WAIT_STALL_REFRESH_SECONDS = 90.0

    def wait_for_card(self, marker, before, timeout):
        """Chờ video MỚI nằm sau prompt có mã tác vụ này. Trên Playwright dùng Event-Driven Push (MutationObserver + Network) 0ms."""
        until = time.monotonic() + timeout
        new_card = None
        seen_url = None
        last_reply, reply_since, answered = None, time.monotonic(), 0
        last_refresh = time.monotonic()
        is_pw = self._is_playwright_driver()
        has_net_tracker = is_pw and hasattr(self.driver, "new_page_media_urls")
        before_list = list(before)

        def _maybe_refresh_stalled():
            nonlocal last_refresh, reply_since
            now = time.monotonic()
            stall_limit = max(5.0, float(self.WAIT_STALL_REFRESH_SECONDS))
            if now - reply_since < stall_limit or now - last_refresh < stall_limit:
                return False
            if not hasattr(self.driver, "refresh"):
                return False
            try:
                cur_url = str(getattr(self.driver, "current_url", "") or "")
            except Exception:
                cur_url = ""
            if "/c/" not in cur_url and "/chat/" not in cur_url:
                return False
            try:
                if self.named("button", {"Dừng", "Stop"}):
                    return False
            except Exception:
                pass
            last_refresh = now
            reply_since = now
            self.phase("Muse phản hồi chậm; tự tải lại trang để kiểm tra video")
            try:
                if hasattr(self.driver, "mark_page_media_baseline"):
                    self.driver.mark_page_media_baseline()
                self.driver.refresh()
            except Exception:
                return False
            return True

        while time.monotonic() < until:
            try:  # báo địa chỉ cuộc trò chuyện (đổi sau khi gửi) để Chrome có tắt ngang vẫn mở lại lấy được video
                url = self.driver.current_url
                if url != seen_url:
                    seen_url = url
                    self.url_seen(url)
            except Exception:
                pass
            if is_pw:
                self._clear_push()
                has_net_media = bool(self.driver.new_page_media_urls()) if has_net_tracker else False
                polled = None
                try:
                    polled = self.driver.execute_script(self.JS_POLL_WAIT_STATE, marker, before_list, has_net_media)
                except Exception:
                    polled = None
                if isinstance(polled, list) and len(polled) == 4:
                    alert_text, reply, quota_text, found_card = polled
                    alert_text = str(alert_text or "")
                    if any(t in alert_text for t in ("captcha", "verify you are human", "xác minh bạn là con người")):
                        raise MuseFailure("Muse yêu cầu xác minh. Mở phiên Muse để xử lý.", state="attention")
                    if any(t in alert_text for t in ("too many requests", "rate limit", "quá nhiều yêu cầu", "hết credit", "không đủ credit")):
                        raise MuseFailure("Muse báo giới hạn hoặc hết credit. Tài khoản đã tạm dừng; kiểm tra trên Muse.")
                    if found_card is not None:
                        new_card = found_card
                        break
                    reply = str(reply or "")
                    self.muse_said = reply if account_quota(reply) else str(quota_text or "")
                    problem = reply_problem(reply.split(AUTO_REPLY_TAG)[-1] if AUTO_REPLY_TAG in reply else reply)
                    if problem:
                        raise MuseFailure(*problem)
                    quota_text = str(quota_text or "")
                    if account_quota(quota_text):
                        q_until = quota_reset(quota_text)
                        when = time.strftime("%d/%m", time.localtime(q_until)) if q_until else ""
                        raise MuseFailure(f"Tài khoản Muse hết hạn mức tạo video{f' (đặt lại {when})' if when else ''}. Tool chuyển prompt "
                                          "sang tài khoản khác.", "limited", kind="quota", until=q_until)
                    if reply != last_reply:
                        last_reply, reply_since = reply, time.monotonic()
                    elif (needs_answer(reply) and time.monotonic() - reply_since >= 8 and answered < AUTO_REPLY_MAX
                          and not self.named("button", {"Dừng", "Stop"})):
                        if self.answer_question():
                            answered += 1
                            self.phase(f"Muse hỏi lại — tool đã tự trả lời đồng ý (lần {answered}), Muse tạo tiếp")
                            last_reply, reply_since = None, time.monotonic()
                    else:
                        _maybe_refresh_stalled()
                    # Event-Driven Push: thức dậy ngay (<16ms) khi DOM biến đổi hoặc gói tin .mp4 vừa về trình duyệt.
                    self._wait_push(1.0)
                    continue
            self.guard()
            for card in self.video_cards():
                try:
                    key = self.card_key(card)
                    if not key or key in before:
                        continue
                    # Chỉ nhận video nằm trong phần trò chuyện của đúng tác vụ này.
                    if self.driver.execute_script(self.JS_IN_SEGMENT, card, marker):
                        new_card = card
                        break
                except Exception:
                    # Muse vẽ lại khung video khi video đang tải (khung xám → video): khung cũ biến mất.
                    # Bỏ qua, lần quét sau lấy khung mới.
                    continue
            if new_card:
                break
            reply = self.reply_text(marker)
            self.muse_said = reply
            problem = reply_problem(reply.split(AUTO_REPLY_TAG)[-1] if AUTO_REPLY_TAG in reply else reply)
            if problem:
                raise MuseFailure(*problem)
            notice = self.quota_notice()
            if notice:
                raise notice
            # Muse hỏi lại: đợi Muse viết xong (chữ đứng yên ~8 giây, không còn nút Dừng) rồi tự trả lời đồng ý.
            if reply != last_reply:
                last_reply, reply_since = reply, time.monotonic()
            elif (needs_answer(reply) and time.monotonic() - reply_since >= 8 and answered < AUTO_REPLY_MAX
                  and not self.named("button", {"Dừng", "Stop"})):
                if self.answer_question():
                    answered += 1
                    self.phase(f"Muse hỏi lại — tool đã tự trả lời đồng ý (lần {answered}), Muse tạo tiếp")
                    last_reply, reply_since = None, time.monotonic()
            else:
                _maybe_refresh_stalled()
            time.sleep(0.5)
        if not new_card:
            self.write_video_debug()
            raise MuseFailure(f"Muse chưa trả video sau {timeout // 60} phút (prompt dài / 4K thường lâu hơn). "
                              "Không gửi lại; khi Muse làm xong, bấm ⇩ Lấy video để tải về.", pending=True)
        return new_card

    def relocate_card(self, marker, card):
        """Lấy lại khung video của tác vụ khi Muse đã vẽ lại khung (khung cũ không còn dùng được)."""
        for candidate in self.video_cards():
            try:
                if self.driver.execute_script(self.JS_IN_SEGMENT, candidate, marker):
                    return candidate
            except Exception:
                continue
        return card

    JS_CARD_MEDIA_INFO = r"""
const card = arguments[0], menuLabels = new Set((arguments[1] || []).map(s => String(s || '').trim().toLowerCase()));
if (!card) return {hasMenu: false, videoSrc: '', durationOk: false, totalCards: 0, fiberUrls: [], domUrls: [], blobReadable: false};
const hoverEl = el => {
  try {
    const r = el.getBoundingClientRect();
    const o = {bubbles: true, cancelable: true, view: window, clientX: r.x + Math.max(4, r.width / 2), clientY: r.y + Math.max(4, r.height / 2)};
    for (const t of ['pointerover', 'pointerenter', 'mouseover', 'mouseenter', 'mousemove']) {
      el.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, o));
    }
  } catch (e) {}
};
hoverEl(card);
const video = (card.tagName || '').toLowerCase() === 'video' ? card : (card.querySelector ? card.querySelector('video') : null);
let videoSrc = '', durationOk = false;
if (video) {
  try { if (!video.preload || video.preload === 'none') video.preload = 'metadata'; } catch (e) {}
  durationOk = Number.isFinite(video.duration) && video.duration > 0;
  videoSrc = video.currentSrc || video.getAttribute('src') || video.src || '';
  if (!videoSrc) {
    const inner = video.querySelector('source[src]');
    if (inner) videoSrc = inner.getAttribute('src') || inner.src || '';
  }
}
const blobReadable = Boolean(
  videoSrc && /^blob:/i.test(videoSrc) && window.__hanaBlobRegistry && window.__hanaBlobRegistry.has(videoSrc)
);
const btnLabel = b => {
  const svgA = [...b.querySelectorAll('[aria-label]')].map(n => n.getAttribute('aria-label') || '').join(' ');
  return ((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') + ' ' + svgA).trim().toLowerCase();
};
const isMenuBtn = b => {
  const lbl = btnLabel(b);
  if (/trả lời|reply|chia sẻ|share|cảm xúc|react|biểu cảm|phát|play|tạm dừng|pause|tắt tiếng|mute/i.test(lbl)) return false;
  if (lbl && (menuLabels.has((b.getAttribute('aria-label') || '').trim().toLowerCase()) ||
      /tùy chọn|tuỳ chọn|lựa chọn|thao tác|hành động khác|xem thêm|more options|more actions|^thêm$|^more$|khác/i.test(lbl))) {
    return true;
  }
  const haspop = (b.getAttribute('aria-haspopup') || '').toLowerCase();
  if (haspop === 'menu' || haspop === 'true' || haspop === 'dialog') return true;
  const txt = (b.innerText || b.textContent || '').trim();
  return txt === '···' || txt === '...' || txt === '⋯' || txt === '•••';
};
let host = card, hasMenu = false, turnRoot = card;
for (let i = 0; i < 16 && host && host.parentElement; i++) {
  host = host.parentElement;
  if ((host.getAttribute('role') || '') === 'log') break;
  turnRoot = host;
  hoverEl(host);
  const cands = [...host.querySelectorAll("button,[role='button']")].filter(isMenuBtn);
  if (cands.length >= 1) { hasMenu = true; break; }
}
const domUrls = [];
try {
  if (turnRoot && turnRoot.querySelectorAll) {
    for (const a of turnRoot.querySelectorAll('a[href]')) {
      const h = String(a.href || a.getAttribute('href') || '').trim();
      if (/^https?:\/\//i.test(h) && (a.hasAttribute('download') || /\.(mp4|webm|m3u8)($|[?#])/i.test(h))) {
        domUrls.push(h);
      }
    }
  }
} catch (e) {}

// Inspect React Fiber / Props on THIS video card & its turn wrapper for direct HD/download video URLs
const hdFiber = [], sdFiber = [], seenFiber = new Set();
const prioKeys = /^(download_url|browser_native_hd_url|playable_url_quality_hd|hd_src_no_ratelimit|hd_src|video_delivery_url|original_url)$/i;
const mediaKeys = /^(playable_url|browser_native_sd_url|sd_src|video_url|progressive_url|media_url|src|uri|url)$/i;
const isMediaUrl = (k, val) => {
  if (typeof val !== 'string' || !/^https?:\/\//i.test(val) || /\s/.test(val)) return false;
  if (/\/(sticker|emoji|avatar|onboarding)\b/i.test(val)) return false;
  if (prioKeys.test(k)) return 'hd';
  if (/\.(mp4|webm|m3u8)($|[?#])/i.test(val) || /mime_type=video_mp4|mime=video/i.test(val)) {
    return /hd|1080|4k|download/i.test(k + ' ' + val) ? 'hd' : 'sd';
  }
  if (mediaKeys.test(k) && /fbcdn\.net|cdninstagram\.com|muse\.ai|scontent|video/i.test(val) && !/\.(png|jpe?g|webp|gif|svg)($|[?#])/i.test(val)) {
    return 'sd';
  }
  return false;
};
try {
  const visited = new WeakSet();
  let visits = 0;
  const scanObj = (obj, depth) => {
    if (!obj || typeof obj !== 'object' || depth > 6 || visits > 320 || visited.has(obj)) return;
    if (obj.nodeType) return;
    visited.add(obj);
    visits += 1;
    const keys = Object.keys(obj);
    for (let i = 0; i < keys.length && i < 45; i++) {
      const k = keys[i];
      if (k === 'children' || k === '_owner' || k === 'stateNode' || k === 'return' || k === 'alternate') continue;
      let v;
      try { v = obj[k]; } catch (_) { continue; }
      const kind = isMediaUrl(k, v);
      if (kind && !seenFiber.has(v)) {
        seenFiber.add(v);
        if (kind === 'hd') hdFiber.push(v); else sdFiber.push(v);
      } else if (v && typeof v === 'object') {
        scanObj(v, depth + 1);
      }
    }
  };
  let el = video || card;
  for (let lv = 0; lv < 12 && el && el !== document.body; lv++) {
    if (el.getAttribute && el.getAttribute('role') === 'log') break;
    for (const pk of Object.keys(el)) {
      if (pk.startsWith('__reactProps$') || pk.startsWith('__reactEventHandlers$')) {
        scanObj(el[pk], 0);
      } else if (pk.startsWith('__reactFiber$')) {
        let fib = el[pk];
        for (let f = 0; f < 6 && fib && visits <= 320; f++) {
          if (fib.memoizedProps) scanObj(fib.memoizedProps, 0);
          fib = fib.return;
        }
      }
    }
    el = el.parentElement;
  }
} catch (e) {}

const allCards = document.querySelectorAll("[role='log'] video, main video");
return {
  hasMenu,
  videoSrc: String(videoSrc || ''),
  durationOk,
  totalCards: allCards.length || 1,
  fiberUrls: [...hdFiber, ...sdFiber].slice(0, 6),
  domUrls: domUrls.slice(0, 4),
  blobReadable
};
"""

    JS_FIND_CARD_MENU = r"""
const card = arguments[0], menuLabels = new Set((arguments[1] || []).map(s => String(s || '').trim().toLowerCase()));
if (!card) return null;
const vis = e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const hoverEl = el => {
  try {
    const r = el.getBoundingClientRect();
    const o = {bubbles: true, cancelable: true, view: window, clientX: r.x + Math.max(4, r.width / 2), clientY: r.y + Math.max(4, r.height / 2)};
    for (const t of ['pointerover', 'pointerenter', 'mouseover', 'mouseenter', 'mousemove']) {
      el.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, o));
    }
  } catch (e) {}
};
const btnLabel = b => {
  const svgA = [...b.querySelectorAll('[aria-label]')].map(n => n.getAttribute('aria-label') || '').join(' ');
  return ((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') + ' ' + svgA).trim().toLowerCase();
};
const isMenuBtn = b => {
  if (!vis(b)) return false;
  const aria = (b.getAttribute('aria-label') || '').trim().toLowerCase();
  const title = (b.getAttribute('title') || '').trim().toLowerCase();
  const lbl = btnLabel(b);
  if (/trả lời|reply|chia sẻ|share|cảm xúc|react|biểu cảm|phát|play|tạm dừng|pause|tắt tiếng|mute/i.test(lbl)) return false;
  if (lbl && (menuLabels.has(aria) || menuLabels.has(title) ||
      /tùy chọn|tuỳ chọn|lựa chọn|thao tác|hành động khác|xem thêm|more options|more actions|^thêm$|^more$|khác/i.test(lbl))) {
    return true;
  }
  const haspop = (b.getAttribute('aria-haspopup') || '').toLowerCase();
  if (haspop === 'menu' || haspop === 'true' || haspop === 'dialog') return true;
  const txt = (b.innerText || b.textContent || '').trim();
  return txt === '···' || txt === '...' || txt === '⋯' || txt === '•••';
};
hoverEl(card);
let host = card;
for (let i = 0; i < 16 && host && host.parentElement; i++) {
  host = host.parentElement;
  if ((host.getAttribute('role') || '') === 'log') break;
  hoverEl(host);
  const cands = [...host.querySelectorAll("button,[role='button']")].filter(isMenuBtn);
  if (cands.length === 1) return cands[0];
  if (cands.length > 1) {
    // Chọn nút ··· nằm gần khung video nhất theo toạ độ Y
    const cr = card.getBoundingClientRect();
    const cy = cr.top + cr.height / 2;
    cands.sort((a, b) => Math.abs(a.getBoundingClientRect().top - cy) - Math.abs(b.getBoundingClientRect().top - cy));
    return cands[0];
  }
  // Dự phòng dải 3 nút hành động [☺] [📤] [···] khi Muse ẩn aria-label trên nút thứ 3
  const allBtns = [...host.querySelectorAll("button,[role='button']")].filter(b => vis(b) && !card.contains(b));
  if (allBtns.length >= 2 && allBtns.length <= 4 && allBtns.some(b => /cảm xúc|react|chia sẻ|share/i.test(btnLabel(b)))) {
    const lastBtn = allBtns[allBtns.length - 1];
    if (!/cảm xúc|react|chia sẻ|share|trả lời|reply/i.test(btnLabel(lastBtn))) return lastBtn;
  }
}
return null;
"""

    def _try_direct_video_fetch(self, video_src, expected_stem=None):
        """Tải trực tiếp luồng MP4 hợp lệ qua phiên trình duyệt hoặc Smart Media Download Engine V2."""
        from .playwright_driver import _is_safe_direct_media_url

        src = str(video_src or "").strip()
        if not src or src.lower().startswith("blob:"):
            return None
        try:
            page_url = str(getattr(self.driver, "current_url", "") or "")
        except Exception:
            page_url = ""
        if not _is_safe_direct_media_url(src, page_url):
            return None
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(expected_stem or "muse_video")).strip() or "muse_video"
        if self._is_playwright_driver():
            from .smart_download import MediaDetectionEngine, SmartDownloadRequest, get_smart_download_engine

            cand = MediaDetectionEngine.build_candidate(src, page_url=page_url, source="direct", media_id=stem)
            if cand is not None:
                last_phase_t = [0.0]

                def _on_prog(done_b: int, total_b: int, speed_bps: float) -> None:
                    now_t = time.monotonic()
                    if now_t - last_phase_t[0] < 0.25:
                        return
                    last_phase_t[0] = now_t
                    mb_s = speed_bps / (1024.0 * 1024.0)
                    pct = f" ({min(99, int(done_b * 100 / total_b))}%)" if total_b > 0 else ""
                    self.phase(f"Đang tải trực tiếp từ link video · {mb_s:.1f} MB/s{pct}")

                dl_res = get_smart_download_engine().download_sync(
                    SmartDownloadRequest(
                        candidates=[cand],
                        destination_dir=self.downloads,
                        filename_stem=stem,
                        media_id=stem,
                        provider="muse",
                        page_url=page_url,
                        browser_driver=self.driver,
                        on_progress=_on_prog,
                    )
                )
                if dl_res.ok and dl_res.path is not None and dl_res.path.is_file() and valid_mp4(dl_res.path):
                    return dl_res.path

        fetcher = getattr(self.driver, "fetch_url_to_file", None)
        if not callable(fetcher):
            return None
        dest = self.downloads / f"{stem}.mp4"
        if dest.exists():
            idx = 1
            while (self.downloads / f"{stem} ({idx}).mp4").exists():
                idx += 1
            dest = self.downloads / f"{stem} ({idx}).mp4"
        if fetcher(src, dest) and dest.is_file() and valid_mp4(dest):
            return dest
        dest.unlink(missing_ok=True)
        return None

    def _collect_direct_stream_candidates(self, video_src, expected_stem, total_cards, fiber_urls=None, dom_urls=None):
        """Gộp danh sách link video trực tiếp theo thứ tự ưu tiên: React Fiber HD -> DOM <a/video> -> Network/WS CDP."""
        candidates = []
        seen = set()

        def _add(u):
            s = str(u or "").strip()
            if s and not s.lower().startswith("blob:") and s not in seen:
                seen.add(s)
                candidates.append(s)

        for u in fiber_urls or ():
            _add(u)
        for u in dom_urls or ():
            _add(u)

        intercepted = []
        if self._is_playwright_driver() and hasattr(self.driver, "new_page_media_urls"):
            try:
                intercepted = list(self.driver.new_page_media_urls() or [])
            except Exception:
                intercepted = []

        if expected_stem:
            low_stem = expected_stem.lower()
            for u in intercepted:
                if low_stem in u.lower():
                    _add(u)
        _add(video_src)
        if total_cards <= 1:
            for u in intercepted:
                _add(u)
        return candidates[:6]

    def _run_smart_direct_download(
        self,
        *,
        video_src,
        expected_stem,
        total_cards,
        fiber_urls,
        dom_urls,
        blob_readable,
        detection_latency_ms=0.0,
        task_id="",
    ):
        """Cắm thẳng vào link video (Direct URL / Parallel Range / Browser Stream / Blob) để tải về ngay (0-click)."""
        if not self._is_playwright_driver():
            for cand_url in self._collect_direct_stream_candidates(
                video_src, expected_stem, total_cards, fiber_urls=fiber_urls, dom_urls=dom_urls
            ):
                direct = self._try_direct_video_fetch(cand_url, expected_stem)
                if direct is not None:
                    return direct
            return None

        from .smart_download import SmartDownloadRequest, get_smart_download_engine

        engine = get_smart_download_engine()
        try:
            page_url = str(getattr(self.driver, "current_url", "") or "")
        except Exception:
            page_url = ""
        intercepted = []
        if hasattr(self.driver, "new_page_media_urls"):
            try:
                intercepted = list(self.driver.new_page_media_urls() or [])
            except Exception:
                intercepted = []

        cands = engine.adapter_for("muse").collect_candidates(
            {
                "page_url": page_url,
                "task_id": task_id,
                "expected_stem": expected_stem or "",
                "total_cards": total_cards,
                "fiber_urls": fiber_urls or [],
                "dom_urls": dom_urls or [],
                "video_src": video_src or "",
                "intercepted_urls": intercepted,
                "blob_readable": blob_readable,
                "post_baseline": bool(getattr(self.driver, "has_page_media_baseline", lambda: False)()),
            }
        )
        if not cands:
            return None

        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(expected_stem or "muse_video")).strip() or "muse_video"
        last_phase_t = [0.0]

        def _on_prog(done_b: int, total_b: int, speed_bps: float) -> None:
            now_t = time.monotonic()
            if now_t - last_phase_t[0] < 0.25:
                return
            last_phase_t[0] = now_t
            mb_s = speed_bps / (1024.0 * 1024.0)
            pct = f" ({min(99, int(done_b * 100 / total_b))}%)" if total_b > 0 else ""
            self.phase(f"Đang tải trực tiếp từ link video · {mb_s:.1f} MB/s{pct}")

        res = engine.download_sync(
            SmartDownloadRequest(
                candidates=cands,
                destination_dir=self.downloads,
                filename_stem=stem,
                task_id=task_id,
                media_id=expected_stem or "",
                provider="muse",
                page_url=page_url,
                detection_latency_ms=detection_latency_ms,
                browser_driver=self.driver,
                on_progress=_on_prog,
            )
        )
        if res.ok and res.path is not None and res.path.is_file() and valid_mp4(res.path):
            return res.path
        return None

    def _find_download_via_right_click(self, card, timeout_s=0.9):
        """Chuột phải trực tiếp lên `<video>` để mở menu ngữ cảnh (`Trả lời / Chia sẻ / Tải xuống`) và tìm nút tải."""
        from .playwright_driver import action_chains

        try:
            target = (
                self.driver.execute_script(
                    "const c = arguments[0]; if (!c) return null; return (c.tagName || '').toLowerCase() === 'video' ? c : (c.querySelector('video') || c);",
                    card,
                )
                or card
            )
        except Exception:
            target = card

        def _lookup():
            return (
                self.named("[role='menuitem'],[role='menuitemradio'],[role='option']", DOWNLOAD_LABELS)
                or self.download_item()
            )

        try:
            if hasattr(target, "right_click"):
                target.right_click()
            else:
                action_chains(self.driver).context_click(target).perform()
        except Exception:
            pass

        deadline = time.monotonic() + max(0.2, float(timeout_s))
        while time.monotonic() < deadline:
            found = _lookup()
            if found is not None:
                return found
            self._wait_push(0.06)

        try:
            self.driver.execute_script(
                """
                const el = arguments[0];
                if (!el) return false;
                const r = el.getBoundingClientRect();
                const cx = r.x + Math.max(4, r.width / 2);
                const cy = r.y + Math.max(4, r.height / 2);
                el.dispatchEvent(new MouseEvent('contextmenu', {
                  bubbles: true, cancelable: true, view: window,
                  button: 2, buttons: 2, clientX: cx, clientY: cy, screenX: cx, screenY: cy
                }));
                return true;
                """,
                target,
            )
        except Exception:
            return None

        deadline2 = time.monotonic() + 0.45
        while time.monotonic() < deadline2:
            found = _lookup()
            if found is not None:
                return found
            self._wait_push(0.06)
        return None

    # Như bản đầu: bấm Tải xuống MỘT lần rồi kiên nhẫn chờ file về (tối đa 10 phút), không tải lại trang giữa chừng
    # (tải lại trang làm Chrome hủy file đang tải dở). Không về thì mở lại trang thử thêm 1 lần.
    DOWNLOAD_RETRY_WAIT = 600.0
    DOWNLOAD_MAX_CYCLES = 2
    DOWNLOAD_PLAYABLE_WAIT = 60.0  # đợi video phát được rồi mới bấm tải (bấm sớm Muse có thể chưa có file đầy đủ)
    # Chrome đang tải dở file (proxy chậm) thì cứ chờ tiếp tới mức này thay vì bấm Lưu lại — bấm lại
    # chỉ sinh thêm bản "(1)", "(2)"… và tải lại từ đầu qua proxy nên càng lâu.
    DOWNLOAD_INFLIGHT_MAX_WAIT = 900.0

    def _downloads_inflight(self):
        fn = getattr(self.driver, "page_downloads_inflight", None)
        if not callable(fn):
            return 0
        try:
            return int(fn() or 0)
        except Exception:
            return 0

    def _reload_and_relocate_card(self, marker, fallback_card, timeout_s=10.0):
        self.phase("Đang tải lại trang Muse để thử tải lại video")
        if hasattr(self.driver, "clear_page_media_urls"):
            try:
                self.driver.clear_page_media_urls()
            except Exception:
                pass
        if hasattr(self.driver, "mark_page_media_baseline"):
            try:
                self.driver.mark_page_media_baseline()
            except Exception:
                pass
        if hasattr(self.driver, "refresh"):
            try:
                self.driver.refresh()
            except Exception:
                pass
        relocate_wait = max(0.05, float(timeout_s))
        if marker and hasattr(self, "find_in_history"):
            try:
                self.find_in_history(marker, timeout=relocate_wait)
            except Exception:
                pass
        deadline = time.monotonic() + relocate_wait
        while time.monotonic() < deadline:
            if marker:
                for candidate in self.video_cards():
                    try:
                        if self.driver.execute_script(self.JS_IN_SEGMENT, candidate, marker):
                            return candidate
                    except Exception:
                        continue
            else:
                cards = self.video_cards()
                if cards:
                    return cards[-1]
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            time.sleep(min(0.25, rem))
        return self.relocate_card(marker, fallback_card) if marker else fallback_card

    def download_card(self, new_card, files_before, automatic=True, marker=None):
        if not automatic:
            return self._download_card_once(new_card, files_before, automatic=False, marker=marker, wait_timeout=1200.0)
        max_cycles = max(1, int(self.DOWNLOAD_MAX_CYCLES))
        retry_wait = max(0.0, float(self.DOWNLOAD_RETRY_WAIT))
        card = new_card
        for cycle in range(1, max_cycles + 1):
            cycle_start = time.monotonic()
            try:
                return self._download_card_once(
                    card,
                    files_before,
                    automatic=True,
                    marker=marker,
                    wait_timeout=max(0.05, retry_wait),
                    retry=cycle > 1,
                )
            except MuseFailure as error:
                if not error.pending or cycle >= max_cycles:
                    raise
                if self._downloads_inflight():
                    # File vẫn đang về: không tải lại trang, không bấm Lưu lần nữa — vòng sau chỉ chờ file đó.
                    self.phase("Chrome vẫn đang tải video về (mạng/proxy chậm); chờ tiếp, không tải lại từ đầu")
                    continue
                remaining = min(5.0, max(0.0, retry_wait - (time.monotonic() - cycle_start)))
                self.phase(f"Chưa tải được video; mở lại trang và chuột phải → Tải xuống lần nữa (lần {cycle + 1}/{max_cycles})")
                if remaining > 0:
                    time.sleep(remaining)
                card = self._reload_and_relocate_card(
                    marker, card, timeout_s=min(15.0, max(0.05, retry_wait))
                )

    def _download_card_once(self, new_card, files_before, automatic=True, marker=None, wait_timeout=10.0, retry=False):
        from selenium.webdriver.common.keys import Keys

        from .playwright_driver import action_chains

        t_detected = time.monotonic()
        self.phase(
            "Đã có video; chuột phải vào video → Tải xuống"
            if automatic
            else "Video sẵn sàng; chuột phải vào video → Tải xuống hoặc bấm ··· → Lưu trên Muse"
        )
        key = self.card_key(new_card)
        expected = re.search(r"([^\s/?#]+\.mp4)$", key)
        expected_stem = Path(expected.group(1)).stem if expected else None

        def matching_download(p):
            if p.suffix.lower() != ".mp4":
                return False
            return expected_stem is None or p.stem == expected_stem or bool(
                re.fullmatch(re.escape(expected_stem) + r" \(\d+\)", p.stem))

        is_pw = self._is_playwright_driver()
        has_pw_event_dl = is_pw and automatic and hasattr(self.driver, "wait_for_page_download")
        video_src = key if str(key or "").lower().startswith(("https://", "http://127.0.0.1:", "http://localhost:")) else ""
        total_cards = 1
        fiber_urls: list[str] = []
        dom_urls: list[str] = []
        blob_readable = False
        menu_labels_list = list(MENU_LABELS)
        settle_until = time.monotonic() + (float(self.DOWNLOAD_PLAYABLE_WAIT) if automatic else 0.8)
        while True:
            self._clear_push()
            has_net = bool(self.driver.new_page_media_urls()) if (is_pw and hasattr(self.driver, "new_page_media_urls")) else False
            try:
                info = self.driver.execute_script(self.JS_CARD_MEDIA_INFO, new_card, menu_labels_list) or {}
                if isinstance(info, dict):
                    if info.get("videoSrc"):
                        video_src = str(info["videoSrc"])
                    if info.get("totalCards") is not None:
                        total_cards = int(info.get("totalCards") or 1)
                    if info.get("fiberUrls"):
                        fiber_urls = [str(u) for u in info["fiberUrls"] if u]
                    if info.get("domUrls"):
                        dom_urls = [str(u) for u in info["domUrls"] if u]
                    blob_readable = bool(info.get("blobReadable"))
                    # video đã phát được → bấm tải; Muse có lúc báo thời lượng NaN dù video đã có: có link/menu
                    # sau 1 giây thì cũng bấm, không đợi đủ 1 phút.
                    if info.get("durationOk") or (
                            (info.get("videoSrc") or info.get("hasMenu") or fiber_urls or dom_urls)
                            and time.monotonic() - t_detected >= 1.0):
                        break
            except Exception:
                if marker:
                    new_card = self.relocate_card(marker, new_card)
                break
            if time.monotonic() >= settle_until:
                break
            self._wait_push(0.5)

        det_latency_ms = max(0.5, (time.monotonic() - t_detected) * 1000.0)

        # Lần thử lại: cú bấm Lưu trước có thể đã tải xong hoặc đang tải dở. Lấy file đó, đừng bấm lại.
        skip_click = False
        if has_pw_event_dl and retry:
            done = self.driver.wait_for_page_download(timeout_s=0.01)
            if done is not None and done.is_file() and done.suffix.lower() == ".mp4" and valid_mp4(done):
                return done
            skip_click = self._downloads_inflight() > 0

        # Chỉ tải bằng giao diện như người dùng tự làm (đã bỏ tải thẳng từ link):

        # TẦNG 2 — DỰ PHÒNG GIAO DIỆN:
        # 2A: Chuột phải trực tiếp lên khung <video> → chọn "Tải xuống" / "Lưu"
        # 2B: Di chuột mở dải nút ··· → chọn "Lưu" / "Tải xuống"
        if is_pw and automatic:
            self.set_download_directory(self.downloads)

        click_files_before = set(files_before)
        with self.exclusive():
            if is_pw and automatic and hasattr(self.driver, "bring_active_page_to_front"):
                try:
                    self.driver.bring_active_page_to_front()
                except Exception:
                    pass
            if self.router and not is_pw and automatic:
                self.set_download_directory(self.downloads)
            menu_error = None
            for attempt in range(3):
                if not automatic or skip_click:
                    break
                if not has_pw_event_dl and not self.router and any(
                    matching_download(p) for p in self.downloads.iterdir() if p not in click_files_before
                ):
                    break
                self.close_promo()
                try:
                    # 2A — Chuột phải trực tiếp vào video để mở menu Trả lời / Chia sẻ / Tải xuống.
                    download = self._find_download_via_right_click(new_card, timeout_s=0.9)
                    if download is not None:
                        self.phase("Đã chuột phải vào video → bấm Tải xuống")
                        click_files_before = set(self.downloads.iterdir())
                        if is_pw and hasattr(self.driver, "clear_page_downloads"):
                            self.driver.clear_page_downloads()
                        try:
                            download.click()
                        except Exception:
                            self.driver.execute_script("arguments[0].click();", download)
                        menu_error = None
                        break

                    # Đóng popup ngữ cảnh (nếu mở nhầm menu không có nút tải) trước khi thử ···.
                    try:
                        action_chains(self.driver).send_keys(Keys.ESCAPE).perform()
                    except Exception:
                        pass

                    # 2B — Di chuột thật vào khung video để kích hoạt CSS :hover và React dải nút [☺] [📤] [···].
                    try:
                        action_chains(self.driver).move_to_element(new_card).perform()
                    except Exception:
                        pass
                    menu = None
                    pw_menu_checked = False
                    if is_pw:
                        try:
                            menu = self.driver.execute_script(self.JS_FIND_CARD_MENU, new_card, menu_labels_list)
                            pw_menu_checked = True
                        except Exception:
                            menu = None
                    if menu is None and not pw_menu_checked:
                        host = new_card
                        for _ in range(14):
                            try:
                                host = host.find_element("xpath", "..")
                            except Exception:
                                break
                            if host.get_attribute("role") == "log":
                                break
                            candidates = [
                                b for b in host.find_elements("css selector", "button[aria-label],[role='button'][aria-label]")
                                if (b.get_attribute("aria-label") or "").strip() in MENU_LABELS
                            ]
                            if len(candidates) == 1:
                                menu = candidates[0]
                                break
                    if menu is None:
                        self.write_video_debug()
                        raise MuseFailure(
                            "Đã có video nhưng chưa mở được menu Tải xuống (chuột phải hoặc ···). "
                            "Chuột phải vào video → Tải xuống trên Muse, hoặc bấm ⇩ Lấy video. Đã lưu data/logs/muse-video-debug.html để sửa tool.",
                            pending=True,
                        )
                    try:
                        menu.click()
                    except Exception:
                        self.driver.execute_script("arguments[0].click();", menu)
                    download = self.wait(
                        lambda: self.named("[role='menuitem'],[role='menuitemradio'],[role='option']", DOWNLOAD_LABELS)
                        or self.download_item(),
                        8,
                        "Menu video không có nút Lưu / Tải xuống; chưa thể tải tự động.",
                    )
                    click_files_before = set(self.downloads.iterdir())
                    if is_pw and hasattr(self.driver, "clear_page_downloads"):
                        self.driver.clear_page_downloads()
                    try:
                        download.click()
                    except Exception:
                        self.driver.execute_script("arguments[0].click();", download)
                    menu_error = None
                    break
                except MuseFailure as error:
                    if "Menu video không có" in str(error):
                        raise MuseFailure(str(error) + " Tool sẽ tự mở lại cuộc trò chuyện để tải.", pending=True) from None
                    raise
                except Exception as error:
                    menu_error = error
                    time.sleep(0.35)
                    if marker:
                        new_card = self.relocate_card(marker, new_card)
            if self.router and not is_pw and automatic and menu_error is None:
                started = time.monotonic() + min(30.0, max(0.5, float(wait_timeout)))
                while time.monotonic() < started and not any(p not in click_files_before for p in self.downloads.iterdir()):
                    time.sleep(0.2)
        if menu_error is not None:
            raise MuseFailure("Muse đã có video nhưng tool không bấm được nút Lưu (giao diện Muse thay đổi giữa chừng). "
                              "Bấm ⇩ Lấy video để thử lại — không gửi lại prompt.", pending=True)
        if automatic:
            self.phase("Đã bấm Lưu; đang tải MP4 về thư mục đã chọn")
        stable, previous = 0, None
        last_partial_size = -1
        wait_started = time.monotonic()
        stall_wait = max(0.05, float(wait_timeout))
        until = wait_started + stall_wait
        inflight_cap = wait_started + max(stall_wait, float(self.DOWNLOAD_INFLIGHT_MAX_WAIT))
        while time.monotonic() < until:
            if has_pw_event_dl:
                pw_file = self.driver.wait_for_page_download(timeout_s=min(0.25, stall_wait))
                if pw_file is not None and pw_file.is_file() and pw_file.suffix.lower() == ".mp4" and valid_mp4(pw_file):
                    return pw_file
                if self._downloads_inflight():
                    # Playwright chỉ ghi file khi tải xong (file .crdownload đứng ở 0 byte), nên không đo được tiến độ:
                    # còn tải dở là còn chờ, tới trần DOWNLOAD_INFLIGHT_MAX_WAIT.
                    until = max(until, min(inflight_cap, time.monotonic() + stall_wait))
                    continue
                try:
                    partials = [
                        p.stat().st_size
                        for p in self.downloads.iterdir()
                        if p not in click_files_before and p.is_file() and p.suffix.lower() in (".crdownload", ".tmp", ".part")
                    ]
                    if partials:
                        cur_size = sum(partials)
                        if cur_size != last_partial_size:
                            last_partial_size = cur_size
                            until = max(until, time.monotonic() + stall_wait)
                except OSError:
                    pass
                continue
            new_files = [p for p in self.downloads.iterdir() if p not in click_files_before and p.is_file()]
            partial_files = [p for p in new_files if p.suffix.lower() in (".crdownload", ".tmp", ".part")]
            partial = bool(partial_files)
            if partial:
                try:
                    cur_size = sum(p.stat().st_size for p in partial_files)
                    if cur_size != last_partial_size:
                        last_partial_size = cur_size
                        until = max(until, time.monotonic() + stall_wait)
                except OSError:
                    pass
            videos = [p for p in new_files if matching_download(p)]
            if not partial and videos:
                video = min(videos, key=lambda p: (p.stat().st_mtime, len(p.name)))
                signature = (str(video), video.stat().st_size)
                stable = stable + 1 if signature == previous else 0
                previous = signature
                if stable >= 1 and valid_mp4(video):
                    return video
            time.sleep(min(0.15, stall_wait * 0.25))
        raise MuseFailure("Đã bấm Lưu nhưng file MP4 chưa tải hoàn tất. Bấm ⇩ Lấy video để thử lại; không gửi lại prompt.",
                          pending=True)
