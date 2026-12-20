import json
import tempfile
import time
import unittest
from pathlib import Path

from runner import muse_quota
from runner.store import Store


class ParseTests(unittest.TestCase):
    def test_parse_full_reply(self):
        info = muse_quota.parse_reply("TOKEN_CON=900.000; TOKEN_TONG=1.000.000; VIDEO_CON_HOM_NAY=25; MO_LAI=khong_ro")
        self.assertEqual(info, {"tokens_left": 900000, "tokens_total": 1000000, "videos_left": 25})
        self.assertEqual(muse_quota.summary(info), "Token 900.000/1.000.000 (90%) · còn 25 video")

    def test_parse_units_and_unknown(self):
        info = muse_quota.parse_reply("Dạ đây ạ:\nTOKEN_CON=1 tỷ; TOKEN_TONG=khong_ro; VIDEO_CON_HOM_NAY=30; MO_LAI=15:47 27/12")
        self.assertEqual(info["tokens_left"], 10 ** 9)
        self.assertNotIn("tokens_total", info)
        self.assertEqual(info["videos_left"], 30)
        self.assertEqual(info["reopen"], "15:47 27/12")

    def test_garbage_gives_empty(self):
        self.assertEqual(muse_quota.parse_reply("Mình không có thông tin này."), {})
        self.assertEqual(muse_quota.summary({}), "")


class StoreFlowTests(unittest.TestCase):
    def make(self, tmp):
        store = Store(Path(tmp) / "t.db")
        for i in range(3):
            store.add_account(f"u{i}@example.com", "", 1000)
        ids = [a["id"] for a in store.snapshot()["accounts"]]
        return store, ids

    def test_ask_dedupes_and_record_updates_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ids = self.make(tmp)
            self.assertEqual(muse_quota.ask(store, ids[:2]), 2)
            self.assertEqual(muse_quota.ask(store, ids[:2]), 0)  # đã có câu hỏi chờ
            self.assertEqual(muse_quota.ask(store, ids), 1)
            self.assertEqual(store.training.overview()["trainings"], [])  # không lẫn vào danh sách huấn luyện
            muse_quota.record(store, ids[0], "TOKEN_CON=10; TOKEN_TONG=100; VIDEO_CON_HOM_NAY=3; MO_LAI=khong_ro")
            a = next(x for x in store.snapshot()["accounts"] if x["id"] == ids[0])
            self.assertEqual(json.loads(a["quota_info"])["videos_left"], 3)
            self.assertGreater(a["quota_at"], 0)

    def test_enqueue_due_only_live_idle_and_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ids = self.make(tmp)
            with store.connect() as db:
                db.execute("UPDATE accounts SET health='LIVE',state='ready'")
                db.execute("UPDATE accounts SET quota_at=? WHERE id=?", (time.time(), ids[0]))  # vừa hỏi
                db.execute("UPDATE accounts SET health='LOGIN_REQUIRED' WHERE id=?", (ids[1],))
            self.assertEqual(muse_quota.enqueue_due(store), 1)  # chỉ nick thứ 3
            self.assertEqual(muse_quota.enqueue_due(store), 0)  # đã có câu hỏi chờ
            store.save_setting("auto_quota", False)
            with store.connect() as db:
                db.execute("DELETE FROM muse_training_runs")
            self.assertEqual(muse_quota.enqueue_due(store), 0)

    def test_enqueue_due_skips_while_videos_waiting(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, ids = self.make(tmp)
            with store.connect() as db:
                db.execute("UPDATE accounts SET health='LIVE',state='ready'")
                db.execute("""INSERT INTO jobs(id,prompt,status,cost,created,updated,batch,ordinal)
                              VALUES('j1','p','waiting',1,0,0,'b',0)""")
            self.assertEqual(muse_quota.enqueue_due(store), 0)


class PopupTests(unittest.TestCase):
    def test_popup_explains_ask_quota(self):
        from runner.release_notes import CURRENT_RELEASE
        item = next(i for i in CURRENT_RELEASE["items"] if "hạn mức" in i["title"].lower())
        self.assertTrue(item["steps"])
        self.assertEqual(item["action_page"], "accounts")


if __name__ == "__main__":
    unittest.main()
