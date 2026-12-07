"""Gửi prompt có phần đầu «SCENE … | Duration …»: tool bỏ phần đầu, kiểm tra ô nhập theo ĐÚNG chữ gửi đi rồi bấm gửi."""
import tempfile
import unittest

from runner.simple_prompt import apply_style, english
from contextlib import contextmanager
from pathlib import Path

from runner.muse import MuseBrowser, MuseFailure, prompt_marker
from runner.store import Store

PROMPT = ("SCENE 001 | Duration 10 seconds | ENVIRONMENT: Amazonian oxbow, tea-brown water. | CHARACTERS: Exactly 2 animals "
          "in view: the two smaller giant otters. | ACTION: The otters round the shelf in single file.")
SENT = ("Amazonian oxbow, tea-brown water. Exactly 2 animals in view: the two smaller giant otters. "
        "The otters round the shelf in single file.")


class Box:
    def __init__(self):
        self.text, self.sent = "", False

    def clear(self):
        self.text = ""

    def click(self):
        pass

    def send_keys(self, value):
        if value == "":  # Keys.ENTER
            self.sent = True
        else:
            self.text += value


class Driver:
    def __init__(self, box):
        self.box = box

    def execute_script(self, script, *args):
        return self.box.text


def browser(box):
    b = MuseBrowser.__new__(MuseBrowser)
    b.driver = Driver(box)
    b.attachments = lambda box=None: {"count": 0, "busy": False}
    return b


class SendTests(unittest.TestCase):
    def test_header_prompt_is_typed_without_header_and_sent(self):
        box, marks = Box(), []
        b = browser(box)
        b.guard = b.clear_attachments = lambda: None
        b.quota_notice = lambda: None
        b.named = lambda *a: []
        b.composer = lambda: box
        b.video_cards = lambda: []
        b.downloads = Path(tempfile.mkdtemp())
        b.phase = lambda value: None

        @contextmanager
        def exclusive():
            yield
        b.exclusive = exclusive
        seen = {}

        def finish(marker, before, files_before, automatic, timeout):
            seen["marker"] = marker
            return "video.mp4"
        b.finish_generation = finish
        self.assertEqual(b.generate(PROMPT, "j1", lambda: marks.append(1)), "video.mp4")
        self.assertEqual((box.text, box.sent, marks), (english(SENT), True, [1]))
        self.assertIn("in English", box.text)  # video phải ra tiếng Anh
        self.assertEqual(seen["marker"], prompt_marker(english(SENT)))  # tìm thẻ video theo đúng tin nhắn đã gửi
        self.assertNotIn("SCENE", seen["marker"])

    def test_truncated_text_is_still_refused_before_send(self):
        box = Box()
        b = browser(box)
        b.driver.execute_script = lambda *a: box.text[:40]  # Muse cắt bớt chữ trong ô nhập
        with self.assertRaisesRegex(MuseFailure, "không hiển thị đầy đủ"):
            b.type_and_send(box, SENT, SENT, prompt_marker(SENT), [], lambda: None, True)
        self.assertFalse(box.sent)


class FieldTests(unittest.TestCase):
    def test_labeled_fields_are_dropped_in_queue_and_muse_message(self):
        from runner.muse import compose_request
        old = PROMPT + " | CAMERA: 0-10s medium track. | AUDIO: water. | RENDERING RULES: 4K, no music."
        message = compose_request(old)
        for word in ("ENVIRONMENT", "CHARACTERS", "CAMERA", "AUDIO", "RENDERING", "|", "SCENE", "4K"):
            self.assertNotIn(word, message)
        self.assertIn("Amazonian oxbow", message)
        self.assertIn("The otters round the shelf in single file.", message)
        simple = "Báo trên đồi cỏ. 1 là báo lao rất nhanh. 2 là báo vồ mạnh."
        self.assertEqual(compose_request(simple), english(apply_style(simple)))
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "hana.db")
            store.enqueue([old], 1, "r" * 20)
            with store.connect() as db:
                saved = db.execute("SELECT prompt FROM jobs").fetchone()[0]
            self.assertTrue(saved.startswith("SCENE 001 | Duration 10 seconds | Amazonian"))  # giữ số giây cho tool
            self.assertNotIn("CAMERA", saved)


class RepairTests(unittest.TestCase):
    def test_unsent_jobs_requeued_and_paused_accounts_reopened_once(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "hana.db")
            store.save_setting("repair_unsent_marker", False)
            store.add_accounts("a@x.com", 1000)
            with store.connect() as db:
                account = db.execute("SELECT id FROM accounts").fetchone()[0]
            store.enqueue(["p1", "p2", "p3"], 1, "r" * 20)
            with store.connect() as db:
                db.execute("UPDATE jobs SET status='error',submitted=0,account_id=?,error=?", (account, Store.UNSENT_MARKER))
                db.execute("UPDATE accounts SET state='attention',detail='3 tác vụ liền bị lỗi trên tài khoản này.' WHERE id=?",
                           (account,))
            self.assertEqual(store.repair_unsent_marker(), 3)
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE status='waiting' AND error=''").fetchone()[0], 3)
                self.assertEqual(db.execute("SELECT state FROM accounts WHERE id=?", (account,)).fetchone()[0], "ready")
            self.assertEqual(store.repair_unsent_marker(), 0)  # chỉ sửa một lần


if __name__ == "__main__":
    unittest.main()
