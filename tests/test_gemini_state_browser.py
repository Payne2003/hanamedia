"""Integration: nhận diện trạng thái trang Gemini (giao diện có khung "đang suy nghĩ") trên Chromium thật.
Bỏ qua nếu máy không có Playwright + Chromium."""
import glob
import shutil
import unittest

from runner.gemini_web import JS_CHECK, JS_STATE

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None
CHROME = (
    (sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")) or [None])[-1]
    or shutil.which("chromium")
    or shutil.which("chromium-browser")
    or shutil.which("google-chrome")
)

THINKING = """<model-response><div class="response-container-content has-thoughts"><div class="response-content">
<thinking-overlay><thinking-dots-animation><div class="thinking-dots-animation"><svg width="28" height="28"></svg></div>
</thinking-dots-animation><div class="thinking-container"><div data-test-id="thinking-overlay-content">
<span>Describing more Vietnamese video scenes</span></div></div></thinking-overlay>
<model-response-content><structured-content-container class="model-response-text has-thoughts processing-state-visible">
<message-content><div class="markdown" aria-busy="true"></div></message-content></structured-content-container>
</model-response-content></div></div></model-response>"""
DONE_WITH_LEFTOVER_BUSY = """<model-response><model-response-content><structured-content-container class="model-response-text has-thoughts">
<message-content><div class="markdown" aria-busy="true"><p>1. Setting: Snowy cliff; Camera: wide</p></div></message-content>
</structured-content-container></model-response-content><div class="response-footer"><button aria-label="Sao chép">c</button></div>
</model-response>"""
STREAMING = """<model-response><message-content><div class="markdown" aria-busy="true"><p>1. Setting: Snow</p></div>
</message-content></model-response><button aria-label="Dừng tạo câu trả lời">stop</button>"""


@unittest.skipUnless(sync_playwright and CHROME, "Cần Playwright + Chromium")
class GeminiStateTests(unittest.TestCase):
    def state(self, html):
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, args=["--headless", "--no-sandbox"])
            try:
                page = browser.new_page()
                page.set_content("<html><body>" + html + "</body></html>")
                return page.evaluate("() => {" + JS_STATE + "}")
            finally:
                browser.close()

    def test_thinking_is_busy_and_reports_what_gemini_is_doing(self):
        state = self.state(THINKING)
        self.assertEqual((state["busy"], state["done"], state["text"]), (True, False, ""))
        self.assertEqual(state["thinking"], "Describing more Vietnamese video scenes")

    def test_finished_answer_is_not_held_by_leftover_busy_marker(self):
        state = self.state(DONE_WITH_LEFTOVER_BUSY)
        self.assertEqual((state["busy"], state["done"]), (False, True))
        self.assertEqual(state["text"], "1. Setting: Snowy cliff; Camera: wide")

    def test_streaming_with_stop_button_stays_busy(self):
        state = self.state(STREAMING)
        self.assertEqual((state["busy"], state["done"]), (True, False))

    def test_field_with_old_prompt_left_over_is_not_accepted(self):
        new = "Yêu cầu mới\nVideo con hổ\nViết đủ cảnh"
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, args=["--headless", "--no-sandbox"])
            try:
                page = browser.new_page()
                page.set_content('<div id="f" contenteditable="true"></div>')
                check = lambda value: page.evaluate("([v,t]) => {const e=document.getElementById('f');e.innerText=v;"
                                                    "return ((element, text) => {" + JS_CHECK.replace("const [element, text] = arguments;", "")
                                                    + "})(e,t);}", [value, new])
                self.assertTrue(check(new)["ok"])
                self.assertFalse(check("Yêu cầu CŨ về con gấu nâu, kịch bản 40 cảnh cũ…\n" + new)["ok"])  # chữ cũ còn sót
            finally:
                browser.close()


PAGE = """<div id="chips"></div><div id="box" contenteditable="true" role="textbox">x</div><script>
const add = files => { for (const f of files) { const c = document.createElement('span'); c.textContent = f.name; chips.appendChild(c); } };
document.addEventListener('%s', e => { e.preventDefault(); add((e.dataTransfer || e.clipboardData).files); });
</script>"""


@unittest.skipUnless(sync_playwright and CHROME, "Cần Playwright + Chromium")
class FileDropTests(unittest.TestCase):
    """Tệp được thả/dán thẳng vào ô nhập (không cần tìm nút "+" / "Tải tệp lên")."""
    def deliver(self, listens, how):
        import tempfile
        from runner.gemini_web import GeminiWebSession
        with tempfile.NamedTemporaryFile(suffix=".mp4") as clip, sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, args=["--headless", "--no-sandbox"])
            try:
                page = browser.new_page()
                page.set_content(PAGE % listens)
                page.evaluate("() => {" + GeminiWebSession.JS_DROP_INPUT + "}")
                page.set_input_files("#hana-file-source", clip.name)
                field = page.query_selector("#box")
                sent = page.evaluate("([f, h]) => (function(){" + GeminiWebSession.JS_DELIVER + "}).apply(null, [f, h])",
                                     [field, how])
                seen = page.evaluate("(n) => (function(){" + GeminiWebSession.JS_ATTACHED + "}).apply(null, [n])",
                                     clip.name.split("/")[-1])
                return sent, seen["named"]
            finally:
                browser.close()

    def test_drop_reaches_page_that_accepts_dropped_files(self):
        self.assertEqual(self.deliver("drop", "drop"), ("sent", True))

    def test_paste_reaches_page_that_accepts_pasted_files(self):
        self.assertEqual(self.deliver("paste", "paste"), ("sent", True))

    def test_page_that_ignores_drop_is_detected(self):
        self.assertEqual(self.deliver("paste", "drop"), ("sent", False))


if __name__ == "__main__":
    unittest.main()
