"""Ước lượng số video Muse/ngày và kiểm tra tải video (dữ liệu trên máy, không gửi gì lên Muse)."""
import datetime as dt
import tempfile
import time
import unittest
from pathlib import Path

from runner import muse_capacity as mc


def at(days_ago, hour=12, now=None):
    base = dt.datetime.fromtimestamp(now or time.time()).replace(hour=hour, minute=0, second=0, microsecond=0)
    return (base - dt.timedelta(days=days_ago)).timestamp()


class EstimateTests(unittest.TestCase):
    def test_median_of_days_that_hit_the_limit(self):
        now = at(0, 18)
        done = [at(3, 10)] * 20 + [at(2, 10)] * 24 + [at(1, 10)] * 22 + [at(0, 9)] * 5
        hits = [at(3, 15), at(2, 15), at(1, 15)]
        cap = mc.estimate(done, hits, now)
        self.assertEqual((cap["per_day"], cap["exact"], cap["samples"], cap["today"], cap["left_today"]), (22, True, 3, 5, 17))
        self.assertEqual(cap["confidence"], "cao")

    def test_soft_limit_counts_videos_made_after_muse_said_limit(self):
        now = at(0, 23)
        # Muse báo hết lúc 15h nhưng sau đó vẫn tạo thêm 6 video trong ngày hôm qua
        done = [at(1, 10)] * 20 + [at(1, 16)] * 6
        cap = mc.estimate(done, [at(1, 15)], now)
        self.assertEqual(cap["per_day"], 26)

    def test_never_hit_limit_gives_lower_bound_only(self):
        now = at(0, 18)
        cap = mc.estimate([at(2)] * 9 + [at(1)] * 12, [], now)
        self.assertEqual((cap["per_day"], cap["exact"], cap["left_today"]), (12, False, None))
        self.assertIn("≥12/ngày", mc.capacity_text(cap))


class DownloadHealthTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.good = self.dir / "a.mp4"
        self.good.write_bytes(b"x" * 10)
        self.now = time.time()

    def test_recent_files_on_disk_means_ok(self):
        rows = [(self.now - i * 60, "done", str(self.good), "") for i in range(5)]
        self.assertEqual(mc.download_health(rows, self.now)["status"], "ok")

    def test_two_latest_broken_means_fail_even_if_older_ok(self):
        rows = [(self.now - 10, "done", str(self.dir / "missing.mp4"), ""),
                (self.now - 20, "error", "", "Không tải được video từ Muse"),
                (self.now - 30, "done", str(self.good), "")]
        h = mc.download_health(rows, self.now)
        self.assertEqual((h["status"], h["ok"], h["total"]), ("fail", 1, 3))
        self.assertTrue(h["reason"])

    def test_prompt_errors_do_not_count_as_download(self):
        rows = [(self.now - 10, "error", "", "Prompt vi phạm chính sách"), (self.now - 20, "done", str(self.good), "")]
        self.assertEqual(mc.download_health(rows, self.now)["status"], "ok")

    def test_no_recent_attempt_is_unknown(self):
        self.assertEqual(mc.download_health([(self.now - 3 * 86400, "done", str(self.good), "")], self.now)["status"], "unknown")


class StoreIntegrationTests(unittest.TestCase):
    def test_mark_limited_records_event_and_snapshot_has_capacity(self):
        from runner.store import Store
        d = Path(tempfile.mkdtemp())
        store = Store(d / "db.sqlite")
        with store.connect() as db:
            db.execute("INSERT INTO accounts (id,email,mailbox,budget) VALUES ('a1','x@y.z','',100)")
        store.mark_limited("a1", time.time() + 3600, "Hết hạn mức")
        store.mark_limited("a1", time.time() + 3600, "Hết hạn mức")   # trong 10 phút: không ghi trùng
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM account_quota_events").fetchone()[0], 1)
        acc = store.snapshot()["accounts"][0]
        self.assertIn("capacity", acc)
        self.assertEqual(acc["download"]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
