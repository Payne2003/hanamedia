import json
import os
import stat
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from runner.workflows import Workflows, WorkflowError, slugify


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "HanaMedia"
        self.fake_user = self.base / "user"
        self.fake_user.mkdir()
        self.patch = mock.patch("pathlib.Path.home", return_value=self.fake_user)
        self.patch.start()
        self.flows = Workflows(lambda: self.home)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def skill(self, name, text="Hướng dẫn"):
        folder = self.base / "src" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f'---\nname: "{name}"\ndescription: "Mô tả {name}"\n---\n# {name}\n{text}\n', encoding="utf-8")
        return folder

    def test_wildlife_skills_get_one_managed_action_analysis_block(self):
        from runner import agent_rules
        flows = self.flows
        flows.list()
        folder = self.home / "workflows" / "wildlife" / "skills"
        original = {}
        for name in ("phan-tich-video-doi-thu", "wildlife-motion-prompt-meta", "hanamedia-wildlife-workflow"):
            (folder / name).mkdir(parents=True)
            original[name] = f'---\nname: "{name}"\ndescription: "mô tả"\n---\n# {name}\nNội dung gốc của người dùng.\n'
            (folder / name / "SKILL.md").write_text(original[name], encoding="utf-8")
        flows.sync("wildlife")
        flows.sync("wildlife")  # chạy lại không nhân đôi khối
        analyst = (folder / "phan-tich-video-doi-thu" / "SKILL.md").read_text(encoding="utf-8")
        writer = (folder / "wildlife-motion-prompt-meta" / "SKILL.md").read_text(encoding="utf-8")
        conductor = (folder / "hanamedia-wildlife-workflow" / "SKILL.md").read_text(encoding="utf-8")
        for text, role in ((analyst, "analyst"), (writer, "writer"), (conductor, "conductor")):
            self.assertEqual(text.count(agent_rules.begin(role)), 1)
            self.assertEqual(text.count(agent_rules.end(role)), 1)
        self.assertTrue(analyst.startswith(original["phan-tich-video-doi-thu"]))     # phần của người dùng giữ nguyên
        for phrase in ("lao về phía", "chạm vào", "bắt giữ", "chưa xác định tiếp xúc", "CẮT CẢNH", "REVIEW.md", "review_conclusions.json"):
            self.assertIn(phrase, analyst)
        self.assertIn("ngoạm được dê", writer)                                     # ví dụ: không tự thêm kết quả không nhìn thấy
        self.assertIn("review_handoff.md", writer + conductor)
        # bản sao Claude Code / Codex nhận cùng nội dung (workflow thật nạp từ đây)
        copied = (self.home / ".claude" / "skills" / "phan-tich-video-doi-thu" / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(copied, analyst)
        # khối đổi phiên bản: được thay, không thêm khối thứ hai
        skill = folder / "phan-tich-video-doi-thu" / "SKILL.md"
        skill.write_text(analyst.replace(agent_rules.begin("analyst"), "<!-- HANAMEDIA:action-analysis:analyst v0 BEGIN -->")
                         .replace("lao về phía", "SỬA TAY"), encoding="utf-8")
        flows.sync("wildlife")
        again = skill.read_text(encoding="utf-8")
        self.assertEqual(again.count("HANAMEDIA:action-analysis:analyst"), 2)  # BEGIN + END, không phải bốn dòng
        self.assertNotIn("SỬA TAY", again)
        # kỹ năng chưa nạp thì bỏ qua, workflow khác không bị đụng
        shutil_target = self.home / "workflows" / "thoai-phim" / "skills"
        self.assertFalse(any("HANAMEDIA:action-analysis" in p.read_text(encoding="utf-8") for p in shutil_target.rglob("SKILL.md")))
        self.assertIn("REVIEW.md", flows.prompt("wildlife", "run"))

    def test_default_and_new_workflow_with_skills_and_requests(self):
        items = self.flows.list()
        self.assertEqual(items[0]["slug"], "wildlife")
        self.assertEqual(items[0]["agents"]["writer"]["skill"], "wildlife-motion-prompt-meta")
        wf = self.flows.save({"name": "Phim hoạt hình", "command": "Chạy cartoon-workflow"})
        self.assertEqual(wf["slug"], "phim-hoat-hinh")
        self.assertEqual(self.flows.save({"name": "Phim hoạt hình"})["slug"], "phim-hoat-hinh-2")  # không trùng
        self.skill("cartoon-writer")
        self.skill("cartoon-workflow")
        names = self.flows.import_skills("phim-hoat-hinh", self.base / "src")
        self.assertEqual(sorted(names), ["cartoon-workflow", "cartoon-writer"])
        # nạp từ zip
        z = self.base / "k.zip"
        with zipfile.ZipFile(z, "w") as handle:
            handle.writestr("reviewer/SKILL.md", '---\nname: "reviewer"\n---\nKiểm duyệt')
        self.assertEqual(self.flows.import_skills("phim-hoat-hinh", z), ["reviewer"])
        wf = self.flows.save({"slug": "phim-hoat-hinh", "name": "Phim hoạt hình", "command": "Chạy cartoon-workflow",
                              "agents": {"conductor": {"skill": "cartoon-workflow"}, "writer": {"name": "Biên kịch", "skill": "cartoon-writer"}}})
        self.assertEqual(len(wf["skills"]), 3)
        self.assertEqual(wf["agents"]["writer"]["name"], "Biên kịch")
        requests = self.flows.add_request("phim-hoat-hinh", "Phần kiểm duyệt bỏ sót cảnh trùng", "reviewer")
        self.assertEqual(len(requests), 1)
        self.assertIn("kỹ năng: reviewer", requests[0])
        prompt = self.flows.prompt("phim-hoat-hinh", "run")
        self.assertIn("workflows/phim-hoat-hinh/requests.md", prompt)
        self.assertIn("Chạy cartoon-workflow", prompt)
        self.assertIn("output/_status/phim-hoat-hinh.json", prompt)
        self.assertIn("KHÔNG chạy workflow", self.flows.prompt("phim-hoat-hinh", "apply"))
        done = self.flows.sync("phim-hoat-hinh")
        self.assertEqual(done, {"claude": 3, "codex": 3, "gemini": 3, "zip": 3})
        self.assertTrue((self.home / ".claude" / "skills" / "cartoon-writer" / "SKILL.md").is_file())
        self.assertTrue((self.home / ".gemini" / "skills" / "cartoon-writer" / "SKILL.md").is_file())
        self.assertTrue((self.fake_user / ".codex" / "skills" / "reviewer" / "SKILL.md").is_file())
        self.assertTrue((self.home / "workflows" / "phim-hoat-hinh" / "dist" / "reviewer.zip").is_file())
        with self.assertRaises(WorkflowError):
            self.flows.delete("wildlife")
        self.flows.delete("phim-hoat-hinh-2")
        self.assertNotIn("phim-hoat-hinh-2", [w["slug"] for w in self.flows.list()])
        self.assertTrue(any((self.home / "workflows-deleted").iterdir()))  # không xóa hẳn

    def test_bad_inputs(self):
        with self.assertRaises(WorkflowError):
            self.flows.folder("../x")
        with self.assertRaises(WorkflowError):
            self.flows.save({"name": " "})
        self.flows.save({"name": "A"})
        with self.assertRaises(WorkflowError):
            self.flows.import_skills("a", self.base / "khong-co")
        with self.assertRaises(WorkflowError):
            self.flows.add_request("a", "   ")
        self.assertEqual(slugify("Review Sản phẩm!"), "review-san-pham")

    @unittest.skipIf(sys.platform == "win32", "dùng script shell giả")
    def test_run_with_fake_codex_applies_request_and_reports_progress(self):
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "codex"
        # Codex giả: đọc lệnh từ stdin, sửa SKILL.md theo yêu cầu, ghi CHANGELOG + tiến độ
        fake.write_text("#!/bin/sh\ncat > prompt.txt\n"
                        "echo 'Đã thêm: cấm slow motion' >> workflows/a/skills/writer/SKILL.md\n"
                        "echo 'sửa writer' >> workflows/a/CHANGELOG.md\n"
                        "rm -f workflows/a/requests.md\n"
                        "mkdir -p output/_status\n"
                        "echo '{\"agents\": {\"writer\": \"done\", \"boss\": \"working\"}, \"item\": \"video-1\", \"percent\": 60}' > output/_status/a.json\n"
                        "echo xong\n", encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.flows.save({"name": "A", "command": "Chạy boss", "agents": {"conductor": {"skill": "boss"}, "writer": {"skill": "writer"}}})
        self.skill("writer")
        self.flows.import_skills("a", self.base / "src" / "writer")
        self.flows.add_request("a", "Cấm slow motion")
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}):
            self.assertTrue(self.flows.engines()["codex"])
            status = self.flows.run("a", "codex", "run")
            self.assertTrue(status["running"] or status["code"] == 0)
            with self.assertRaises(WorkflowError):
                if self.flows.running("a"):
                    self.flows.run("a", "codex")
                else:
                    raise WorkflowError("đã xong")
            for _ in range(100):
                if not self.flows.running("a"):
                    break
                time.sleep(.05)
            time.sleep(.8)  # _finish đợi luồng đọc nhật ký ghi nốt (.3s) rồi mới chép kỹ năng
        status = self.flows.status("a")
        self.assertEqual(status["code"], 0)
        self.assertIn("xong", status["log"])
        self.assertIn("requests.md", (self.home / "prompt.txt").read_text(encoding="utf-8"))
        self.assertIn("cấm slow motion", (self.home / "workflows/a/skills/writer/SKILL.md").read_text(encoding="utf-8"))
        # sau khi chạy: kỹ năng đã sửa được chép lại cho Codex
        self.assertIn("cấm slow motion", (self.fake_user / ".codex/skills/writer/SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(self.flows.requests("a"), [])
        [item] = self.flows.board("a")
        self.assertEqual((item["name"], item["percent"], item["stages"]["writer"], item["stages"]["conductor"]),
                         ("video-1", 60, "done", "working"))
        with self.assertRaises(WorkflowError):
            self.flows.run("a", "gemini")


class StreamTests(unittest.TestCase):
    def test_stream_json_is_readable(self):
        from runner.workflows import stream_line
        self.assertIn("model opus", stream_line('{"type":"system","subtype":"init","model":"opus"}'))
        self.assertEqual(stream_line('{"type":"assistant","message":{"content":[{"type":"text","text":"Đang xem video"},'
                                     '{"type":"tool_use","name":"Skill","input":{"skill":"phan-tich"}}]}}'),
                         "💬 Đang xem video\n  • Dùng kỹ năng «phan-tich»")
        self.assertIn("✕", stream_line('{"type":"user","message":{"content":[{"type":"tool_result","is_error":true,"content":"denied"}]}}'))
        self.assertIsNone(stream_line('{"type":"user","message":{"content":[{"type":"tool_result","content":"ok"}]}}'))
        self.assertIn("✓ HOÀN TẤT: Đã ghi 4 file", stream_line('{"type":"result","subtype":"success","result":"Đã ghi 4 file"}'))
        self.assertEqual(stream_line("Invalid API key · Please run /login"), "Invalid API key · Please run /login")
        bash = stream_line('{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Bash",'
                           '"input":{"command":"ffmpeg -i input/ho.mp4 -vf fps=1 out/%03d.jpg"}}]}}')
        self.assertEqual(bash, "  • Xử lý video / âm thanh «ho.mp4»")  # không hiện dòng lệnh

    def test_codex_json_events_are_readable(self):
        from runner.workflows import codex_line, describe_command
        self.assertEqual(codex_line('{"type":"thread.started","thread_id":"x"}'), "▶ Codex bắt đầu làm việc")
        started = codex_line(json.dumps({"type": "item.started", "item": {"type": "command_execution", "command":
                             "powershell -Command \"$b.Save((Join-Path $d 'review-1.jpg'));$g.Dispose()\"", "status": "in_progress"}}))
        self.assertTrue(started.startswith("  • ") and "Save" not in started and "Dispose" not in started, started)
        self.assertIsNone(codex_line(json.dumps({"type": "item.completed", "item": {"type": "command_execution", "exit_code": 0}})))
        self.assertIn("lỗi", codex_line(json.dumps({"type": "item.completed", "item": {"type": "command_execution", "exit_code": 1}})))
        self.assertEqual(codex_line(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Đã phân tích 12 cảnh."}})),
                         "💬 Đã phân tích 12 cảnh.")
        self.assertIn("prompts.json", codex_line(json.dumps({"type": "item.completed", "item": {
            "type": "file_change", "changes": [{"path": "C:/HanaMedia/output/a/prompts.json", "kind": "add"}]}})))
        self.assertIn("HOÀN TẤT", codex_line('{"type":"turn.completed","usage":{}}'))
        self.assertIn("DỪNG VÌ LỖI: hết hạn mức", codex_line('{"type":"turn.failed","error":{"message":"hết hạn mức"}}'))
        self.assertIn("Đọc / tìm file", describe_command(["bash", "-lc", "cat workflows/wildlife/skills/a/SKILL.md"]))
        self.assertIn("Python", describe_command("python tools/cut.py"))
        self.assertIsNone(codex_line('{"type":"turn.started"}'))


class PromptOnlyWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.home = base / "HanaMedia"
        self.fake_user = base / "user"
        self.fake_user.mkdir()
        self.patch = mock.patch("pathlib.Path.home", return_value=self.fake_user)
        self.patch.start()
        self.flows = Workflows(lambda: self.home)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_all_builtin_and_custom_workflows_enforce_prompt_only_no_images(self):
        self.flows.list()
        self.flows.save({"name": "Custom Review", "command": "Chạy custom"})
        for slug in ("wildlife", "universal", "kich-ban", "thoai-phim", "custom-review"):
            run_prompt = self.flows.prompt(slug, "run")
            self.assertIn("CHỈ TẠO PROMPT — KHÔNG TẠO ẢNH", run_prompt, slug)
            self.assertIn("KHÔNG tạo thư mục anh-tham-chieu/", run_prompt, slug)
            self.assertNotIn("tạo một ảnh nền trơn bằng công cụ tạo ảnh bạn có", run_prompt, slug)

        # AGENTS.md template enforces prompt-only
        from runner import claude_bridge
        self.assertIn("CHỈ TẠO PROMPT", claude_bridge.AGENTS_TEXT)
        self.assertNotIn("có nhân vật cố định thì lưu ảnh tham chiếu vào output/<tên-video>/anh-tham-chieu/", claude_bridge.AGENTS_TEXT)

    def test_legacy_skills_with_managed_blocks_auto_upgrade_to_prompt_only_and_stay_idempotent(self):
        import hashlib
        from runner import universal_skills as upack
        from runner.skillcenter.v3.workflow_bridge import upgrade_workflow_skills

        self.flows.list()
        conductor = self.home / "workflows" / "universal" / "skills" / upack.CONDUCTOR / "SKILL.md"
        old_base = "legacy base before prompt-only"
        old_hash = hashlib.sha256(old_base.encode("utf-8")).hexdigest()[:16]
        old_with_managed = (
            old_base
            + "\n\n<!-- HANAMEDIA:skill-v3:universal-video-workflow v3.1.0 BEGIN -->\n"
            + "old v3 block mentioning sharpest frame\n"
            + "<!-- HANAMEDIA:skill-v3:universal-video-workflow END -->\n"
        )
        conductor.write_text(old_with_managed, encoding="utf-8")
        marker = self.home / "workflows" / "universal" / ".builtin"
        marker.write_text("2", encoding="utf-8")

        with mock.patch.dict(upack.UPGRADES, {f"{upack.CONDUCTOR}/SKILL.md": (old_hash,)}):
            self.flows.refresh_all()

        upgraded_text = conductor.read_text(encoding="utf-8")
        self.assertIn("CHỈ TẠO PROMPT — KHÔNG TẠO ẢNH", upgraded_text)
        self.assertIn("Prompt-Only Output", upgraded_text)
        self.assertNotIn("legacy base before prompt-only", upgraded_text)

        # Second V3 upgrade pass must be 100% idempotent (0 files rewritten)
        self.assertEqual(upgrade_workflow_skills(self.flows, "universal"), 0)

    def test_prompts_include_video_parameters_aspect_and_duration_end_to_end(self):
        import uuid
        from runner import claude_bridge as bridge
        from runner import simple_prompt, video_tools
        from runner.muse import compose_request
        from runner.store import Store, ensure_prompt_video_spec, prompt_aspect, prompt_seconds

        # 1. Aspect detection from video dimensions
        self.assertEqual(video_tools.detect_aspect(1920, 1080), "16:9")
        self.assertEqual(video_tools.detect_aspect(1080, 1920), "9:16")
        self.assertEqual(video_tools.detect_aspect(1080, 1080), "1:1")
        self.assertEqual(video_tools.detect_aspect(1440, 1080), "4:3")
        self.assertEqual(video_tools.detect_aspect(1080, 1440), "3:4")

        # 2. All workflows require video specs (aspect ratio + duration) in every prompt
        self.flows.list()
        for slug in ("wildlife", "universal", "kich-ban", "thoai-phim"):
            run_prompt = self.flows.prompt(slug, "run")
            self.assertIn("THÔNG SỐ VIDEO TRONG TỪNG PROMPT", run_prompt, slug)
            self.assertIn("Aspect ratio", run_prompt, slug)

        # 3. ensure_prompt_video_spec + prompt_aspect + full-length prompt_seconds
        long_body = (
            "Snow leopard stalking a mountain goat on a steep snowy ridge, medium tracking shot, realistic like BBC. "
            + ("1. The leopard crouches low behind a grey rock. " * 14)
            + "2. It sprints uphill fast. 3. The goat leaps onto a high ledge."
        )
        self.assertGreater(len(long_body), 650)
        enriched = ensure_prompt_video_spec(long_body, aspect="9:16", duration=8)
        self.assertTrue(enriched.endswith("Aspect ratio 9:16, duration 8 seconds."))
        # Calling again is idempotent (no duplication)
        self.assertEqual(ensure_prompt_video_spec(enriched, aspect="16:9", duration=10), enriched)
        self.assertEqual(prompt_aspect(enriched), "9:16")
        self.assertEqual(prompt_seconds(enriched), 8)
        self.assertTrue(simple_prompt.is_simple(enriched), simple_prompt.problems(enriched))

        # 4. parse() + studio_prompt() inherit aspect from input/<name>_pack/video_spec.json and append specs cleanly
        pack_dir = self.home / "input" / "demo_pack"
        pack_dir.mkdir(parents=True)
        (pack_dir / "video_spec.json").write_text(
            json.dumps({"width": 1080, "height": 1920, "aspect": "9:16", "duration": 16.0}),
            encoding="utf-8",
        )
        out_dir = self.home / "output" / "demo"
        out_dir.mkdir(parents=True)
        res_file = out_dir / "hanamedia_demo.json"
        res_file.write_text(
            json.dumps({
                "scenes": [
                    {"scene": 1, "duration": 8, "prompt": "A tiger walks through dense jungle. 1. Steps over roots. 2. Looks ahead."},
                    {"scene": 2, "duration": 6, "prompt": "The tiger leaps across a stream. 1. Crouches low. 2. Jumps fast. Aspect ratio 9:16, duration 6 seconds."},
                ]
            }),
            encoding="utf-8",
        )
        parsed = bridge.parse(res_file)
        self.assertEqual(parsed["aspect"], "9:16")
        p1, p2 = [bridge.studio_prompt(s) for s in parsed["scenes"]]
        self.assertTrue(p1.endswith("Aspect ratio 9:16, duration 8 seconds."), p1)
        self.assertEqual(p2.count("Aspect ratio"), 1, p2)

        # 5. Store.enqueue extracts both aspect & duration straight from prompt text, and compose_request preserves them for Muse
        store = Store(self.home / "test.db")
        store.enqueue([p1, p2], 1, uuid.uuid4().hex)
        jobs = sorted(store.snapshot()["jobs"], key=lambda j: j["ordinal"])
        self.assertEqual([(j["aspect"], j["duration"]) for j in jobs], [("9:16", 8), ("9:16", 6)])
        muse_msg = compose_request(jobs[0]["prompt"])
        self.assertIn("Aspect ratio 9:16, duration 8 seconds.", muse_msg)

    def test_finish_joins_reader_and_closes_stdout_cleanly(self):
        import io
        import tempfile
        import threading
        from runner.workflows import pump_stream
        with tempfile.TemporaryDirectory() as tmp:
            wf = Workflows(lambda: tmp)
            log_path = Path(tmp) / "run.log"
            log = open(log_path, "w", encoding="utf-8")

            class FakeProc:
                returncode = 0
                stdout = io.StringIO("line1\n")

                def wait(self):
                    return 0

            proc = FakeProc()
            reader = threading.Thread(target=pump_stream, args=(proc.stdout, log))
            reader.start()
            wf._finish("wildlife", proc, log, "run", reader=reader)
            self.assertFalse(reader.is_alive())
            self.assertTrue(proc.stdout.closed)
            self.assertTrue(log.closed)


if __name__ == "__main__":
    unittest.main()
