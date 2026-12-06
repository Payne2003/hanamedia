"""Huấn luyện Muse: xếp hàng theo tài khoản, nhận khi tài khoản rảnh, không gửi trùng, khôi phục, gửi tin nhắn (trình duyệt giả)."""
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path

from runner.muse import MuseFailure
from runner.muse_training import send_training
from runner.store import Store

TEXT = "Trọn bộ 20 link GitHub:\n1. ComfyUI https://github.com/Comfy-Org/ComfyUI\n20. FFmpeg https://github.com/FFmpeg/FFmpeg"


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.store = Store(self.root / "queue.db")
        self.training = self.store.training
        with self.store.connect() as db:
            for n in range(3):
                db.execute("INSERT INTO accounts(id,email,mailbox,budget,state,enabled) VALUES(?,?,?,?,'ready',?)",
                           (f"{n:032x}", f"acc{n}@example.com", "m", 1000, 0 if n == 2 else 1))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def statuses(self):
        with self.store.connect() as db:
            return {r["account_id"]: r["status"] for r in db.execute("SELECT account_id,status FROM muse_training_runs")}


class TrainingQueueTests(Base):
    def test_start_targets_enabled_accounts_or_chosen_ones(self):
        self.assertEqual(self.training.start(TEXT)["accounts"], 2)  # tài khoản tắt không được gửi
        self.assertEqual(self.training.start(TEXT, [f"{1:032x}"])["accounts"], 1)
        for bad in ("", "x" * 20001):
            with self.assertRaises(ValueError):
                self.training.start(bad)
        with self.assertRaises(ValueError):
            self.training.start(TEXT, ["f" * 32])

    def test_claim_marks_account_busy_and_never_takes_busy_accounts(self):
        self.training.start(TEXT)
        run, account = self.training.claim()
        self.assertEqual(run["text"], TEXT)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM accounts WHERE id=?", (account["id"],)).fetchone()[0], "busy")
        run2, account2 = self.training.claim()
        self.assertNotEqual(account2["id"], account["id"])
        self.assertIsNone(self.training.claim())  # cả hai tài khoản bật đều bận

    def test_failure_before_send_can_retry_after_send_never_resends(self):
        self.training.start(TEXT)
        first, a1 = self.training.claim()
        second, a2 = self.training.claim()
        self.training.fail(first["id"], "Ô nhập Muse thay đổi. Chưa gửi.")
        self.training.submitting(second["id"])
        self.training.fail(second["id"], "Mất mạng sau khi gửi")
        self.assertEqual(self.statuses(), {a1["id"]: "error", a2["id"]: "uncertain"})
        self.training.retry(first["id"])
        with self.assertRaises(ValueError):
            self.training.retry(second["id"])
        self.assertEqual(self.statuses()[a1["id"]], "waiting")

    def test_restart_recovery(self):
        self.training.start(TEXT)
        first, a1 = self.training.claim()
        second, a2 = self.training.claim()
        self.training.submitting(second["id"])
        self.store.recover()
        self.assertEqual(self.statuses(), {a1["id"]: "waiting", a2["id"]: "uncertain"})

    def test_overview_and_cancel(self):
        self.training.start(TEXT)
        run, _ = self.training.claim()
        self.training.complete(run["id"], "Đã ghi nhớ 20 công cụ.")
        self.assertEqual(self.training.cancel(), 1)
        view = self.training.overview()["trainings"][0]
        self.assertEqual((view["counts"]["done"], view["counts"]["cancelled"]), (1, 1))
        self.assertIn("Đã ghi nhớ", [r for r in view["runs"] if r["status"] == "done"][0]["reply"])


class FakeBrowser:
    def __init__(self, replies, composer=True):
        self.replies, self.has_box, self.sent, self.calls = list(replies), composer, [], []

    def guard(self):
        pass

    def named(self, tag, names):
        return [] if not self.replies or self.replies[0] != "BUSY" else [1]

    def composer(self):
        return object() if self.has_box else None

    def clear_attachments(self):
        pass

    @contextmanager
    def exclusive(self):
        yield

    def type_and_send(self, box, request, prompt, marker, images, before_submit, automatic):
        before_submit()
        self.sent.append(request)

    def phase(self, value):
        pass

    def reply_text(self, marker):
        value = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return "" if value == "BUSY" else value


class SendTrainingTests(unittest.TestCase):
    def test_waits_for_stable_reply(self):
        browser, marks = FakeBrowser(["", "BUSY", "Đang", "Đã ghi nhớ.", "Đã ghi nhớ.", "Đã ghi nhớ."]), []
        reply = send_training(browser, TEXT, lambda: marks.append(1), sleep=lambda s: None)
        self.assertEqual((reply, browser.sent, marks), ("Đã ghi nhớ.", [TEXT], [1]))

    def test_no_composer_is_unsent_and_no_reply_is_pending(self):
        with self.assertRaises(MuseFailure) as caught:
            send_training(FakeBrowser(["x"], composer=False), TEXT, lambda: None, sleep=lambda s: None)
        self.assertTrue(caught.exception.unsent)
        ticks = iter(range(0, 10000, 100))
        with self.assertRaises(MuseFailure) as caught:
            send_training(FakeBrowser([""]), TEXT, lambda: None, timeout=300, sleep=lambda s: None, clock=lambda: next(ticks))
        self.assertTrue(caught.exception.pending)


class TrainingHTTPTests(Base):
    def setUp(self):
        super().setUp()
        from app import AppServer
        engine = type("Idle", (), {"snapshot": lambda self: {}, "changed": threading.Event()})()
        self.server = AppServer(0, self.store, engine)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().tearDown()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Origin": self.server.origin, "Content-Type": "application/json", "X-Runner-Key": self.server.secret}
        connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = connection.getresponse()
        data = json.loads(response.read() or b"{}")
        connection.close()
        return response.status, data

    def test_start_and_overview(self):
        status, data = self.request("POST", "/api/muse-training/start", {"text": TEXT, "account_ids": [f"{0:032x}"]})
        self.assertEqual((status, data["accounts"], len(data["trainings"][0]["runs"])), (200, 1, 1))
        status, data = self.request("GET", "/api/muse-training")
        self.assertEqual(data["trainings"][0]["runs"][0]["email"], "acc0@example.com")
        status, data = self.request("POST", "/api/muse-training/start", {"text": " "})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
