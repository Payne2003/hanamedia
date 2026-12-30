"""Tạo ẢNH (Master nhân vật / ảnh mở đầu của cảnh) qua Muse, dùng chung Chrome + phiên đăng nhập của MuseBrowser.

Cách làm giống tạo video: mở cuộc trò chuyện mới, đính kèm ảnh Master đầu vào (nếu có), gửi một tin nhắn yêu cầu MỘT
ảnh tĩnh, chờ ảnh mới xuất hiện trong phần trả lời của đúng tin nhắn đó, rồi lấy bytes ảnh (đọc trực tiếp ảnh trên trang;
không được thì dùng menu Tải xuống của ảnh). Ghi "đã gửi" ngay trước khi bấm gửi: lỗi sau đó KHÔNG tự gửi lại.

Bộ chọn dựa trên cấu trúc cuộc trò chuyện Muse đã thấy khi tạo video (role="log", data-message-turn-id). Giao diện ảnh của
Muse chưa được kiểm tra trên phiên thật trong lúc viết: không nhận ra ảnh thì dừng với lỗi rõ ràng và lưu
data/logs/muse-image-debug.html để sửa, không đoán.
"""
import base64
import contextlib
from pathlib import Path
import re
import threading
import time
import urllib.parse

from .muse import DOWNLOAD_LABELS, MENU_LABELS, MuseBrowser, MuseFailure, needs_answer, prompt_marker, reply_problem

IMAGE_PREFIX = ("Tạo đúng MỘT ảnh tĩnh (hình ảnh, KHÔNG phải video), tỉ lệ khung {aspect}. Nếu mô tả yêu cầu nhiều khung "
                "hoặc nhiều góc, ghép TẤT CẢ trong cùng một ảnh duy nhất (không tách thành nhiều ảnh). Nếu có ảnh đính kèm, "
                "đó là ảnh tham chiếu nhân vật: giữ nguyên ngoại hình từng nhân vật. Không hỏi lại. Mô tả ảnh: ")
IMAGE_REPLY_TAG = "Đồng ý, hãy tạo ảnh tĩnh ngay"
IMAGE_REPLY = IMAGE_REPLY_TAG + " theo đúng mô tả ở trên (một ảnh, không phải video). Phần chưa rõ bạn tự chọn, không hỏi lại."
MIN_SIDE = 120  # ảnh hiển thị nhỏ hơn thế là ảnh đại diện / biểu tượng / ảnh đính kèm thu nhỏ
ASYNC_IDLE_TIMEOUT = 1800.0  # 30 phút tối đa chờ các đệ Muse Network trả đủ ảnh trong cùng đợt
REMIND_IDLE_S = 120.0  # im lặng quá mức này mà còn thiếu ảnh thì nhắc tất cả đệ gửi về
REMIND_EVERY_S = 180.0  # khoảng cách tối thiểu giữa hai lần nhắc
REMIND_MAX = 5  # tối đa số lần nhắc trong một đợt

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

# Đọc TẤT CẢ ảnh Muse trả về sau tin nhắn chứa marker (KHÔNG giới hạn 6 ảnh), kèm nhãn (alt/aria-label/figcaption),
# ngữ cảnh lân cận (tiêu đề/đoạn văn/caption phía trước hoặc thẻ bao quanh tối đa 320 ký tự, dừng trước ảnh khác)
# và toàn bộ chữ trả lời (tail) để phân loại hạn mức và ghép đúng "Ảnh số 1", "Ảnh số 2", "Đệ 1"...
JS_RESULT_IMAGES_LABELED = r"""
const marker = String(arguments[0] || ''), minSide = arguments[1], replyTag = arguments[2], itemMarker = String(arguments[3] || '');
const root = document.querySelector('[role="log"]') || document.querySelector('main') || document.body;
const clean = t => String(t || '').replace(/\s+/g, ' ').trim();
const normMarker = clean(marker);
const normItem = clean(itemMarker);
if (!root || !normMarker) return {found: false, images: [], videos: 0, tail: ''};

const shortMarker = normMarker.slice(0, 48).trim();
const matchPair = txt => (txt.includes(normMarker) || (shortMarker.length >= 12 && txt.includes(shortMarker)))
  && normItem.length >= 6 && txt.includes(normItem);

let own = null;
if (normItem.length >= 6) {
  own = [...root.querySelectorAll('[data-message-turn-id]')]
    .filter(t => matchPair(clean(t.innerText || t.textContent))).pop() || null;
  if (!own) {
    const pairCands = [...root.querySelectorAll('article,section,div,p,li,pre')]
      .filter(e => e !== root && matchPair(clean(e.innerText || e.textContent)));
    own = pairCands.filter(e => !pairCands.some(o => o !== e && e.contains(o))).pop() || null;
  }
}
if (!own) {
  own = [...root.querySelectorAll('p,div,span,li,pre')]
    .filter(e => e.childElementCount === 0 && clean(e.innerText || e.textContent).includes(normMarker)).pop() || null;
}
if (!own) {
  own = [...root.querySelectorAll('[data-message-turn-id]')]
    .filter(t => clean(t.innerText || t.textContent).includes(normMarker)).pop() || null;
}
if (!own) {
  const cands = [...root.querySelectorAll('article,section,div,p,li,pre')]
    .filter(e => e !== root && clean(e.innerText || e.textContent).includes(normMarker));
  own = cands.filter(e => !cands.some(o => o !== e && e.contains(o))).pop() || null;
}
if (!own && shortMarker.length >= 12) {
  own = [...root.querySelectorAll('p,div,span,li,pre')]
    .filter(e => e.childElementCount === 0 && clean(e.innerText || e.textContent).includes(shortMarker)).pop() || null;
  if (!own) {
    own = [...root.querySelectorAll('[data-message-turn-id]')]
      .filter(t => clean(t.innerText || t.textContent).includes(shortMarker)).pop() || null;
  }
}
if (!own) return {found: false, images: [], videos: 0, tail: ''};

const follows = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
const myTurn = own.closest('[data-message-turn-id]') || own.closest('[data-message-role]');
const myRole = myTurn ? myTurn.getAttribute('data-message-role') : null;
let next = null;
if (myTurn) {
  const myTurnId = myTurn.getAttribute('data-message-turn-id');
  const turnSelector = myTurnId ? '[data-message-turn-id]' : '[data-message-role]';
  next = [...root.querySelectorAll(turnSelector)].find(t => {
    if (t === myTurn || !follows(myTurn, t)) return false;
    if (myTurnId && t.getAttribute('data-message-turn-id') === myTurnId) return false;
    if (myRole ? t.getAttribute('data-message-role') !== myRole : t.className !== myTurn.className) return false;
    const turnText = t.innerText || t.textContent || '';
    if (turnText.includes(replyTag)) return false;
    return /đệ\s+trong\s+muse\s+network/i.test(turnText);
  }) || null;
}
const inside = e => {
  if (!e || e === own) return false;
  if (myTurn && myTurn.contains(e)) return false;
  if (own.contains(e) || e.contains(own)) return false;
  if (!follows(own, e)) return false;
  if (next && (next.contains(e) || follows(next, e))) return false;
  return true;
};

const resultImgs = [];
for (const img of root.querySelectorAll('img')) {
  if (!inside(img)) continue;
  const r = img.getBoundingClientRect();
  const bigSide = Math.max(r.width, r.height);
  const smallSide = Math.min(r.width, r.height);
  const natBig = Math.max(img.naturalWidth || 0, img.naturalHeight || 0);
  const meta = ((img.className || '') + ' ' + (img.alt || '') + ' ' + (img.getAttribute('aria-label') || '')).toLowerCase();
  const isTinyOrIcon = (r.width <= 48 && r.height <= 48) || /\b(avatar|emoji|icon|logo)\b/.test(meta);
  if (isTinyOrIcon) continue;
  const minBig = Math.min(Number(minSide) || 120, 100);
  const okRender = bigSide >= minBig && smallSide >= 56;
  const okNatural = natBig >= 200 && r.width >= 60 && r.height >= 40;
  if (!okRender && !okNatural) continue;
  resultImgs.push(img);
}

const countResultImgs = el => {
  if (!el) return 0;
  let n = 0;
  for (const im of resultImgs) {
    if (el === im || el.contains(im)) n++;
  }
  return n;
};

const hasIndex = s => /(?:ảnh|anh|hình|hinh|image|cảnh|canh|scene|video|clip)\s*(?:(?:số|so)\s*)?#?\s*\d+|(?:^|\s)#\s*\d+/i.test(s);
const hasWorker = s => /(?:đệ|de|sub[\s-]?agent|agent|worker)\s*(?:(?:số|so)\s*)?#?\s*\d+/i.test(s);
const isUserTurn = el => {
  if (!myRole || !el) return false;
  if (el.getAttribute && el.getAttribute('data-message-role') === myRole) return true;
  if (el.querySelectorAll) {
    for (const child of el.querySelectorAll('[data-message-role]')) {
      if (child.getAttribute('data-message-role') === myRole) return true;
    }
  }
  return false;
};

const images = [];
for (const img of resultImgs) {
  const fig = img.closest('figure');
  const figCapNode = fig ? fig.querySelector('figcaption') : null;
  const figCap = figCapNode ? clean(figCapNode.innerText || figCapNode.textContent) : '';
  const label = clean(img.alt) || clean(img.getAttribute('aria-label')) || figCap;

  let card = img;
  let cur = img.parentElement;
  for (let depth = 0; depth < 10 && cur && cur !== root && cur !== document.body && cur !== document.documentElement; depth++) {
    if (!inside(cur)) break;
    if (countResultImgs(cur) !== 1) break;
    card = cur;
    if (cur.hasAttribute('data-message-turn-id') || cur.hasAttribute('data-message-role')) break;
    cur = cur.parentElement;
  }

  const ownText = card !== img ? clean(card.innerText || card.textContent) : '';
  let sibBase = card;
  for (let up = 0; up < 6 && !sibBase.previousElementSibling && sibBase.parentElement &&
      sibBase.parentElement !== root && sibBase.parentElement !== document.body &&
      sibBase.parentElement !== document.documentElement &&
      inside(sibBase.parentElement) && countResultImgs(sibBase.parentElement) === 1; up++) {
    sibBase = sibBase.parentElement;
  }
  const prevParts = [];
  const visitedSibs = new Set();
  let prevLen = 0;
  let foundIdx = hasIndex(label) || hasIndex(ownText);
  let foundWorker = hasWorker(label) || hasWorker(ownText);
  let sib = sibBase.previousElementSibling;
  for (let steps = 0; steps < 4 && sib; steps++, sib = sib.previousElementSibling) {
    if (!inside(sib) || countResultImgs(sib) > 0 || isUserTurn(sib)) break;
    visitedSibs.add(sib);
    const txt = clean(sib.innerText || sib.textContent);
    if (!txt) continue;
    if (foundIdx) {
      if (!foundWorker && hasWorker(txt) && !hasIndex(txt) && txt.length <= 80) {
        prevParts.unshift(txt);
        foundWorker = true;
      }
      break;
    }
    prevParts.unshift(txt);
    prevLen += txt.length + 1;
    if (hasIndex(txt)) foundIdx = true;
    if (hasWorker(txt)) foundWorker = true;
    if (prevLen >= 220) break;
  }

  if (!foundIdx) {
    let cardTurn = card.closest('[data-message-turn-id]') || card.closest('[data-message-role]') || null;
    if (cardTurn && countResultImgs(cardTurn) === 1) {
      for (let up = 0; up < 4 && !cardTurn.previousElementSibling && cardTurn.parentElement &&
          cardTurn.parentElement !== root && cardTurn.parentElement !== document.body &&
          cardTurn.parentElement !== document.documentElement &&
          inside(cardTurn.parentElement) && countResultImgs(cardTurn.parentElement) === 1; up++) {
        cardTurn = cardTurn.parentElement;
      }
      let prevTurn = cardTurn.previousElementSibling;
      for (let tSteps = 0; tSteps < 2 && prevTurn; tSteps++, prevTurn = prevTurn.previousElementSibling) {
        if (prevTurn === myTurn || (myTurn && (prevTurn.contains(myTurn) || myTurn.contains(prevTurn)))) break;
        if (!inside(prevTurn) || countResultImgs(prevTurn) > 0 || isUserTurn(prevTurn)) break;
        if (visitedSibs.has(prevTurn)) continue;
        visitedSibs.add(prevTurn);
        const txt = clean(prevTurn.innerText || prevTurn.textContent);
        if (!txt) continue;
        if (foundIdx) {
          if (!foundWorker && hasWorker(txt) && !hasIndex(txt) && txt.length <= 80) {
            prevParts.unshift(txt);
            foundWorker = true;
          }
          break;
        }
        prevParts.unshift(txt);
        prevLen += txt.length + 1;
        if (hasIndex(txt)) foundIdx = true;
        if (hasWorker(txt)) foundWorker = true;
        if (prevLen >= 220) break;
      }
    }
  }

  const combined = [];
  const prevText = clean(prevParts.join(' '));
  if (prevText) combined.push(prevText.length > 220 ? prevText.slice(-220).trim() : prevText);
  if (ownText && (!prevText || !prevText.includes(ownText))) {
    combined.push(ownText.length > 220 ? ownText.slice(0, 220).trim() : ownText);
  }
  if (label && !clean(combined.join(' ')).includes(label)) {
    combined.push(label);
  }
  let context = clean(combined.join(' '));
  if (context.length > 320) context = context.slice(-320).trim();

  images.push({
    src: img.currentSrc || img.src || '',
    w: img.naturalWidth || 0,
    h: img.naturalHeight || 0,
    done: Boolean(img.complete && img.naturalWidth > 0),
    label,
    context,
  });
}

const videos = [...root.querySelectorAll('video')].filter(inside).length;

const tailParts = [];
const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
while (walker.nextNode()) {
  const node = walker.currentNode;
  const parent = node.parentElement;
  if (!parent) continue;
  const tag = (parent.tagName || '').toLowerCase();
  if (tag === 'script' || tag === 'style' || tag === 'noscript') continue;
  if (!inside(parent)) continue;
  const txt = clean(node.nodeValue);
  if (txt) tailParts.push(txt);
}
const tail = clean(tailParts.join(' ')).slice(0, 8000);

return {found: true, images, videos, tail};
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
_IMAGE_REFUSAL_RE = re.compile(
    r"(?:không|chưa)\s+(?:thể\s+)?(?:tiếp tục\s+)?tạo\s+(?:được\s+)?(?:các\s+|những\s+|bức\s+|tấm\s+)?(?:hình\s+)?ảnh"
    r"|(?:can't|cannot|can not|unable to|won't)\s+(?:continue\s+)?(?:create|generate|make|produce)\s+(?:this|that|the|a|an|these|those|any)?\s*(?:image|picture|photo)s?"
    r"|vi phạm chính sách|violat(?:es?|ing)\s+(?:our\s+|the\s+)?(?:content\s+|safety\s+)?polic"
    r"|không khả dụng (?:ở|tại|với)|not available in your (?:country|region)|isn't available in your (?:country|region)",
    re.IGNORECASE,
)
_SCRIPT_TIMEOUT_LOCK = threading.Lock()
_SCRIPT_TIMEOUT_STATE: dict[int, dict[str, object]] = {}


def _read_script_timeout(driver):
    timeouts = getattr(driver, "timeouts", None)
    if timeouts is not None:
        try:
            value = timeouts.script
            if isinstance(value, (int, float)) and value > 0:
                return float(value)
        except Exception:
            pass
    try:
        value = getattr(driver, "_script_timeout_s", None)
        if isinstance(value, (int, float)) and value > 0:
            return float(value)
    except Exception:
        pass
    return None


@contextlib.contextmanager
def _script_timeout_guard(driver, min_seconds=90.0):
    """Tạm nâng script timeout lên tối thiểu `min_seconds` theo refcount trên từng driver để không đè luồng video song song."""
    setter = getattr(driver, "set_script_timeout", None)
    if not callable(setter):
        yield
        return
    key = id(driver)
    entered = False
    with _SCRIPT_TIMEOUT_LOCK:
        state = _SCRIPT_TIMEOUT_STATE.get(key)
        if state is None:
            orig = _read_script_timeout(driver)
            changed = False
            applied = None
            if orig is None or orig < min_seconds:
                try:
                    setter(min_seconds)
                    changed = True
                    applied = float(min_seconds)
                except Exception:
                    changed = False
            state = {"count": 1, "orig": orig, "changed": changed, "applied": applied}
            _SCRIPT_TIMEOUT_STATE[key] = state
        else:
            state["count"] = int(state["count"]) + 1
            cur = _read_script_timeout(driver)
            if cur is None or cur < min_seconds:
                try:
                    setter(min_seconds)
                    state["changed"] = True
                    state["applied"] = float(min_seconds)
                except Exception:
                    pass
        entered = True
    try:
        yield
    finally:
        if entered:
            with _SCRIPT_TIMEOUT_LOCK:
                state = _SCRIPT_TIMEOUT_STATE.get(key)
                if state is not None:
                    state["count"] = int(state["count"]) - 1
                    if state["count"] <= 0:
                        _SCRIPT_TIMEOUT_STATE.pop(key, None)
                        if state["changed"]:
                            cur = _read_script_timeout(driver)
                            applied = state["applied"]
                            orig = state["orig"]
                            if orig is not None and (cur is None or applied is None or abs(cur - applied) < 1e-6):
                                try:
                                    setter(orig)
                                except Exception:
                                    pass


def _is_playwright(browser):
    checker = getattr(browser, "_is_playwright_driver", None)
    if callable(checker):
        try:
            if checker():
                return True
        except Exception:
            pass
    return getattr(getattr(browser, "driver", None), "engine_id", "") == "playwright"


def _safe_current_url(browser):
    for target in (getattr(browser, "driver", None), browser):
        if target is None:
            continue
        try:
            url = getattr(target, "current_url", "") or ""
            if url:
                return str(url)
        except Exception:
            pass
    return ""


def _image_ext_from_src(src):
    text = str(src or "").strip()
    if text.lower().startswith("data:image/"):
        match = re.match(r"^data:image/([a-zA-Z0-9.+-]+)", text, re.IGNORECASE)
        if match:
            fmt = match.group(1).lower().split("+")[0]
            if fmt in ("jpeg", "jpg"):
                return ".jpg"
            if fmt in ("png", "webp"):
                return f".{fmt}"
        return ".png"
    try:
        parsed = urllib.parse.urlparse(text)
        suffix = Path(urllib.parse.unquote(parsed.path)).suffix.lower()
        if suffix == ".jpeg":
            return ".jpg"
        if suffix in IMAGE_FILES:
            return suffix
        qs = urllib.parse.parse_qs(parsed.query)
        for key in ("format", "fm", "ext", "type"):
            for value in qs.get(key) or []:
                fmt = str(value or "").strip().lower().lstrip(".")
                if fmt in ("jpeg", "jpg"):
                    return ".jpg"
                if fmt in ("png", "webp"):
                    return f".{fmt}"
    except Exception:
        pass
    return ".png"


def _detect_image_ext_from_bytes(data):
    """Nhận diện phần mở rộng ảnh hợp lệ (.png/.jpg/.webp) từ magic bytes."""
    if not isinstance(data, (bytes, bytearray)):
        return ""
    header = bytes(data[:16])
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return ".webp"
    return ""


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


def result_images_labeled(browser, marker, item_marker=""):
    """Đọc TẤT CẢ ảnh Muse trả về sau tin nhắn chứa `marker` (không giới hạn 6 ảnh), kèm nhãn, ngữ cảnh lân cận và chữ trả lời."""
    try:
        if item_marker:
            raw = browser.driver.execute_script(JS_RESULT_IMAGES_LABELED, marker, MIN_SIDE, IMAGE_REPLY_TAG, item_marker)
        else:
            raw = browser.driver.execute_script(JS_RESULT_IMAGES_LABELED, marker, MIN_SIDE, IMAGE_REPLY_TAG)
    except Exception:
        raw = None
    if not isinstance(raw, dict):
        return {"found": False, "images": [], "videos": 0, "tail": ""}
    images = []
    for item in raw.get("images") or []:
        if not isinstance(item, dict):
            continue
        images.append({
            "src": str(item.get("src") or ""),
            "w": int(item.get("w") or 0),
            "h": int(item.get("h") or 0),
            "done": bool(item.get("done")),
            "label": str(item.get("label") or "").strip(),
            "context": str(item.get("context") or "").strip(),
        })
    return {
        "found": bool(raw.get("found")),
        "images": images,
        "videos": int(raw.get("videos") or 0),
        "tail": str(raw.get("tail") or ""),
    }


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
    try:
        with _script_timeout_guard(browser.driver, 90.0):
            result = browser.driver.execute_async_script(JS_FETCH, src) or {}
    except Exception as error:
        result = {"ok": False, "error": str(error)}
    if result.get("ok") and result.get("data"):
        try:
            return base64.b64decode(result["data"])
        except Exception:
            pass
    with browser.exclusive():
        if _is_playwright(browser) and hasattr(browser.driver, "bring_active_page_to_front"):
            try:
                browser.driver.bring_active_page_to_front()
            except Exception:
                pass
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
            if _is_playwright(browser) and hasattr(browser.driver, "bring_active_page_to_front"):
                try:
                    browser.driver.bring_active_page_to_front()
                except Exception:
                    pass
            box = browser.composer()
            if not box:
                return False
            box.clear()
            box.click()
            box.send_keys(IMAGE_REPLY)
            box.send_keys(Keys.ENTER)
            if (
                _is_playwright(browser)
                and hasattr(browser, "_verify_prompt_submitted")
                and hasattr(browser, "_click_composer_send_button")
                and not browser._verify_prompt_submitted(box, IMAGE_REPLY_TAG, timeout_s=0.4)
            ):
                browser._click_composer_send_button(box)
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


def download_image_src(
    browser,
    src,
    dest_dir,
    number,
    prompt,
    max_attempts=3,
    existing_path="",
    existing_sha256="",
) -> dict:
    """Tải và xác minh ảnh từ `src` (data:image, đọc trong trang hoặc HTTP fallback) kèm retry không gửi lại prompt."""
    from . import muse_network

    src_str = str(src or "").strip()
    ext = _image_ext_from_src(src_str)

    def _clean_image_ext(value):
        cand = str(value or "").strip().lower()
        if cand and not cand.startswith("."):
            cand = f".{cand}"
        return cand if cand in IMAGE_FILES else ""

    def _fetch_http_bytes(url):
        fetched = muse_network.fetch_url_bytes(url)
        if isinstance(fetched, tuple) and len(fetched) >= 2:
            return fetched[0], _clean_image_ext(fetched[1])
        if isinstance(fetched, tuple) and len(fetched) == 1:
            return fetched[0], ""
        return fetched, ""

    def _fetch(part_path):
        if not src_str:
            raise ValueError("Thiếu đường dẫn ảnh nguồn để tải xuống.")
        detected_ext = ""
        if src_str.lower().startswith("data:image/"):
            if "," not in src_str:
                raise ValueError("Dữ liệu data:image không hợp lệ.")
            data = base64.b64decode(src_str.split(",", 1)[1], validate=False)
        elif browser is not None:
            downloads_dir = getattr(browser, "downloads", None)
            try:
                files_before = set(downloads_dir.iterdir()) if downloads_dir is not None and downloads_dir.exists() else set()
            except Exception:
                files_before = set()
            data = b""
            read_err = None
            try:
                data = read_image(browser, src_str, files_before) or b""
            except Exception as err:
                read_err = err
                data = b""
            if not data and src_str.lower().startswith(("http://", "https://")):
                data, detected_ext = _fetch_http_bytes(src_str)
            elif not data and read_err is not None:
                raise read_err
        else:
            data, detected_ext = _fetch_http_bytes(src_str)
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise RuntimeError("Không đọc được dữ liệu ảnh từ nguồn.")
        raw_bytes = bytes(data)
        if not detected_ext:
            detected_ext = _detect_image_ext_from_bytes(raw_bytes)
        if part_path is not None:
            part = Path(part_path)
            part.parent.mkdir(parents=True, exist_ok=True)
            part.write_bytes(raw_bytes)
        if detected_ext:
            return raw_bytes, detected_ext
        return raw_bytes

    return muse_network.download_with_retries(
        dest_dir=dest_dir,
        number=number,
        prompt=prompt,
        ext=ext,
        kind="image",
        fetch_fn=_fetch,
        max_attempts=max_attempts,
        existing_path=existing_path,
        existing_sha256=existing_sha256,
    )


def generate_image_batch(
    browser,
    items,
    agent_count,
    aspect="16:9",
    before_submit=None,
    on_image_ready=None,
    images=None,
    timeout=1800,
    stop_event=None,
    on_sent=None,
    next_item=None,
    on_follow_result=None,
) -> dict:
    """Chạy 1 wave tạo nhiều ảnh đồng thời trên Đoạn chat phụ (side chat) theo chế độ Muse Network.

    `next_item(entry)` (tùy chọn, chế độ xếp hàng theo đệ): khi một ảnh vừa tải xong, trả `(số_ảnh, prompt)`
    của tác vụ kế tiếp hoặc None. Tác vụ đó được gửi thêm vào CÙNG đoạn chat cho đệ vừa rảnh.
    `on_follow_result(số_ảnh, "sent"|"unsent"|"uncertain", lỗi)` báo kết quả gửi để engine ghi nhận.
    """
    from . import muse_network

    normalized_items = [(int(idx), str(prompt or "")) for idx, prompt in (items or [])]
    expected_indices = [idx for idx, _ in normalized_items]
    if not normalized_items:
        return {
            "send_uncertain": False,
            "chat_url": _safe_current_url(browser),
            "matched": {},
            "unmatched": [],
            "missing": [],
            "duplicate_indices": [],
            "main_quota": False,
            "quota_error": "",
            "subagent_notes": [],
        }

    if stop_event is not None and stop_event.is_set():
        raise MuseFailure("Đã dừng tạo ảnh theo yêu cầu.", unsent=True)

    # 1. Side Chat ONLY — tuyệt đối không chiếm main chat (tái sử dụng nếu đã ở đoạn chat phụ trống).
    already_in_side_chat = False
    try:
        cur_url = _safe_current_url(browser)
        turn_count_fn = getattr(browser, "turn_count", None)
        if "/thread/" in cur_url and callable(turn_count_fn):
            turns = turn_count_fn()
            if (
                isinstance(turns, int)
                and not isinstance(turns, bool)
                and turns == 0
                and browser.composer() is not None
                and not browser.named("button", {"Dừng", "Stop"})
            ):
                already_in_side_chat = True
    except Exception:
        already_in_side_chat = False

    if not already_in_side_chat:
        opened = browser.open_side_chat()
        if not opened:
            raise MuseFailure("Không mở được đoạn chat phụ (side chat) để tạo ảnh.", unsent=True)

    # 2. Kiểm tra guard (chỉ chặn captcha/xác minh; không chặn theo hạn mức/credit) & nút Dừng trước khi gửi.
    try:
        browser.guard()
    except MuseFailure as err:
        if getattr(err, "state", "") == "attention":
            raise
    if browser.named("button", {"Dừng", "Stop"}):
        browser.wait_previous()

    # 3. Tìm ô nhập trong side chat.
    box = browser.composer()
    if not box:
        raise MuseFailure(
            "Phiên đăng nhập đã hết hạn hoặc ô nhập Muse thay đổi. Chưa gửi.",
            state="attention",
            unsent=True,
        )

    # 4. Dọn ảnh đính kèm cũ và tải ảnh tham chiếu (nếu có).
    browser.clear_attachments()
    if images:
        browser.phase("Đang tải ảnh tham chiếu lên Muse")
        browser.attach_images(images)
        box = browser.wait(browser.composer, 10, "Ảnh đã chọn nhưng không tìm thấy lại ô nhập trên Muse.")

    # 5. Tạo prompt Muse Network chuẩn cho wave ảnh.
    request = muse_network.build_image_batch_prompt(normalized_items, agent_count, aspect)

    # 6. Tạo dấu nhận dạng duy nhất và chụp snapshot ảnh hiện có trước khi gửi.
    marker = prompt_marker(request)
    item_marker = re.sub(r"\s+", " ", str(normalized_items[0][1] or "")).strip()[:40]
    before_srcs = {
        img["src"]
        for img in (result_images_labeled(browser, marker, item_marker).get("images") or [])
        if img.get("src")
    }

    # 7. Send-Uncertainty Guard: ghi nhận ngay trước khi gửi; lỗi sau submit_called KHÔNG tự gửi lại.
    submit_called = False

    def _before():
        nonlocal submit_called
        submit_called = True
        if callable(before_submit):
            before_submit()

    try:
        with browser.exclusive():
            browser.type_and_send(box, request, request, marker, images, _before, True)
    except MuseFailure as err:
        if getattr(err, "unsent", False):
            raise
        if submit_called:
            return {
                "send_uncertain": True,
                "error": str(err),
                "chat_url": _safe_current_url(browser),
                "matched": {},
                "unmatched": [],
                "missing": list(expected_indices),
                "duplicate_indices": [],
                "main_quota": False,
                "quota_error": "",
                "subagent_notes": [],
            }
        raise
    except Exception as err:
        if submit_called:
            return {
                "send_uncertain": True,
                "error": str(err),
                "chat_url": _safe_current_url(browser),
                "matched": {},
                "unmatched": [],
                "missing": list(expected_indices),
                "duplicate_indices": [],
                "main_quota": False,
                "quota_error": "",
                "subagent_notes": [],
            }
        raise

    chat_url = _safe_current_url(browser)
    if callable(on_sent):
        try:
            on_sent(chat_url)
        except Exception:
            pass

    def _safe_phase(msg: str) -> None:
        try:
            browser.phase(msg)
        except Exception:
            pass

    _safe_phase("Muse Network đang tạo ảnh hàng loạt")

    # 8. Poll mỗi 3 giây và gọi on_image_ready ngay khi từng ảnh hoàn tất.
    # TUYỆT ĐỐI KHÔNG thoát sớm vì chữ trả lời của Muse (hết lượt/lỗi đệ lẻ/nhắc quy tắc/chưa tạo được ảnh...):
    # chỉ thoát khi đủ N ảnh đã tải, hoặc người dùng bấm Dừng, hoặc đủ >= N ảnh thật đã dừng hẳn, hoặc hết timeout 30 phút.
    timeout = max(1, int(timeout or 1800))
    until = time.monotonic() + timeout
    followup_blocked = False

    def _report_follow(idx, status, err=""):
        if callable(on_follow_result):
            try:
                on_follow_result(idx, status, err)
            except Exception:
                pass

    def _focus_wave():
        """True nếu đang ở đúng tab đoạn chat phụ của đợt (hoặc trình duyệt không hỗ trợ chọn tab)."""
        if not hasattr(browser, "focus_chat_window"):
            return True
        with browser.exclusive():
            return bool(browser.focus_chat_window(wave_handle))

    def _send_reminder(missing_indices):
        """Nhắc TẤT CẢ đệ gửi ảnh còn thiếu về đúng đoạn chat phụ của đợt (không tạo ảnh mới, chỉ gửi ảnh đã làm xong)."""
        nonlocal until
        nums = ", ".join(str(i) for i in missing_indices)
        req = (
            f"Các đệ ơi, mình chưa nhận được ảnh số: {nums}. "
            "Đệ nào đã làm xong thì gửi ảnh của mình về đây ngay, ghi rõ Ảnh số mấy. "
            "Không tạo ảnh mới, chỉ gửi ảnh đã làm xong."
        )
        try:
            # Giữ khóa suốt từ lúc chọn tab đến lúc gửi, để không bị tab khác chen vào.
            with browser.exclusive():
                if not _focus_wave():
                    return False
                box_r = browser.composer()
                if not box_r:
                    return False
                browser.type_and_send(box_r, req, req, prompt_marker(req), [], lambda: None, True)
        except Exception:
            return False
        until = max(until, time.monotonic() + timeout)
        return True

    def _send_followup(entry):
        """Giao tác vụ kế tiếp cho đệ vừa xong (cùng đoạn chat). Lỗi trước khi gửi → trả về hàng đợi."""
        nonlocal until, followup_blocked
        if followup_blocked or (stop_event is not None and stop_event.is_set()):
            return
        got = next_item(entry)
        if not got:
            return
        f_idx, f_prompt = got
        if not _focus_wave():
            _report_follow(f_idx, "unsent", "Không về được đoạn chat phụ của đợt để giao việc tiếp.")
            return
        worker = str(entry.get("worker") or "") if isinstance(entry, dict) else ""
        if not worker and isinstance(entry, dict):
            worker = muse_network.extract_worker_name(f"{entry.get('label', '')}\n{entry.get('context', '')}")
        req = muse_network.build_followup_prompt("image", (f_idx, f_prompt), worker, aspect)
        box_f = browser.composer()
        if not box_f:
            _report_follow(f_idx, "unsent", "Không thấy ô nhập Muse để giao việc tiếp.")
            return
        f_marker = prompt_marker(req)
        sent_f = {"v": False}

        def _mark_sent_f():
            sent_f["v"] = True

        try:
            with browser.exclusive():
                browser.type_and_send(box_f, req, req, f_marker, [], _mark_sent_f, True)
        except Exception as err:
            if sent_f["v"]:
                # Đã bấm Gửi nhưng chưa rõ: KHÔNG tự gửi lại, đánh dấu cần kiểm tra và dừng xếp hàng.
                followup_blocked = True
                _report_follow(f_idx, "uncertain", str(err)[:300])
            else:
                _report_follow(f_idx, "unsent", str(err)[:300])
            return
        expected_indices.append(f_idx)
        until = max(until, time.monotonic() + timeout)
        _report_follow(f_idx, "sent", "")

    seen_url = None
    dispatched = set()
    subagent_notes = []
    main_quota = False
    quota_error = ""
    parsed = {
        "matched": {},
        "unmatched": [],
        "missing": list(expected_indices),
        "duplicate_indices": [],
    }
    now_init = time.monotonic()
    # Tab đoạn chat phụ của đợt này: mọi đọc kết quả và gửi nhắc/giao việc đều phải diễn ra ở tab này.
    wave_handle = browser.chat_window() if hasattr(browser, "chat_window") else None
    last_remind = now_init
    reminders = 0
    last_tail = None
    last_activity = now_init
    last_approval_check = 0.0
    prev_fresh_count = 0
    stable = 0
    prev_signature = None

    while time.monotonic() < until:
        if stop_event is not None and stop_event.is_set():
            break

        if hasattr(browser, "focus_chat_window"):
            with browser.exclusive():
                browser.focus_chat_window(wave_handle, need_thread=False)
        cur_url = _safe_current_url(browser)
        if cur_url:
            chat_url = cur_url
            if cur_url != seen_url:
                seen_url = cur_url
                try:
                    browser.url_seen(cur_url)
                except Exception:
                    pass

        try:
            approval_res = muse_network.click_network_approvals(browser)
        except Exception:
            approval_res = 0
        if isinstance(approval_res, dict):
            clicked_approvals = int(approval_res.get("clicked") or 0)
        elif isinstance(approval_res, (int, float)):
            clicked_approvals = int(approval_res)
        else:
            clicked_approvals = 0
        if clicked_approvals > 0:
            last_activity = time.monotonic()
            stable = 0
            prev_signature = None

        state = result_images_labeled(browser, marker, item_marker)
        fresh = [
            img for img in (state.get("images") or [])
            if img.get("src") and img["src"] not in before_srcs
        ]
        tail = state.get("tail") or ""

        quota_cls = muse_network.classify_network_quota_text(tail)
        if quota_cls == "subagent_quota":
            note = " ".join(tail.split())[:300]
            if note and note not in subagent_notes:
                if subagent_notes and note.startswith(subagent_notes[-1]):
                    subagent_notes[-1] = note
                else:
                    subagent_notes.append(note)

        done_fresh = [img for img in fresh if img.get("done")]
        parsed = muse_network.parse_labeled_media_results(done_fresh, expected_indices, kind="image") or {
            "matched": {},
            "unmatched": [],
            "missing": list(expected_indices),
            "duplicate_indices": [],
        }

        dispatched_before = len(dispatched)
        for idx, entry in (parsed.get("matched") or {}).items():
            if idx in dispatched:
                continue
            dispatched.add(idx)
            if callable(on_image_ready):
                try:
                    on_image_ready(idx, entry, chat_url)
                except Exception:
                    pass
            if callable(next_item):
                _send_followup(entry)
        if len(dispatched) > dispatched_before:
            last_activity = time.monotonic()

        if len(dispatched) >= len(expected_indices):
            break

        try:
            needs_main_approval = bool(muse_network.mentions_main_chat_approval(tail))
        except Exception:
            needs_main_approval = False
        if needs_main_approval and (time.monotonic() - last_approval_check) >= 20.0:
            _safe_phase("Muse chờ bấm Chấp nhận file ở chat chính — đang tự duyệt...")
            last_approval_check = time.monotonic()
            try:
                accepted_res = muse_network.auto_accept_main_chat_approvals(browser)
            except Exception:
                accepted_res = 0
            if isinstance(accepted_res, dict):
                accepted = int(accepted_res.get("clicked") or 0)
            elif isinstance(accepted_res, (int, float)):
                accepted = int(accepted_res)
            else:
                accepted = 0
            if accepted > 0:
                last_activity = time.monotonic()
                stable = 0
                prev_signature = None

        try:
            working = bool(
                browser.named(
                    "button,[role='button']",
                    {"Dừng", "Dừng tạo", "Dừng phản hồi", "Stop", "Stop generating", "Stop response"},
                )
            )
        except Exception:
            working = False
        try:
            async_active = bool(muse_network.is_async_network_in_progress(tail))
        except Exception:
            async_active = False
        try:
            handoff_waiting = bool(
                getattr(muse_network, "mentions_handoff_confirmation", lambda _t: False)(tail)
            )
        except Exception:
            handoff_waiting = False

        now = time.monotonic()
        tail_changed_or_working = (tail != last_tail or working)
        if tail_changed_or_working or len(fresh) != prev_fresh_count:
            last_activity = now
            prev_fresh_count = len(fresh)
        if tail_changed_or_working:
            last_tail = tail

        if handoff_waiting and len(done_fresh) < len(expected_indices):
            # Không tự bấm nút đổi đệ sau lưng người dùng — giữ nguyên Chrome và chờ người dùng xác nhận.
            last_activity = time.monotonic()
            stable = 0
            prev_signature = None
            _safe_phase(
                f"Muse đang hỏi xác nhận đổi đệ — hãy bấm xác nhận trong Chrome "
                f"(đã tải {len(dispatched)}/{len(expected_indices)} ảnh)..."
            )
        elif not working:
            if len(dispatched) >= len(expected_indices):
                break
            if (
                len(done_fresh) >= len(expected_indices)
                and not async_active
                and not handoff_waiting
                and not needs_main_approval
            ):
                # Đủ N ảnh đã xuất hiện thật trên DOM (kể cả khi có ảnh thiếu nhãn) -> chờ ổn định rõ ràng rồi mới kết thúc.
                signature = tuple((img.get("src"), bool(img.get("done"))) for img in fresh)
                stable = stable + 1 if signature == prev_signature else 0
                prev_signature = signature
                if all(img.get("done") for img in fresh) and stable >= 6:
                    break
                if stable >= 10:
                    break
            else:
                # Chưa đủ N ảnh: TUYỆT ĐỐI KHÔNG thoát sớm — giữ nguyên đoạn chat phụ, chờ kiên nhẫn các đệ trả ảnh!
                stable = 0
                prev_signature = None
                if (now - last_activity) >= 30.0:
                    _safe_phase(
                        f"Muse Network đang chờ đủ ảnh ({len(dispatched)}/{len(expected_indices)} ảnh đã tải)..."
                    )
                missing_now = [i for i in expected_indices if i not in dispatched]
                if (
                    missing_now
                    and reminders < REMIND_MAX
                    and (now - last_activity) >= REMIND_IDLE_S
                    and (now - last_remind) >= REMIND_EVERY_S
                ):
                    last_remind = now
                    if _send_reminder(missing_now):
                        reminders += 1
                        last_activity = now
                        _safe_phase(
                            f"Đã nhắc các đệ gửi ảnh số {', '.join(str(i) for i in missing_now)} "
                            f"(lần {reminders}/{REMIND_MAX})..."
                        )
        else:
            stable = 0
            prev_signature = None

        remaining = until - time.monotonic()
        if remaining <= 0:
            break
        sleep_s = min(3.0, remaining)
        if stop_event is not None:
            wait_fn = getattr(stop_event, "wait", None)
            if callable(wait_fn):
                if wait_fn(sleep_s):
                    break
            else:
                time.sleep(sleep_s)
                if stop_event.is_set():
                    break
        else:
            time.sleep(sleep_s)

    matched = parsed.get("matched") or {}
    return {
        "send_uncertain": False,
        "chat_url": chat_url,
        "matched": matched,
        "unmatched": parsed.get("unmatched") or [],
        "missing": parsed["missing"] if "missing" in parsed else [i for i in expected_indices if i not in matched],
        "duplicate_indices": parsed.get("duplicate_indices", []),
        "main_quota": main_quota,
        "quota_error": quota_error,
        "subagent_notes": subagent_notes,
    }


MuseBrowser.generate_image = generate_image
MuseBrowser.fetch_existing_image = fetch_existing_image
MuseBrowser.generate_image_batch = generate_image_batch
