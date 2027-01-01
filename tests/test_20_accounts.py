"""20 tài khoản Muse chạy cùng lúc: mỗi cảnh nhận đúng video của mình, Chrome mở lần lượt, tải chung thư mục không đè nhau."""
import asyncio
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from runner import engine as engine_module
from runner import playwright_driver
from runner.engine import Engine
from runner.muse import MuseBrowser, MuseFailure, full_marker, prompt_marker, small_window_position
from runner.store import Store

N = 20  # bằng mức cao nhất người dùng chọn được (hardware.USER_CAP)
START = "Photorealistic live-action footage of one adult Korean artist painting an ink landscape on paper, "


class FakeBrowser:
    """Chrome giả: nhớ đã gửi prompt nào, chờ tới khi cả 20 tài khoản cùng đang tạo video rồi mới trả file."""
    lock = threading.Lock()

    def __init__(self, profile, downloads, headless, phase, proxy=""):
        self.account, self.downloads = Path(profile).name, Path(downloads)
        self.driver = SimpleNamespace(window_handles=["a"], current_window_handle="a", current_url="https://muse.ai/c/" + self.account,
                                      quit=lambda: None)
        with self.lock:
            type(self).opening += 1
            type(self).most_opening = max(self.most_opening, self.opening)

    def login(self, account):
        time.sleep(0.02)
        with self.lock:
            type(self).opening -= 1

    def set_download_directory(self, path):
        self.downloads = Path(path)

    def session_ready(self):
        return True

    def new_chat(self):
        pass

    def generate(self, prompt, job_id, before_submit, automatic=True, images=None, **extra):
        before_submit()
        self.together.wait(timeout=40)  # thiếu một tài khoản là hỏng test
        file = self.downloads / f"{job_id}.mp4"
        file.write_text(prompt, encoding="utf-8")
        return file

    def close(self):
        pass


class TwentyAccounts(unittest.TestCase):
    def test_all_run_together_and_each_scene_gets_its_own_video(self):
        FakeBrowser.opening = FakeBrowser.most_opening = 0
        FakeBrowser.together = threading.Barrier(N)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            root = Path(temp)
            out = root / "out"
            out.mkdir()
            store = Store(root / "test.db")
            for i in range(N):
                store.add_account(f"m{i}@tuan89.site", "", 10)
            store.save_setting("output_folder", str(out))
            store.save_setting("max_accounts", N)
            store.enqueue([f"{START}scene number {i}." for i in range(N)], 1, uuid.uuid4().hex)
            with mock.patch.object(engine_module, "MuseBrowser", FakeBrowser):
                engine = Engine(store, root / "data")
                engine.license_ok = lambda: True
                try:
                    engine.start(N, False)
                    until = time.monotonic() + 50
                    while time.monotonic() < until:
                        jobs = store.snapshot()["jobs"]
                        if all(j["status"] in ("done", "error") for j in jobs):
                            break
                        time.sleep(0.1)
                finally:
                    engine.shutdown()
            self.assertEqual([j["status"] for j in jobs], ["done"] * N, [j["error"] for j in jobs])
            self.assertEqual(len({j["account_id"] for j in jobs}), N)
            self.assertEqual(len({j["output"] for j in jobs}), N)
            for job in jobs:
                self.assertEqual(Path(job["output"]).read_text(encoding="utf-8"), job["prompt"])
            self.assertLessEqual(FakeBrowser.most_opening, Engine.OPEN_AT_ONCE)

    def test_idle_accounts_start_the_next_project(self):
        for chosen, expected in ((0, 2), (N, 6)):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
                store = Store(Path(temp) / "test.db")
                for i in range(6):
                    store.add_account(f"m{i}@tuan89.site", "", 10)
                store.save_setting("max_accounts", chosen)
                store.enqueue(["A1", "A2"], 1, uuid.uuid4().hex)
                store.enqueue(["B1", "B2", "B3", "B4"], 1, uuid.uuid4().hex)
                got = []
                while len(got) < 9 and (pair := store.claim(N)):
                    got.append(pair)
                self.assertEqual(len(got), expected)
                self.assertEqual({job["prompt"] for job, _ in got[:2]}, {"A1", "A2"})  # dự án trước vẫn được ưu tiên
                self.assertEqual(len({account["id"] for _, account in got}), expected)

    def test_closed_chrome_fetches_the_video_instead_of_sending_again(self):
        """Chrome bị đóng khi Muse đang tạo video trong chat chính (muse.ai/): lấy lại video, không tốn lượt tài khoản khác."""
        sent, fetched = [], []

        class Closing(FakeBrowser):
            def __init__(self, *args, **extra):
                super().__init__(*args, **extra)
                self.driver.current_url = "https://muse.ai/"

            def generate(self, prompt, job_id, before_submit, automatic=True, images=None, **extra):
                before_submit()
                sent.append(self.account)
                self.url_seen("https://muse.ai/")
                self.driver.window_handles = []
                raise RuntimeError("Cửa sổ Chrome đã đóng (không còn tab hoạt động).")

            def fetch_existing(self, job_id, url, timeout=90, prompt=None):
                fetched.append((self.account, url, self.strict_match))
                file = self.downloads / f"{job_id}.mp4"
                file.write_text(prompt, encoding="utf-8")
                return file

        FakeBrowser.opening = 0
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            store = Store(Path(temp) / "test.db")
            for i in range(2):
                store.add_account(f"m{i}@tuan89.site", "", 10)
            store.save_setting("output_folder", temp)
            store.enqueue([START + "one."], 1, uuid.uuid4().hex)
            with mock.patch.object(engine_module, "MuseBrowser", Closing), \
                    mock.patch.object(Engine, "alive", lambda self, browser: bool(browser.driver.window_handles)):
                engine = Engine(store, Path(temp) / "data")
                engine.license_ok = lambda: True
                try:
                    engine.start(2, False)
                    until = time.monotonic() + 15
                    while time.monotonic() < until and store.snapshot()["jobs"][0]["status"] not in ("done", "error"):
                        time.sleep(0.1)
                finally:
                    engine.shutdown()
            job = store.snapshot()["jobs"][0]
        self.assertEqual(job["status"], "done", job["error"] or job["phase"])
        self.assertEqual(len(sent), 1)
        self.assertEqual(fetched, [(sent[0], "https://muse.ai/", True)])

    def test_slow_login_gives_up_its_turn(self):
        fake = SimpleNamespace(open_gate=threading.BoundedSemaphore(1), OPEN_HOLD=0.05, closing=False)
        with Engine.opening(fake, lambda _t: None):
            with Engine.opening(fake, lambda _t: None):  # người trước vẫn đang chờ OTP
                pass
        self.assertTrue(fake.open_gate.acquire(blocking=False))
        fake.closing = True
        with self.assertRaises(MuseFailure):
            with Engine.opening(fake, lambda _t: None):
                pass


class SmallWindows(unittest.TestCase):
    def test_twenty_windows_fill_the_screen_without_leaving_it(self):
        size = MuseBrowser.SMALL_WINDOW
        spots = [small_window_position(i, N, 3840, 2080, size) for i in range(N)]
        self.assertEqual(len(set(spots)), N)
        for left, top in spots:
            self.assertTrue(0 <= left <= 3840 - size[0] and 0 <= top <= 2080 - size[1], (left, top))
        self.assertEqual(small_window_position(0, 1, 1366, 728, size), (0, 0))

    def test_follows_account_count_until_the_user_chooses(self):
        saved = {}
        fake = SimpleNamespace(store=SimpleNamespace(setting=saved.get), SMALL_FROM=Engine.SMALL_FROM, max_parallel=N)
        self.assertTrue(Engine.small_windows(fake))
        fake.max_parallel = 2
        self.assertFalse(Engine.small_windows(fake))
        saved["small_chrome"] = True
        self.assertTrue(Engine.small_windows(fake))

    def test_closed_window_gives_its_place_back(self):
        placed = []

        class Window:
            headless = closed = False

            def place_window(self, slot, total):
                placed.append(slot)
        fake = SimpleNamespace(lock=threading.RLock(), window_slots={}, max_parallel=N, small_windows=lambda: True)
        windows = [Window() for _ in range(3)]
        for window in windows:
            Engine.arrange_window(fake, window)
        windows[1].closed = True
        Engine.arrange_window(fake, Window())
        self.assertEqual(placed, [0, 1, 2, 1])


class SmallWindowInRealChrome(unittest.TestCase):
    """Chrome thật, trang giả giống Muse: thanh trên / ô nhập đè lên khung chat, video dọc, bảng giới thiệu che cả trang."""
    PAGE = """<meta charset=utf-8><body style="margin:0;height:100vh;overflow:hidden">
<header style="position:fixed;top:0;left:0;right:0;height:110px;background:#eee;z-index:5">Muse</header>
<div style="height:calc(100vh - 150px);overflow:auto"><div style="height:1500px"></div>
<div id=card><video style="width:160px;height:284px;background:#456;display:block"></video></div><div style="height:30px"></div></div>
<footer style="position:fixed;bottom:0;left:0;right:0;height:150px;background:#ddd;z-index:5"></footer>
<div role=dialog data-slot=sheet-content data-state=open style="position:fixed;inset:0;background:#fff;z-index:9">Kết nối với Muse để mua sắm
<button data-slot=sheet-close onclick="this.parentElement.remove()">Đóng</button></div>
<div role=menu id=m hidden style="position:fixed;top:200px;left:300px;z-index:8"><div role=menuitem>Tải xuống</div></div>
<script>document.querySelector('video').oncontextmenu=e=>{e.preventDefault();m.hidden=!e.isTrusted}</script>"""

    def test_video_menu_opens_in_a_small_window(self):
        try:
            from runner.gemini_web import chrome_executable
            chrome_executable()
        except Exception:
            self.skipTest("Máy không có Chrome")
        if not playwright_driver.is_playwright_available() or playwright_driver._selenium_chrome_is_mocked():
            self.skipTest("Cần Playwright")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            page = Path(temp) / "muse.html"
            page.write_text(self.PAGE, encoding="utf-8")
            try:
                browser = MuseBrowser(Path(temp) / "p", Path(temp) / "d", False, small=True)
            except MuseFailure as error:  # máy build không có màn hình
                self.skipTest(str(error))
            try:
                browser.driver.get(page.as_uri())
                self.assertTrue(browser.place_window(0, N))
                time.sleep(0.5)
                width, height, ratio = browser.driver.execute_script("return [innerWidth, innerHeight, devicePixelRatio]")
                self.assertGreater(height, 600)
                self.assertLessEqual(width * ratio, 520)  # trên màn hình vẫn là cửa sổ nhỏ
                self.assertTrue(browser.close_promo())
                self.assertFalse(browser.close_promo())
                card = browser.driver.execute_script("return document.getElementById('card')")
                self.assertIsNotNone(browser._find_download_via_right_click(card))
                # Khung chat của Muse xếp ngược: tin cũ chỉ tải khi cuộn lên (scrollTop âm).
                browser.driver.execute_script("""document.body.innerHTML='<div id=b style="height:300px;overflow:auto;display:flex;flex-direction:column-reverse"><div role=log><div style="height:2000px">moi</div></div></div>';
                    const b=document.getElementById('b'); b.onscroll=()=>{ if (b.scrollTop < -1500 && !window.old) { window.old=1;
                    b.firstChild.insertAdjacentHTML('afterbegin','<p>prompt cu</p>'); } };""")
                self.assertTrue(browser.find_in_history("prompt cu", timeout=15))
            finally:
                browser.close()


class SharedDownloadFolder(unittest.TestCase):
    def test_two_chromes_saving_the_same_name_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)

            def driver():
                d = object.__new__(playwright_driver.PlaywrightChromeDriver)
                d._lock, d._user_data_dir, d._download_dir = threading.RLock(), folder, folder
                d._page_download_dirs, d._page_completed_downloads, d._page_download_events = {}, {}, {}
                d._inflight_download_paths = playwright_driver._INFLIGHT_DOWNLOADS
                return d

            class Page:
                async def opener(self):
                    return None

            def download(text):
                async def save_as(path):
                    await asyncio.sleep(0.01)
                    Path(path).write_text(text)
                return SimpleNamespace(suggested_filename="video.mp4", save_as=save_as)

            pairs = [(driver(), Page(), f"video {i}") for i in range(N)]
            threads = [threading.Thread(target=lambda d=d, p=p, t=t: asyncio.run(
                d._save_download_coro(download(t), explicit_dir=folder, page=p))) for d, p, t in pairs]
            [t.start() for t in threads]
            [t.join() for t in threads]
            for d, page, text in pairs:
                (path,) = d._page_completed_downloads[id(page)]
                self.assertEqual(path.read_text(), text)
            self.assertFalse(playwright_driver._INFLIGHT_DOWNLOADS)

    def test_fallback_driver_downloads_into_its_own_folder(self):
        browser = object.__new__(MuseBrowser)
        fake = SimpleNamespace(download_dir=lambda job: Path("rieng") / job["id"])
        browser._is_playwright_driver = lambda: False
        self.assertEqual(Engine.private_target(fake, {"id": "x"}, browser, Path("chung")), Path("rieng/x"))
        browser._is_playwright_driver = lambda: True
        self.assertEqual(Engine.private_target(fake, {"id": "x"}, browser, Path("chung")), Path("chung"))


class FetchTheRightVideo(unittest.TestCase):
    def browser(self, temp, history, strict=False):
        b = object.__new__(MuseBrowser)
        b.phase, b.downloads, b.strict_match = (lambda _t: None), Path(temp), strict
        b.driver = SimpleNamespace(get=lambda _u: None)
        b.find_in_history = lambda marker, timeout=180: any(marker in h for h in history)
        b.same_start_count = lambda marker: sum(marker in h for h in history)
        b.wait_for_card = lambda marker, before, timeout: [h for h in history if marker in h][-1]
        b.download_card = lambda card, files, auto, marker: card
        return b

    def test_prompts_with_the_same_start_are_told_apart(self):
        from runner.muse import compose_request
        prompts = [f"{START}{x}." for x in ("with a stone bridge", "with a moonlit river", "with an old pine tree")]
        sent = [" ".join(compose_request(p).split()) for p in prompts]
        self.assertEqual(len({prompt_marker(s) for s in sent}), 1)  # 80 ký tự đầu giống hệt nhau
        self.assertEqual(len({full_marker(s) for s in sent}), 3)
        with tempfile.TemporaryDirectory() as temp:
            for prompt, text in zip(prompts, sent):
                self.assertEqual(self.browser(temp, sent, True).fetch_existing("id", "u", prompt=prompt), text)
            # Muse rút gọn tin nhắn: không phân biệt được thì báo, không tải bừa.
            short = [s[:90] for s in sent]
            with self.assertRaises(MuseFailure):
                self.browser(temp, short, True).fetch_existing("id", "u", prompt=prompts[0])
            # Vừa gửi xong (không phải nút Lấy video) thì prompt cuối cùng chính là của tác vụ này.
            self.assertEqual(self.browser(temp, short).fetch_existing("id", "u", prompt=prompts[2]), short[-1])


if __name__ == "__main__":
    unittest.main()
