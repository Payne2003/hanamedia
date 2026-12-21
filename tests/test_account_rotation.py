"""Chạy theo lượt: chỉ N tài khoản chạy, hết hạn mức thì proxy chuyển ngay cho tài khoản kế tiếp (không tốn lượt Muse)."""
import tempfile
import time
import unittest
from pathlib import Path

from runner import muse_capacity as mc
from runner.store import Store


class RotationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "hana.db")
        for i in range(12):
            self.store.add_account(f"nick{i:02d}@example.com", "", 1000)
        with self.store.connect() as db:
            self.ids = [r[0] for r in db.execute("SELECT id FROM accounts ORDER BY rowid")]
            db.execute("UPDATE accounts SET state='ready'")
        self.rotated = []
        self.store.on_rotate = self.rotated.extend

    def tearDown(self):
        self.tmp.cleanup()

    def accounts(self):
        with self.store.connect() as db:
            return {r["id"]: dict(r) for r in db.execute("SELECT id,state,proxy_mode,proxy_profile_id FROM accounts")}

    def running(self):
        acc = self.accounts()
        return [i for i in self.ids if acc[i]["proxy_mode"] != "standby"]

    def test_only_five_run_and_each_holds_one_proxy(self):
        self.store.setup_rotation(True, 5, ["p1", "p2", "p3", "p4", "p5"])
        acc = self.accounts()
        self.assertEqual(self.running(), self.ids[:5])
        self.assertEqual(sorted(acc[i]["proxy_profile_id"] for i in self.ids[:5]), ["p1", "p2", "p3", "p4", "p5"])
        self.assertTrue(all(acc[i]["proxy_mode"] == "standby" for i in self.ids[5:]))
        self.assertEqual(self.store.rotation_summary()["queue"], self.ids[5:])

    def test_limited_account_hands_its_proxy_to_next_immediately(self):
        self.store.setup_rotation(True, 5, ["p1", "p2", "p3", "p4", "p5"])
        proxy = self.accounts()[self.ids[1]]["proxy_profile_id"]
        self.rotated.clear()
        self.store.mark_limited(self.ids[1], time.time() + 3600, "Hết hạn mức")
        acc = self.accounts()
        self.assertEqual(acc[self.ids[1]]["proxy_mode"], "standby")
        self.assertEqual(acc[self.ids[5]]["proxy_profile_id"], proxy)
        self.assertEqual(self.running(), [self.ids[i] for i in (0, 2, 3, 4, 5)])
        self.assertEqual(self.rotated, [self.ids[5]])

    def test_batch_of_five_rolls_on_to_next_five_until_accounts_run_out(self):
        self.store.setup_rotation(True, 5, ["p1", "p2", "p3", "p4", "p5"])
        for i in range(5):
            self.store.mark_limited(self.ids[i], time.time() + 3600, "Hết hạn mức")
        self.assertEqual(self.running(), self.ids[5:10])
        for i in range(5, 10):
            self.store.mark_limited(self.ids[i], time.time() + 3600, "Hết hạn mức")
        self.assertEqual(self.running(), self.ids[10:12])  # chỉ còn 2 tài khoản còn hạn mức → chỉ 2 cái chạy
        # hạn mức đặt lại → tài khoản đầu danh sách vào lại lượt, nhận proxy đang rảnh
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET limited_until=? WHERE id IN (?,?,?)", (time.time() - 1, *self.ids[:3]))
        self.store.release_limits()
        self.assertEqual(self.running(), self.ids[:3] + self.ids[10:12])

    def test_waiting_prompts_move_to_the_account_that_takes_the_turn(self):
        self.store.setup_rotation(True, 2, ["p1", "p2"])
        with self.store.connect() as db:
            for n in range(4):
                db.execute("""INSERT INTO jobs(id,batch,ordinal,prompt,status,assigned_account_id,cost,created,updated)
                              VALUES(?,?,?,?,?,?,?,?,?)""", (f"j{n}", "b", n, "p", "waiting", self.ids[0], 1, n, n))
        self.store.mark_limited(self.ids[0], time.time() + 3600, "Hết hạn mức")
        with self.store.connect() as db:
            owners = {r[0] for r in db.execute("SELECT assigned_account_id FROM jobs WHERE status='waiting'")}
        self.assertNotIn(self.ids[0], owners)
        self.assertTrue(owners <= {self.ids[1], self.ids[2]})

    def test_manual_promote_takes_proxy_from_chosen_account(self):
        self.store.setup_rotation(True, 3, ["p1", "p2", "p3"])
        proxy = self.accounts()[self.ids[0]]["proxy_profile_id"]
        self.store.rotation_promote(self.ids[8], from_id=self.ids[0])
        acc = self.accounts()
        self.assertEqual(acc[self.ids[8]]["proxy_profile_id"], proxy)
        self.assertEqual(acc[self.ids[0]]["proxy_mode"], "standby")
        self.store.rotation_demote(self.ids[8])
        self.assertIn(self.ids[8], self.store.rotation_summary()["queue"])
        self.assertEqual(len(self.running()), 3)

    def test_smart_queue_skips_accounts_out_of_weekly_quota_or_failing_downloads(self):
        now = time.time()
        with self.store.connect() as db:
            # nick05: đã chạm hạn mức tuần (15 video trong tuần, đã báo hết) → xuống cuối hàng
            for n in range(15):
                db.execute("""INSERT INTO jobs(id,batch,ordinal,prompt,status,account_id,cost,created,updated,output)
                              VALUES(?,?,?,?,?,?,?,?,?,?)""", (f"w{n}", "w", n, "p", "done", self.ids[5], 1, now - 3 * 86400,
                                                                 now - 3 * 86400 + n * 60, ""))
            db.execute("CREATE TABLE IF NOT EXISTS account_quota_events (account_id TEXT NOT NULL, at REAL NOT NULL, note TEXT NOT NULL DEFAULT '')")
            db.execute("INSERT INTO account_quota_events VALUES(?,?,?)", (self.ids[5], now - 3 * 86400 + 20 * 60, "hết"))
            # nick06: hai lượt gần nhất lỗi tải → xuống cuối hàng
            for n in range(2):
                db.execute("""INSERT INTO jobs(id,batch,ordinal,prompt,status,account_id,cost,created,updated,error)
                              VALUES(?,?,?,?,?,?,?,?,?,?)""", (f"e{n}", "e", n, "p", "error", self.ids[6], 1, now - 600,
                                                                 now - 600 + n, "Không tải được video"))
        self.store.setup_rotation(True, 5, [])
        queue = self.store.rotation_summary()["queue"]
        self.assertEqual(queue[:5], self.ids[7:12])
        self.assertEqual(set(queue[5:]), {self.ids[5], self.ids[6]})
        self.store.mark_limited(self.ids[0], now + 3600, "Hết hạn mức")
        self.assertIn(self.ids[7], self.running())
        self.assertNotIn(self.ids[5], self.running())

    def test_without_proxies_still_limits_running_accounts(self):
        self.store.setup_rotation(True, 4, [])
        self.assertEqual(self.running(), self.ids[:4])
        self.assertEqual(self.accounts()[self.ids[0]]["proxy_mode"], "default")

    def test_turning_off_releases_everyone(self):
        self.store.setup_rotation(True, 5, [])
        self.store.setup_rotation(False)
        self.assertEqual(len(self.running()), 12)

    def test_standby_accounts_get_no_prompts(self):
        self.store.setup_rotation(True, 2, [])
        with self.store.connect() as db:
            for n in range(6):
                db.execute("""INSERT INTO jobs(id,batch,ordinal,prompt,status,cost,created,updated)
                              VALUES(?,?,?,?,?,?,?,?)""", (f"j{n}", "b", n, "p", "waiting", 1, n, n))
        self.store.plan_waiting()
        with self.store.connect() as db:
            owners = {r[0] for r in db.execute("SELECT assigned_account_id FROM jobs")}
        self.assertEqual(owners, set(self.ids[:2]))


class WeeklyTests(unittest.TestCase):
    def test_weekly_cap_learned_from_limit_hits(self):
        now = time.time()
        day = 86400
        done = [now - 20 * day + i * 3600 for i in range(15)] + [now - 10 * day + i * 3600 for i in range(15)]
        done += [now - 2 * day + i * 3600 for i in range(9)]
        hits = [now - 20 * day + 15 * 3600, now - 10 * day + 15 * 3600]
        w = mc.weekly(done, hits, now)
        self.assertEqual((w["per_week"], w["week_exact"], w["week_done"], w["week_left"]), (15, True, 9, 6))
        cap = mc.estimate(done, hits, now)
        cap.update(w)
        self.assertIn("tuần: 9/~15", mc.capacity_text(cap))

    def test_no_hits_reports_last_seven_days(self):
        now = time.time()
        w = mc.weekly([now - 3600] * 4, [], now)
        self.assertEqual((w["week_done"], w["week_exact"], w["week_left"]), (4, False, None))


if __name__ == "__main__":
    unittest.main()


class BriefTests(unittest.TestCase):
    """Huấn luyện kịch bản: tài khoản vào lượt (cả tài khoản vào thay) phải học xong mới nhận prompt."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "hana.db")
        for i in range(4):
            self.store.add_account(f"nick{i}@example.com", "", 1000)
        with self.store.connect() as db:
            self.ids = [r[0] for r in db.execute("SELECT id FROM accounts ORDER BY rowid")]
            db.execute("UPDATE accounts SET state='ready'")
            for n in range(6):
                db.execute("""INSERT INTO jobs(id,batch,ordinal,prompt,status,cost,created,updated)
                              VALUES(?,?,?,?,?,?,?,?)""", (f"j{n}", "b", n, f"Scene {n} of the fox", "waiting", 1, n, n))

    def tearDown(self):
        self.tmp.cleanup()

    def modes(self):
        with self.store.connect() as db:
            return {r[0]: r[1] for r in db.execute("SELECT id,proxy_mode FROM accounts")}

    def owners(self):
        with self.store.connect() as db:
            return {r[0] for r in db.execute("SELECT assigned_account_id FROM jobs WHERE status='waiting'")}

    def finish_training(self, account_id, ok=True):
        run = self.store.training.claim()
        self.assertEqual(run[1]["id"], account_id)
        if ok:
            self.store.training.complete(run[0]["id"], "Got it")
        else:
            self.store.training.fail(run[0]["id"], "network")
        self.store.training.release_account(account_id)

    def test_draft_is_intro_plus_numbered_beats(self):
        draft = self.store.rotation_brief_draft()
        self.assertIn("ONE single script", draft)
        self.assertIn("1. Scene 0 of the fox", draft)
        self.assertIn("6. Scene 5 of the fox", draft)

    def test_accounts_train_before_prompts_and_replacement_trains_too(self):
        self.store.setup_rotation(True, 2, [], brief=self.store.rotation_brief_draft())
        m = self.modes()
        self.assertEqual((m[self.ids[0]], m[self.ids[1]]), ("briefing", "briefing"))
        self.assertEqual(self.owners(), {None})          # chưa học xong thì chưa nhận prompt nào
        self.finish_training(self.ids[0])
        self.assertEqual(self.modes()[self.ids[0]], "default")
        self.assertEqual(self.owners(), {self.ids[0]})
        self.finish_training(self.ids[1])
        self.assertEqual(self.owners(), {self.ids[0], self.ids[1]})
        # tài khoản 0 hết hạn mức → tài khoản 2 vào thay, phải học kịch bản trước
        self.store.mark_limited(self.ids[0], time.time() + 3600, "Hết hạn mức")
        self.assertEqual(self.modes()[self.ids[2]], "briefing")
        self.assertNotIn(self.ids[2], self.owners())
        self.finish_training(self.ids[2])
        self.assertIn(self.ids[2], self.owners())

    def test_account_that_already_learned_runs_immediately(self):
        self.store.setup_rotation(True, 1, [], brief="Study the fox script.")
        self.finish_training(self.ids[0])
        self.store.rotation_demote(self.ids[0])
        self.store.rotation_promote(self.ids[0], from_id=self.ids[1])
        self.assertEqual(self.modes()[self.ids[0]], "default")

    def test_training_failed_before_sending_gives_turn_to_next(self):
        self.store.setup_rotation(True, 1, [], brief="Study the fox script.")
        self.finish_training(self.ids[0], ok=False)
        m = self.modes()
        self.assertEqual(m[self.ids[0]], "standby")
        self.assertEqual(m[self.ids[1]], "briefing")
