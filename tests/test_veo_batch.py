import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from runner.store import Store
from runner.veo_batch import VeoBatch, flow_home_url


def write_video(path):
    boxes = [(b"ftyp", b"isom"), (b"moov", b""), (b"mdat", b"x" * 1100)]
    path.write_bytes(b"".join(struct.pack(">I4s", len(data) + 8, kind) + data for kind, data in boxes))
    return path


class VeoBatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.flow = Mock()
        self.engine = SimpleNamespace(closing=False, flow_status="", queue_flow=Mock())
        self.license = Mock()
        self.store = Store(self.root / "test.db")
        self.queue = VeoBatch(self.store, self.engine, self.license, self.root)
        self.queue.output.mkdir()
        self.project = "https://flow.google.com/project/example"
        self.keys = []
        self.sent = []
        self.state = {"url": "https://flow.google.com", "onProject": False}
        self.current_prompt = None
        self.flow.call.side_effect = self.call

    def call(self, method, *args):
        if method == "state":
            return self.state
        if method == "openNewProject":
            self.state = {"url": self.project, "onProject": True}
            return {"ok": True, "url": self.project}
        if method == "setPrompt":
            self.current_prompt = args[0]
        if method == "snapshot":
            return {"keys": list(self.keys)}
        if method == "clickGenerateAndConfirm":
            active = next(job for job in self.queue.status()["jobs"] if job["status"] == "submitted")
            self.assertEqual(active["prompt"], self.current_prompt)
            self.sent.append(self.current_prompt)
            self.keys.append("result-" + str(len(self.sent)))
            return {"ok": True, "evidence": {}}
        if method == "watch":
            return {"state": "done", "tile": {"key": self.keys[-1], "isVideo": True}}
        return {"ok": True}

    def queue_prompts(self):
        self.queue.enqueue("Dawn\n\nDusk", "Veo 3.1 - Fast", "16:9")

    def jobs(self):
        return {job["prompt"]: job for job in self.queue.status()["jobs"]}

    def test_batch_submits_each_prompt_in_order_and_saves_one_video_per_job(self):
        self.queue_prompts()
        self.queue.start()
        self.queue.start()
        self.engine.queue_flow.assert_called_once()
        with patch("runner.veo_batch.wait_download", side_effect=lambda folder, *_: write_video(folder / "result.mp4")):
            self.queue.process(self.flow, self.root)
        self.assertEqual(self.sent, ["Dawn", "Dusk"])
        self.assertEqual(self.license.reserve_jobs.call_count, 2)
        for job in self.jobs().values():
            self.assertEqual(job["status"], "done")
            self.assertTrue((self.queue.output / (job["id"] + ".mp4")).is_file())

    def test_unknown_submission_stops_without_requeueing_or_refunding(self):
        self.queue_prompts()

        def lost_confirmation(method, *args):
            if method == "clickGenerateAndConfirm":
                raise RuntimeError("Browser connection lost")
            return self.call(method, *args)

        self.flow.call.side_effect = lost_confirmation
        self.queue.process(self.flow, self.root)
        jobs = self.jobs()
        self.assertEqual(jobs["Dawn"]["status"], "uncertain")
        self.assertIn(self.project, jobs["Dawn"]["detail"])
        self.assertEqual(jobs["Dusk"]["status"], "waiting")
        self.license.reserve_jobs.assert_called_once_with(1)
        self.license.refund_jobs.assert_not_called()
        with self.assertRaises(ValueError):
            self.queue.retry(jobs["Dawn"]["id"])

    def test_restart_preserves_submission_uncertainty_but_recovers_preparation(self):
        self.queue_prompts()
        jobs = self.jobs()
        self.queue.update(jobs["Dawn"]["id"], "preparing")
        self.queue.update(jobs["Dusk"]["id"], "submitted", self.project)
        self.queue = VeoBatch(self.store, self.engine, self.license, self.root)
        self.assertEqual(self.jobs()["Dawn"]["status"], "waiting")
        self.assertEqual(self.jobs()["Dusk"]["status"], "uncertain")
        self.assertIn(self.project, self.jobs()["Dusk"]["detail"])

    def test_account_url_keeps_google_account_path_and_rejects_external_urls(self):
        account = "https://flow.google.com/u/2/?pli=1"
        self.assertEqual(flow_home_url(account), account)
        for url in ("https://flow.google.com.evil.example/u/2/", "https://flow.google.com/project/test"):
            with self.assertRaises(ValueError):
                flow_home_url(url)

    def test_account_redirect_stops_before_creating_project(self):
        self.queue_prompts()
        self.state["url"] = "https://flow.google.com/u/0/"
        self.queue.process(self.flow, self.root, "https://flow.google.com/u/2/?pli=1")
        self.flow.call.assert_called_once_with("state")
        self.assertEqual(self.jobs()["Dawn"]["status"], "error")
        self.assertEqual(self.jobs()["Dusk"]["status"], "waiting")
        self.license.reserve_jobs.assert_not_called()

    def test_pause_after_current_video_leaves_other_prompt_waiting(self):
        self.queue_prompts()

        def pause_on_watch(method, *args):
            if method == "watch":
                self.queue.pause()
            return self.call(method, *args)

        self.flow.call.side_effect = pause_on_watch
        with patch("runner.veo_batch.wait_download", return_value=write_video(self.root / "result.mp4")):
            self.queue.process(self.flow, self.root)
        self.assertEqual(self.jobs()["Dawn"]["status"], "done")
        self.assertEqual(self.jobs()["Dusk"]["status"], "waiting")

class VeoAPITests(VeoBatchTests):
    def setUp(self):
        super().setUp()
        self.queue.key_vault = Mock()
        self.queue.key_vault.credential.return_value = ('test-key', 'local')

    def test_api_batch_and_restart_resume_without_submitting_twice(self):
        self.queue.enqueue('API scene', 'Veo 3.1 - Fast', '16:9', 'api')
        operation = 'models/veo-3.1-fast-generate-preview/operations/test'
        with patch('runner.veo_batch.veo_api.start', return_value=operation) as start, \
             patch('runner.veo_batch.veo_api.poll', side_effect=ValueError('network')):
            self.queue.run_api()
            start.assert_called_once()
        job = self.jobs()['API scene']
        self.assertEqual((job['status'], job['operation']), ('submitted', operation))
        self.queue = VeoBatch(self.store, self.engine, self.license, self.root, self.queue.key_vault)
        with patch('runner.veo_batch.veo_api.start') as start, \
             patch('runner.veo_batch.veo_api.poll', return_value={'done': True}), \
             patch('runner.veo_batch.veo_api.download', side_effect=lambda key, result, path: write_video(path)):
            self.queue.run_api()
            start.assert_not_called()
        self.assertEqual(self.jobs()['API scene']['status'], 'done')

    def test_unknown_submission_does_not_retry(self):
        self.queue.enqueue('API scene', 'Veo 3.1 - Fast', '16:9', 'api')
        with patch('runner.veo_batch.veo_api.start', side_effect=ValueError('network')) as start:
            self.queue.run_api()
            self.queue.run_api()
            start.assert_called_once()
        self.assertEqual(self.jobs()['API scene']['status'], 'uncertain')

    def test_google_api_request_uses_known_origin_and_payload(self):
        from runner import veo_api
        reply = b'{"name":"models/veo-3.1-fast-generate-preview/operations/test"}'
        with patch('runner.veo_api.request', return_value=reply) as request:
            operation = veo_api.start('secret', 'Veo 3.1 - Fast', '16:9', 'Forest')
        self.assertTrue(operation.endswith('/test'))
        self.assertEqual(request.call_args.args[3]['instances'][0]['prompt'], 'Forest')
        with self.assertRaises(ValueError):
            veo_api.request('GET', 'https://example.com/video', 'secret')

    def test_api_download_validates_mp4_and_rejects_external_host(self):
        from runner import veo_api
        file = write_video(self.root / 'fixture.mp4')
        data = file.read_bytes()
        result = {'response': {'generateVideoResponse': {'generatedSamples': [
            {'video': {'uri': 'https://generativelanguage.googleapis.com/v1beta/files/video:download?alt=media'}}]}}}
        with patch('runner.veo_api.request', return_value=data):
            veo_api.download('test-key', result, self.root / 'out.mp4')
        self.assertEqual((self.root / 'out.mp4').read_bytes(), data)

    def test_enqueue_prompts_list_preserves_newlines_and_deduplicates_batch(self):
        with self.assertRaises(ValueError):
            self.queue.enqueue(prompts=['One'], expected_count=2)
        first = self.queue.enqueue(
            prompts=['Line A1\nLine A2', 'Line B1'],
            expected_count=2,
            model='Veo 3.1 - Fast',
            aspect='16:9',
            provider='chrome',
            batch='veo-batch-001',
        )
        self.assertEqual(first['added'], 2)
        dup = self.queue.enqueue(
            prompts=['Line A1\nLine A2', 'Line B1'],
            expected_count=2,
            model='Veo 3.1 - Fast',
            aspect='16:9',
            provider='chrome',
            batch='veo-batch-001',
        )
        self.assertTrue(dup.get('duplicate'))
        self.assertEqual(dup['added'], 0)
        jobs = self.jobs()
        self.assertIn('Line A1\nLine A2', jobs)
        self.assertIn('Line B1', jobs)

    def test_api_poll_retries_429_respecting_retry_after_without_resubmitting(self):
        from runner import veo_api
        self.queue.enqueue('Retry poll scene', 'Veo 3.1 - Fast', '16:9', 'api')
        operation = 'models/veo-3.1-fast-generate-preview/operations/poll429'
        polls = [
            veo_api.VeoAPIError('rate limited', code=429, retry_after=0.05),
            veo_api.VeoAPIError('busy', code=503, retry_after=0.05),
            {'done': True},
        ]
        with patch('runner.veo_batch.veo_api.start', return_value=operation) as start, \
                patch('runner.veo_batch.veo_api.poll', side_effect=polls) as poll, \
                patch('runner.veo_batch.veo_api.download', side_effect=lambda key, result, path: write_video(path)):
            self.queue.run_api()
            start.assert_called_once()
            self.assertEqual(poll.call_count, 3)
        self.assertEqual(self.jobs()['Retry poll scene']['status'], 'done')
