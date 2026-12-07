"""Agent kiểm duyệt video: đo cứng đơ / lặp lại, chấm theo tình tiết, tự tạo lại khi không đạt (không gọi AI thật)."""
import json
import tempfile
import unittest
from pathlib import Path

from runner import video_review as vr
from runner.store import Store


def frame(value, size=64 * 36):
    return bytes([value % 256]) * size


def moving(n):
    return [bytes(((i * 23 + k * 7) % 256 for k in range(64 * 36))) for i in range(n)]


class MotionTests(unittest.TestCase):
    def test_still_video_is_stiff(self):
        m = vr.motion_metrics([frame(100)] * 24)
        self.assertTrue(m["stiff"])
        self.assertFalse(m["looped"])

    def test_moving_video_is_not_stiff(self):
        m = vr.motion_metrics(moving(24))
        self.assertFalse(m["stiff"])
        self.assertGreater(m["motion"], vr.LOW_MOTION)

    def test_loop_detected(self):
        cycle = moving(4)
        m = vr.motion_metrics(cycle * 6)
        self.assertTrue(m["looped"])

    def test_prompt_lists_beats_and_machine_doubts(self):
        text = vr.build_prompt("SCENE 1 | Duration 8 seconds | Báo trên đồi cỏ. 1 là báo lao rất nhanh. 2 là báo vồ mạnh linh dương.",
                               {"motion": 1.0, "still": 0.9, "repeat": 0, "stiff": True}, 8)
        self.assertIn("1 là báo lao rất nhanh. 2 là báo vồ mạnh linh dương.", text)
        self.assertIn("CỨNG ĐƠ", text)
        self.assertNotIn("SCENE 1", text)


class DirectionTests(unittest.TestCase):
    def blob(self, x):
        """Khung 64x36 nền xám với một khối sáng 6x6 ở cột x."""
        data = bytearray([60] * (64 * 36))
        for row in range(15, 21):
            for col in range(x, min(x + 6, 64)):
                data[row * 64 + col] = 230
        return bytes(data)

    def test_left_to_right_and_reversals(self):
        right = vr.trajectory([self.blob(2 + i * 2) for i in range(24)])
        self.assertEqual((right["direction"], right["reversals"]), ("trái→phải", 0))
        left = vr.trajectory([self.blob(54 - i * 2) for i in range(24)])
        self.assertEqual(left["direction"], "phải→trái")
        xs = list(range(4, 40, 4)) + list(range(40, 4, -4)) + list(range(4, 40, 4))
        zigzag = vr.trajectory([self.blob(x) for x in xs])
        self.assertGreaterEqual(zigzag["reversals"], 2)
        self.assertEqual(vr.trajectory([frame(100)] * 24)["direction"], "không rõ")

    def test_prompt_asks_per_frame_count_direction_logic(self):
        text = vr.build_prompt("Báo đuổi linh dương. 1 là báo lao. 2 là báo vồ.",
                               {"motion": 9, "still": 0, "repeat": 0, "direction": "trái→phải", "reversals": 3, "path": []}, 8)
        for word in ("đếm số con", "hướng", "logic", "expected_count", "direction_ok", "đảo hướng ngang 3 lần"):
            self.assertIn(word, text)


class ReportTests(unittest.TestCase):
    def test_count_direction_logic_flags_fail(self):
        base = {"verdict": "pass", "score": 92, "expected_count": 2,
                "frames": [{"frame": n, "count": 2, "action": "báo đuổi linh dương", "direction": "trái→phải"}
                           for n in range(1, 13)]}
        ok = vr.parse_report(json.dumps(base), 70)
        self.assertEqual((ok["verdict"], len(ok["frames"]), ok["count_ok"]), ("pass", 12, True))
        for key, category in (("direction_ok", "direction"), ("logic_ok", "logic"), ("count_ok", "count")):
            bad = vr.parse_report(json.dumps({**base, key: False}), 70)
            self.assertEqual(bad["verdict"], "fail")
            self.assertIn(category, {i["category"] for i in bad["issues"]})
        extra = dict(base, frames=[{"frame": n, "count": 3 if n > 4 else 2} for n in range(1, 13)])
        report = vr.parse_report(json.dumps(extra), 70)  # AI quên đánh dấu nhưng số con sai ở > 1/3 khung
        self.assertEqual((report["verdict"], report["count_ok"]), ("fail", False))

    def test_missing_beat_or_major_issue_fails(self):
        ok = json.dumps({"verdict": "pass", "score": 88, "beats": [{"beat": 1, "seen": True}, {"beat": 2, "seen": True}],
                         "issues": [], "summary": "đẹp"})
        self.assertEqual(vr.parse_report(ok, 70)["verdict"], "pass")
        missing = json.dumps({"verdict": "pass", "score": 90, "beats": [{"beat": 1, "seen": True}, {"beat": 2, "seen": False}]})
        self.assertEqual(vr.parse_report(missing, 70)["verdict"], "fail")
        low = json.dumps({"verdict": "pass", "score": 50})
        self.assertEqual(vr.parse_report(low, 70)["verdict"], "fail")
        major = json.dumps({"verdict": "pass", "score": 90, "issues": [{"severity": "major", "category": "speed",
                                                                         "description": "chậm"}]})
        self.assertEqual(vr.parse_report("```json\n" + major + "\n```", 70)["verdict"], "fail")

    def test_machine_measurement_adds_stiff_issue_but_loop_is_only_a_hint(self):
        report = vr.parse_report(json.dumps({"verdict": "pass", "score": 95}), 70,
                                 {"stiff": True, "motion": 0.4, "looped": True, "repeat": 3})
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual({i["category"] for i in report["issues"]}, {"stiff"})
        hint = vr.parse_report(json.dumps({"verdict": "pass", "score": 95}), 70, {"motion": 9, "looped": True, "repeat": 3})
        self.assertEqual(hint["verdict"], "pass")  # chỉ máy nghi lặp: AI quyết
        with self.assertRaises(ValueError):
            vr.parse_report("không có json", 70)


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "hana.db")
        self.review = self.store.video_review
        self.answers = []
        self.review.cli_run = lambda engine, question, folder, images, skill: {"answer": self.answers.pop(0), "model": "fake"}
        self.review.probe = lambda path: (8.0, moving(24))

        def sample(path, duration, folder, count=vr.FRAMES):
            out = []
            for n in range(count):
                p = Path(folder) / f"{n + 1}.jpg"
                p.write_bytes(b"\xff\xd8\xff")
                out.append(p)
            return out
        self.review.sample = sample
        self.clip = self.root / "clip.mp4"
        self.clip.write_bytes(b"fake")
        self.store.enqueue(["Báo trên đồi cỏ. 1 là báo lao rất nhanh. 2 là báo vồ mạnh."], 1, "r" * 20)
        with self.store.connect() as db:
            self.job = db.execute("SELECT id FROM jobs").fetchone()[0]
        self.done()

    def tearDown(self):
        self.temp.cleanup()

    def done(self):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status='done',output=?,submitted=1 WHERE id=?", (str(self.clip), self.job))

    def row(self):
        with self.store.connect() as db:
            return dict(db.execute("SELECT * FROM jobs WHERE id=?", (self.job,)).fetchone())

    def cycle(self, answer):
        self.answers.append(answer)
        self.assertTrue(self.review.enqueue(self.job))
        return self.review.run_one(self.review.claim())

    def test_disabled_by_default_and_manual_check_still_works(self):
        self.assertFalse(self.review.settings()["enabled"])
        self.assertIsNone(self.review.enqueue(self.job))
        self.assertTrue(self.review.enqueue(self.job, force=True))
        with self.assertRaises(ValueError):
            self.review.enqueue(self.job, force=True)  # đang chờ kiểm duyệt

    def test_pass_marks_job(self):
        vr.save_settings(self.store, {"enabled": True})
        report = self.cycle(json.dumps({"verdict": "pass", "score": 86, "beats": [{"beat": 1, "seen": True}]}))
        self.assertEqual(report["action"], "pass")
        row = self.row()
        self.assertEqual((row["status"], row["phase"]), ("done", "Agent duyệt: ĐẠT 86/100"))
        self.assertEqual(self.review.latest()[self.job]["verdict"], "pass")

    def test_fail_requeues_until_limit_then_keeps(self):
        vr.save_settings(self.store, {"enabled": True, "max_retries": 2})
        bad = json.dumps({"verdict": "fail", "score": 40, "issues": [{"severity": "major", "category": "stiff",
                                                                       "description": "báo đứng yên, cứng đơ"}]})
        for attempt in (1, 2):
            self.assertEqual(self.cycle(bad)["action"], "retry")
            row = self.row()
            self.assertEqual((row["status"], row["review_retries"], row["output"]), ("waiting", attempt, None))
            self.assertIn(f"Agent yêu cầu tạo lại ({attempt}/2)", row["phase"])
            self.assertIn("cứng đơ", row["phase"])
            self.done()  # Muse tạo xong video mới
        self.assertEqual(self.cycle(bad)["action"], "keep")
        row = self.row()
        self.assertEqual(row["status"], "done")
        self.assertIn("CHƯA ĐẠT 40/100", row["phase"])
        self.assertTrue(self.clip.exists())  # video cũ không bị xóa

    def test_no_auto_retry_and_ai_error_never_requeue(self):
        vr.save_settings(self.store, {"enabled": True, "auto_retry": False})
        self.assertEqual(self.cycle(json.dumps({"verdict": "fail", "score": 10}))["action"], "keep")
        self.assertEqual(self.row()["status"], "done")
        self.answers.append("lỗi")
        self.review.enqueue(self.job)
        self.assertIsNone(self.review.run_one(self.review.claim()))
        self.assertEqual(self.row()["status"], "done")
        self.assertEqual(self.review.latest()[self.job]["status"], "error")

    def test_engine_background_worker_reviews_new_video(self):
        import threading
        from runner.engine import Engine
        vr.save_settings(self.store, {"enabled": True})
        self.answers.append(json.dumps({"verdict": "pass", "score": 91}))
        engine = Engine(self.store, self.root / "engine-data")
        try:
            self.assertTrue(engine.review_thread.is_alive())
            self.review.enqueue(self.job)
            engine.review_wake.set()
            for _ in range(100):
                if self.row()["phase"].startswith("Agent duyệt"):
                    break
                threading.Event().wait(.05)
            self.assertEqual(self.row()["phase"], "Agent duyệt: ĐẠT 91/100")
        finally:
            engine.shutdown()

    def test_settings_validation(self):
        with self.assertRaises(ValueError):
            vr.save_settings(self.store, {"max_retries": 9})
        with self.assertRaises(ValueError):
            vr.save_settings(self.store, {"provider": "midjourney"})
        saved = vr.save_settings(self.store, {"provider": "gemini", "min_score": 80})
        self.assertEqual((saved["provider"], saved["min_score"]), ("gemini", 80))


class HTTPTests(unittest.TestCase):
    def test_settings_and_manual_check_via_api(self):
        from tests.test_references import ReferenceHTTPTests
        case = ReferenceHTTPTests("test_choose_accounts_via_api")
        case.setUp()
        try:
            status, data = case.request("POST", "/api/video-review/settings", {"settings": {"enabled": True, "max_retries": 1}})
            self.assertEqual((status, data["settings"]["enabled"], data["settings"]["max_retries"]), (200, True, 1))
            self.assertEqual(case.request("GET", "/api/state")[1]["video_review"]["max_retries"], 1)
            self.assertEqual(case.request("POST", "/api/video-review/settings", {"settings": {"min_score": 500}})[0], 400)
            self.assertEqual(case.request("POST", "/api/video-review/run", {"job_id": "x" * 32})[0], 400)
            status, data = case.request("GET", "/api/video-review")
            self.assertEqual((status, data["reports"]), (200, {}))
        finally:
            case.tearDown()


if __name__ == "__main__":
    unittest.main()
