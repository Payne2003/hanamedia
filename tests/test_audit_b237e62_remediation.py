"""Regression tests covering all 17 findings from the b237e62 QC audit."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import struct
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from runner.claude_bridge import plan_input_names, send as bridge_send, short_name
from runner.db_schema import migrate_remove_legacy_features
from runner.gemini_api import GeminiAPIError, GeminiAPISession
from runner.paths import import_old_data, load_dotenv
from runner.skillcenter.v3.github_updater import GitHubSkillUpdater
from runner.skillcenter.v3.registry_v3 import SkillRegistryV3, SkillV3Error
from runner.skillcenter.v3.workflow_bridge import sync_v3_skills_to_targets, upgrade_workflow_skills
from runner.smart_download import MuseMediaAdapter
from runner.store import Store
from runner.veo_api import download as veo_api_download
from runner.veo_batch import VeoBatch
from runner.voice import VoiceError, VoiceStudio, _valid_audio_file
from runner.workflows import WorkflowError, Workflows


def _fake_mp4_bytes() -> bytes:
    boxes = [(b"ftyp", b"isom"), (b"moov", b"mvhd"), (b"mdat", b"x" * 1200)]
    return b"".join(struct.pack(">I4s", len(data) + 8, kind) + data for kind, data in boxes)


def _fake_wav_bytes() -> bytes:
    # Valid PCM 16-bit mono 24kHz WAV >= 256 bytes
    samples = b"\x01\x00" * 200
    data_sz = len(samples)
    riff_sz = 36 + data_sz
    return (
        b"RIFF"
        + struct.pack("<I", riff_sz)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16)
        + b"data"
        + struct.pack("<I", data_sz)
        + samples
    )


class MigrationAndPersistenceTests(unittest.TestCase):
    def test_partial_editor_backup_creates_complete_verified_copy_before_deleting_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            editor_dir = data / "editor"
            editor_dir.mkdir(parents=True)
            (editor_dir / "timeline.json").write_text('{"clips":[1]}', encoding="utf-8")
            (editor_dir / "notes.txt").write_text("giữ nguyên", encoding="utf-8")

            # Pre-existing incomplete backup missing notes.txt
            partial = data / "backups" / "pre_content_studio_v5" / "editor"
            partial.mkdir(parents=True)
            (partial / "stale.txt").write_text("old", encoding="utf-8")

            store = Store(data / "studio.sqlite3")
            store.save_setting("editor_last_project", "proj-1")
            summary = migrate_remove_legacy_features(data, store)

            self.assertFalse(editor_dir.exists())
            items = {i["type"]: i for i in summary["items"]}
            backup_path = Path(items["directory"]["backup"])
            self.assertNotEqual(backup_path, partial)
            self.assertTrue((backup_path / "timeline.json").is_file())
            self.assertTrue((backup_path / "notes.txt").is_file())
            self.assertTrue((partial / "stale.txt").is_file())
            # Deprecated setting backed up and removed from SQLite
            settings_bak = Path(items["settings"]["backup"])
            self.assertTrue(settings_bak.is_file())
            self.assertEqual(json.loads(settings_bak.read_text(encoding="utf-8"))["editor_last_project"], "proj-1")

    def test_backup_copy_failure_preserves_legacy_editor_and_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            editor_dir = data / "editor"
            editor_dir.mkdir(parents=True)
            (editor_dir / "timeline.json").write_text('{"ok":true}', encoding="utf-8")
            store = Store(data / "studio.sqlite3")
            store.save_setting("editor_last_project", "keep")
            with patch("runner.db_schema._verify_dir_copied", return_value=False):
                with self.assertRaises(OSError):
                    migrate_remove_legacy_features(data, store)
            self.assertTrue((editor_dir / "timeline.json").is_file())
            self.assertEqual(store.setting("editor_last_project"), "keep")

    def test_import_old_data_preserves_wal_frames_via_sqlite_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "old_runner" / "data"
            tgt = root / "new_data"
            src.mkdir(parents=True)
            src_db = src / "studio.sqlite3"

            conn = sqlite3.connect(src_db)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
            conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT)")
            conn.execute("INSERT INTO t(val) VALUES ('committed-before')")
            conn.commit()
            conn.execute("INSERT INTO t(val) VALUES ('committed-in-wal')")
            conn.commit()
            # Keep conn open so -wal holds uncheckpointed frame while backup reads safely
            with patch("runner.paths.old_data_candidates", return_value=[src]):
                imported = import_old_data(tgt)
            conn.close()

            self.assertEqual(imported.resolve(), src.resolve())
            with contextlib.closing(sqlite3.connect(tgt / "studio.sqlite3")) as check:
                rows = [r[0] for r in check.execute("SELECT val FROM t ORDER BY id").fetchall()]
            self.assertEqual(rows, ["committed-before", "committed-in-wal"])

    def test_store_rejects_schema_v7_before_ddl_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "future.sqlite3"
            with contextlib.closing(sqlite3.connect(db_path)) as db:
                db.execute("CREATE TABLE schema_versions(component TEXT PRIMARY KEY, version INTEGER NOT NULL, updated REAL NOT NULL, note TEXT NOT NULL DEFAULT '')")
                db.execute("INSERT INTO schema_versions(component, version, updated, note) VALUES('studio', 7, 1.0, 'future')")
                db.execute("CREATE TABLE sentinel(x INTEGER)")
                db.commit()
            with self.assertRaises(RuntimeError):
                Store(db_path)
            with contextlib.closing(sqlite3.connect(db_path)) as db:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertEqual(tables, {"schema_versions", "sentinel"})

    def test_load_dotenv_sets_missing_vars_without_overwriting_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "# comment\n"
                "HANA_TEST_KEY_A=from_dotenv\n"
                'HANA_TEST_KEY_B="quoted value"\n'
                "export HANA_TEST_KEY_C=with_export\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"HANA_TEST_KEY_A": "existing_env"}, clear=False):
                os.environ.pop("HANA_TEST_KEY_B", None)
                os.environ.pop("HANA_TEST_KEY_C", None)
                loaded = load_dotenv(env_path)
                self.assertEqual(loaded, env_path)
                self.assertEqual(os.environ["HANA_TEST_KEY_A"], "existing_env")
                self.assertEqual(os.environ["HANA_TEST_KEY_B"], "quoted value")
                self.assertEqual(os.environ["HANA_TEST_KEY_C"], "with_export")
                os.environ.pop("HANA_TEST_KEY_B", None)
                os.environ.pop("HANA_TEST_KEY_C", None)


class BridgeBatchAndGeminiTests(unittest.TestCase):
    def test_claude_bridge_does_not_double_strip_version_suffixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v1 = root / "Bão.v1.mp4"
            v2 = root / "Bão.v2.mp4"
            v3 = root / "other.mp4"
            v1.write_bytes(b"v1")
            v2.write_bytes(b"v2")
            v3.write_bytes(b"v3")

            ws = root / "ws"
            ws.mkdir(parents=True)

            planned = plan_input_names([v1, v2])
            self.assertEqual(planned, ["bao.v1", "bao.v2"])
            keep = set(planned)
            r1 = bridge_send(ws, v1, [1.0], keep=keep, name=planned[0])
            r2 = bridge_send(ws, v2, [1.0], keep=keep, name=planned[1])
            self.assertNotEqual(r1["video"], r2["video"])
            self.assertEqual(Path(r1["video"]).read_bytes(), b"v1")
            self.assertEqual(Path(r2["video"]).read_bytes(), b"v2")
            self.assertEqual(short_name(short_name("Bão.v1.mp4"), strip_ext=False), "bao.v1")
            # Explicit conflicting base name inside same keep batch gets unique -2 suffix instead of overwriting
            r3 = bridge_send(ws, v3, [1.0], keep=keep, name="bao.v1")
            self.assertEqual(r3["name"], "bao.v1-2")
            self.assertEqual(Path(r1["video"]).read_bytes(), b"v1")
            self.assertEqual(Path(r3["video"]).read_bytes(), b"v3")

    def test_veo_batch_concurrent_same_batch_dedup_and_download_failed_non_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / "studio.sqlite3")
            engine = SimpleNamespace(closing=False, flow_status="", queue_flow=lambda *a, **k: None)
            vb = VeoBatch(store, engine, None, root)

            results = []
            barrier = threading.Barrier(2)

            def worker():
                barrier.wait()
                results.append(vb.enqueue(None, "Veo 3.1 - Fast", "16:9", "api", prompts=["A", "B"], batch="same-batch"))

            t1 = threading.Thread(target=worker)
            t2 = threading.Thread(target=worker)
            t1.start()
            t2.start()
            t1.join()
            t2.join()

            total_jobs = len(vb.status()["jobs"])
            self.assertEqual(total_jobs, 2)

            # Verify run_api marks missing-video download failure as download_failed & finishes second job
            vb.license = SimpleNamespace(check=lambda *_a: True, reserve_jobs=lambda n: "res", refund_jobs=lambda *_a: None)
            vb.key_vault = SimpleNamespace(credential=lambda k: ("AIza_fake_key_1234567890", None))
            calls = []

            def fake_start(key, model, aspect, prompt):
                return f"models/veo/operations/{prompt}"

            def fake_poll(key, op):
                return {"done": True, "response": {"generateVideoResponse": {"generatedSamples": []}}}

            def fake_download(key, res, path):
                calls.append(Path(path).name)
                if "A" in Path(path).name or len(calls) == 1:
                    raise ValueError("Missing video output")
                Path(path).write_bytes(_fake_mp4_bytes())

            with patch("runner.veo_api.start", side_effect=fake_start), \
                 patch("runner.veo_api.poll", side_effect=fake_poll), \
                 patch("runner.veo_api.download", side_effect=fake_download), \
                 patch("runner.veo_batch.time.sleep", return_value=None):
                vb.run_api()

            jobs = {j["prompt"]: j for j in vb.status()["jobs"]}
            self.assertEqual(jobs["A"]["status"], "download_failed")
            self.assertTrue(jobs["A"]["operation"])
            self.assertEqual(jobs["B"]["status"], "done")

    def test_gemini_504_no_retry_and_media_resolution_stripped_at_most_once(self):
        import io
        import urllib.error
        from runner import gemini_api

        calls = []

        def fake_urlopen(req, timeout=60, handlers=(), **kw):
            body = req.data.decode("utf-8") if isinstance(req.data, (bytes, bytearray)) else ""
            calls.append((req.full_url, body))
            raise urllib.error.HTTPError(
                req.full_url, 504, "Gateway Timeout", {}, io.BytesIO(b'{"error":{"message":"timeout"}}')
            )

        with patch.object(gemini_api, "opener", return_value=fake_urlopen), \
             patch.object(gemini_api, "RETRY_WAIT", (0, 0, 0)), \
             patch.object(gemini_api, "OVERLOAD_WAIT", (0, 0)):
            sess = GeminiAPISession("AIza_fake_1234567890", "gemini-2.5-pro")
            with self.assertRaises(GeminiAPIError):
                sess.generate([{"role": "user", "parts": [{"text": "hi"}]}], lambda _t: None, threading.Event(), 60)
        self.assertEqual(len(calls), 1)

        # mediaResolution 400 loop breaks after stripping once
        calls.clear()

        def fake_media_res_400(req, timeout=60, handlers=(), **kw):
            body = req.data.decode("utf-8") if isinstance(req.data, (bytes, bytearray)) else ""
            calls.append(body)
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                {},
                io.BytesIO(b'{"error":{"message":"Unknown field mediaResolution in Part"}}'),
            )

        with patch.object(gemini_api, "opener", return_value=fake_media_res_400), \
             patch.object(gemini_api, "RETRY_WAIT", (0, 0, 0)), \
             patch.object(gemini_api, "OVERLOAD_WAIT", (0, 0)):
            sess2 = GeminiAPISession("AIza_fake_1234567890", "gemini-2.5-pro")
            with self.assertRaises(GeminiAPIError):
                sess2.generate(
                    [{"role": "user", "parts": [{"text": "hi", "mediaResolution": {"level": "low"}}]}],
                    lambda _t: None,
                    threading.Event(),
                    60,
                )
        self.assertEqual(len(calls), 2)
        self.assertIn("mediaResolution", calls[0])
        self.assertNotIn("mediaResolution", calls[1])

    def test_skills_review_to_queue_resumes_same_batch_without_duplication(self):
        from PySide6.QtWidgets import QApplication
        from hanaqt.pages.script.review import ReviewPanel
        from hanaqt.services.studio_transfer import MemoryResume

        QApplication.instance() or QApplication([])
        job_posts = []
        prompts = [f"Scene {i}" for i in range(201)]
        fail_chunk2 = {"active": True}

        class DummyAPI:
            def post(self, path, payload):
                if path == "/api/claude/read":
                    return {
                        "name": "sample",
                        "aspect": "16:9",
                        "signature": "sig1",
                        "folder_key": "fk1",
                        "prompts": prompts,
                        "images": [[] for _ in prompts],
                    }
                if path == "/api/jobs":
                    job_posts.append(payload)
                    if payload.get("append") == 200 and fail_chunk2["active"]:
                        fail_chunk2["active"] = False
                        raise RuntimeError("transient network drop")
                return {"ok": True}

        def sync_run(fn, _msg_fn, done_fn=None):
            try:
                res = fn()
            except RuntimeError:
                return
            if done_fn:
                done_fn(res)

        dummy_self = SimpleNamespace(
            api=DummyAPI(),
            window=SimpleNamespace(
                state={"accounts": []},
                pages={
                    "studio": SimpleNamespace(
                        video_options=lambda: {"aspect": "16:9", "duration": 8},
                        cost=SimpleNamespace(value=lambda: 1),
                    )
                },
            ),
            c=lambda _act, _body: {"ok": True},
            run=sync_run,
            render=lambda *a, **k: None,
            toast=lambda *a, **k: None,
            _resume=MemoryResume(),
            sent_to_studio=SimpleNamespace(emit=lambda *_a: None),
        )

        ReviewPanel._review_to_queue(dummy_self, "/tmp/sample.txt")
        self.assertEqual(len(job_posts), 2)
        first_batch = job_posts[0]["batch"]
        self.assertEqual(len(job_posts[0]["prompts"]), 200)
        self.assertEqual(len(job_posts[1]["prompts"]), 1)

        # Retry after partial failure: must reuse same batch and ONLY resend chunk 2 (index 200)
        ReviewPanel._review_to_queue(dummy_self, "/tmp/sample.txt")
        self.assertEqual(len(job_posts), 3)
        self.assertEqual(job_posts[2]["batch"], first_batch)
        self.assertEqual(job_posts[2]["append"], 200)
        self.assertEqual(len(job_posts[2]["prompts"]), 1)


class DownloadAndAutomationTests(unittest.TestCase):
    def test_smart_download_multi_card_ignores_untargeted_intercepted_urls_even_after_baseline(self):
        adapter = MuseMediaAdapter()
        ctx = {
            "video_src": "https://cdn.muse.ai/cards/target-card.mp4",
            "dom_urls": ["https://cdn.muse.ai/cards/target-card.mp4"],
            "fiber_urls": [],
            "intercepted_urls": ["https://cdn.muse.ai/cards/other-card.mp4"],
            "total_cards": 3,
            "post_baseline": True,
            "expected_stem": "target-card",
        }
        cands = adapter.collect_candidates(ctx)
        urls = [c.url for c in cands]
        self.assertEqual(urls[0], "https://cdn.muse.ai/cards/target-card.mp4")
        self.assertNotIn("https://cdn.muse.ai/cards/other-card.mp4", urls)

    def test_veo_api_download_to_part_destination_does_not_unlink_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / ".api_job1.mp4.part"
            with patch("runner.veo_api.request", return_value=_fake_mp4_bytes()):
                veo_api_download(
                    "fake_key",
                    {"response": {"generateVideoResponse": {"generatedSamples": [{"video": {"uri": "https://generativelanguage.googleapis.com/v1beta/files/x"}}]}}},
                    dest,
                )
            self.assertTrue(dest.is_file())
            self.assertGreater(dest.stat().st_size, 1000)

    def test_orchestrator_records_download_on_api_failure_and_supports_retry(self):
        from runner import video_tools as video
        from runner.automation.orchestrator import BatchGenerationOrchestrator

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / "studio.sqlite3")
            orch = BatchGenerationOrchestrator(store, root)
            enq = orch.enqueue_job(prompt="Tiger walking", kind="video", provider="google_veo_api", engine="official_api")
            jid = enq["job_id"]

            fake_provider = orch.providers.get("google_veo_api")
            fake_op = {"done": True, "response": {"generateVideoResponse": {"generatedSamples": [{"video": {"uri": "https://generativelanguage.googleapis.com/v1beta/files/v1"}}]}}}

            dl_attempt = {"n": 0}

            def mock_dl_outputs(payload, out_path):
                dl_attempt["n"] += 1
                if dl_attempt["n"] == 1:
                    return {"ok": False, "error": "temporary connection reset"}
                video.run([video.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.2",
                           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", str(out_path)], 30)
                return {"ok": True, "path": str(out_path)}

            with patch.object(orch.api_engine, "health_check", return_value={"ok": True, "configured": True}), \
                 patch.object(fake_provider, "check_authentication", return_value={"ok": True}), \
                 patch.object(fake_provider, "start_generation", return_value={"ok": True, "operation_name": "models/veo/operations/op1"}), \
                 patch.object(fake_provider, "get_generation_status", return_value={"ok": True, "status": "output_ready", "operation_result": fake_op}), \
                 patch.object(fake_provider, "download_outputs", side_effect=mock_dl_outputs):
                res1 = orch.execute_job(jid, poll_interval_s=0.01)
                self.assertFalse(res1["ok"])
                self.assertEqual(orch.get_job(jid)["state"], "DOWNLOAD_FAILED")

                with store.connect() as db:
                    dl_rows = db.execute("SELECT * FROM automation_downloads WHERE job_id=?", (jid,)).fetchall()
                self.assertEqual(len(dl_rows), 1)

                res2 = orch.retry_job_download(jid)
                self.assertTrue(res2["ok"])
                self.assertEqual(orch.get_job(jid)["state"], "COMPLETED")


class SkillV3WorkflowAndVoiceTests(unittest.TestCase):
    def test_sync_v3_honors_disabled_and_overrides_and_upgrade_aborts_on_snapshot_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            wf_dir = home / "workflows"
            wf_dir.mkdir()
            workflows = Workflows(lambda: wf_dir)
            slug = "universal"
            sk_dir = wf_dir / slug / "skills" / "universal-prompt-generator"
            sk_dir.mkdir(parents=True)
            (sk_dir / "SKILL.md").write_text("---\nname: universal-prompt-generator\n---\nOld\n", encoding="utf-8")
            (sk_dir / "skill.json").write_text(json.dumps({"name": "universal-prompt-generator", "version": "1.0.0"}), encoding="utf-8")

            with patch("runner.skillcenter.v3.workflow_bridge.Registry.snapshot", side_effect=OSError("disk full")):
                upgraded = upgrade_workflow_skills(workflows, slug)
            self.assertEqual(upgraded, 0)
            self.assertEqual(json.loads((sk_dir / "skill.json").read_text(encoding="utf-8"))["version"], "1.0.0")

            # Disabled V3 skill is excluded and cleaned from sync targets
            reg3 = SkillRegistryV3(lambda: home)
            target_id = "script-writing-v3"
            reg3.set_enabled(target_id, False)
            claude_sync = home / "claude_skills"
            summary = sync_v3_skills_to_targets(home, [("claude", claude_sync)])
            self.assertGreater(summary["skills"], 0)
            self.assertFalse((home / "skillcenter" / "v3" / "live" / target_id).exists())
            self.assertFalse((claude_sync / target_id).exists())

    def test_github_proposal_rejects_stale_approve_and_import_overwrite_aborts_on_snapshot_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            reg3 = SkillRegistryV3(lambda: home)
            updater = GitHubSkillUpdater(reg3, lambda: home)
            p1 = updater.propose_upgrade(
                "model-veo",
                "raphaelbgr/ai-video-prompting",
                ["Always verify physical camera movement terms."],
                note="P1",
            )
            p2 = updater.propose_upgrade(
                "model-veo",
                "raphaelbgr/ai-video-prompting",
                ["Always enforce lighting continuity notes."],
                note="P2",
            )
            updater.approve_proposal(p1["id"])
            with self.assertRaises(SkillV3Error):
                updater.approve_proposal(p2["id"])

            # import_skills with overwrite=True must keep live skill intact if snapshot fails
            wf_dir = home / "workflows"
            wf_dir.mkdir(exist_ok=True)
            wfs = Workflows(lambda: wf_dir)
            slug = "custom-wf"
            existing = wf_dir / slug / "skills" / "demo-skill"
            existing.mkdir(parents=True)
            (existing / "SKILL.md").write_text("---\nname: demo-skill\ndescription: original\n---\nOriginal body\n", encoding="utf-8")
            (existing / "skill.json").write_text(json.dumps({"name": "demo-skill", "version": "1.2.0"}), encoding="utf-8")

            src_import = home / "incoming" / "demo-skill"
            src_import.mkdir(parents=True)
            (src_import / "SKILL.md").write_text("---\nname: demo-skill\ndescription: updated\n---\nNew body\n", encoding="utf-8")
            with patch("runner.skillcenter.registry.Registry.snapshot", side_effect=OSError("snapshot failed")):
                with self.assertRaises(WorkflowError):
                    wfs.import_skills(slug, str(src_import), overwrite=True)
            self.assertIn("Original body", (existing / "SKILL.md").read_text(encoding="utf-8"))

    def test_voice_concurrency_corrupt_validation_retry_and_all_error_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            studio = VoiceStudio(data, autostart=False)
            pdir = studio.profiles_dir / "abcdef012345"
            pdir.mkdir(parents=True)
            (pdir / "ref.wav").write_bytes(_fake_wav_bytes())
            (pdir / "profile.json").write_text(
                json.dumps({"id": "abcdef012345", "name": "Giong Test", "ref_text": "Xin chao", "created": 1.0}),
                encoding="utf-8",
            )

            # Corrupt zero-filled file >= 256 bytes rejected
            bad_wav = data / "bad.wav"
            bad_wav.write_bytes(b"\x00" * 512)
            self.assertFalse(_valid_audio_file(bad_wav))
            bad_mp3 = data / "bad.mp3"
            bad_mp3.write_bytes(b"ID3" + b"\x00" * 500)
            self.assertFalse(_valid_audio_file(bad_mp3))
            good_wav = data / "good.wav"
            good_wav.write_bytes(_fake_wav_bytes())
            self.assertTrue(_valid_audio_file(good_wav))

            # Concurrent create_batch appends serialize without duplicate indices & keep error lines in manifest
            init_proj = studio.create_batch("abcdef012345", "Mo dau hop le", "Du An")
            gid = init_proj["group"]
            b = threading.Barrier(2)

            def append_one(label):
                b.wait()
                studio.create_batch("abcdef012345", f"{label} A\n[ngắt 1s]\n{label} B", group=gid)

            t1 = threading.Thread(target=append_one, args=("X",))
            t2 = threading.Thread(target=append_one, args=("Y",))
            t1.start()
            t2.start()
            t1.join()
            t2.join()

            group_jobs = sorted((j for j in studio.jobs() if j.get("group") == gid), key=lambda j: j["index"])
            self.assertEqual([j["index"] for j in group_jobs], list(range(1, 8)))
            self.assertEqual(sum(1 for j in group_jobs if j["status"] == "error"), 2)

            # All-error group still exports voice_manifest.json with error report
            all_err = studio.create_batch("abcdef012345", "[ngắt 1s]\n[ngắt 2s]", "Toan Loi")
            out_dir = studio.save_group(all_err["group"], data / "err_exports")
            err_mf = json.loads((out_dir / "voice_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(err_mf), 2)
            self.assertTrue(all(e["status"] == "error" and e.get("error") for e in err_mf))

            # BrokenPipeError in WorkerSlot.request & TimeoutExpired in merge convert to VoiceError so process retries
            studio.retry_delays = (0,)
            j = studio.create_batch("abcdef012345", "Thu lai khi FFmpeg timeout", "Retry")["jobs"][0]
            studio.update_job(j["id"], status="waiting")

            def mock_synth(ref_audio, ref_text, text, out, speed=1.0, timeout=900, nfe=None, seed=None):
                Path(out).write_bytes(_fake_wav_bytes())

            with patch.object(studio, "synth", side_effect=mock_synth), \
                 patch.object(studio, "merge", side_effect=[VoiceError("FFmpeg timeout"), ("001_thu.mp3", 1.2)]):
                studio.process(j["id"])
            self.assertEqual(studio.load_job(j["id"])["status"], "done")

            # Also verify merge itself catches subprocess.TimeoutExpired directly and raises VoiceError
            j_raw = studio.create_job("abcdef012345", "Kiem tra merge timeout", "MergeErr", "wav")
            (studio.jobs_dir / j_raw["id"] / "chunk_0000.wav").write_bytes(_fake_wav_bytes())
            with patch("runner.voice.video.run", side_effect=subprocess.TimeoutExpired(["ffmpeg"], 60)):
                with self.assertRaises(VoiceError):
                    studio.merge(j_raw["id"])

            # Verify BrokenPipeError in WorkerSlot.request raises VoiceError & calls stop()
            slot = studio.slots[0]
            fake_proc = SimpleNamespace(
                poll=lambda: None,
                stdin=SimpleNamespace(closed=False, write=lambda s: (_ for _ in ()).throw(BrokenPipeError("pipe closed")), flush=lambda: None, close=lambda: None),
                stdout=SimpleNamespace(closed=True, close=lambda: None),
                wait=lambda t=None: 0,
                kill=lambda: None,
            )
            slot.proc = fake_proc
            with patch.object(slot, "start", return_value=None):
                with self.assertRaises(VoiceError):
                    slot.request({"op": "ping"}, 5, "slow")
            self.assertIsNone(slot.proc)

    def test_500_line_batch_exports_500_mp3_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            studio = VoiceStudio(data, autostart=False)
            pdir = studio.profiles_dir / "abcdef012345"
            pdir.mkdir(parents=True)
            (pdir / "ref.wav").write_bytes(_fake_wav_bytes())
            (pdir / "profile.json").write_text(
                json.dumps({"id": "abcdef012345", "name": "500 Profile", "ref_text": "Ok", "created": 1.0}),
                encoding="utf-8",
            )
            text = "\n".join(f"Cau doc so {i:03d}." for i in range(1, 501))
            batch = studio.create_batch("abcdef012345", text, "Du An 500")
            self.assertEqual(len(batch["jobs"]), 500)
            valid_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x11" * 300
            for j in batch["jobs"]:
                out_file = studio.jobs_dir / j["id"] / f"001_{j['id']}.mp3"
                out_file.write_bytes(valid_mp3)
                studio.update_job(j["id"], status="done", output=out_file.name, seconds=0.5)
            out_dir = studio.save_group(batch["group"], data / "exports_500")
            mf = json.loads((out_dir / "voice_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(mf), 500)
            mp3s = list(out_dir.glob("*.mp3"))
            self.assertEqual(len(mp3s), 500)

    def test_app_image_studio_http_jobs_running_and_iss_scope(self):
        import urllib.request
        import app as app_mod
        from runner.engine import Engine

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(app_mod, "DATA", root):
                store = Store(root / "studio.sqlite3")
                eng = Engine(store, root)
                srv = app_mod.AppServer(0, store, eng)
                srv.license.check = lambda *_a, **_kw: True
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    headers = {
                        "Origin": srv.origin,
                        "X-Runner-Key": srv.secret,
                        "Content-Type": "application/json",
                    }
                    # /api/image-studio/generate must enqueue an automation image job (not 404)
                    req_gen = urllib.request.Request(
                        f"{srv.origin}/api/image-studio/generate",
                        data=json.dumps({"prompt": "Neon cityscape", "aspect_ratio": "9:16", "provider": "google_flow"}).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req_gen, timeout=10) as resp:
                        gen_res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(gen_res["ok"])
                    self.assertEqual(gen_res["provider"], "google_flow")
                    self.assertEqual(srv.automation.get_job(gen_res["job_id"])["kind"], "image")

                    # /api/image-studio/send-to-video with engine='veo' routes to VeoBatch with aspect='9:16'
                    req_veo = urllib.request.Request(
                        f"{srv.origin}/api/image-studio/send-to-video",
                        data=json.dumps({"prompt": "Veo vertical shot", "aspect_ratio": "9:16", "engine": "veo"}).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req_veo, timeout=10) as resp:
                        veo_res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(veo_res["engine"], "veo")
                    self.assertEqual(veo_res["aspect_ratio"], "9:16")
                    self.assertEqual(srv.veo.status()["jobs"][0]["aspect"], "9:16")
                    self.assertEqual(len(store.snapshot()["jobs"]), 0)

                    # /api/image-studio/send-to-video with engine='muse' preserves aspect in job
                    req_muse = urllib.request.Request(
                        f"{srv.origin}/api/image-studio/send-to-video",
                        data=json.dumps({"prompt": "Muse portrait", "aspect_ratio": "9:16", "engine": "muse"}).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req_muse, timeout=10) as resp:
                        muse_res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(muse_res["engine"], "muse")
                    self.assertEqual(store.snapshot()["jobs"][0]["aspect"], "9:16")

                    # jobs_running() includes Voice active/current
                    self.assertFalse(srv.jobs_running())
                    srv.voice.current = "voice_job_1"
                    self.assertTrue(srv.jobs_running())
                    srv.voice.current = None
                finally:
                    srv.automation.shutdown()
                    srv.voice.stop()
                    eng.shutdown()
                    srv.shutdown()
                    srv.server_close()

        iss_src = (Path(__file__).resolve().parents[1] / "packaging" / "HanaMedia.iss").read_text(encoding="utf-8")
        self.assertNotIn("/IM HanaMedia.exe", iss_src)
        self.assertIn("ExecutablePath", iss_src)
        self.assertIn("/PID $_.ProcessId", iss_src)


if __name__ == "__main__":
    unittest.main()
