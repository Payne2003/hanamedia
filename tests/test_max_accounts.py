"""Người dùng tự chọn số tài khoản Muse chạy cùng lúc (không còn kẹt ở mức RAM / CPU tự tính, ví dụ 5)."""
import threading
import unittest
from types import SimpleNamespace

from runner import hardware, release_notes
from runner.engine import Engine


class FakeStore:
    def __init__(self):
        self.values = {}

    def setting(self, key, default=None):
        return self.values.get(key, default)

    def save_setting(self, key, value):
        self.values[key] = value


def fake_engine(recommended=5, enabled=True):
    engine = SimpleNamespace(store=FakeStore(), hardware={"max_threads": recommended}, lock=threading.RLock(),
                             changed=threading.Event(), enabled=enabled, limit=recommended)
    engine.parallel_cap = lambda: Engine.parallel_cap(engine)
    engine.max_parallel = engine.parallel_cap()
    return engine


class MaxAccountsTests(unittest.TestCase):
    def test_default_follows_machine(self):
        self.assertEqual(fake_engine(5).max_parallel, 5)

    def test_user_can_go_above_recommendation_and_it_applies_while_running(self):
        engine = fake_engine(5)
        self.assertEqual(Engine.set_max_accounts(engine, 10), 10)
        self.assertEqual((engine.max_parallel, engine.limit), (10, 10))
        self.assertTrue(engine.changed.is_set())
        self.assertEqual(Engine.set_max_accounts(engine, 0), 5)  # 0 = theo máy
        self.assertEqual(engine.limit, 5)

    def test_stopped_runner_lowers_limit_but_does_not_raise(self):
        engine = fake_engine(5, enabled=False)
        engine.limit = 2
        Engine.set_max_accounts(engine, 12)
        self.assertEqual((engine.max_parallel, engine.limit), (12, 2))
        Engine.set_max_accounts(engine, 1)
        self.assertEqual(engine.limit, 1)

    def test_rejects_out_of_range(self):
        engine = fake_engine(5)
        for bad in (-1, hardware.USER_CAP + 1, "8", 3.0):
            with self.assertRaises(ValueError):
                Engine.set_max_accounts(engine, bad)
        engine.store.values["max_accounts"] = 999  # giá trị hỏng trong file cài đặt → theo máy
        self.assertEqual(Engine.parallel_cap(engine), 5)

    def test_recommendation_cap_unchanged(self):
        self.assertEqual(hardware.recommended_threads(128, 64)[0], hardware.HARD_CAP)
        self.assertGreater(hardware.USER_CAP, hardware.HARD_CAP)

    def test_settings_hint(self):
        from hanaqt.pages.settings import SettingsPage
        self.assertIn("khuyến nghị 5", SettingsPage.max_accounts_hint(5, 5))
        self.assertIn("hạ số", SettingsPage.max_accounts_hint(10, 5))

    def test_popup_guide(self):
        first = release_notes.CURRENT_RELEASE["items"][0]
        self.assertIn("cùng lúc", first["title"])
        self.assertEqual(first["action_page"], "settings")


if __name__ == "__main__":
    unittest.main()
