"""Bộ điều khiển Google Flow cho Claim Studio (chỉ phần ẢNH).

Bám theo tài liệu thao-tac-flow.md: chọn cài đặt ảnh (Hình ảnh, 16:9, Nano Banana 2.1, Cao, x1),
gửi prompt, chờ ô mới, đổi tên ô thành số cảnh, rồi tải về.

CẢNH BÁO: các đoạn JavaScript tìm nút theo tên là suy đoán từ tài liệu. Chưa chạy trên Flow thật.
Mọi lỗi tìm nút đều dừng lại và ghi chẩn đoán, không bấm đoán.
Chế độ video chưa được nối: gửi cảnh video sẽ dừng với thông báo rõ ràng.
"""
from __future__ import annotations

import base64
import re
import shutil
import time
from pathlib import Path

from runner.flow import MOD_KEY

from .jobs import SceneJob
from .runner import Blocked, QuotaExceeded, SubmitUncertain

ENTER = "\ue007"
ESCAPE = "\ue00c"
QUALITY_LABEL = {"1k": "1K", "2k": "2K", "4k": "4K"}

# Bấm phần tử hiển thị có chữ khớp regex (arguments[0]). Chọn phần tử nhỏ nhất trùng khớp.
JS_CLICK = r"""
const re = new RegExp(arguments[0], 'i');
const txt = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
const visible = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
const hits = [...document.querySelectorAll('button,[role="button"],[role="option"],[role="menuitem"],[role="tab"],a,li,div,span')]
  .filter(e => visible(e) && txt(e).length > 0 && txt(e).length < 60 && re.test(txt(e)));
if (!hits.length) return false;
hits.sort((a, b) => a.getBoundingClientRect().width * a.getBoundingClientRect().height -
                    b.getBoundingClientRect().width * b.getBoundingClientRect().height);
const target = hits[0].closest('button,[role="button"],[role="option"],[role="menuitem"],a') || hits[0];
target.scrollIntoView({block: 'center'});
['mouseover', 'mouseenter'].forEach(t => target.dispatchEvent(new MouseEvent(t, {bubbles: true})));
target.click();
return true;
"""

# Liệt kê mã của các ô ảnh đã có (ảnh thật, không phải ô đang tải). Gắn data-claim-id cho ô chưa có mã.
JS_TILES = r"""
const visible = e => { const r = e.getBoundingClientRect(); return r.width > 80 && r.height > 80; };
const out = [];
const stamp = e => { if (!e.dataset.claimId) e.dataset.claimId = 'c' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8); out.push(e.dataset.claimId); };
for (const e of document.querySelectorAll('img')) {
  const src = e.currentSrc || e.src || '';
  if (!visible(e) || !/googleusercontent|storage\.googleapis|blob:/.test(src)) continue;
  stamp(e);
}
// Ô đang tạo: chưa có ảnh, chỉ có phần trăm (ví dụ "50%"). Tính là ô mới ngay khi Flow nhận lệnh.
for (const e of document.querySelectorAll('div,article,li')) {
  if (!visible(e) || e.dataset.claimId) continue;
  const text = (e.innerText || '').replace(/\s+/g, ' ');
  if (!/^\s*\d{1,3}\s?%/.test(text) && !/\b\d{1,3}\s?%/.test(text)) continue;
  if (e.parentElement && e.parentElement.closest('[data-claim-id]')) continue;
  if (e.querySelector('[data-claim-id]')) continue;
  stamp(e);
}
return out;
"""

# Trạng thái một ô theo mã: đang tạo (có %), lỗi, hay xong.
JS_TILE_STATE = r"""
const el = document.querySelector('[data-claim-id="' + arguments[0] + '"]');
if (!el) return {found: false, busy: false, error: ''};
const card = el.closest('[role="listitem"],article') || el.parentElement || el;
const text = (card.innerText || '').replace(/\s+/g, ' ');
return {found: true, busy: /\d{1,3}\s?%/.test(text), error: /không thành công|lỗi|failed/i.test(text) ? text.slice(0, 200) : ''};
"""

# Mở menu chuột phải của ô (arguments[0] = mã ô).
JS_CONTEXT = r"""
const el = document.querySelector('[data-claim-id="' + arguments[0] + '"]');
if (!el) return false;
el.scrollIntoView({block: 'center'});
const r = el.getBoundingClientRect();
el.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: r.x + r.width / 2, clientY: r.y + r.height / 2}));
return true;
"""

# Bấm nút gửi: nút ngoài cùng bên phải trong khung chứa ô prompt (Flow chỉ có mũi tên, không có chữ).
JS_SEND = r"""
const box = arguments[0];
// Flow có nút gửi đúng nhãn "Bắt đầu tạo" (mũi tên →). Ưu tiên nút này, không đoán theo vị trí.
const exact = [...document.querySelectorAll('button[aria-label="Bắt đầu tạo"]')]
  .filter(b => !b.disabled && b.getBoundingClientRect().width > 0);
if (exact.length) { exact[exact.length - 1].click(); return true; }
let root = box;
for (let i = 0; i < 6 && root; i++) {
  root = root.parentElement;
  if (!root) break;
  const btns = [...root.querySelectorAll('button')].filter(b => {
    const r = b.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !b.disabled; });
  if (btns.length) {
    btns.sort((x, y) => x.getBoundingClientRect().right - y.getBoundingClientRect().right);
    btns[btns.length - 1].click();
    return true;
  }
}
return false;
"""

# Flow đời mới: rê chuột lên ô sẽ hiện thanh nút (yêu thích, tải, ⋮, Tạo ảnh động). Bấm nút ⋮ để mở menu.
JS_MORE = r"""
const el = document.querySelector('[data-claim-id="' + arguments[0] + '"]');
if (!el) return false;
el.scrollIntoView({block: 'center'});
const card = el.closest('[role="listitem"],article') || el.parentElement || el;
['mouseover', 'mouseenter', 'mousemove'].forEach(t => card.dispatchEvent(new MouseEvent(t, {bubbles: true})));
// Thanh nút của ô (trong flow-image-tile) có nút ⋮ nhãn "Tuỳ chọn khác": bấm đúng nút này trước.
let host = el;
for (let i = 0; i < 8 && host; i++) {
  const more = host.querySelector('button[aria-label="Tuỳ chọn khác"]');
  if (more) { more.click(); return true; }
  host = host.parentElement;
}
const cr = el.getBoundingClientRect();  // khung của đúng ảnh cảnh, không phải cả lưới
const btns = [...document.querySelectorAll('button')].filter(b => {
  const r = b.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && r.width < 80 && r.left >= cr.left - 4 && r.right <= cr.right + 4
    && r.top >= cr.top - 4 && r.top <= cr.top + cr.height * 0.4 && !/Tạo ảnh động/.test(b.innerText || '');
});
if (!btns.length) return false;
btns.sort((a, b) => a.getBoundingClientRect().right - b.getBoundingClientRect().right);
btns[btns.length - 1].click();
return true;
"""

# Địa chỉ ảnh thật của ô (ví dụ .../asb/...=s1600-rw), lấy từ thẻ <img> của ô.
JS_SRC = r"""
const el = document.querySelector('[data-claim-id="' + arguments[0] + '"]');
if (!el) return '';
const imgs = el.tagName === 'IMG' ? [el] : [...el.querySelectorAll('img')];
const ok = imgs.filter(i => {
  const r = i.getBoundingClientRect(); const src = i.currentSrc || i.src || '';
  return r.width > 80 && r.height > 80 && /googleusercontent|storage\.googleapis|blob:|flow\.google/.test(src);
});
return ok.length ? (ok[0].currentSrc || ok[0].src) : '';
"""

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

JS_CLOSE_MENUS = r"""
document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
return true;
"""


class FlowClaimDriver:
    """Gửi và tải ảnh qua một phiên FlowImageSession đã mở.

    `session` cần có: `.driver` (đối tượng Selenium), `.prompt(text)`, `.dump(reason)`.
    """

    def __init__(self, session, downloads: Path, *, quality: str = "1k", wait_seconds: float = 240.0,
                 poll_seconds: float = 2.0, sleep=time.sleep, clock=time.monotonic,
                 project_key: str = "", project_store: Path | None = None):
        self.session = session
        self.driver = session.driver
        self.downloads = Path(downloads)
        self.quality = QUALITY_LABEL.get(quality, "1K")
        self.wait_seconds = wait_seconds
        self.poll_seconds = poll_seconds
        self.sleep = sleep
        self.clock = clock
        self.settings_ok = False
        self.project_key = project_key
        self.project_store = Path(project_store) if project_store else None
        self.project_ok = False

    # ---- dự án Flow: mở đúng dự án đã lưu, hoặc tạo mới rồi lưu lại địa chỉ ----
    def _load_projects(self) -> dict:
        import json
        try:
            return json.loads(self.project_store.read_text(encoding="utf-8")) if self.project_store.exists() else {}
        except (OSError, ValueError):
            return {}

    def _wait_prompt(self, seconds: float) -> bool:
        deadline = self.clock() + seconds
        while self.clock() < deadline:
            if self.session.prompt_box() is not None:
                return True
            self.sleep(1.0)
        return False

    def ensure_project(self) -> None:
        if self.project_ok or not self.project_key or self.project_store is None:
            return
        import json
        from runner.flow import JS_NEW_PROJECT
        saved = self._load_projects().get(self.project_key, "")
        if saved:
            self.driver.get(saved)
            if self._wait_prompt(40):
                self.project_ok = True
                return
        # Chưa có dự án đã lưu (hoặc mở lỗi): tạo dự án mới rồi lưu địa chỉ của nó.
        if not self.session.prompt_box():
            clicked = self.driver.execute_script(JS_NEW_PROJECT)
            if not clicked:
                self.session.dump("Không thấy nút Dự án mới")
                raise Blocked("Không thấy nút «Dự án mới» trên Flow.")
        if not self._wait_prompt(60):
            self.session.dump("Không mở được dự án Flow")
            raise Blocked("Không mở được dự án trên Flow. Xem profiles/flow-debug.txt rồi thử lại.")
        projects = self._load_projects()
        projects[self.project_key] = self.driver.current_url
        self.project_store.parent.mkdir(parents=True, exist_ok=True)
        self.project_store.write_text(json.dumps(projects, ensure_ascii=False, indent=2), encoding="utf-8")
        self.project_ok = True

    # ---- kiểm tra trang ----
    def _page_text(self) -> str:
        return self.driver.execute_script("return (document.body && document.body.innerText || '').slice(0, 6000);") or ""

    def _check_page(self) -> None:
        text = self._page_text()
        if re.search(r"captcha|xác minh bạn|verify (that )?you('re| are) (a )?human", text, re.I):
            self.session.dump("Flow hiện CAPTCHA hoặc xác minh")
            raise Blocked("Flow yêu cầu xác minh (CAPTCHA). Dừng, bạn xử lý trên Chrome rồi bấm Chạy lại.")
        if re.search(r"quá nhiều|too many|đang bận|try again later", text, re.I):
            raise QuotaExceeded("Flow báo quá nhiều lượt.")

    def _click(self, pattern: str, label: str) -> None:
        if not self.driver.execute_script(JS_CLICK, pattern):
            self.session.dump(f"Không thấy nút: {label}")
            raise Blocked(f"Không thấy nút «{label}» trên Flow. Xem profiles/flow-debug.txt rồi thử lại.")
        self.sleep(0.8)

    # ---- cài đặt ảnh (một lần cho mỗi phiên) ----
    def ensure_image_settings(self) -> None:
        if self.settings_ok:
            return
        chip = self.driver.execute_script(
            "return [...document.querySelectorAll('button,div,span')].map(e=>(e.innerText||'').trim())"
            ".filter(t=>t.length<60 && /Nano Banana 2\\.1/.test(t) && /x1/.test(t)).length > 0;")
        if chip:
            self.settings_ok = True
            return
        self._click(r"Video|Hình ảnh|giây", "cài đặt (mở bảng)")
        self._click(r"^Hình ảnh$", "Hình ảnh")
        self._click(r"^16:9$", "16:9")
        self._click(r"Nano Banana 2\.1", "Nano Banana 2.1")
        self._click(r"^Cao$", "Cao")
        self._click(r"^x1$", "x1")
        self.driver.execute_script(JS_CLOSE_MENUS)
        self.settings_ok = True

    # ---- FlowDriver ----
    def submit(self, job: SceneJob, prompt: str, aspect: str) -> str:
        if job.kind != "image":
            raise Blocked("Chế độ video chưa được nối trong bản này.")
        self._check_page()
        self.ensure_project()
        self.ensure_image_settings()
        before = set(self.driver.execute_script(JS_TILES) or [])
        self.session.prompt(prompt)
        box = self.session.prompt_box()
        if box is None:
            raise Blocked("Không thấy ô nhập prompt trên Flow.")
        if not self.driver.execute_script(JS_SEND, box):
            box.send_keys(ENTER)  # dự phòng khi không tìm thấy nút gửi
        deadline = self.clock() + self.wait_seconds
        while self.clock() < deadline:
            self._check_page()
            new = [tile for tile in (self.driver.execute_script(JS_TILES) or []) if tile not in before]
            if new:
                return new[0]
            self.sleep(self.poll_seconds)
        # Có thể Flow đã nhận lệnh nhưng chưa hiện ô: không gửi lại để tránh tạo trùng.
        self.session.dump("Đã bấm Bắt đầu tạo nhưng không thấy ô mới")
        raise SubmitUncertain("Đã bấm tạo nhưng chưa thấy ô mới. Kiểm tra Flow trước khi chạy lại cảnh này.")

    def poll(self, handle: str) -> str:
        state = self.driver.execute_script(JS_TILE_STATE, handle) or {}
        if not state.get("found"):
            return "running"
        if state.get("error"):
            return "error:" + state["error"]
        return "running" if state.get("busy") else "done"

    def fetch(self, handle: str, scene: int, dest_dir: Path) -> Path:
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        direct = self._fetch_direct(handle, scene, dest_dir)
        if direct is not None:
            return direct
        return self._fetch_via_menu(handle, scene, dest_dir)

    def _fetch_direct(self, handle: str, scene: int, dest_dir: Path) -> Path | None:
        """Cách chính: lấy địa chỉ ảnh của ô rồi tải trực tiếp. Không đổi tên, không mở menu.
        Trả về None nếu không lấy được (để chuyển sang cách menu)."""
        url = self.driver.execute_script(JS_SRC, handle)
        if not url:
            return None
        try:
            result = self.driver.execute_async_script(JS_FETCH, url) or {}
        except Exception as error:  # noqa: BLE001 - hết giờ hoặc lỗi trình duyệt: chuyển sang đường menu
            self.session.dump(f"Tải trực tiếp cảnh {scene} hết giờ: {str(error)[:200]}")
            return None
        if not result.get("ok"):
            self.session.dump(f"Tải trực tiếp cảnh {scene} lỗi: {result.get('error', '')[:200]}")
            return None
        header, _, payload = str(result["data"]).partition(",")
        raw = base64.b64decode(payload)
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(result.get("type", ""), ".png")
        target = dest_dir / f"{scene}{ext}"
        target.write_bytes(raw)
        return target

    def _fetch_via_menu(self, handle: str, scene: int, dest_dir: Path) -> Path:
        self._rename(handle, scene)
        before = {p.name for p in self.downloads.glob("*")} if self.downloads.exists() else set()
        if not self._open_menu(handle):
            self.session.dump(f"Không tìm thấy ô của cảnh {scene} để mở menu tải")
            raise RuntimeError(f"Không tìm thấy ô ảnh cảnh {scene} sau khi đổi tên (Flow có thể đã vẽ lại ô).")
        self._click(r"^Tải xuống", "Tải xuống")
        self._click(rf"^{re.escape(self.quality)}", self.quality)
        downloaded = self._wait_file(scene, before)
        target = dest_dir / f"{scene}{downloaded.suffix}"
        shutil.copy2(downloaded, target)
        return target

    def _open_menu(self, handle: str) -> bool:
        """Mở menu của ô: bấm nút ⋮ khi rê chuột (Flow mới), nếu không có thì chuột phải."""
        if self.driver.execute_script(JS_MORE, handle):
            self.sleep(0.5)
            return True
        if self.driver.execute_script(JS_CONTEXT, handle):
            self.sleep(0.5)
            return True
        return False

    def _rename(self, handle: str, scene: int) -> None:
        if not self._open_menu(handle):
            raise RuntimeError(f"Không mở được menu của ô cảnh {scene}.")
        self._click(r"^Đổi tên$", "Đổi tên")
        box = self.driver.switch_to.active_element
        box.send_keys(MOD_KEY, "a")
        box.send_keys(str(scene))
        box.send_keys(ENTER)
        self.sleep(0.8)

    def _wait_file(self, scene: int, before: set[str]) -> Path:
        """Tìm tệp vừa tải. Ưu tiên tệp mang số cảnh; nếu Flow không đặt tên theo số thì nhận tệp mới duy nhất.
        Tải chạy tuần tự nên tệp mới duy nhất chính là tệp của cảnh này."""
        deadline = self.clock() + self.wait_seconds
        fallback_after = self.clock() + min(30.0, self.wait_seconds / 2)
        while self.clock() < deadline:
            if self.downloads.exists():
                fresh = [p for p in self.downloads.glob("*")
                         if p.name not in before and p.suffix != ".crdownload" and p.is_file()]
                for path in fresh:
                    head = re.split(r"[_.\s]", path.name, maxsplit=1)[0]
                    if head == str(scene):
                        return path
                if len(fresh) == 1 and self.clock() >= fallback_after and not any(
                        p.suffix == ".crdownload" for p in self.downloads.glob("*")):
                    return fresh[0]
            self.sleep(self.poll_seconds)
        names = [p.name for p in self.downloads.glob("*")] if self.downloads.exists() else []
        raise RuntimeError(f"Không thấy tệp tải về của cảnh {scene}. Thư mục tải có: {names[-5:]}")
