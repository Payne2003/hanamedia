import struct
import tempfile
import unittest
from pathlib import Path

from runner.muse import MuseBrowser, MuseFailure


def box(kind, payload=b""):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def write_mp4(path):
    path.write_bytes(box(b"ftyp", b"isom" * 4) + box(b"moov", b"\0" * 64) + box(b"mdat", b"\0" * 2048))
    return path


class FakeDriver:
    engine_id = "playwright"

    def __init__(self, inflight=0, completed=None):
        self.inflight = inflight
        self.completed = list(completed or [])
        self.cleared = 0

    def page_downloads_inflight(self):
        return self.inflight

    def wait_for_page_download(self, timeout_s=0.15):
        return self.completed.pop(0) if self.completed else None

    def clear_page_downloads(self):
        self.cleared += 1

    def execute_cdp_cmd(self, *args):
        return {}

    def new_page_media_urls(self):
        return []

    def execute_script(self, *args):
        return {"durationOk": True}


def fake_browser(driver, downloads):
    b = object.__new__(MuseBrowser)
    b.driver = driver
    b.downloads = Path(downloads)
    b.phases = []
    b.phase = b.phases.append
    b._clear_push = lambda: None
    b._wait_push = lambda t: None
    b.card_key = lambda card: ""
    return b


class DownloadNoDuplicateTests(unittest.TestCase):
    def test_retry_does_not_reload_or_reclick_while_chrome_still_downloading(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = FakeDriver(inflight=1)
            b = fake_browser(driver, tmp)
            b.DOWNLOAD_RETRY_WAIT = 0.0
            calls, reloads = [], []
            done = write_mp4(Path(tmp) / "Wild boar and wolves video.mp4")

            def once(card, files_before, automatic=True, marker=None, wait_timeout=10.0, retry=False):
                calls.append(retry)
                if len(calls) == 1:
                    raise MuseFailure("Đã bấm Lưu nhưng file MP4 chưa tải hoàn tất.", pending=True)
                return done

            b._download_card_once = once
            b._reload_and_relocate_card = lambda *a, **k: reloads.append(a)
            self.assertEqual(b.download_card(object(), set(), True, "m1"), done)
            self.assertEqual(calls, [False, True])
            self.assertEqual(reloads, [])

    def test_retry_takes_the_file_the_earlier_click_finished_instead_of_clicking_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = write_mp4(Path(tmp) / "Wild boar and wolves video.mp4")
            driver = FakeDriver(inflight=0, completed=[done])
            b = fake_browser(driver, tmp)
            b._run_smart_direct_download = lambda **k: self.fail("không được tải lại bằng link trực tiếp")
            b._find_download_via_right_click = lambda *a, **k: self.fail("không được bấm Lưu lần nữa")
            got = b._download_card_once(object(), set(), automatic=True, marker="m1", wait_timeout=0.05, retry=True)
            self.assertEqual(got, done)
            self.assertEqual(driver.cleared, 0)

    def test_wait_keeps_going_while_file_is_in_flight(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = write_mp4(Path(tmp) / "Cảnh.mp4")

            class SlowDriver(FakeDriver):
                polls = 0

                def wait_for_page_download(self, timeout_s=0.15):
                    self.polls += 1
                    if self.polls >= 6:  # xong sau lâu hơn hạn chờ 0,05 giây
                        self.inflight = 0
                        return done
                    import time
                    time.sleep(0.02)
                    return None

            driver = SlowDriver(inflight=1)
            b = fake_browser(driver, tmp)
            b._run_smart_direct_download = lambda **k: None
            got = b._download_card_once(object(), set(), automatic=True, marker="m1", wait_timeout=0.05, retry=True)
            self.assertEqual(got, done)

    def test_popup_explains_the_download_fix(self):
        from runner.release_notes import CURRENT_RELEASE
        item = next(i for i in CURRENT_RELEASE["items"] if "trùng" in i["title"].lower() and "chờ" in i["title"].lower())
        self.assertTrue(item["steps"])


if __name__ == "__main__":
    unittest.main()
