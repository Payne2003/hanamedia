"""Tạo ẢNH (Master nhân vật / ảnh mở đầu của cảnh) qua Muse, dùng chung Chrome + phiên đăng nhập của MuseBrowser.

Cách làm giống tạo video: mở cuộc trò chuyện mới, đính kèm ảnh Master đầu vào (nếu có), gửi một tin nhắn yêu cầu MỘT
ảnh tĩnh, chờ ảnh mới xuất hiện trong phần trả lời của đúng tin nhắn đó, rồi lấy bytes ảnh (đọc trực tiếp ảnh trên trang;
không được thì dùng menu Tải xuống của ảnh). Ghi "đã gửi" ngay trước khi bấm gửi: lỗi sau đó KHÔNG tự gửi lại.

Bộ chọn dựa trên cấu trúc cuộc trò chuyện Muse đã thấy khi tạo video (role="log", data-message-turn-id). Giao diện ảnh của
Muse chưa được kiểm tra trên phiên thật trong lúc viết: không nhận ra ảnh thì dừng với lỗi rõ ràng và lưu
data/logs/muse-image-debug.html để sửa, không đoán.
"""
import base64
import time

from .muse import DOWNLOAD_LABELS, MENU_LABELS, MuseBrowser, MuseFailure, needs_answer, prompt_marker, reply_problem

IMAGE_PREFIX = ("Tạo đúng MỘT ảnh tĩnh (hình ảnh, KHÔNG phải video), tỉ lệ khung {aspect}. Nếu mô tả yêu cầu nhiều khung "
                "hoặc nhiều góc, ghép TẤT CẢ trong cùng một ảnh duy nhất (không tách thành nhiều ảnh). Nếu có ảnh đính kèm, "
                "đó là ảnh tham chiếu nhân vật: giữ nguyên ngoại hình từng nhân vật. Không hỏi lại. Mô tả ảnh: ")
IMAGE_REPLY_TAG = "Đồng ý, hãy tạo ảnh tĩnh ngay"
IMAGE_REPLY = IMAGE_REPLY_TAG + " theo đúng mô tả ở trên (một ảnh, không phải video). Phần chưa rõ bạn tự chọn, không hỏi lại."
MIN_SIDE = 120  # ảnh hiển thị nhỏ hơn thế là ảnh đại diện / biểu tượng / ảnh đính kèm thu nhỏ

# Ảnh nằm sau tin nhắn của tác vụ (dấu nhận dạng = đoạn đầu tin nhắn) và trước tin nhắn người dùng kế tiếp; bỏ ảnh trong
# chính tin nhắn người dùng (ảnh Master đính kèm) và ảnh nhỏ.
JS_RESULT_IMAGES = r"""
const marker = arguments[0], minSide = arguments[1], replyTag = arguments[2];
const root = document.querySelector('[role="log"]') || document.querySelector('main') || document.body;
const flat = t => (t || '').replace(/\s+/g, ' ');
const own = [...root.querySelectorAll('p,div,span')].filter(e => e.childElementCount === 0 && flat(e.innerText).includes(marker)).pop();
if (!own) return {found: false, images: [], videos: 0};
const follows = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
const myTurn = own.closest('[data-message-turn-id]');
let next = null;
if (myTurn) {
  const role = myTurn.getAttribute('data-message-role');
  next = [...root.querySelectorAll('[data-message-turn-id]')].find(t => t !== myTurn && follows(myTurn, t) &&
    (role ? t.getAttribute('data-message-role') === role : t.className === myTurn.className) &&
    !(t.innerText || '').includes(replyTag)) || null;
}
const inside = e => follows(own, e) && !(myTurn && myTurn.contains(e)) && !(next && (next.contains(e) || follows(next, e)));
const images = [];
for (const img of root.querySelectorAll('img')) {
  if (!inside(img)) continue;
  const r = img.getBoundingClientRect();
  if (r.width < minSide || r.height < minSide) continue;
  images.push({src: img.currentSrc || img.src || '', w: img.naturalWidth || 0, h: img.naturalHeight || 0,
               done: Boolean(img.complete && img.naturalWidth > 0)});
}
const videos = [...root.querySelectorAll('video')].filter(inside).length;
return {found: true, images, videos};
"""
JS_FETCH = r"""
const done = arguments[arguments.length - 1];
fetch(arguments[0], {credentials: 'include'}).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.blob(); })
  .then(b => { if (b.size > 15000000) throw new Error('ảnh quá lớn');
    const fr = new FileReader(); fr.onload = () => done({ok: true, data: String(fr.result).split(',')[1] || '', type: b.type});
    fr.onerror = () => done({ok: false, error: 'không đọc được ảnh'}); fr.readAsDataURL(b); })
  .catch(e => done({ok: false, error: String(e)}));
"""
JS_IMAGE_MENU = r"""
const src = arguments[0], labels = arguments[1];
const img = [...document.querySelectorAll('img')].find(i => (i.currentSrc || i.src) === src);
if (!img) return false;
img.scrollIntoView({block: 'center'});
img.dispatchEvent(new MouseEvent('mouseover', {bubbles: true}));
let host = img;
for (let i = 0; i < 8 && host.parentElement; i++) {
  host = host.parentElement;
  if (host.getAttribute('role') === 'log') break;
  const found = [...host.querySelectorAll('button[aria-label],[role="button"][aria-label]')]
    .filter(b => labels.includes((b.getAttribute('aria-label') || '').trim()));
  if (found.length === 1) { found[0].click(); return true; }
}
return false;
"""
IMAGE_FILES = (".png", ".jpg", ".jpeg", ".webp")


def image_request(prompt, aspect="16:9"):
    return IMAGE_PREFIX.format(aspect=aspect) + " ".join(str(prompt or "").split())


def _debug(browser, name="muse-image-debug.html"):
    """Ghi cấu trúc khung chat Muse (không có chữ, không có ảnh) để chẩn đoán khi Muse đổi giao diện."""
    try:
        html = browser.driver.execute_script("""
            const log=document.querySelector('[role="log"]')||document.querySelector('main')||document.body;
            const copy=log.cloneNode(true); copy.querySelectorAll('script,style,svg').forEach(e=>e.remove());
            copy.querySelectorAll('img').forEach(e=>{ const s=e.getAttribute('src')||'';
                e.setAttribute('src', s.startsWith('data:') ? 'data:…' : s.split('?')[0]); e.removeAttribute('srcset'); });
            // Chỉ giữ cấu trúc trang để sửa bộ chọn: thay mọi chữ (prompt, câu trả lời) bằng độ dài, không ghi nội dung.
            const walker=document.createTreeWalker(copy, NodeFilter.SHOW_TEXT); const texts=[];
            while (walker.nextNode()) texts.push(walker.currentNode);
            texts.forEach(t=>{ const n=t.nodeValue.trim().length; t.nodeValue = n ? `[${n} ký tự]` : ''; });
            copy.querySelectorAll('textarea,input').forEach(e=>{ e.value=''; e.removeAttribute('value'); });
            return copy.outerHTML.slice(-200000);""")
        folder = browser.profile.parent.parent / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(html or "", encoding="utf-8")
    except Exception:
        pass


def result_images(browser, marker):
    try:
        return browser.driver.execute_script(JS_RESULT_IMAGES, marker, MIN_SIDE, IMAGE_REPLY_TAG) or {}
    except Exception:
        return {}


def read_all(browser, fresh, files_before):
    """Một ảnh: đọc thẳng. Muse tách bảng hành động / sheet nhân vật thành nhiều ảnh rời: đọc từng ảnh (tối đa 6) rồi ghép
    lại thành MỘT ảnh lưới theo thứ tự trên trang (không ghép được thì lấy ảnh đầu)."""
    if len(fresh) == 1:
        return read_image(browser, fresh[0]["src"], files_before)
    from .reference_qc import compose_grid
    parts = []
    for n, item in enumerate(fresh[:6]):
        before = files_before if n == 0 else set(browser.downloads.iterdir())
        parts.append(read_image(browser, item["src"], before))
    return compose_grid(parts) or parts[0]


def read_image(browser, src, files_before):
    """Bytes của ảnh trên trang. Đọc trực tiếp (cùng phiên đăng nhập); bị chặn thì bấm Tải xuống ở menu của ảnh và chờ file
    ảnh mới trong thư mục tải của tác vụ."""
    if src.startswith("data:image/"):
        try:
            return base64.b64decode(src.split(",", 1)[1], validate=False)
        except Exception:
            pass
    prev_timeout = None
    try:
        try:
            prev_timeout = browser.driver.timeouts.script
        except Exception:
            prev_timeout = 30
        browser.driver.set_script_timeout(90)
        result = browser.driver.execute_async_script(JS_FETCH, src) or {}
    except Exception as error:
        result = {"ok": False, "error": str(error)}
    finally:
        if prev_timeout is not None:
            try:
                browser.driver.set_script_timeout(prev_timeout)
            except Exception:
                pass
    if result.get("ok") and result.get("data"):
        try:
            return base64.b64decode(result["data"])
        except Exception:
            pass
    with browser.exclusive():
        try:
            opened = browser.driver.execute_script(JS_IMAGE_MENU, src, sorted(MENU_LABELS))
        except Exception:
            opened = False
        item = None
        if opened:
            until = time.monotonic() + 15
            while time.monotonic() < until and item is None:
                item = browser.named("[role='menuitem'],[role='menuitemradio'],[role='option']", DOWNLOAD_LABELS | {
                    "Tải ảnh xuống", "Tải ảnh", "Download image", "Lưu ảnh"}) or browser.download_item()
                time.sleep(0.5)
        if item is None:
            _debug(browser)
            raise MuseFailure("Muse đã tạo ảnh nhưng tool không đọc / tải được ảnh (" + str(result.get("error") or "không thấy menu")[:120]
                              + "). Mở cuộc trò chuyện Muse để tải tay; không gửi lại. Đã lưu data/logs/muse-image-debug.html.",
                              pending=True)
        item.click()
    until = time.monotonic() + 120
    while time.monotonic() < until:
        files = [p for p in browser.downloads.iterdir() if p not in files_before and p.is_file()]
        partial = any(p.suffix.lower() in (".crdownload", ".tmp", ".part") for p in files)
        images = [p for p in files if p.suffix.lower() in IMAGE_FILES]
        if images and not partial:
            return min(images, key=lambda p: p.stat().st_mtime).read_bytes()
        time.sleep(1)
    raise MuseFailure("Đã bấm Tải xuống ảnh nhưng file chưa về. Lấy ảnh từ cuộc trò chuyện Muse; không gửi lại.", pending=True)


def collect_image(browser, marker, before, timeout=600):
    """Chờ ảnh MỚI trong phần trả lời của tin nhắn có dấu nhận dạng `marker`, đợi ảnh ổn định rồi trả về bytes."""
    timeout = max(1, int(timeout or 600))
    until = time.monotonic() + timeout
    files_before = set(browser.downloads.iterdir())
    last_reply, reply_since, answered, stable, previous = None, time.monotonic(), 0, 0, None
    seen_url = None
    while time.monotonic() < until:
        try:
            url = browser.driver.current_url
            if url != seen_url:
                seen_url = url
                browser.url_seen(url)
        except Exception:
            pass
        browser.guard()
        state = result_images(browser, marker)
        fresh = [i for i in state.get("images") or [] if i.get("src") and i["src"] not in before]
        working = bool(browser.named("button", {"Dừng", "Stop"}))
        if fresh and all(i.get("done") for i in fresh):
            signature = tuple(i["src"] for i in fresh)
            stable = stable + 1 if signature == previous else 0
            previous = signature
            if stable >= 2 and not working:  # ảnh đứng yên ~6 giây và Muse đã viết xong
                return read_all(browser, fresh, files_before), len(fresh)
        elif state.get("videos") and not working:
            raise MuseFailure("Muse trả VIDEO thay vì ảnh cho yêu cầu này (đã tốn lượt). Không gửi lại; xem cuộc trò chuyện Muse.")
        reply = browser.reply_text(marker)
        tail = reply.split(IMAGE_REPLY_TAG)[-1]
        problem = reply_problem(tail)
        if problem and not fresh:
            raise MuseFailure(*problem)
        notice = browser.quota_notice()
        if notice:
            raise notice
        if reply != last_reply:
            last_reply, reply_since = reply, time.monotonic()
        elif (not fresh and not working and time.monotonic() - reply_since >= 10 and needs_answer(tail)
              and answered < 1 and send_reply(browser)):
            answered += 1
            browser.phase("Muse hỏi lại — tool đã trả lời: tạo ảnh ngay")
            last_reply, reply_since = None, time.monotonic()
        elif (not fresh and not working and tail.strip() and answered and time.monotonic() - reply_since >= 90):
            _debug(browser)
            raise MuseFailure("Muse trả lời bằng chữ, không tạo ảnh: " + " ".join(tail.split())[:200]
                              + " (đã gửi yêu cầu, không tự gửi lại).")
        time.sleep(3)
    _debug(browser)
    waited = f"{timeout // 60} phút" if timeout >= 60 else f"{timeout} giây"
    raise MuseFailure(f"Chưa thấy ảnh Muse trả về sau {waited}. Không gửi lại; mở cuộc trò chuyện Muse để xem. "
                      "Đã lưu data/logs/muse-image-debug.html.", pending=True)


def send_reply(browser):
    from selenium.webdriver.common.keys import Keys
    try:
        with browser.exclusive():
            box = browser.composer()
            if not box:
                return False
            box.clear()
            box.click()
            box.send_keys(IMAGE_REPLY)
            box.send_keys(Keys.ENTER)
        return True
    except Exception:
        return False


def generate_image(browser, prompt, before_submit, images=None, aspect="16:9", timeout=600):
    """Gửi yêu cầu tạo một ảnh (kèm ảnh Master đầu vào) và trả về (bytes, số ảnh Muse trả)."""
    browser.guard()
    notice = browser.quota_notice()
    if notice:
        notice.unsent = True
        raise notice
    if browser.named("button", {"Dừng"}):
        browser.wait_previous()
    box = browser.composer()
    if not box:
        raise MuseFailure("Phiên đăng nhập đã hết hạn hoặc ô nhập Muse thay đổi. Chưa gửi.", state="attention", unsent=True)
    browser.clear_attachments()
    if images:
        browser.phase("Đang tải ảnh Master đầu vào lên Muse")
        browser.attach_images(images)
        box = browser.wait(browser.composer, 10, "Ảnh đã chọn nhưng không tìm thấy lại ô nhập trên Muse.")
    request = image_request(prompt, aspect)
    marker = prompt_marker(request)
    before = {i["src"] for i in (result_images(browser, marker).get("images") or [])}
    with browser.exclusive():
        browser.type_and_send(box, request, request, marker, images, before_submit, True)
    browser.phase("Muse đang tạo ảnh")
    return collect_image(browser, marker, before, timeout)


def fetch_existing_image(browser, url, prompt, aspect="16:9", timeout=120):
    """Tác vụ đã gửi mà chưa rõ kết quả: mở lại cuộc trò chuyện và lấy ảnh đã có (không gửi gì mới)."""
    if not url or not url.startswith("https://muse.ai/"):
        raise MuseFailure("Chưa có địa chỉ cuộc trò chuyện Muse của tác vụ này. Mở Muse để tìm ảnh và nhập tay.")
    browser.driver.get(url)
    marker = prompt_marker(image_request(prompt, aspect))
    if hasattr(browser, "find_in_history") and not browser.find_in_history(marker, timeout=60):
        raise MuseFailure("Không thấy tin nhắn của tác vụ trong cuộc trò chuyện Muse đã lưu.")
    return collect_image(browser, marker, set(), timeout)


MuseBrowser.generate_image = generate_image
MuseBrowser.fetch_existing_image = fetch_existing_image
