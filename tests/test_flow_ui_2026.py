"""Bộ điều khiển trang Google Flow (giao diện 12/2026) chạy trên trang giả lập bằng Chromium + Playwright (Node).

Trang giả lập dựng theo ảnh chụp giao diện Flow: tab Quy trình nhanh / Dự án / Học viện, bảng cài đặt có menu mô hình,
360p/720p, thanh "Độ dài", menu tỉ lệ ảnh. Không dùng tài khoản Google, không tốn tín dụng. Máy không có Node + Playwright
thì bỏ qua."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from runner.flow import JS_NEW_PROJECT
from runner.hana_short.veo import PAGE_JS, PAGE_JS_2026

HTML = Path(__file__).with_name("fixtures") / "flow_ui_2026_12.html"
SCRIPT = r"""
const { chromium } = require('playwright'); const fs = require('fs');
(async () => {
  const [html, js, legacy] = process.argv.slice(2).map(f => fs.readFileSync(f, 'utf8'));
  const b = await chromium.launch(); const pg = await b.newPage(); const out = {};
  await pg.route('http://flow.test/**', r => r.fulfill({ body: html, contentType: 'text/html; charset=utf-8' }));
  await pg.goto('http://flow.test/');
  out.legacyTab = await pg.evaluate(`(() => {${legacy}})()`);
  await pg.goto('http://flow.test/');
  await pg.evaluate(js);
  const call = (n, ...a) => pg.evaluate(([n, a]) => window.__hana[n](...a), [n, a]);
  out.open = await call('openNewProject');
  out.video6 = await call('applySettings', { model: 'Veo 3.1 - Fast', aspect_ratio: '9:16', outputs: 'x1', duration_label: '6 giây', mode: 'Thành phần' });
  out.after6 = [await pg.$eval('#sl', e => e.value), await pg.innerText('#model'), await pg.innerText('#trig')];
  out.video8 = await call('applySettings', { model: 'Veo 3.1 - Quality', aspect_ratio: '16:9', outputs: 'x1', duration_label: '8 giây' });
  out.after8 = [await pg.$eval('#sl', e => e.value), await pg.innerText('#model')];
  out.bad = await call('applySettings', { model: 'Veo 9', aspect_ratio: '16:9', outputs: 'x1', duration_label: '8 giây' });
  out.image = await call('applySettings', { kind: ['Hình ảnh', 'Image'], aspect_ratio: '16:9', outputs: 'x1' });
  out.imageAspect = await pg.innerText('#imgar');
  console.log(JSON.stringify(out)); await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def playwright_ok():
    if not shutil.which("node"):
        return False
    return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0


@unittest.skipUnless(playwright_ok(), "cần Node + Playwright")
class FlowUi2026Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "page.js").write_text(PAGE_JS + PAGE_JS_2026, encoding="utf-8")
            (tmp / "legacy.js").write_text(JS_NEW_PROJECT, encoding="utf-8")
            (tmp / "run.js").write_text(SCRIPT, encoding="utf-8")
            run = subprocess.run(["node", str(tmp / "run.js"), str(HTML), str(tmp / "page.js"), str(tmp / "legacy.js")],
                                 capture_output=True, text=True, timeout=120)
        if run.returncode:
            raise AssertionError(run.stderr[-2000:])
        cls.out = json.loads(run.stdout.strip().splitlines()[-1])

    def test_opens_projects_tab_then_new_project(self):
        self.assertEqual(self.out["legacyTab"], "tab")
        self.assertTrue(self.out["open"]["ok"], self.out["open"])
        self.assertIn("/project/", self.out["open"]["url"])

    def test_video_settings_pick_model_aspect_and_slider(self):
        self.assertTrue(self.out["video6"]["ok"], self.out["video6"])
        self.assertEqual(self.out["after6"][0], "6")
        self.assertTrue(self.out["after6"][1].startswith("Veo 3.1 - Fast"))
        self.assertIn("crop_9_16", self.out["after6"][2])
        self.assertIn("24 tín dụng", self.out["video6"]["cost"])
        self.assertTrue(self.out["video8"]["ok"], self.out["video8"])
        self.assertEqual(self.out["after8"][0], "8")
        self.assertTrue(self.out["after8"][1].startswith("Veo 3.1 - Quality"))

    def test_missing_model_lists_available_models(self):
        self.assertFalse(self.out["bad"]["ok"])
        self.assertIn("Veo 3.1 - Fast", self.out["bad"]["detail"])
        self.assertIn("Omni 1.2 Flash", self.out["bad"]["detail"])

    def test_image_mode_uses_aspect_dropdown(self):
        self.assertTrue(self.out["image"]["ok"], self.out["image"])
        self.assertTrue(self.out["imageAspect"].startswith("16:9"))


if __name__ == "__main__":
    unittest.main()
