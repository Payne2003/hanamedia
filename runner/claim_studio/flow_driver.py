"""Bộ điều khiển Google Flow cho Claim Studio (chỉ phần ẢNH).

Đã đối chiếu với trang Flow thật (30/12/2026). Những điểm quyết định:
- Nút gửi (mũi tên, "Bắt đầu tạo") KHÔNG nhận cú bấm giả `element.click()` trong JavaScript: phải bấm bằng chuột thật.
- Mỗi ảnh có mã cố định `data-media-id`. Lưới ảnh là danh sách ảo nên không đánh dấu lên phần tử, chỉ dùng mã này.
- Ô đang tạo (`flow-pending-tile`) chứa nguyên văn prompt. Khi ảnh xong, mã ảnh và prompt cùng nằm trong một ô khoảng
  3 giây: bộ theo dõi trong trang ghi lại cặp đó, nhờ vậy biết chắc ảnh nào của cảnh nào.
- Nút "Tải xuống" trên ô tải ảnh gốc; tên tệp kết thúc bằng 8 ký tự đầu của mã ảnh.

Không chắc ảnh thuộc cảnh nào thì báo lỗi cảnh đó, không đoán. Chế độ video chưa được nối.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from .jobs import SceneJob
from .runner import Blocked, CapacityFull, QuotaExceeded, SubmitUncertain

ENTER = "\ue007"
ESCAPE = "\ue00c"
QUALITY_LABEL = {"1k": "1K", "2k": "2K", "4k": "4K"}
SEND_BUTTON = 'button[aria-label="Bắt đầu tạo"], flow-generate-icon-button button'
MAX_FLOW_PARALLEL = 12  # nhiều hơn thì ô đang tạo bị đẩy khỏi phần lưới đang hiển thị

QUOTA_RE = re.compile(r"quá nhiều|too many|đang bận|try again later|thử lại sau|giới hạn", re.I)
CAPACITY_RE = re.compile(r"too many (?:media )?generations in progress|concurrent generation limit|"
                         r"quá nhiều.{0,50}(?:đang tạo|đang xử lý|cùng lúc)|giới hạn.{0,40}(?:đồng thời|cùng lúc)", re.I)
BLOCK_RE = re.compile(r"captcha|xác minh (rằng )?bạn|verify (that )?you|hoạt động bất thường|unusual activity|"
                      r"hết tín dụng|không đủ tín dụng|not enough credits|out of credits", re.I)
FAIL_RE = re.compile(r"không thành công|thất bại|không thể tạo|đã xảy ra lỗi|lỗi|vi phạm|chính sách|failed|error|policy", re.I)

# Đọc lưới ảnh và ghi cặp prompt -> mã ảnh. Bộ theo dõi chạy trong trang mỗi 250ms, tự cài lại sau khi trang tải lại.
JS_SNAPSHOT = r"""
const norm = t => (t || '').replace(/\s+/g, ' ').trim();
if (!window.__claimTrack) {
  const track = {seen: {}, src: {}};
  track.scan = () => {
    const out = {pending: [], failed: [], ids: []};
    for (const c of document.querySelectorAll('flow-tile-container')) {
      const img = c.querySelector('img[data-media-id]');
      const wait = c.querySelector('flow-pending-tile');
      const sub = wait && wait.querySelector('.subtitle');
      const key = sub ? norm(sub.textContent) : '';
      if (img) {
        const id = img.dataset.mediaId;
        out.ids.push(id);
        track.src[id] = img.currentSrc || img.src;
        if (key) {
          const list = track.seen[key] = track.seen[key] || [];
          if (!list.includes(id)) list.push(id);
        }
      } else if (key) {
        const copy = wait.cloneNode(true);
        copy.querySelectorAll('.subtitle,mat-icon,button').forEach(e => e.remove());
        out.pending.push({prompt: key, label: norm(copy.textContent).slice(0, 200)});
      } else if (c.querySelector('button[aria-label="Thử lại"],button[aria-label="Retry"]')) {  // ô hỏng, chưa chắc có prompt
        const copy = c.cloneNode(true);
        copy.querySelectorAll('mat-icon,button').forEach(e => e.remove());
        out.failed.push(norm(copy.textContent).slice(0, 4000));
      }
    }
    return out;
  };
  window.__claimTrack = track;
  setInterval(() => { try { track.scan(); } catch (e) {} }, 250);
}
const now = window.__claimTrack.scan();
const box = document.querySelector('flow-prompt-box [role="textbox"]');
const send = document.querySelector('button[aria-label="Bắt đầu tạo"], flow-generate-icon-button button');
return {
  ...now, seen: window.__claimTrack.seen, box: box ? norm(box.textContent) : '',
  can_send: !!send && !send.disabled,
  notice: [...document.querySelectorAll('mat-snack-bar-container,[role="alert"],[role="alertdialog"],[role="dialog"]')]
    .map(e => norm(e.innerText)).filter(Boolean).join(' | ').slice(0, 1000),
  captcha: [...document.querySelectorAll('iframe[src*="recaptcha"][src*="bframe"]')]
    .some(e => { const r = e.getBoundingClientRect(); return r.width > 100 && r.height > 100 && r.top >= 0 &&
                 getComputedStyle(e).visibility !== 'hidden'; }),
};
"""

# Cuộn lưới ảnh: arguments[0] = 'top' hoặc 'down'. Trả về false khi đã hết lưới.
JS_SCROLL = r"""
const v = document.querySelector('cdk-virtual-scroll-viewport');
if (!v) return false;
const old = v.scrollTop;
v.scrollTop = arguments[0] === 'top' ? 0 : old + v.clientHeight * 0.7;
return v.scrollTop !== old;
"""

# Đánh dấu nút trong bảng cài đặt hoặc menu có chữ khớp regex, để bấm bằng chuột thật.
JS_MARK = r"""
document.querySelectorAll('[data-claim-target]').forEach(e => e.removeAttribute('data-claim-target'));
const re = new RegExp(arguments[0], 'i');
const visible = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
const text = e => { const c = e.cloneNode(true); c.querySelectorAll('mat-icon').forEach(i => i.remove());
                    return (c.textContent || '').replace(/\s+/g, ' ').trim(); };
const area = e => { const r = e.getBoundingClientRect(); return r.width * r.height; };
const hits = [...document.querySelectorAll('.cdk-overlay-container button,.cdk-overlay-container [role]')]
  .filter(e => /^(button|option|menuitem|menuitemradio|tab|radio)$/.test(e.getAttribute('role') || e.tagName.toLowerCase()))
  .filter(e => visible(e) && (re.test(text(e)) || re.test(e.getAttribute('aria-label') || '')))
  .sort((a, b) => area(a) - area(b));
if (!hits.length) return false;
hits[0].setAttribute('data-claim-target', '1');
return true;
"""

# Đánh dấu nút «Dự án mới» ở trang chủ Flow (hoặc tab «Dự án» khi nút chưa hiện).
JS_MARK_NEW_PROJECT = r"""
document.querySelectorAll('[data-claim-target]').forEach(e => e.removeAttribute('data-claim-target'));
const text = e => { const c = e.cloneNode(true); c.querySelectorAll('mat-icon').forEach(i => i.remove());
                    return (c.textContent || '').replace(/\s+/g, ' ').trim(); };
const buttons = [...document.querySelectorAll('button,[role="tab"],[role="button"]')]
  .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
const pick = (re, kind) => {
  const hit = buttons.find(e => re.test(text(e)));
  if (hit) hit.setAttribute('data-claim-target', '1');
  return hit ? kind : '';
};
return pick(/^(dự án mới|new project)$/i, 'new') || pick(/^(dự án|projects)$/i, 'tab');
"""

JS_SETTINGS = r"""
const b = document.querySelector('flow-prompt-box button[aria-label="Điều kiện kích hoạt cài đặt"]');
return b ? (b.innerText || '').replace(/\s+/g, ' ').trim() : '';
"""

JS_SRC = "return (window.__claimTrack && window.__claimTrack.src[arguments[0]]) || '';"

# Tải địa chỉ ảnh bằng chính phiên trình duyệt (có cookie đăng nhập), trả về dữ liệu base64.
JS_FETCH = r"""
const url = arguments[0];
const done = arguments[arguments.length - 1];
fetch(url, {credentials: 'include'})
  .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.blob(); })
  .then(blob => new Promise((ok, bad) => {
    const fr = new FileReader();
    fr.onload = () => ok({type: blob.type, data: fr.result});
    fr.onerror = bad;
    fr.readAsDataURL(blob);
  }))
  .then(o => done({ok: true, type: o.type, data: o.data}))
  .catch(e => done({ok: false, error: String(e)}));
"""


def normalize_prompt(text: str) -> str:
    """Một dòng, một dấu cách: xuống dòng trong ô prompt của Flow sẽ gửi lệnh khi chưa gõ xong."""
    return re.sub(r"\s+", " ", str(text or "")).strip()


@dataclass
class _Sent:
    prompt: str
    started: float
    media_id: str = ""
    missing_since: float | None = None


class FlowClaimDriver:
    """Gửi và tải ảnh qua một phiên FlowImageSession đã mở.

    `session` cần có: `.driver` (Selenium hoặc Playwright của app), `.prompt(text)`, `.prompt_box()`, `.dump(reason)`.
    """

    max_parallel = MAX_FLOW_PARALLEL

    def __init__(self, session, downloads: Path, *, quality: str = "1k", wait_seconds: float = 90.0,
                 create_seconds: float = 600.0, poll_seconds: float = 0.5, sleep=time.sleep, clock=time.monotonic,
                 project_key: str = "", project_store: Path | None = None):
        self.session = session
        self.driver = session.driver
        self.downloads = Path(downloads)
        self.quality = QUALITY_LABEL.get(quality, "1K")
        self.wait_seconds = wait_seconds
        self.create_seconds = create_seconds
        self.poll_seconds = poll_seconds
        self.sleep = sleep
        self.clock = clock
        self.settings_ok = False
        self.single_tab = False
        self.project_key = project_key
        self.project_store = Path(project_store) if project_store else None
        self.project_ok = False
        self.sent: dict[str, _Sent] = {}
        self.known_ids: set[str] = set()   # ảnh có trước khi gửi, hoặc đã giao cho một cảnh
        self._counter = 0

    # ---- dự án Flow: mở đúng dự án đã lưu, hoặc tạo mới rồi lưu lại địa chỉ ----
    def _load_projects(self) -> dict:
        try:
            data = json.loads(self.project_store.read_text(encoding="utf-8")) if self.project_store.exists() else {}
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _in_project(self) -> bool:
        return "/project/" in str(self.driver.current_url or "") and self.session.prompt_box() is not None

    def _wait(self, check, seconds: float) -> bool:
        deadline = self.clock() + seconds
        while True:
            if check():
                return True
            if self.clock() >= deadline:
                return False
            self.sleep(self.poll_seconds)

    def ensure_project(self) -> None:
        if self.project_ok or not self.project_key or self.project_store is None:
            return
        from runner.flow import JS_FLOW_PAGE
        saved = self._load_projects().get(self.project_key, "")
        if saved:
            self.driver.get(saved)
            if self._wait(self._in_project, 40):
                self.sleep(2)
                self._remember_old_images()
                self.project_ok = True
                return
        last_click = [-100.0]

        def opened():
            if self._in_project():
                return True
            page = self.driver.execute_script(JS_FLOW_PAGE) or {}
            if page.get("signIn"):
                raise Blocked("Flow chưa đăng nhập. Vào Cài đặt → Google Flow → Đăng nhập, xong đóng cửa sổ đó rồi bấm Chạy lại.")
            if not page.get("loading") and self.clock() - last_click[0] > 10:
                clicked = self._click_new_project()
                if clicked:  # 'tab': vừa mở tab Dự án, 2 giây sau mới bấm Dự án mới
                    last_click[0] = self.clock() - (8 if clicked == "tab" else 0)
            return False

        if not self._wait(opened, 75):
            self.session.dump("Không mở được dự án Flow")
            raise Blocked("Không mở được dự án mới trên Flow. Xem profiles/flow-debug.txt rồi thử lại.")
        projects = self._load_projects()
        projects[self.project_key] = self.driver.current_url
        self.project_store.parent.mkdir(parents=True, exist_ok=True)
        self.project_store.write_text(json.dumps(projects, ensure_ascii=False, indent=2), encoding="utf-8")
        self.sleep(1.5)
        self.project_ok = True

    def _click_new_project(self) -> str:
        """Bấm «Dự án mới» bằng chuột thật (Flow bỏ qua cú bấm giả). Chưa thấy nút thì mở tab «Dự án»."""
        mark = self.driver.execute_script(JS_MARK_NEW_PROJECT)
        if mark:
            self.driver.find_elements("css selector", "[data-claim-target]")[0].click()
        return mark or ""

    def _remember_old_images(self) -> None:
        """Cuộn hết lưới một lần để ghi nhớ ảnh cũ: lưới là danh sách ảo, ảnh cũ hiện ra sau dễ bị tưởng là ảnh mới."""
        self.driver.execute_script(JS_SCROLL, "top")
        for _step in range(200):
            self.sleep(0.3)
            self.known_ids.update(self._snapshot().get("ids") or [])
            if not self.driver.execute_script(JS_SCROLL, "down"):
                break
        self.driver.execute_script(JS_SCROLL, "top")

    # ---- đọc trang ----
    def _snapshot(self) -> dict:
        return self.driver.execute_script(JS_SNAPSHOT) or {}

    def _check_notice(self, snap: dict) -> None:
        notice = str(snap.get("notice") or "")
        if snap.get("captcha") or BLOCK_RE.search(notice):
            self.session.dump("Flow chặn: " + (notice or "CAPTCHA"))
            raise Blocked("Flow yêu cầu xác minh hoặc đã chặn tạo ảnh: " + (notice[:200] or "CAPTCHA")
                          + ". Xử lý trên Flow rồi bấm Chạy lại.")
        if CAPACITY_RE.search(notice):
            raise CapacityFull(notice[:200])
        if QUOTA_RE.search(notice):
            raise QuotaExceeded(notice[:200])

    # ---- thao tác bằng chuột thật ----
    def _elements(self, css: str) -> list:
        return [e for e in self.driver.find_elements("css selector", css) if e.is_displayed()]

    def _hover(self, element) -> None:
        if getattr(self.driver, "engine_id", "") == "playwright":
            from runner.playwright_driver import PlaywrightActionChains as Chains
        else:
            from selenium.webdriver import ActionChains as Chains
        Chains(self.driver).move_to_element(element).perform()

    def _press_escape(self) -> None:
        box = self.session.prompt_box()
        if box is not None:
            box.send_keys(ESCAPE)

    def _click_text(self, pattern: str, label: str, seconds: float = 6.0) -> None:
        if not self._wait(lambda: self.driver.execute_script(JS_MARK, pattern), seconds):
            self.session.dump(f"Không thấy nút: {label}")
            raise Blocked(f"Không thấy nút «{label}» trên Flow. Xem profiles/flow-debug.txt rồi thử lại.")
        self.driver.find_elements("css selector", "[data-claim-target]")[0].click()
        self.sleep(0.5)

    # ---- cài đặt ảnh (một lần cho mỗi phiên) ----
    def _settings_match(self, aspect: str = "16:9") -> bool:
        chip = self.driver.execute_script(JS_SETTINGS) or ""
        return bool(re.search(r"Nano Banana 2\.1", chip) and re.search(rf"(?<!\d){aspect.replace(':', '[_:]')}(?!\d)", chip) and re.search(r"\bx1\b", chip))

    def ensure_image_settings(self, aspect: str = "16:9") -> None:
        if self.settings_ok:
            return
        if not self._settings_match(aspect):
            button = self._elements('flow-prompt-box button[aria-label="Điều kiện kích hoạt cài đặt"]')
            if not button:
                self.session.dump("Không thấy nút cài đặt")
                raise Blocked("Không thấy nút cài đặt ảnh trên Flow. Xem profiles/flow-debug.txt rồi thử lại.")
            button[0].click()
            self.sleep(0.8)
            self._click_text(r"^Hình ảnh$", "Hình ảnh")
            self._click_text(f"^{aspect}$", aspect)
            self._click_text(r"^x1$|^1x$", "x1")
            if not re.search(r"Nano Banana 2\.1", self.driver.execute_script(JS_SETTINGS) or ""):
                self._click_text(r"Nano Banana", "chọn mô hình")
                self._click_text(r"Nano Banana 2\.1", "Nano Banana 2.1")
            self._press_escape()
            if not self._wait(lambda: self._settings_match(aspect), 5):
                self.session.dump("Cài đặt ảnh chưa đúng")
                raise Blocked(f"Chưa chọn được Hình ảnh, {aspect}, x1, Nano Banana 2.1 trên Flow. "
                              "Bạn chọn tay một lần trong dự án Flow rồi bấm Chạy lại.")
        self.settings_ok = True

    # ---- FlowDriver: gửi ----
    def submit(self, job: SceneJob, prompt: str, aspect: str) -> str:
        if job.kind != "image":
            raise Blocked("Chế độ video chưa được nối trong bản này.")
        text = normalize_prompt(prompt)
        if not text:
            raise ValueError("Prompt trống.")
        self.ensure_project()
        if self.single_tab and len(self.driver.window_handles) != 1:
            raise Blocked("Chỉ giữ một tab Flow trong hồ sơ này rồi bấm Tiếp tục tài khoản.")
        self.ensure_image_settings(aspect)
        self.driver.execute_script(JS_SCROLL, "top")  # ô mới nằm trên cùng
        snap = self._snapshot()
        self._check_notice(snap)
        self.known_ids.update(self._new_ids(snap) if not self._open() else ())
        before = self._count(snap, text)

        for _attempt in range(2):
            self.session.prompt(text)
            if self._wait(lambda: self._typed(text), 5):
                break
        else:
            self.session.dump("Không nhập được prompt")
            raise RuntimeError("Không nhập được prompt vào ô của Flow.")

        presses = (self._click_send,) if self.single_tab else (self._click_send, self._click_send, self._press_enter)
        def check_after_click(snapshot):
            try:
                self._check_notice(snapshot)
            except (QuotaExceeded, Blocked) as error:
                raise SubmitUncertain(f"{error} Đã bấm tạo, kiểm tra Flow trước khi gửi lại.") from error

        for press in presses:
            press()
            if self._wait(lambda: self._snapshot().get("box") != text, 6):
                break  # ô prompt đã trống: Flow đã nhận lệnh
            check_after_click(self._snapshot())
        else:
            self.session.dump("Đã bấm mũi tên nhưng Flow không nhận prompt")
            raise RuntimeError("Đã bấm mũi tên nhưng Flow không nhận prompt.")

        def accepted():
            now = self._snapshot()
            if self._count(now, text) > before:
                return True
            check_after_click(now)
            return False

        if not self._wait(accepted, 25):
            self.session.dump("Đã bấm Bắt đầu tạo nhưng không thấy ô mới")
            raise SubmitUncertain("Đã bấm tạo nhưng chưa thấy ô mới. Kiểm tra Flow trước khi chạy lại cảnh này.")
        self._counter += 1
        handle = f"g{self._counter}"
        self.sent[handle] = _Sent(text, self.clock())
        return handle

    def _typed(self, text: str) -> bool:
        snap = self._snapshot()
        return snap.get("box") == text and bool(snap.get("can_send"))

    def _click_send(self) -> None:
        buttons = self._elements(SEND_BUTTON)
        if buttons and buttons[-1].is_enabled():
            buttons[-1].click()

    def _press_enter(self) -> None:
        box = self.session.prompt_box()
        if box is not None:
            box.send_keys(ENTER)

    @staticmethod
    def _count(snap: dict, text: str) -> int:
        """Số lần prompt này đã xuất hiện trên lưới: ô đang tạo cộng ảnh đã xong."""
        return (sum(1 for p in snap.get("pending") or [] if p.get("prompt") == text)
                + len((snap.get("seen") or {}).get(text) or []))

    def _open(self) -> list[_Sent]:
        return [s for s in self.sent.values() if not s.media_id]

    def _new_ids(self, snap: dict) -> list[str]:
        return [i for i in snap.get("ids") or [] if i not in self.known_ids]

    # ---- FlowDriver: chờ ảnh ----
    def poll(self, handle: str) -> str:
        item = self.sent.get(handle)
        if item is None:
            return "error:Không còn theo dõi được cảnh này."
        if item.media_id:
            return "done"
        snap = self._snapshot()
        ready = [i for i in (snap.get("seen") or {}).get(item.prompt) or [] if i not in self.known_ids]
        if ready:
            return self._assign(item, ready[0])
        if snap.get("captcha") or BLOCK_RE.search(str(snap.get("notice") or "")):
            self._check_notice(snap)
        mine = [p for p in snap.get("pending") or [] if p.get("prompt") == item.prompt]
        failed = next((p["label"] for p in mine if FAIL_RE.search(p.get("label") or "")), "")
        if failed:
            return self._fail(handle, "Flow không tạo được ảnh: " + failed[:200])
        now = self.clock()
        if mine:
            item.missing_since = None
        else:
            item.missing_since = item.missing_since if item.missing_since is not None else now
            waited = now - item.missing_since
            fresh = self._new_ids(snap)
            # Lỡ mất lúc ảnh thay ô chờ: chỉ nhận khi đúng một cảnh đang chờ và đúng một ảnh mới.
            if waited > 3 and len(fresh) == 1 and len(self._open()) == 1:
                return self._assign(item, fresh[0])
            broken = snap.get("failed") or []
            if waited > 5 and broken and not fresh:  # ô chờ của cảnh này đã đổi thành ô hỏng có nút Thử lại
                text = next((t for t in broken if item.prompt in t), broken[0]).replace(item.prompt, "").strip()
                self.session.dump("Flow báo tạo hỏng: " + (text or "không ghi lý do"))
                return self._fail(handle, "Flow báo tạo ảnh hỏng" + (f": {text[:200]}" if text else "."))
            if waited > 45:
                self.session.dump("Ô đang tạo biến mất mà không có ảnh")
                notice = str(snap.get("notice") or "")[:150]
                return self._fail(handle, "Flow không trả ảnh cho prompt này." + (f" ({notice})" if notice else ""))
        if now - item.started > self.create_seconds:
            return self._fail(handle, "Quá lâu mà Flow chưa tạo xong ảnh.")
        return "running"

    def _assign(self, item: _Sent, media_id: str) -> str:
        item.media_id = media_id
        self.known_ids.add(media_id)
        return "done"

    def _fail(self, handle: str, reason: str) -> str:
        self.sent.pop(handle, None)
        return "error:" + reason

    # ---- FlowDriver: tải ----
    def fetch(self, handle: str, scene: int, dest_dir: Path) -> Path:
        item = self.sent[handle]
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        reason = ""
        for _attempt in range(2):
            try:
                downloaded = self._download(item.media_id)
                target = dest_dir / f"{scene}{downloaded.suffix.lower()}"
                shutil.move(str(downloaded), target)
                return target
            except Exception as error:  # noqa: BLE001 - thử lại một lần, rồi mới dùng đường dự phòng
                reason = str(error)[:300]
                self.sleep(1.0)
        self.session.dump(f"Nút Tải xuống lỗi ở cảnh {scene}: {reason}")
        if self.quality != "1K":  # không lặng lẽ thay bản 2K/4K bằng bản nhỏ hơn
            raise RuntimeError(f"Không tải được bản {self.quality}: {reason}")
        return self._fetch_direct(item.media_id, scene, dest_dir)

    def _find_tile(self, media_id: str) -> str:
        css = f'flow-image-tile:has(img[data-media-id="{media_id}"])'
        self.driver.execute_script(JS_SCROLL, "top")
        self.sleep(0.2)
        for _step in range(80):
            if self.driver.find_elements("css selector", css):
                return css
            if not self.driver.execute_script(JS_SCROLL, "down"):
                break
            self.sleep(0.3)
        raise RuntimeError("Không tìm thấy ô ảnh trên Flow.")

    def _download(self, media_id: str) -> Path:
        tile = self._find_tile(media_id)
        before = {p.name for p in self.downloads.glob("*")}
        self._hover(self.driver.find_elements("css selector", f"{tile} img[data-media-id]")[0])
        self.sleep(0.3)
        if self.quality == "1K":
            self._tile_button(tile, "Tải xuống").click()
        else:
            self._tile_button(tile, "Tuỳ chọn khác").click()
            self.sleep(0.5)
            self._click_text(r"^Tải xuống", "Tải xuống")
            self._click_text(rf"^{self.quality}\b", self.quality)
        return self._wait_file(media_id, before)

    def _tile_button(self, tile: str, name: str):
        found = self._elements(f'{tile} button[aria-label="{name}"]')
        if not found:
            raise RuntimeError(f"Không thấy nút {name} trên ô ảnh.")
        return found[0]

    def _wait_file(self, media_id: str, before: set[str]) -> Path:
        """Chờ tệp của đúng ảnh này: Flow đặt tên tệp có 8 ký tự đầu của mã ảnh."""
        mark = media_id[:8]
        size: dict[Path, int] = {}
        # Bản 2K/4K phải phóng to trước khi tải nên chờ lâu hơn.
        deadline = self.clock() + (self.wait_seconds if self.quality == "1K" else self.wait_seconds * 3)
        while self.clock() < deadline:
            for path in self.downloads.glob("*"):
                if path.name in before or mark not in path.name or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                    continue
                current = path.stat().st_size
                if current and size.get(path) == current:
                    return path
                size[path] = current
            self.sleep(self.poll_seconds)
        raise RuntimeError("Bấm Tải xuống nhưng không thấy tệp ảnh.")

    def _fetch_direct(self, media_id: str, scene: int, dest_dir: Path) -> Path:
        """Dự phòng khi nút Tải xuống hỏng: lấy ảnh từ địa chỉ của ô (đủ kích thước, nén mạnh hơn bản gốc)."""
        url = self.driver.execute_script(JS_SRC, media_id)
        if not url:
            raise RuntimeError("Không lấy được địa chỉ ảnh.")
        result = self.driver.execute_async_script(JS_FETCH, re.sub(r"=s\d+[\w-]*$", "=s0", url)) or {}
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(result.get("type", ""))
        if not result.get("ok") or not ext:
            raise RuntimeError(f"Tải ảnh lỗi: {result.get('error') or result.get('type') or 'không rõ'}"[:200])
        target = dest_dir / f"{scene}{ext}"
        target.write_bytes(base64.b64decode(str(result["data"]).partition(",")[2]))
        return target
