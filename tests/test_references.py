"""Reference Studio: Master một lần cho mỗi nhân vật, ảnh mở đầu riêng cho từng cảnh, Auto Mapper và chặn chạy.

Mọi kiểm thử dùng ảnh PNG tạo tại chỗ và trình duyệt giả: KHÔNG gọi Muse thật, không tốn lượt tạo ảnh / video.
"""
import http.client
import json
import shutil
import struct
import tempfile
import threading
import unittest
from unittest import mock
import zlib
from pathlib import Path
from unittest.mock import patch

from runner.characters import NeedsConfirm
from runner.engine import Engine
from runner.muse import MuseFailure
from runner.store import Store

COUNTER = [0]


def png(width=256, height=256):
    COUNTER[0] += 1
    seed = COUNTER[0]
    raw = b"".join(b"\x00" + bytes(((x * 7 + y + seed) % 256) for x in range(width)) * 3 for y in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# Kịch bản 12 cảnh / 3 nhân vật: cảnh 1, 6, 12 không có nhân vật; cảnh 2 và 9 có hai nhân vật.
CAST = {2: ["A", "B"], 3: ["A"], 4: ["B"], 5: ["C"], 7: ["A"], 8: ["C"], 9: ["A", "B"], 10: ["B"], 11: ["C"]}


def script(order=None, changed=None):
    scenes = [{"scene_code": f"SCENE_{n:03d}", "prompt": f"SCENE {n:03d} | Duration 8 seconds | shot {n}",
               "characters": CAST.get(n, []), "scene_ref": {"prompt": f"opening frame {n}"}} for n in range(1, 13)]
    if changed:
        for n, prompt in changed.items():
            scenes[n - 1]["scene_ref"] = {"prompt": prompt}
    if order:
        scenes = [scenes[n - 1] for n in order]
    return {"characters": [{"code": "A", "name": "Báo mẹ", "description": "adult female leopard"},
                           {"code": "B", "name": "Báo con", "description": "leopard cub"},
                           {"code": "C", "name": "Linh dương", "description": "gazelle"}],
            "scenes": scenes}


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.store = Store(self.root / "queue.db")
        self.refs = self.store.references
        with self.store.connect() as db:
            for n in range(3):
                db.execute("INSERT INTO accounts(id,email,mailbox,budget,state) VALUES(?,?,?,?, 'ready')",
                           (f"{n:032x}", f"acc{n}@example.com", "m", 1000))
        self.made = self.refs.sync_workflow("Phim thử", script(), "dtest0000000000000000")
        self.project = self.made["project_id"]
        with self.store.connect() as db:  # các test cũ kiểm tra chế độ đầy đủ (có ảnh từng cảnh)
            db.execute("UPDATE projects SET refs_mode='full'")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def enqueue(self, batch="b" * 20, images=None):
        prompts = [f"prompt {n}" for n in range(1, 13)]
        self.store.enqueue(prompts, 1, batch, images=images, scene_ids=self.made["scene_ids"])
        with self.store.connect() as db:
            return {r["scene_id"]: r["id"] for r in db.execute("SELECT id,scene_id FROM jobs WHERE batch=?", (batch,))}

    def drain(self, approve=True):
        """Chạy mọi tác vụ đang chờ bằng 'Muse giả' (ảnh PNG thật), duyệt ứng viên nếu approve. Trả về danh sách tác vụ."""
        done = []
        while True:
            self.refs._planned = 0
            claimed = self.store.claim_reference(5)
            if not claimed:
                break
            task, account = claimed
            self.refs.submitting(task["id"])
            self.refs.complete(task["id"], png())
            self.refs.release_account(account["id"])
            done.append(task)
        if approve:
            self.approve_all()
        return done

    def approve_all(self):
        view = self.refs.overview(self.project)
        for char in view["characters"]:
            if not char["master_token"] and char["assets"]:
                self.store.characters.approve_asset(char["assets"][-1]["id"])
        for scene in view["scenes"]:
            candidates = [r for r in scene["refs"] if r["status"] == "candidate"]
            if scene["ref_state"] != "approved" and candidates:
                try:
                    self.refs.approve_scene_ref(candidates[-1]["id"])
                except ValueError:
                    pass

    def job(self, job_id):
        with self.store.connect() as db:
            return dict(db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())


class PlanAndGenerateTests(Base):
    def test_one_master_per_character_and_one_scene_image_per_scene_with_correct_inputs(self):
        self.refs.start(self.project)
        first = self.drain(approve=False)
        kinds = [t["kind"] for t in first]
        # Lượt đầu: đúng 3 Master + 3 ảnh cảnh KHÔNG có nhân vật; cảnh có nhân vật chờ Master đã duyệt.
        self.assertEqual(kinds.count("character"), 3)
        self.assertEqual(kinds.count("scene"), 3)
        self.assertTrue(all(t["input_files"] == [] for t in first))
        self.approve_all()
        second = self.drain(approve=False)
        self.assertEqual([t["kind"] for t in second], ["scene"] * 9)
        view = self.refs.overview(self.project)
        masters = {c["code"]: c["master_token"] for c in view["characters"]}
        by_scene = {s["id"]: s for s in view["scenes"]}
        for task in second:
            scene = by_scene[task["target_id"]]
            wanted = [masters[code] for code in CAST[int(scene["code"][-3:])]]
            with self.store.connect() as db:
                inputs = db.execute("SELECT inputs FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()[0]
            self.assertEqual(json.loads(inputs), wanted)
            self.assertEqual([Path(f).stem for f in task["input_files"]], wanted)
        self.approve_all()
        # Không tạo thêm: đủ 3 Master + 12 ảnh cảnh; lập kế hoạch lại không sinh tác vụ mới.
        self.assertEqual(self.refs.plan(self.project), {"characters": 0, "scenes": 0, "waiting_masters": 0})
        view = self.refs.overview(self.project)
        self.assertEqual((view["kpi"]["masters_ready"], view["kpi"]["scene_refs_ready"]), (3, 12))
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reference_tasks").fetchone()[0], 15)

    def test_invalid_or_tiny_download_is_rejected_and_task_not_marked_done(self):
        self.refs.start(self.project)
        task, account = self.store.claim_reference(1)
        self.refs.submitting(task["id"])
        for bad in (b"", b"<svg></svg>", b"\x89PNG\r\n\x1a\nbroken", png(40, 40)):
            with self.assertRaises(ValueError):
                self.refs.complete(task["id"], bad)
        with self.store.connect() as db:
            row = db.execute("SELECT status,result_token FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()
        self.assertEqual((row["status"], row["result_token"]), ("running", None))

    def test_restart_recovers_unsent_and_never_resends_submitted(self):
        self.refs.start(self.project)
        unsent, _ = self.store.claim_reference(5)
        sent, _ = self.store.claim_reference(5)
        self.refs.submitting(sent["id"])
        Store(self.root / "queue.db").recover()
        with self.store.connect() as db:
            states = {r["id"]: r["status"] for r in db.execute("SELECT id,status FROM reference_tasks")}
        self.assertEqual((states[unsent["id"]], states[sent["id"]]), ("waiting", "uncertain"))
        with self.assertRaises(NeedsConfirm):
            self.refs.retry(sent["id"])
        self.refs.retry(sent["id"], confirmed=True)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT status,submitted FROM reference_tasks WHERE id=?", (sent["id"],)).fetchone()[:],
                             ("waiting", 0))
            # Lập kế hoạch nhiều lần không tạo tác vụ trùng cho cùng nhân vật / cảnh.
            before = db.execute("SELECT count(*) FROM reference_tasks").fetchone()[0]
        for _ in range(3):
            self.refs.plan(self.project)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reference_tasks").fetchone()[0], before)

    def test_failure_before_submit_requeues_and_after_submit_is_uncertain(self):
        self.refs.start(self.project)
        task, account = self.store.claim_reference(1)
        self.refs.fail(task["id"], "Chrome lỗi trước khi gửi", unsent=True)
        self.refs.release_account(account["id"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()[0], "waiting")
        task, account = self.store.claim_reference(1)
        self.refs.submitting(task["id"])
        self.refs.fail(task["id"], "Muse chưa trả ảnh", uncertain=True)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()[0], "uncertain")
        # Tác vụ chưa rõ không bị nhận lại tự động.
        self.refs.release_account(account["id"])
        while True:
            claimed = self.store.claim_reference(5)
            if not claimed:
                break
            self.assertNotEqual(claimed[0]["id"], task["id"])
            self.refs.fail(claimed[0]["id"], "x", unsent=True)
            self.refs.set_state(self.project, "paused")


class StopAllTests(Base):
    def test_stop_blocks_every_project_and_resume_continues(self):
        self.refs.start(self.project)
        self.refs.stop_all()
        self.assertTrue(self.refs.stopped())
        self.refs._planned = self.refs._queued = 0
        self.assertIsNone(self.store.claim_reference(5))
        self.assertFalse(self.refs.has_waiting())
        self.refs.resume_all()
        self.assertIsNotNone(self.store.claim_reference(5))

    def test_reopening_app_does_not_continue_by_itself(self):
        self.assertFalse(self.refs.stop_after_launch())  # chưa có dự án chạy: không bật dừng
        self.refs.start(self.project)
        self.assertTrue(self.refs.stop_after_launch())
        self.assertTrue(self.refs.stopped())
        self.assertIsNone(self.store.claim_reference(5))
        with self.store.connect() as db:  # trạng thái dự án giữ nguyên: Tiếp tục là chạy đúng chỗ cũ
            self.assertEqual(db.execute("SELECT state FROM reference_runs WHERE project_id=?", (self.project,)).fetchone()[0],
                             "running")


class MultiProjectQueueTests(Base):
    def setUp(self):
        super().setUp()
        self.second = self.refs.sync_workflow("Phim hai", script(), "dtest1111111111111111")["project_id"]

    def states(self):
        with self.store.connect() as db:
            return {r["project_id"]: (r["state"], r["queue_active"]) for r in db.execute("SELECT * FROM reference_runs")}

    def tick(self):
        self.refs._queued = 0  # bỏ giới hạn 5 giây giữa các lần chuyển lượt

    def test_projects_run_one_after_another_in_chosen_order(self):
        queue = self.refs.start_queue([self.second, self.project], {"aspect": "9:16"})
        self.assertEqual([q["project_id"] for q in queue], [self.second, self.project])
        self.assertEqual([q["status"] for q in queue], ["running", "queued"])
        self.assertEqual(queue[1]["text"], "Chờ lượt #1")
        # Chỉ tác vụ của dự án đầu được nhận; dự án sau chưa có tác vụ nào.
        while True:
            self.tick()
            claimed = self.store.claim_reference(5)
            if not claimed or claimed[0]["project_id"] != self.second:
                break
            task, account = claimed
            self.assertEqual(task["project_id"], self.second)
            self.refs.submitting(task["id"])
            self.refs.complete(task["id"], png())
            self.refs.release_account(account["id"])
            # Master đã duyệt → thêm ảnh cảnh của dự án đầu; vẫn chưa sang dự án sau
            view = self.refs.overview(self.second)
            for char in view["characters"]:
                if not char["master_token"] and char["assets"]:
                    self.store.characters.approve_asset(char["assets"][-1]["id"])
        # Dự án đầu hết ảnh cần tạo → tự sang dự án kế
        self.assertEqual(claimed[0]["project_id"], self.project)
        states = self.states()
        self.assertEqual(states[self.project], ("running", 1))
        self.assertEqual(states[self.second][1], 0)
        queue = self.refs.queue()
        self.assertEqual(queue[0]["status"], "done")  # chỉ cần ảnh nhân vật và cả 3 Master đã duyệt: không còn gì chờ
        self.assertEqual(queue[1]["status"], "running")

    def test_paused_head_holds_the_queue_and_cancel_drops_waiting_projects(self):
        self.refs.start_queue([self.project, self.second])
        self.refs.set_state(self.project, "paused")
        self.tick()
        self.assertIsNone(self.store.claim_reference(5))
        self.assertEqual(self.states()[self.second], ("queued", 0))
        self.assertEqual([q["status"] for q in self.refs.queue()], ["paused", "queued"])
        self.assertEqual(self.refs.cancel_queue(), 1)
        self.assertEqual(self.states()[self.second], ("paused", 0))
        self.assertEqual([q["project_id"] for q in self.refs.queue()], [self.project])

    def test_bad_input_is_refused(self):
        for bad in ([], None, ["x" * 32], [self.project, "f" * 32]):
            with self.assertRaises(ValueError):
                self.refs.start_queue(bad)
        self.assertEqual(self.refs.queue(), [])


class FakeQCApi:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def complete(self, provider, prompt, files=(), model=""):
        self.calls.append((provider, prompt, [Path(f).read_bytes()[:3] for f in files]))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"answer": answer, "model": "fake-vision"}


PASS = json.dumps({"verdict": "pass", "score": 92, "panels_found": 4, "issues": [], "summary": "Sạch.", "fix_prompt": ""})
FAIL = json.dumps({"verdict": "warn", "score": 88, "panels_found": 4, "summary": "Con non có 5 chân.",
                   "issues": [{"severity": "critical", "category": "anatomy", "panel": 3, "description": "Con non 5 chân",
                               "fix": "đúng 4 chân"}], "fix_prompt": "each goat has exactly four legs"})


class PromptAndQCTests(Base):
    def test_master_is_multi_angle_sheet_and_scene_is_opening_frame(self):
        from runner.references import character_prompt, panel_count, scene_prompt
        with self.store.connect() as db:
            char = db.execute("SELECT * FROM characters WHERE project_id=? ORDER BY created LIMIT 1", (self.project,)).fetchone()
            scene = dict(db.execute("SELECT * FROM scenes WHERE id=?", (self.made["scene_ids"][1],)).fetchone())
        sheet = character_prompt(char)
        for words in ("Character sheet of ONE single animal", "front view", "3/4 view", "side view", "back view",
                      "close-up of the face", "same scale", "same individual", "No text or labels"):
            self.assertIn(words, sheet)
        frame = scene_prompt(scene, [{"code": "A", "name": "Báo mẹ"}])
        self.assertTrue(frame.startswith("Create the opening frame of a video clip: one single full-frame photograph"))
        self.assertIn("@Image1 is the character sheet of A (Báo mẹ)", frame)
        self.assertIn("its own place in the frame", frame)
        for word in ("grid", "panels", "SCENE", "Duration"):
            self.assertNotIn(word, frame)
        self.assertEqual(panel_count(scene), 1)

    def test_scene_frame_shows_start_of_first_beat(self):
        from runner.references import scene_prompt
        scene = {"ref_prompt": "", "duration": 8, "prompt": "SCENE 004 | Duration 8 seconds | Goat mother and kid on a slope. "
                 "1. They look ahead, startled. 2. They turn in fear. 3. They rush down the slope."}
        text = scene_prompt(scene, [])
        self.assertIn("The scene: Goat mother and kid on a slope.", text)
        self.assertIn("just before this happens: They look ahead, startled.", text)
        self.assertNotIn("rush down", text)
        self.assertNotIn("SCENE", text)

    def test_video_legend_names_each_attached_image_by_tag_and_role(self):
        from runner.references import video_legend
        self.assertEqual(video_legend([]), "")
        one = video_legend(["x"])
        self.assertIn("The clip opens on @Image1", one)
        self.assertNotIn("@Image2", one)
        many = video_legend(["s", "a", "o"], {"s": "scene", "a": "character:A", "o": "own"},
                            {"a": {"name": "Báo mẹ", "description": "adult female leopard, 60 cm at the shoulder"}})
        self.assertIn("The clip opens on @Image1", many)
        self.assertIn("the whole scene takes place in the place shown in @Image1", many)
        self.assertIn("Báo mẹ from @Image2", many)
        self.assertIn("@Image2: character sheet of Báo mẹ, adult female leopard, 60 cm at the shoulder.", many)
        self.assertIn("@Image3: extra reference", many)
        self.assertNotIn("@Image4", many)
        for word in ("Do not", "don't", "never", "No "):
            self.assertNotIn(word, many)

    def test_compose_request_appends_legend_and_keeps_marker(self):
        from runner.muse import compose_request, prompt_marker
        base = compose_request("A leopard walks on a branch. 1. It stops. 2. It looks down.")
        with_refs = compose_request("A leopard walks on a branch. 1. It stops. 2. It looks down.", refs="References: @Image1: x.")
        self.assertTrue(with_refs.endswith("References: @Image1: x."))
        self.assertEqual(prompt_marker(base), prompt_marker(with_refs))

    def test_report_is_normalised_critical_means_fail(self):
        from runner.reference_qc import parse_report
        report = parse_report("```json\n" + FAIL + "\n```", 75)
        self.assertEqual((report["verdict"], report["issues"][0]["panel"]), ("fail", 3))
        self.assertEqual(parse_report(json.dumps({"verdict": "pass", "score": 60}), 75)["verdict"], "warn")
        with self.assertRaises(ValueError):
            parse_report("không có json", 75)

    def run_qc(self, answers, auto=True):
        from runner.reference_qc import save_settings
        save_settings(self.store, {"enabled": True, "provider": "gemini"})
        self.refs.qc._api = api = FakeQCApi(answers)
        self.refs.start(self.project, {"auto_approve": auto})
        task, account = self.store.claim_reference(1)
        self.refs.submitting(task["id"])
        token = self.refs.complete(task["id"], png())
        self.refs.release_account(account["id"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()[0], "candidate")
        job = self.refs.qc.claim()
        self.assertEqual(job["image_token"], token)
        report = self.refs.qc.run_one(job)
        with self.store.connect() as db:
            status = db.execute("SELECT status FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()[0]
            qc = self.refs.qc.latest(db)[token]
        return task, report, status, qc, api

    def test_default_qc_uses_cli_and_old_api_choice_migrates(self):
        from runner.reference_qc import settings
        self.assertEqual(settings(self.store)["provider"], "cli")
        self.store.save_setting("reference_qc", {"enabled": True, "provider": "chatgpt", "min_score": 75})  # lưu từ bản cũ
        self.assertEqual(settings(self.store)["provider"], "cli")
        calls = []

        def fake_cli(engine, question, folder, images, skill):
            calls.append((engine, images, Path(folder, images[0]).read_bytes()[:3], skill))
            return {"answer": PASS, "model": "Codex CLI"}
        self.refs.qc.cli_run = fake_cli
        self.refs.start(self.project, {"auto_approve": True})
        task, account = self.store.claim_reference(1)
        self.refs.submitting(task["id"])
        token = self.refs.complete(task["id"], png())
        self.refs.release_account(account["id"])
        report = self.refs.qc.run_one(self.refs.qc.claim())
        self.assertEqual(report["verdict"], "pass")
        engine, images, head, skill = calls[0]
        self.assertEqual((engine, images[0], head), ("cli", "1.jpg", b"\xff\xd8\xff"))
        self.assertIn("name: reference-image-qc", skill)
        with self.store.connect() as db:
            self.assertEqual(self.refs.qc.latest(db)[token]["status"], "done")

    def test_cli_runner_commands_and_errors(self):
        import subprocess
        from runner import qc_cli
        folder = Path(self.tmp.name if hasattr(self, "tmp") else tempfile.mkdtemp())
        seen = {}

        def codex_ok(args, **kw):
            seen["codex"] = (args, kw["input"], kw["cwd"])
            Path(kw["cwd"], "answer.txt").write_text(PASS, encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, "", "")
        out = qc_cli.run("cli", "Q", folder, ["1.jpg", "2.jpg"], "SKILL", finder=lambda n: "/bin/codex" if n == "codex" else None,
                         runner=codex_ok, env={})
        args, prompt, cwd = seen["codex"]
        self.assertEqual(out["answer"], PASS)
        self.assertEqual(args[:2], ["/bin/codex", "exec"])
        self.assertIn("read-only", args)
        self.assertEqual(args[args.index("--image") + 1], "1.jpg,2.jpg")
        self.assertEqual(args[-1], "-")
        self.assertIn("SKILL.md", prompt)
        self.assertEqual(Path(cwd, "SKILL.md").read_text(encoding="utf-8"), "SKILL")

        def claude_ok(args, **kw):
            seen["claude"] = args
            return subprocess.CompletedProcess(args, 0, json.dumps({"type": "result", "is_error": False, "result": PASS}), "")
        out = qc_cli.run("claude", "Q", folder, ["1.jpg"], "S", finder=lambda n: "/bin/claude", runner=claude_ok, env={})
        self.assertEqual(out["answer"], PASS)
        self.assertEqual(seen["claude"][seen["claude"].index("--allowedTools") + 1], "Read")

        def fails(args, **kw):
            return subprocess.CompletedProcess(args, 1, "", "Error: not logged in")
        with self.assertRaisesRegex(ValueError, "đăng nhập"):
            qc_cli.run("codex", "Q", folder, ["1.jpg"], "S", finder=lambda n: "/bin/codex", runner=fails, env={})
        with self.assertRaisesRegex(ValueError, "chưa cài"):
            qc_cli.run("cli", "Q", folder, ["1.jpg"], "S", finder=lambda n: None, runner=fails, env={})

        def slow(args, **kw):
            raise subprocess.TimeoutExpired(args, 1)
        with self.assertRaisesRegex(ValueError, "quá"):
            qc_cli.run("claude", "Q", folder, ["1.jpg"], "S", finder=lambda n: "/bin/claude", runner=slow, env={})

    def test_auto_approve_waits_for_qc_pass(self):
        task, report, status, qc, api = self.run_qc([PASS])
        self.assertEqual((report["verdict"], status, qc["status"]), ("pass", "approved", "done"))
        self.assertEqual(api.calls[0][0], "gemini")
        self.assertEqual(api.calls[0][2][0], b"\xff\xd8\xff")  # gửi JPEG cho API
        view = self.refs.overview(self.project)
        self.assertEqual(sum(1 for c in view["characters"] if c["master_token"]), 1)

    def test_qc_fail_keeps_candidate_and_never_regenerates_by_itself(self):
        with self.store.connect() as db:
            before = db.execute("SELECT count(*) FROM reference_tasks").fetchone()[0]
        task, report, status, qc, _ = self.run_qc([FAIL])
        self.assertEqual((report["verdict"], status), ("fail", "candidate"))
        self.assertEqual(qc["issues"][0]["category"], "anatomy")
        self.refs._planned = 0
        self.refs.plan(self.project)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reference_tasks WHERE kind=? AND target_id=?",
                                        (task["kind"], task["target_id"])).fetchone()[0], 1)
            self.assertGreaterEqual(db.execute("SELECT count(*) FROM reference_tasks").fetchone()[0], before)
        # Người dùng bấm "Tạo lại theo gợi ý QC": cần xác nhận, prompt mới có câu sửa lỗi.
        with self.assertRaises(NeedsConfirm):
            self.refs.generate_one(task["kind"], task["target_id"], fix=qc["fix_prompt"])
        self.refs.generate_one(task["kind"], task["target_id"], True, fix=qc["fix_prompt"])
        with self.store.connect() as db:
            prompt = db.execute("SELECT prompt FROM reference_tasks WHERE target_id=? AND status='waiting'",
                                (task["target_id"],)).fetchone()[0]
        self.assertIn("exactly four legs", prompt)

    def test_api_error_is_recorded_not_retried_and_restart_marks_running_as_error(self):
        from runner.ai_api import APIError
        _, report, status, qc, api = self.run_qc([APIError("Chưa cấu hình khóa Gemini.")])
        self.assertIsNone(report)
        self.assertEqual((qc["status"], status), ("error", "candidate"))
        self.assertIsNone(self.refs.qc.claim())
        self.assertEqual(len(api.calls), 1)
        token = qc["image_token"]
        self.refs.qc.request(qc["kind"], qc["target_id"], token)
        self.assertEqual(self.refs.qc.claim()["image_token"], token)
        self.refs.recover()
        with self.store.connect() as db:
            self.assertEqual(self.refs.qc.latest(db)[token]["status"], "error")
        with self.assertRaises(ValueError):
            self.refs.qc.request("scene", qc["target_id"], "0" * 32)

    def test_qc_disabled_keeps_old_auto_approve(self):
        self.refs.start(self.project, {"auto_approve": True})
        task, account = self.store.claim_reference(1)
        self.refs.submitting(task["id"])
        self.refs.complete(task["id"], png())
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()[0], "approved")
            self.assertEqual(db.execute("SELECT count(*) FROM reference_qc").fetchone()[0], 0)

    def test_separate_panels_are_composed_into_one_image(self):
        from runner.media import image_info
        from runner.reference_qc import compose_grid
        data = compose_grid([png(200, 120) for _ in range(4)])
        info = image_info(data)
        self.assertEqual((info[2], info[3]), (400, 240))


class AccountChoiceTests(Base):
    def test_only_chosen_accounts_generate_images(self):
        chosen = f"{2:032x}"
        self.assertEqual(self.refs.set_accounts([chosen]), [chosen])
        self.refs.start(self.project)
        task, account = self.store.claim_reference(5)
        self.assertEqual(account["id"], chosen)
        # Tài khoản đã chọn đang bận: không lấy tài khoản khác, tác vụ chờ.
        self.refs._planned = 0
        self.assertIsNone(self.store.claim_reference(5))
        self.refs.release_account(chosen)
        self.assertEqual(self.store.claim_reference(5)[1]["id"], chosen)

    def test_empty_choice_means_all_and_bad_ids_rejected(self):
        self.refs.set_accounts([])
        self.refs.start(self.project)
        used = {self.store.claim_reference(5)[1]["id"] for _ in range(3)}
        self.assertEqual(len(used), 3)
        for bad in (["x"], [f"{9:032x}"], "abc"):
            with self.assertRaises(ValueError):
                self.refs.set_accounts(bad)

    def test_deleted_account_in_saved_choice_is_ignored(self):
        self.store.save_setting("reference_accounts", [f"{9:032x}"])
        with self.store.connect() as db:
            self.assertEqual(self.refs.chosen_accounts(db), [])


class MapperAndGuardTests(Base):
    def test_running_job_gets_legend_from_its_mapped_images(self):
        jobs = self.enqueue()
        self.ready_project()
        scene_id = self.made["scene_ids"][1]
        row = self.job(jobs[scene_id])
        tokens = json.loads(row["images"])
        self.assertGreaterEqual(len(tokens), 2)
        paths = [str(self.store.image_file(t)[0]) for t in tokens]  # lúc chạy jobs.images là đường dẫn tệp
        legend = self.refs.legend_for({"id": row["id"], "images": paths})
        self.assertIn("The clip opens on @Image1", legend)
        self.assertIn("from @Image2", legend)
        self.assertIn(f"@Image{len(tokens)}:", legend)
        self.assertNotIn(f"@Image{len(tokens) + 1}", legend)

    def ready_project(self):
        self.refs.start(self.project)
        self.drain()
        self.drain()

    def test_jobs_blocked_until_real_attachments_then_mapped_in_right_order(self):
        jobs = self.enqueue()
        self.refs.set_enabled(self.project, True)
        self.assertIsNone(self.store.claim(3))  # chưa có ảnh: không giao cho Muse
        with self.store.connect() as db:
            self.assertEqual(len(self.refs.blocked(db)), 12)
        self.ready_project()
        view = self.refs.overview(self.project)
        masters = {c["code"]: c["master_token"] for c in view["characters"]}
        scenes = {s["id"]: s for s in view["scenes"]}
        for scene_id, job_id in jobs.items():
            job = self.job(job_id)
            scene = scenes[scene_id]
            wanted = [scene["approved_ref"]["image_token"]] + [masters[c] for c in CAST.get(int(scene["code"][-3:]), [])]
            self.assertEqual(json.loads(job["images"]), wanted)
            self.assertEqual((job["generation_mode"], job["ref_state"]), ("image", "ready"))
        claimed = self.store.claim(1)
        self.assertIsNotNone(claimed)
        job, _ = claimed
        self.assertEqual([Path(p).stem for p in job["images"]], json.loads(self.job(job["id"])["images"]))

    def test_candidate_only_or_stale_master_blocks_even_while_runner_claims(self):
        jobs = self.enqueue()
        self.refs.start(self.project)
        self.drain(approve=False)  # chỉ có ứng viên, chưa duyệt
        self.assertIsNone(self.store.claim(3))
        self.ready_project()
        scene2 = self.made["scene_ids"][1]
        self.assertEqual(self.job(jobs[scene2])["ref_state"], "ready")
        # Thay Master của A: ảnh cảnh có A thành cũ, prompt bị chặn lại (không đụng prompt đã chạy).
        a = [c for c in self.refs.overview(self.project)["characters"] if c["code"] == "A"][0]
        asset = self.store.characters.add_asset(a["id"], self.store.add_image(png())["token"], "upload")
        self.store.characters.approve_asset(asset)
        with self.store.connect() as db:
            blocked = self.refs.blocked(db)
        self.assertIn(jobs[scene2], blocked)
        self.assertIn("Ảnh cảnh cũ", blocked[jobs[scene2]])
        self.assertNotIn(jobs[self.made["scene_ids"][0]], blocked)  # cảnh không có A vẫn chạy được
        while True:
            claimed = self.store.claim(1)
            if not claimed:
                break
            self.assertNotIn(claimed[0]["scene_id"], {self.made["scene_ids"][n - 1] for n in (2, 3, 7, 9)})
            self.store.finish(claimed[0]["id"], error="giả lập")

    def test_manual_images_kept_dedup_and_over_limit_blocked_with_name(self):
        own = [self.store.add_image(png())["token"] for _ in range(9)]
        images = [[] for _ in range(12)]
        images[0] = own[:2]           # cảnh không nhân vật: 1 ảnh cảnh + 2 ảnh riêng
        images[1] = own               # cảnh A+B: 3 bắt buộc + 9 riêng = 12 > 10
        jobs = self.enqueue(images=images)
        self.ready_project()
        first = self.job(jobs[self.made["scene_ids"][0]])
        self.assertEqual(json.loads(first["images"])[1:], own[:2])
        self.assertEqual(first["ref_state"], "ready")
        second = self.job(jobs[self.made["scene_ids"][1]])
        self.assertEqual(second["ref_state"], "blocked")
        self.assertEqual(json.loads(second["images"]), own)  # không cắt ảnh nào
        result = self.refs.map_apply(self.project)
        self.assertEqual(len(result["blocked"]), 1)
        self.assertTrue(result["blocked"][0]["name"].endswith("Prompt 2"))
        self.assertIn("vượt 10", result["blocked"][0]["reason"])

    def test_running_job_is_never_rewritten(self):
        jobs = self.enqueue()
        self.refs.set_enabled(self.project, False)
        job, _ = self.store.claim(1)
        before = self.job(job["id"])["images"]
        self.refs.set_enabled(self.project, True)
        self.ready_project()
        self.assertEqual(self.job(job["id"])["images"], before)
        self.assertEqual(self.job(job["id"])["status"], "running")
        self.assertTrue(jobs)

    def test_replaying_same_import_group_after_mapping_does_not_duplicate_or_fail(self):
        self.enqueue()
        self.ready_project()
        self.enqueue()
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 12)

    def test_race_mapper_and_claim_never_hand_out_unready_job(self):
        jobs = self.enqueue()
        self.ready_project()
        scene = self.made["scene_ids"][0]
        # Ảnh cảnh bị thay bằng ứng viên mới được duyệt giữa chừng: prompt (chưa gắn lại) phải bị chặn trong cùng giao dịch.
        ref = self.refs.add_scene_ref(scene, self.store.add_image(png())["token"], "upload")
        with self.store.connect() as db:
            db.execute("UPDATE scene_refs SET status='candidate' WHERE scene_id=?", (scene,))
            db.execute("UPDATE scene_refs SET status='approved' WHERE id=?", (ref,))
        errors, handed = [], []

        def claimer():
            try:
                for _ in range(20):
                    claimed = self.store.claim(3)
                    if claimed:
                        handed.append(claimed[0])
            except Exception as error:  # noqa: BLE001
                errors.append(error)
        threads = [threading.Thread(target=claimer) for _ in range(3)] + [threading.Thread(target=self.refs.map_apply)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        with self.store.connect() as db:
            token = self.refs.approved_ref(db, scene)["image_token"]
        for job in handed:
            if job["id"] == jobs[scene]:
                self.assertIn(token, [Path(p).stem for p in job["images"]])

    def test_disabled_project_keeps_old_queue_behaviour(self):
        self.enqueue()
        self.assertIsNotNone(self.store.claim(1))


class ScriptSyncTests(Base):
    def test_reorder_and_edit_keep_ids_and_only_changed_scene_goes_stale(self):
        self.refs.start(self.project)
        self.drain()
        self.drain()
        order = [3, 1, 2] + list(range(4, 13))
        again = self.refs.sync_workflow("Phim thử", script(order=order, changed={5: "new opening frame 5"}),
                                        "dtest0000000000000000")
        self.assertEqual(again["project_id"], self.project)
        self.assertEqual(again["scene_ids"], [self.made["scene_ids"][n - 1] for n in order])
        states = {s["code"]: s["ref_state"] for s in self.refs.overview(self.project)["scenes"]}
        self.assertEqual(states.pop("SCENE_005"), "stale")
        self.assertEqual(set(states.values()), {"approved"})
        # Cùng số cảnh nhưng cảnh 12 bị thay bằng cảnh khác mã: cảnh cũ bị gỡ, cảnh mới chưa có ảnh.
        data = script()
        data["scenes"][11] = {"scene_code": "SCENE_099", "prompt": "brand new", "characters": []}
        third = self.refs.sync_workflow("Phim thử", data, "dtest0000000000000000")
        self.assertNotIn(self.made["scene_ids"][11], third["scene_ids"])
        view = {s["code"]: s["ref_state"] for s in self.refs.overview(self.project)["scenes"]}
        self.assertEqual(view["SCENE_099"], "missing")
        self.assertNotIn("SCENE_012", view)

    def test_other_project_with_same_codes_is_separate(self):
        other = self.refs.sync_workflow("Phim khác", script(), "dother000000000000000")
        self.assertNotEqual(other["project_id"], self.project)
        self.assertFalse(set(other["scene_ids"]) & set(self.made["scene_ids"]))

    def test_workflow_scene_image_inside_folder_is_imported_and_traversal_rejected(self):
        folder = self.root / "out"
        (folder / "anh-tham-chieu").mkdir(parents=True)
        (folder / "anh-tham-chieu" / "SCENE_001.png").write_bytes(png())
        (self.root / "secret.png").write_bytes(png())
        data = script()
        data["scenes"][0]["scene_ref"] = {"prompt": "opening frame 1", "image": "anh-tham-chieu/SCENE_001.png"}
        data["scenes"][5]["scene_ref"] = {"prompt": "opening frame 6", "image": "../secret.png"}
        result = self.refs.sync_workflow("Phim thử", data, "dtest0000000000000000", folder)
        self.assertEqual(result["scene_images"], 1)
        states = {s["code"]: s["ref_state"] for s in self.refs.overview(self.project)["scenes"]}
        self.assertEqual((states["SCENE_001"], states["SCENE_006"]), ("approved", "missing"))

    def test_scene_reference_images_survive_cleanup(self):
        self.refs.start(self.project)
        self.drain()
        token = self.refs.overview(self.project)["scenes"][0]["approved_ref"]["image_token"]
        self.store.cleanup_images()
        self.assertTrue(self.store.image_file(token))
        with self.store.connect() as db:
            self.assertIn(token, self.store.media.referenced(db))


class EngineWorkerTests(Base):
    def make_browser(self, behaviour):
        class FakeBrowser:
            def __init__(self, profile, downloads, headless, phase, **kwargs):
                self.downloads = Path(downloads)
                self.driver = type("Driver", (), {"current_url": "https://muse.ai/chat/1", "window_handles": ["main"]})()
                self.calls = []

            def login(self, account):
                pass

            def session_ready(self):
                return True

            def set_download_directory(self, downloads):
                self.downloads = Path(downloads)

            def generate_image(self, prompt, before_submit, images=None, aspect="16:9"):
                self.calls.append((prompt, list(images or [])))
                return behaviour(before_submit)

            def close(self):
                pass
        return FakeBrowser

    def run_one(self, behaviour):
        # Luồng điều phối nền của Engine không được tự nhận tác vụ ảnh (kể cả ngay lúc khởi tạo): test tự nhận rồi gọi
        # work_reference trên luồng chính.
        self.store.claim_reference = lambda limit=1: None
        engine = Engine(self.store, self.root / "engine-data")
        try:
            self.refs.start(self.project)
            with patch("runner.engine.MuseBrowser", self.make_browser(behaviour)):
                task, account = self.refs.claim(1)
                engine.work_reference(task, account, False)
            with self.store.connect() as db:
                return (dict(db.execute("SELECT * FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()),
                        dict(db.execute("SELECT state FROM accounts WHERE id=?", (account["id"],)).fetchone()))
        finally:
            engine.shutdown()

    def test_worker_saves_real_image_and_frees_account(self):
        def ok(before_submit):
            before_submit()
            return png(), 1
        task, account = self.run_one(ok)
        self.assertEqual((task["status"], task["submitted"], account["state"]), ("candidate", 1, "ready"))
        self.assertTrue(self.store.image_file(task["result_token"]))

    def test_worker_error_after_submit_is_uncertain_and_not_resent(self):
        def pending(before_submit):
            before_submit()
            raise MuseFailure("Chưa thấy ảnh", pending=True)
        task, account = self.run_one(pending)
        self.assertEqual((task["status"], account["state"]), ("uncertain", "ready"))

    def test_worker_error_before_submit_requeues(self):
        def unsent(before_submit):
            raise MuseFailure("Ô nhập đổi, chưa gửi", unsent=True)
        task, account = self.run_one(unsent)
        self.assertEqual((task["status"], task["submitted"]), ("waiting", 0))


class ReferenceHTTPTests(Base):
    def setUp(self):
        super().setUp()
        from app import AppServer
        engine = type("Idle", (), {"snapshot": lambda self: {}, "changed": threading.Event()})()
        # Không đặt thì máy chủ quét ~/HanaMedia thật của người chạy test (chậm quá 10 giây khi máy bận, có thể dời file)
        self.store.save_setting("claude_folder", str(self.root / "HanaMedia"))
        self.server = AppServer(0, self.store, engine)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().tearDown()

    def request(self, method, path, body=None, key=True):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Origin": self.server.origin, "Content-Type": "application/json"}
        if key:
            headers["X-Runner-Key"] = self.server.secret
        connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = connection.getresponse()
        data = json.loads(response.read() or b"{}")
        connection.close()
        return response.status, data

    def test_overview_start_and_confirm_required_for_extra_generation(self):
        status, data = self.request("GET", f"/api/references/project/{self.project}")
        self.assertEqual((status, data["kpi"]["scenes"], data["estimate"]["total"]), (200, 12, 15))
        status, data = self.request("POST", "/api/references/start", {"project_id": self.project})
        self.assertEqual((status, data["characters"], data["scenes"]), (200, 3, 3))
        char = self.refs.overview(self.project)["characters"][0]["id"]
        status, data = self.request("POST", "/api/references/generate", {"kind": "character", "target_id": char})
        self.assertEqual((status, data["ok"]), (200, False))
        self.assertIn("tốn một lượt", data["confirm"])

    def test_projects_in_output_folder_load_without_sending_to_studio(self):
        home = self.root / "HanaMedia"
        out = home / "output" / "phim_moi"
        out.mkdir(parents=True)
        file = out / "hanamedia_phim_moi.json"
        file.write_text(json.dumps(script()), encoding="utf-8")
        self.store.save_setting("claude_folder", str(home))
        review = self.server.skills.review
        if self.server.skills.review_required():
            review.open(str(file), "tester")
            review.approve(str(file), "tester")
        before = len(self.store.characters.projects())
        status, data = self.request("GET", "/api/references/projects")
        self.assertEqual(status, 200)
        names = [p["name"] for p in data["projects"]]
        self.assertEqual(len(names), before + 1)
        self.assertIn("phim_moi", names)
        new = next(p for p in data["projects"] if p["name"] == "phim_moi")
        overview = self.refs.overview(new["id"])
        self.assertEqual((overview["refs_mode"], len(overview["characters"])), ("characters", 3))
        self.assertEqual(len(self.request("GET", "/api/references/projects")[1]["projects"]), before + 1)  # không nạp trùng
        status, data = self.request("POST", "/api/references/mode", {"project_id": new["id"], "mode": "full"})
        self.assertEqual((status, data["mode"]), (200, "full"))
        self.request("POST", "/api/references/delete-project", {"project_id": new["id"]})
        names = [p["name"] for p in self.request("GET", "/api/references/projects?scan=1")[1]["projects"]]
        self.assertNotIn("phim_moi", names)  # đã xóa thì không tự nạp lại

    def test_new_script_in_output_auto_creates_masters_and_reports_names(self):
        import os
        home = self.root / "HanaMedia"
        for name in ("cu", "moi"):
            out = home / "output" / name
            out.mkdir(parents=True)
            (out / f"hanamedia_{name}.json").write_text(json.dumps(script()), encoding="utf-8")
        old = home / "output" / "cu" / "hanamedia_cu.json"
        os.utime(old, (1000, 1000))  # kịch bản cũ: chỉ nạp, không tự tạo ảnh (không tự tốn lượt)
        self.store.save_setting("claude_folder", str(home))
        self.store.save_setting("reference_auto_since", 5000)
        review = self.server.skills.review
        if self.server.skills.review_required():
            for name in ("cu", "moi"):
                file = str(home / "output" / name / f"hanamedia_{name}.json")
                review.open(file, "tester")
                review.approve(file, "tester")
        with mock.patch.object(type(self.server), "reference_auto", lambda server: True):
            self.assertEqual(self.server.scan_output_projects(force=True), 2)
        with self.store.connect() as db:
            runs = {r["name"]: (r["state"], r["auto_approve"]) for r in db.execute(
                "SELECT p.name,r.state,r.auto_approve FROM projects p LEFT JOIN reference_runs r ON r.project_id=p.id "
                "WHERE p.name IN ('cu','moi')")}
        self.assertEqual(runs["moi"], ("running", 1))
        self.assertIsNone(runs["cu"][0])
        status, state = self.request("GET", "/api/state")
        notice = [n for n in state["ref_notices"] if n["name"] == "moi"][0]
        self.assertEqual(notice["missing"], ["A - Báo mẹ.png", "B - Báo con.png", "C - Linh dương.png"])
        self.request("POST", "/api/claude/notice-seen", {"id": notice["id"]})
        self.assertEqual(self.request("GET", "/api/state")[1]["ref_notices"], [])
        with self.store.connect() as db:
            tasks = db.execute("""SELECT count(*) FROM reference_tasks t JOIN projects p ON p.id=t.project_id
                                  WHERE p.name='moi' AND t.kind='character'""").fetchone()[0]
        self.assertEqual(tasks, 3)  # chỉ ảnh nhân vật, không có ảnh từng cảnh

    def test_customer_without_reference_feature_is_refused(self):
        allows = self.server.license.allows
        self.server.license.allows = lambda p: p != "reference_studio" and allows(p)
        self.server.license.issuer_context = lambda: None  # không phải máy Super Admin
        for method, path, body in (("GET", "/api/references/projects", None),
                                   ("GET", f"/api/references/project/{self.project}", None),
                                   ("POST", "/api/references/start", {"project_id": self.project})):
            status, data = self.request(method, path, body)
            self.assertEqual(status, 403, path)
            self.assertIn("Reference Studio", data["error"])
        self.assertFalse(self.request("POST", "/api/features", {})[1]["reference_studio"])
        self.assertEqual(self.refs.overview(self.project)["run"]["state"], "idle")  # không bắt đầu lượt tạo ảnh nào
        self.server.license.allows = allows
        self.assertEqual(self.request("GET", "/api/references/projects")[0], 200)

    def test_queue_via_api(self):
        second = self.refs.sync_workflow("Phim hai", script(), "dtest1111111111111111")["project_id"]
        status, data = self.request("POST", "/api/references/queue-start",
                                    {"project_ids": [self.project, second], "options": {"max_tasks": 50}})
        self.assertEqual((status, [q["status"] for q in data["queue"]]), (200, ["running", "queued"]))
        status, data = self.request("GET", "/api/references/projects")
        self.assertEqual([q["project_id"] for q in data["queue"]], [self.project, second])
        status, data = self.request("POST", "/api/references/queue-cancel", {})
        self.assertEqual((status, data["cancelled"]), (200, 1))
        self.assertEqual(self.request("POST", "/api/references/queue-start", {"project_ids": []})[0], 400)

    def test_stop_and_resume_via_api(self):
        self.assertEqual(self.request("POST", "/api/references/stop-all", {})[1]["stopped"], True)
        self.assertTrue(self.request("GET", "/api/references/projects")[1]["stopped"])
        self.assertEqual(self.request("POST", "/api/references/resume-all", {})[1]["stopped"], False)
        self.assertFalse(self.request("GET", "/api/references/projects")[1]["stopped"])

    def test_choose_accounts_via_api(self):
        status, data = self.request("POST", "/api/references/accounts", {"ids": [f"{1:032x}"]})
        self.assertEqual((status, data["accounts"]), (200, [f"{1:032x}"]))
        status, data = self.request("GET", "/api/references/projects")
        self.assertEqual((len(data["accounts"]), data["chosen_accounts"]), (3, [f"{1:032x}"]))

    def test_qc_settings_validated(self):
        status, data = self.request("POST", "/api/references/qc-settings", {"settings": {"enabled": True, "provider": "claude",
                                                                                         "min_score": 80}})
        self.assertEqual((status, data["qc_settings"]), (200, {"enabled": True, "provider": "claude", "min_score": 80}))
        status, data = self.request("POST", "/api/references/qc-settings", {"settings": {"provider": "grok"}})
        self.assertEqual(status, 400)

    def test_mutation_requires_runner_key(self):
        status, _ = self.request("POST", "/api/references/start", {"project_id": self.project}, key=False)
        self.assertEqual(status, 403)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reference_tasks").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()


class CharactersOnlyModeTests(Base):
    def setUp(self):
        super().setUp()
        with self.store.connect() as db:
            db.execute("UPDATE projects SET refs_mode='characters'")

    def test_new_project_defaults_to_characters_only(self):
        made = self.refs.sync_workflow("Phim mới", script(), "dnew00000000000000000")
        self.assertEqual(self.refs.overview(made["project_id"])["refs_mode"], "characters")

    def test_plan_makes_only_masters_and_prompts_get_master_images(self):
        jobs = self.enqueue()
        self.refs.set_enabled(self.project, True)
        self.refs.start(self.project)
        with self.store.connect() as db:
            kinds = [r[0] for r in db.execute("SELECT kind FROM reference_tasks WHERE project_id=?", (self.project,))]
        self.assertIn("character", kinds)
        self.assertNotIn("scene", kinds)
        self.drain()
        self.assertEqual(self.refs.plan(self.project)["scenes"], 0)
        self.assertEqual(self.refs.estimate(self.project)["scenes"], 0)
        self.refs.map_apply(self.project)
        with self.store.connect() as db:
            masters = {r["id"]: r["master_token"] for r in db.execute(
                """SELECT c.id,a.image_token AS master_token FROM characters c JOIN character_assets a ON a.id=c.approved_asset_id
                   WHERE c.project_id=?""", (self.project,))}
            chars_of = {}
            for r in db.execute("SELECT scene_id,character_id FROM scene_characters ORDER BY rowid"):
                chars_of.setdefault(r["scene_id"], []).append(r["character_id"])
        for scene_id, job_id in jobs.items():
            row = self.job(job_id)
            self.assertEqual(row["ref_state"], "ready")
            self.assertEqual(json.loads(row["images"]), [masters[c] for c in chars_of.get(scene_id, [])])
        legend = self.refs.legend_for({"id": jobs[self.made["scene_ids"][1]],
                                       "images": json.loads(self.job(jobs[self.made["scene_ids"][1]])["images"])})
        self.assertIn("from @Image1", legend)
        self.assertNotIn("opens on", legend)

    def test_master_file_is_named_after_character(self):
        self.refs.start(self.project)
        self.drain(approve=False)
        names = [i["name"] for i in self.store.media.list_images()] if hasattr(self.store.media, "list_images") else None
        with self.store.connect() as db:
            code, name = db.execute("SELECT code,name FROM characters WHERE project_id=? ORDER BY created LIMIT 1",
                                    (self.project,)).fetchone()
        from runner.references import master_filename
        self.assertEqual(master_filename(code, name), f"{code} - {name}.png")
        if names is not None:
            self.assertIn(f"{code} - {name}.png", names)

    def test_switching_to_full_then_back_cancels_unsent_scene_tasks(self):
        self.refs.start(self.project)
        self.drain()
        self.refs.set_mode(self.project, "full")
        self.assertGreater(self.refs.plan(self.project)["scenes"], 0)
        self.refs.set_mode(self.project, "characters")
        with self.store.connect() as db:
            waiting = db.execute("SELECT count(*) FROM reference_tasks WHERE kind='scene' AND status='waiting'").fetchone()[0]
        self.assertEqual(waiting, 0)
        with self.assertRaises(ValueError):
            self.refs.set_mode(self.project, "abc")
