"""Tạo ảnh hàng loạt nhiều tab (thử nghiệm, mặc định 1 tab). Chỉ chạy với trình duyệt/đợt giả, không gọi Muse thật."""
from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from runner.batch_image_engine import BatchImageEngine
from runner.batch_image_store import BatchImageStore, _clamp_tabs
from runner.store import Store


def _wait_until(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


class MultiTabSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(Path(self.tmp.name) / "studio.sqlite3")
        self.bstore = BatchImageStore(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_clamp_and_default(self):
        self.assertEqual(_clamp_tabs(None), 1)
        self.assertEqual(_clamp_tabs("abc"), 1)
        self.assertEqual(_clamp_tabs(0), 1)
        self.assertEqual(_clamp_tabs(2), 2)
        self.assertEqual(_clamp_tabs(9), 2)
        self.assertEqual(self.bstore.settings()["tabs"], 1)

    def test_tabs_round_trip_and_survives_other_saves(self):
        self.bstore.save_settings({"tabs": 2})
        self.assertEqual(self.bstore.settings()["tabs"], 2)
        self.bstore.save_settings({"agent_count": 3})
        self.assertEqual(self.bstore.settings()["tabs"], 2)


class MultiTabEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "studio.sqlite3")
        self.store.add_account("a@tuan89.site", "", 100)
        self.bstore = BatchImageStore(self.store)
        self.bstore.save_settings({"save_dir": str(self.root / "ket_qua"), "agent_count": 2, "aspect": "16:9"})

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, tabs: int, n_jobs: int = 4, outcome_for_first: str = "ok", gate_others: bool = False):
        self.bstore.save_settings({"tabs": tabs})
        self.bstore.enqueue([f"p{i}" for i in range(n_jobs)])
        lock = threading.Lock()
        state = {"now": 0, "peak": 0, "waves": []}
        first = {"done": False}
        first_returned = threading.Event()

        def fake_run_wave(self_, wave, account, agent_count):
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
                state["waves"].append([j["id"] for j in wave])
                is_first = not first["done"]
                first["done"] = True
            if is_first:
                time.sleep(0.3)
                with lock:
                    state["now"] -= 1
                first_returned.set()
                return outcome_for_first
            if gate_others:
                # Đợt khác đang chạy: chỉ kết thúc sau khi đợt đầu đã trả kết quả (để kiểm tra cờ tạm dừng).
                first_returned.wait(5)
            else:
                time.sleep(0.3)
            with lock:
                state["now"] -= 1
            return "ok"

        engine = BatchImageEngine(self.store, video_engine=None, data_dir=self.root, images=self.bstore)
        try:
            with mock.patch.object(BatchImageEngine, "_run_wave", fake_run_wave):
                engine.start(agent_count=2)
                self.assertTrue(_wait_until(lambda: not engine.snapshot()["running"] and state["now"] == 0))
                time.sleep(0.2)
        finally:
            engine.stop()
        return state

    def test_one_tab_runs_waves_one_at_a_time(self):
        state = self._run(tabs=1)
        self.assertEqual(state["peak"], 1)
        ids = [i for wave in state["waves"] for i in wave]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 4)

    def test_two_tabs_run_two_waves_at_once_without_double_claims(self):
        state = self._run(tabs=2)
        self.assertEqual(state["peak"], 2)
        ids = [i for wave in state["waves"] for i in wave]
        self.assertEqual(len(ids), len(set(ids)), "một tác vụ bị nhận hai lần")
        self.assertEqual(len(ids), 4)

    def test_incomplete_wave_pauses_other_tabs(self):
        state = self._run(tabs=2, n_jobs=10, outcome_for_first="incomplete", gate_others=True)
        ids = [i for wave in state["waves"] for i in wave]
        self.assertLess(len(ids), 10, "lane khác vẫn nhận đợt mới sau khi có đợt tạm dừng")
        self.assertLessEqual(len(state["waves"]), 2)


if __name__ == "__main__":
    unittest.main()
