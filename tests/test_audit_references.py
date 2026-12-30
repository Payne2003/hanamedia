"""Lỗi tìm thấy khi rà soát Tạo hình ảnh, Veo 3 và AI Voice. Không gọi dịch vụ thật, không tốn lượt tạo."""
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from runner import veo_api
from runner.store import Store
from runner.veo_batch import VeoBatch
from runner.voice import EngineWorker, VoiceError, VoiceStudio
from tests.test_references import Base, png, script
from tests.test_veo_batch import write_video

try:
    from PySide6.QtWidgets import QApplication, QPushButton
    HAS_QT = True
except ImportError:
    HAS_QT = False


class ReferenceAuditTests(Base):
    def character(self, code="A"):
        return next(c for c in self.refs.overview(self.project)["characters"] if c["code"] == code)

    def tasks(self):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM reference_tasks ORDER BY created, rowid")]

    def test_regenerating_one_image_does_not_start_the_whole_project(self):
        self.refs.generate_one("character", self.character()["id"], confirmed=True)
        self.assertTrue(self.refs.has_waiting())
        done = self.drain(approve=False)
        self.assertEqual([t["target_id"] for t in done], [self.character()["id"]])
        self.assertEqual(len(self.tasks()), 1, "chỉ được tạo đúng ảnh người dùng yêu cầu")
        self.assertFalse(self.refs.has_waiting())

    def test_single_image_runs_while_project_is_paused_and_pause_holds_it(self):
        self.refs.start(self.project)
        self.refs.set_state(self.project, "paused")
        with self.store.connect() as db:
            db.execute("DELETE FROM reference_tasks")
        self.refs.generate_one("character", self.character()["id"], confirmed=True)
        self.assertTrue(self.refs.has_waiting())
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM reference_runs").fetchone()[0], "paused")
        self.refs.set_state(self.project, "paused")  # người dùng bấm tạm dừng sau đó: ảnh lẻ cũng dừng
        self.assertFalse(self.refs.has_waiting())
        self.assertIsNone(self.store.claim_reference(5))

    def test_retry_in_paused_project_runs(self):
        self.refs.generate_one("character", self.character()["id"], confirmed=True)
        self.refs._planned = 0
        task, account = self.store.claim_reference(5)
        self.refs.fail(task["id"], "lỗi thử")
        self.refs.release_account(account["id"])
        with self.store.connect() as db:
            db.execute("UPDATE reference_tasks SET solo=0,status='error'")
        self.refs.retry(task["id"], confirmed=True)
        self.assertTrue(self.refs.has_waiting())

    def test_app_restart_holds_a_waiting_single_image(self):
        self.refs.generate_one("character", self.character()["id"], confirmed=True)
        self.assertTrue(self.refs.stop_after_launch())
        self.assertFalse(self.refs.has_waiting())

    def test_approving_master_clears_the_waiting_for_approval_task(self):
        self.refs.generate_one("character", self.character()["id"], confirmed=True)
        self.drain(approve=False)
        self.assertEqual(self.tasks()[0]["status"], "candidate")
        self.store.characters.approve_asset(self.character()["assets"][-1]["id"])
        self.assertEqual(self.tasks()[0]["status"], "approved")

    def test_reimport_keeps_scene_image_prompt_edited_by_user(self):
        scenes = self.made["scene_ids"]
        self.refs.set_scene_ref_prompt(scenes[0], "mô tả tôi tự sửa")

        def prompts():
            with self.store.connect() as db:
                return [db.execute("SELECT ref_prompt FROM scenes WHERE id=?", (s,)).fetchone()[0] for s in scenes[:2]]
        self.refs.sync_workflow("Phim thử", script(changed={1: "bản mới 1", 2: "bản mới 2"}), "dtest0000000000000000")
        self.assertEqual(prompts(), ["mô tả tôi tự sửa", "bản mới 2"])
        self.refs.set_scene_ref_prompt(scenes[0], "")  # xóa trống = quay lại theo kịch bản
        self.refs.sync_workflow("Phim thử", script(changed={1: "bản mới 1"}), "dtest0000000000000000")
        self.assertEqual(prompts()[0], "bản mới 1")

    def test_new_master_replaces_old_master_attached_by_hand(self):
        registry = self.store.characters
        with self.store.connect() as db:
            db.execute("UPDATE projects SET refs_mode='characters'")

        def approve():
            token = self.store.add_image(png())["token"]
            registry.approve_asset(registry.add_asset(self.character()["id"], token))
            return token
        old = approve()
        job = self.enqueue()[self.made["scene_ids"][2]]  # cảnh 3: chỉ có nhân vật A
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET images='[]',ref_images='[]',generation_mode='video' WHERE id=?", (job,))
        registry.attach_job_characters(job, confirm=True)
        self.assertEqual(json.loads(self.job(job)["images"]), [old])
        new = approve()
        with self.store.connect() as db:
            db.execute("UPDATE projects SET refs_enabled=1")
        self.refs.map_apply()
        self.assertEqual(json.loads(self.job(job)["images"]), [new])


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class ReferencePageAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def grid(self):
        from hanaqt.pages.references import CardGrid
        grid = CardGrid(SimpleNamespace(api=None))
        self.addCleanup(grid.close)
        return grid

    def item(self, called, value, key):
        return dict(title="A", state=("Chờ duyệt", "accent"), sub="cùng nội dung", token=None, key=key,
                    actions=(("Duyệt", lambda _=False: called.append(value), True),))

    def test_card_button_uses_latest_data_when_visible_text_is_unchanged(self):
        grid, called = self.grid(), []
        grid.set_items([self.item(called, "ảnh cũ", "1")])
        grid.set_items([self.item(called, "ảnh mới", "2")])
        grid.cards[0].actions.itemAt(0).widget().click()
        self.assertEqual(called, ["ảnh mới"])
        before = grid.cards[0].actions.itemAt(0).widget()
        grid.set_items([self.item(called, "ảnh mới", "2")])
        self.assertIs(grid.cards[0].actions.itemAt(0).widget(), before, "không đổi gì thì không dựng lại nút")

    def test_image_is_requested_again_after_a_failed_load(self):
        grid = self.grid()
        item = dict(title="A", state=("Chờ duyệt", "accent"), sub="", token="a" * 32)
        with patch("hanaqt.pages.references.load_pixmap") as load:
            grid.set_items([item])
            grid.retry_images()
            grid.set_items([item])
            self.assertEqual(load.call_count, 3)
            grid.cards[0].art.mode = "image"
            grid.retry_images()
            self.assertEqual(load.call_count, 3)

    def test_run_switch_always_sends_the_chosen_options(self):
        from hanaqt.pages.references import ReferencesPage
        page = ReferencesPage(SimpleNamespace(api=None, toast=lambda *a, **k: None))
        self.addCleanup(page.close)
        page.project_id = "a" * 32
        page.data = {"run": {"state": "paused", "aspect": page.aspect.currentText()}, "estimate": {"total": 3}}
        sent = []
        page.act = lambda action, **body: sent.append((action, body))
        page.max_tasks.setValue(7)
        page.run_switch.blockSignals(True)
        page.run_switch.setChecked(True)
        with patch("hanaqt.pages.references.confirm", return_value=True):
            page.toggle_run()
        self.assertEqual(sent[0][0], "start")
        self.assertEqual(sent[0][1]["options"]["max_tasks"], 7)


class VeoAuditTests(unittest.TestCase):
    def test_operation_lost_at_google_does_not_block_the_api_queue(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        vault = Mock()
        vault.credential.return_value = ("test-key", "")
        queue = VeoBatch(Store(root / "t.db"), SimpleNamespace(closing=False, flow_status="", queue_flow=Mock()), Mock(), root, vault)
        queue.enqueue(prompts=["Cũ", "Mới"], expected_count=2, model="Veo 3.1 - Fast", aspect="16:9", provider="api")

        def poll(_key, operation):
            if operation.endswith("lost"):
                raise veo_api.VeoAPIError("not found", code=404)
            return {"done": True}
        with queue.store.connect() as db:
            db.execute("UPDATE veo_jobs SET status='submitted',operation='models/x/operations/lost' WHERE prompt='Cũ'")
        with patch("runner.veo_batch.veo_api.start", return_value="models/x/operations/new"), \
                patch("runner.veo_batch.veo_api.poll", side_effect=poll), \
                patch("runner.veo_batch.veo_api.download", side_effect=lambda key, result, path: write_video(path)):
            queue.run_api()
        jobs = {j["prompt"]: j for j in queue.status()["jobs"]}
        self.assertEqual((jobs["Cũ"]["status"], jobs["Mới"]["status"]), ("uncertain", "done"))
        self.assertIn("404", jobs["Cũ"]["detail"])
        queue.delete(jobs["Cũ"]["id"])


    def make(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        root, vault = Path(folder.name), Mock()
        vault.credential.return_value = ("test-key", "")
        queue = VeoBatch(Store(root / "t.db"), SimpleNamespace(closing=False, flow_status="", queue_flow=Mock()), Mock(), root, vault)
        queue.enqueue(prompts=["Cũ"], expected_count=1, model="Veo 3.1 - Fast", aspect="16:9", provider="api")
        return queue

    def test_start_downloads_finished_videos_again(self):
        queue = self.make()
        with queue.store.connect() as db:
            db.execute("UPDATE veo_jobs SET status='download_failed',operation='models/x/operations/ok'")
        with patch("runner.veo_batch.threading.Thread"):
            queue.start(provider="api")
        self.assertEqual(queue.status()["jobs"][0]["status"], "submitted")

    def test_wrong_google_key_does_not_lose_a_submitted_video(self):
        queue = self.make()
        with queue.store.connect() as db:
            db.execute("UPDATE veo_jobs SET status='submitted',operation='models/x/operations/ok'")
        with patch("runner.veo_batch.veo_api.poll", side_effect=veo_api.VeoAPIError("API key not valid", code=400)):
            queue.run_api()
        self.assertNotEqual(queue.status()["jobs"][0]["status"], "uncertain")
        self.assertTrue(queue.status()["jobs"][0]["operation"])


class VoiceAuditTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def studio(self):
        studio = VoiceStudio(self.root, autostart=False)
        folder = studio.profiles_dir / ("a" * 12)
        folder.mkdir(parents=True)
        (folder / "ref.wav").write_bytes(b"x")
        profile = {"id": "a" * 12, "name": "A", "ref_text": "xin chào"}
        studio.profile = lambda _id: profile
        return studio

    def run_and_interrupt(self, change):
        """Trong lúc engine đang đọc: người dùng bấm Dừng rồi change(studio, id)."""
        studio = self.studio()
        job = studio.create_job("a" * 12, "Lời cũ.", "T", "wav")["id"]

        def synth(_ref, _ref_text, text, out, *args, **kwargs):
            studio.cancel(job)
            change(studio, job)
            out.write_bytes(b"audio")
        studio.synth = synth
        with patch("runner.voice._valid_audio_file", return_value=True):
            studio.process(job)
        return studio.load_job(job)

    def test_audio_of_old_text_is_not_kept_after_stop_and_edit(self):
        job = self.run_and_interrupt(lambda s, i: s.edit(i, "Lời mới hoàn toàn."))
        self.assertEqual(job["status"], "waiting")
        self.assertFalse(any(c.get("done") for c in job["chunks"]))

    def test_new_take_after_stop_is_read_again(self):
        job = self.run_and_interrupt(lambda s, i: s.retry(i, again=True))
        self.assertFalse(any(c.get("done") for c in job["chunks"]))

    def test_finished_chunk_is_kept_after_plain_stop(self):
        job = self.run_and_interrupt(lambda s, i: None)
        self.assertEqual(job["status"], "error")
        self.assertTrue(all(c.get("done") for c in job["chunks"]))

    def test_restarting_engine_while_loading_reports_a_voice_error(self):
        killed = threading.Event()

        class Proc:
            stdin = io.StringIO()

            class Stdout:
                closed = False

                def __iter__(self):
                    killed.wait(10)
                    return iter(())

                def close(self):
                    self.closed = True
            stdout = Stdout()

            def poll(self):
                return 0 if killed.is_set() else None

            def wait(self, _timeout=None):
                killed.set()
                return 0
        studio = SimpleNamespace(installed=lambda: True, engine_dir=self.root, venv_python="python", ensure_ffmpeg=lambda: None,
                                 config=lambda: {"mode": "personal", "model": "m", "ckpt": "", "vocab": "", "device": ""},
                                 popen=lambda *a, **k: Proc())
        worker = EngineWorker(studio, 0)
        stopper = threading.Thread(target=lambda: (time.sleep(.3), worker.stop()))
        stopper.start()
        self.addCleanup(stopper.join)
        with self.assertRaises(VoiceError):
            worker.start()

    def test_deleting_project_removes_its_exported_zip(self):
        studio = self.studio()
        group = studio.create_batch("a" * 12, "Dòng một", "Phim Báo Tuyết")
        group = group["group"] if isinstance(group, dict) else studio.jobs()[0]["group"]
        job = studio.jobs()[0]
        (studio.jobs_dir / job["id"] / "out.wav").write_bytes(b"x")
        studio.update_job(job["id"], status="done", output="out.wav")
        path = studio.export_group(group)
        self.assertTrue(path.is_file())
        studio.delete_group(group)
        self.assertFalse(path.exists())


del Base  # không chạy lại lớp nền của tests.test_references

if __name__ == "__main__":
    unittest.main()
