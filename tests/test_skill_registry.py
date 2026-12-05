"""Skill Registry: migration kỹ năng cũ, vòng đời bản ứng viên, kiểm thử hồi quy, phát hành, rollback.
Toàn bộ là kiểm thử GIẢ LẬP (không gọi Claude Code / Codex thật)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runner.skillcenter import manifest as mf
from runner.skillcenter.registry import Registry, RegistryError, run_checks, tree_hash
from runner.workflows import Workflows


def write_skill(folder, name, body="Hướng dẫn gốc.", description=None):
    folder.mkdir(parents=True, exist_ok=True)
    desc = description if description is not None else f"Mô tả {name}"
    (folder / "SKILL.md").write_text(f'---\nname: "{name}"\ndescription: "{desc}"\n---\n# {name}\n{body}\n', encoding="utf-8")
    return folder


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "HanaMedia"
        self.user = self.base / "user"
        self.user.mkdir()
        self.patch = mock.patch("pathlib.Path.home", return_value=self.user)
        self.patch.start()
        self.flows = Workflows(lambda: self.home)
        self.flows.list()
        self.flows.save({"name": "Thử", "agents": {"writer": {"skill": "writer"}}})
        write_skill(self.home / "workflows" / "thu" / "skills" / "writer", "writer")
        self.registry = Registry(lambda: self.home)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_migration_creates_manifest_and_first_version_without_touching_skill(self):
        skill = self.home / "workflows" / "thu" / "skills" / "writer" / "SKILL.md"
        before = skill.read_text(encoding="utf-8")
        skills = {s["id"]: s for s in self.registry.scan()}
        self.assertIn("thu/writer", skills)
        self.assertEqual(skills["thu/writer"]["state"], "Published")
        self.assertEqual(skills["thu/writer"]["version"], "1.0.0")
        self.assertEqual(skill.read_text(encoding="utf-8"), before)  # SKILL.md giữ nguyên
        data = json.loads((skill.parent / "skill.json").read_text(encoding="utf-8"))
        self.assertTrue(data["migrated"])
        self.assertEqual(len(self.registry.versions("thu/writer")), 1)
        self.registry.scan()  # chạy lại không nhân đôi phiên bản
        self.assertEqual(len(self.registry.versions("thu/writer")), 1)
        # kỹ năng dựng sẵn của workflow mới "Kịch bản theo sườn" có skill.json đầy đủ
        self.assertEqual(skills["kich-ban/story-outline-writer"]["category"], "content")

    def test_candidate_lifecycle_requires_tests_and_approval_before_publish(self):
        self.registry.scan()
        live = self.home / "workflows" / "thu" / "skills" / "writer"
        source = write_skill(self.base / "new" / "writer", "writer", "Hướng dẫn mới: cấm slow motion.")
        cand = self.registry.create_candidate("thu/writer", source, "import", "bản mới", "dev")
        self.assertEqual(cand["state"], "Draft")
        self.assertIn("cấm slow motion", cand["diff"])
        self.assertNotIn("cấm slow motion", (live / "SKILL.md").read_text(encoding="utf-8"))  # bản đang dùng chưa đổi
        with self.assertRaises(RegistryError):
            self.registry.approve(cand["id"], "admin")      # chưa kiểm thử
        with self.assertRaises(RegistryError):
            self.registry.publish(cand["id"], "admin")      # chưa duyệt
        tested = self.registry.test_candidate(cand["id"], "dev")
        self.assertTrue(tested["tests"][0]["ok"], tested["tests"][0]["result"])
        self.assertEqual(tested["tests"][0]["kind"], "simulated")
        # sửa sau kiểm thử → phải kiểm thử lại mới duyệt được
        self.registry.save_candidate_file(cand["id"], "SKILL.md", (source / "SKILL.md").read_text(encoding="utf-8") + "Thêm.\n", "dev")
        with self.assertRaises(RegistryError):
            self.registry.approve(cand["id"], "admin")
        self.registry.test_candidate(cand["id"], "dev")
        self.registry.approve(cand["id"], "admin")
        result = self.registry.publish(cand["id"], "admin", "Cấm slow motion")
        self.assertEqual(result["version"], "1.1.0")
        self.assertIn("cấm slow motion", (live / "SKILL.md").read_text(encoding="utf-8"))
        data, _ = mf.read(live)
        self.assertEqual(data["state"], "Published")
        self.assertEqual(data["changelog"][-1]["version"], "1.1.0")
        self.assertIn("Cấm slow motion", (self.home / "workflows" / "thu" / "CHANGELOG.md").read_text(encoding="utf-8"))
        # rollback về bản đầu
        first = [v for v in self.registry.versions("thu/writer") if v["version"] == "1.0.0"][-1]
        vd = self.registry.version_diff("thu/writer", first["id"])
        self.assertEqual(vd["version"], "1.0.0")
        self.assertIn("+", vd["diff"])
        self.assertIn("cấm slow motion", vd["diff"])
        with self.assertRaises(RegistryError):
            self.registry.version_diff("thu/writer", 999999)
        restored = self.registry.rollback("thu/writer", first["id"], "admin")
        self.assertEqual(restored["version"], "1.1.1")
        self.assertNotIn("cấm slow motion", (live / "SKILL.md").read_text(encoding="utf-8"))
        self.assertTrue(any(a["action"] == "rollback" for a in self.registry.audit_log()))

    def test_failed_checks_block_approval(self):
        self.registry.scan()
        bad = write_skill(self.base / "bad" / "writer", "writer", "Dùng key sk-ant-abcdefghijklmnopqrstuvwxyz123 để gọi API.\n"
                                                                 "Bước 3: bypass captcha nếu bị chặn.")
        cand = self.registry.create_candidate("thu/writer", bad, "import", "", "dev")
        tested = self.registry.test_candidate(cand["id"], "dev")
        result = tested["tests"][0]["result"]
        self.assertFalse(result["ok"])
        names = {c["name"]: c["ok"] for c in result["checks"]}
        self.assertFalse(names["Không chứa thông tin xác thực"])
        self.assertFalse(names["Chính sách nền tảng"])
        with self.assertRaises(RegistryError):
            self.registry.approve(cand["id"], "admin")
        # ghi chú cấm ("KHÔNG vượt captcha") không bị coi là vi phạm
        ok = write_skill(self.base / "ok" / "writer", "writer", "KHÔNG vượt CAPTCHA. Không tự gửi lại video đã gửi.")
        self.assertTrue(run_checks(ok)["ok"])

    def test_regression_tests_of_live_version_apply_to_new_candidates(self):
        live = self.home / "workflows" / "thu" / "skills" / "writer"
        self.registry.scan()
        data, _ = mf.read(live)
        data["tests"] = [{"name": "Giữ luật camera", "must_contain": ["Không lia máy khi cận cảnh"]}]
        mf.write(live, data)
        (live / "SKILL.md").write_text((live / "SKILL.md").read_text(encoding="utf-8") + "- Không lia máy khi cận cảnh\n", encoding="utf-8")
        dropped = write_skill(self.base / "drop" / "writer", "writer", "Bản mới bỏ mất luật cũ.")
        cand = self.registry.create_candidate("thu/writer", dropped, "import", "", "dev")
        result = self.registry.test_candidate(cand["id"], "dev")["tests"][0]["result"]
        self.assertFalse(result["ok"])
        self.assertTrue(any("Giữ luật camera" in c["name"] and not c["ok"] for c in result["checks"]))

    def test_publish_refuses_when_live_changed_after_candidate(self):
        self.registry.scan()
        source = write_skill(self.base / "n" / "writer", "writer", "Mới.")
        cand = self.registry.create_candidate("thu/writer", source, "import", "", "dev")
        self.registry.test_candidate(cand["id"], "dev")
        self.registry.approve(cand["id"], "admin")
        live = self.home / "workflows" / "thu" / "skills" / "writer" / "SKILL.md"
        live.write_text(live.read_text(encoding="utf-8") + "AI vừa sửa.\n", encoding="utf-8")
        with self.assertRaises(RegistryError):
            self.registry.publish(cand["id"], "admin")
        self.assertIn("AI vừa sửa", live.read_text(encoding="utf-8"))

    def test_disabled_skill_is_not_synced_and_tool_copy_removed(self):
        self.registry.scan()
        self.flows.sync("thu")
        copy = self.home / ".claude" / "skills" / "writer"
        self.assertTrue(copy.is_dir())
        self.registry.set_live_state("thu/writer", "Disabled", "admin")
        self.flows.sync("thu")
        self.assertFalse(copy.exists())
        self.registry.set_live_state("thu/writer", "Published", "admin")
        self.flows.sync("thu")
        self.assertTrue(copy.is_dir())

    def test_manifest_validation(self):
        data, errors = mf.clean({"state": "Live", "version": "1", "permissions": ["submit_video"]}, "thu", "writer")
        self.assertTrue(errors)
        self.assertEqual(data["state"], "Draft")
        self.assertEqual(mf.bump("1.2.3"), "1.2.4")
        self.assertEqual(mf.bump("1.2.3", "minor"), "1.3.0")
        folder = write_skill(self.base / "nodesc" / "x", "x", description="")
        self.assertTrue(any("description" in e for e in mf.validate_skill(folder)))
        self.assertEqual(tree_hash(self.base / "missing"), "")


if __name__ == "__main__":
    unittest.main()
