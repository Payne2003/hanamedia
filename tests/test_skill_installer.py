"""Skill Installer + đồng bộ có bảo vệ + kiểm tra môi trường (giả lập, không cài / không gọi engine thật)."""
import json
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from runner.skillcenter import installer
from runner.skillcenter.registry import Registry
from runner.workflows import Workflows, WorkflowError


def skill_text(name, body="Nội dung."):
    return f'---\nname: "{name}"\ndescription: "Mô tả {name}"\n---\n# {name}\n{body}\n'


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "HanaMedia"
        self.user = self.base / "user"
        self.user.mkdir()
        self.patch = mock.patch("pathlib.Path.home", return_value=self.user)
        self.patch.start()
        self.flows = Workflows(lambda: self.home)
        self.flows.save({"name": "Thu"})

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def make_zip(self, entries, name="k.zip"):
        path = self.base / name
        with zipfile.ZipFile(path, "w") as z:
            for member, data in entries.items():
                if isinstance(data, zipfile.ZipInfo):
                    z.writestr(data, "x")
                else:
                    z.writestr(member, data)
        return path

    def test_zip_traversal_symlink_and_bomb_are_rejected(self):
        evil = self.make_zip({"../../evil/SKILL.md": skill_text("evil")})
        with self.assertRaises(installer.InstallError):
            installer.collect(evil)
        self.assertFalse((self.base / "evil").exists())
        # tiền tố giống thư mục đích (lỗi cũ: so khớp chuỗi đầu) cũng bị chặn
        sibling = self.make_zip({"../x-sibling/SKILL.md": skill_text("s")}, "s.zip")
        with self.assertRaises(installer.InstallError):
            installer.safe_extract(sibling, self.base / "out" / "x")
        info = zipfile.ZipInfo("link/SKILL.md")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        link = self.make_zip({"link/SKILL.md": info}, "l.zip")
        with self.assertRaises(installer.InstallError):
            installer.collect(link)
        bomb = self.base / "b.zip"
        with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("big/SKILL.md", skill_text("big") + "0" * 3_000_000)
        with self.assertRaises(installer.InstallError):
            installer.collect(bomb)
        with self.assertRaises(installer.InstallError):
            installer.collect(self.base / "khong-co")

    def test_import_to_staging_validates_and_never_touches_live(self):
        registry = Registry(lambda: self.home)
        live = self.home / "workflows" / "thu" / "skills" / "writer"
        live.mkdir(parents=True)
        (live / "SKILL.md").write_text(skill_text("writer", "Bản đang dùng."), encoding="utf-8")
        registry.scan()
        archive = self.make_zip({"writer/SKILL.md": skill_text("writer", "Bản mới."),
                                 "secret/SKILL.md": skill_text("secret", "token = abcdefghijklmnop"),
                                 "nodesc/SKILL.md": '---\nname: "nodesc"\n---\nThiếu mô tả',
                                 "exe/SKILL.md": skill_text("exe"), "exe/run.exe": "MZ"})
        result = installer.import_to_staging(registry, "thu", archive, "dev")
        self.assertEqual([i["name"] for i in result["imported"]], ["writer"])
        failed = {e["name"]: " ".join(e["errors"]) for e in result["errors"]}
        self.assertIn("thông tin xác thực", failed["secret"])
        self.assertIn("description", failed["nodesc"])
        self.assertIn("run.exe", failed["exe"])
        self.assertIn("Bản đang dùng", (live / "SKILL.md").read_text(encoding="utf-8"))
        cand = registry.candidate(result["imported"][0]["candidate"])
        self.assertEqual(cand["state"], "Draft")

    def test_legacy_import_refuses_silent_overwrite(self):
        src = self.base / "src" / "writer"
        src.mkdir(parents=True)
        (src / "SKILL.md").write_text(skill_text("writer", "v1"), encoding="utf-8")
        self.assertEqual(self.flows.import_skills("thu", src), ["writer"])
        self.assertEqual(self.flows.import_skills("thu", src), ["writer"])  # giống hệt: không sao
        (src / "SKILL.md").write_text(skill_text("writer", "v2"), encoding="utf-8")
        with self.assertRaises(WorkflowError):
            self.flows.import_skills("thu", src)
        target = self.home / "workflows" / "thu" / "skills" / "writer" / "SKILL.md"
        self.assertIn("v1", target.read_text(encoding="utf-8"))
        self.flows.import_skills("thu", src, overwrite=True)
        self.assertIn("v2", target.read_text(encoding="utf-8"))
        versions = Registry(lambda: self.home).versions("thu/writer")
        self.assertTrue(versions)  # bản cũ được chụp lại trước khi ghi đè

    def test_sync_protects_user_edits_and_resolves_conflicts(self):
        live = self.home / "workflows" / "thu" / "skills" / "writer"
        live.mkdir(parents=True)
        (live / "SKILL.md").write_text(skill_text("writer", "v1"), encoding="utf-8")
        done = self.flows.sync("thu")
        self.assertEqual(done, {"claude": 1, "codex": 1, "gemini": 1, "zip": 1})
        claude = self.home / ".claude" / "skills" / "writer"
        agents = self.home / ".agents" / "skills" / "writer"
        gemini = self.home / ".gemini" / "skills" / "writer"
        legacy = self.user / ".codex" / "skills" / "writer"
        for path in (claude, agents, gemini, legacy):
            self.assertTrue((path / "SKILL.md").is_file(), path)
        # người dùng sửa tay bản Claude Code; bản nguồn cũng đổi
        (claude / "SKILL.md").write_text(skill_text("writer", "SỬA TAY"), encoding="utf-8")
        (live / "SKILL.md").write_text(skill_text("writer", "v2"), encoding="utf-8")
        self.flows.sync("thu")
        self.assertIn("SỬA TAY", (claude / "SKILL.md").read_text(encoding="utf-8"))  # không bị ghi đè
        self.assertIn("v2", (agents / "SKILL.md").read_text(encoding="utf-8"))       # chỗ khác vẫn cập nhật
        state_path = self.home / "skillcenter" / "sync.json"
        conflicts = json.loads(state_path.read_text(encoding="utf-8"))["conflicts"]
        self.assertIn(str(claude), conflicts)
        statuses = {(r["target"], r["status"]) for r in self.flows.last_sync}
        self.assertIn(("claude", "conflict"), statuses)
        report = installer.verify(state_path, [live], self.flows.sync_targets())
        self.assertFalse(next(r for r in report if r["target"] == "claude")["ok"])
        # giữ bản sửa tay: ghim, các lần sau không đụng
        installer.resolve(state_path, self.home / "skillcenter" / "backups", str(claude), "keep_mine")
        (live / "SKILL.md").write_text(skill_text("writer", "v3"), encoding="utf-8")
        self.flows.sync("thu")
        self.assertIn("SỬA TAY", (claude / "SKILL.md").read_text(encoding="utf-8"))
        # bỏ ghim → đồng bộ lại; sửa tay lần nữa rồi chọn dùng bản nguồn (có sao lưu)
        installer.resolve(state_path, self.home / "skillcenter" / "backups", str(claude), "unpin")
        self.flows.sync("thu")
        self.assertIn("v3", (claude / "SKILL.md").read_text(encoding="utf-8"))
        (claude / "SKILL.md").write_text(skill_text("writer", "SỬA LẦN 2"), encoding="utf-8")
        self.flows.sync("thu")
        resolved = installer.resolve(state_path, self.home / "skillcenter" / "backups", str(claude), "use_source")
        self.assertIn("v3", (claude / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("SỬA LẦN 2", (Path(resolved["backup"]) / "SKILL.md").read_text(encoding="utf-8"))
        self.assertTrue(all(r["ok"] for r in installer.verify(state_path, [live], self.flows.sync_targets())))

    def test_preexisting_copy_without_record_is_a_conflict(self):
        live = self.home / "workflows" / "thu" / "skills" / "writer"
        live.mkdir(parents=True)
        (live / "SKILL.md").write_text(skill_text("writer", "nguồn"), encoding="utf-8")
        old = self.home / ".claude" / "skills" / "writer"
        old.mkdir(parents=True)
        (old / "SKILL.md").write_text(skill_text("writer", "bản cũ người dùng"), encoding="utf-8")
        self.flows.sync("thu")
        self.assertIn("bản cũ người dùng", (old / "SKILL.md").read_text(encoding="utf-8"))

    def test_environment_check_reports_missing_tools(self):
        which = lambda name: {"python3": "/usr/bin/python3", "git": "/usr/bin/git"}.get(name)

        class Done:
            returncode, stdout, stderr = 0, "v1.0", ""
        with mock.patch("runner.skillcenter.installer.subprocess.run", return_value=Done()), \
                mock.patch("runner.video_tools.ffmpeg", return_value="/x/ffmpeg"), \
                mock.patch("runner.agent_cli.candidates", return_value=[]):
            env = installer.environment(which=which, run=lambda *a, **k: Done(), check_login=False)
        checks = {c["key"]: c for c in env["checks"]}
        self.assertTrue(checks["python"]["ok"])
        self.assertFalse(checks["node"]["ok"])
        self.assertTrue(checks["git"]["ok"])
        self.assertTrue(checks["ffmpeg"]["ok"])
        self.assertFalse(checks["claude"]["ok"])
        self.assertFalse(env["ready"])  # chưa có Claude Code lẫn Codex
        from runner import agent_cli
        self.assertIn("OpenJS.NodeJS.LTS", agent_cli.INSTALL["node"]["nt"])
        self.assertIn("Git.Git", agent_cli.INSTALL["git"]["nt"])

    def test_pinned_keep_mine_survives_source_disabled_and_non_pinned_backs_up(self):
        registry = Registry(lambda: self.home)
        live = self.home / "workflows" / "thu" / "skills" / "writer"
        live.mkdir(parents=True)
        (live / "SKILL.md").write_text(skill_text("writer", "v1"), encoding="utf-8")
        registry.scan()
        self.flows.sync("thu")

        claude = self.home / ".claude" / "skills" / "writer"
        agents = self.home / ".agents" / "skills" / "writer"
        state_path = self.home / "skillcenter" / "sync.json"
        backups_root = self.home / "skillcenter" / "backups"

        # Người dùng sửa bản Claude Code và chọn keep_mine (ghim)
        (claude / "SKILL.md").write_text(skill_text("writer", "BẢN SỬA TAY QUAN TRỌNG"), encoding="utf-8")
        (live / "SKILL.md").write_text(skill_text("writer", "v2"), encoding="utf-8")
        self.flows.sync("thu")
        installer.resolve(state_path, backups_root, str(claude), "keep_mine")

        # Chuyển nguồn sang Disabled rồi đồng bộ lại: bản ghim PHẢI còn nguyên, bản không ghim sao lưu trước khi gỡ!
        registry.set_live_state("thu/writer", "Disabled", "admin")
        report = installer.sync_skills([live], self.flows.sync_targets(), state_path, backups_root, workflow="thu")
        claude_row = next(r for r in report if r["target"] == "claude")
        agents_row = next(r for r in report if r["target"] == "codex")
        self.assertEqual(claude_row["status"], "pinned")
        self.assertTrue((claude / "SKILL.md").is_file())
        self.assertIn("BẢN SỬA TAY QUAN TRỌNG", (claude / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(agents_row["status"], "removed")
        self.assertFalse(agents.exists())
        self.assertTrue(Path(agents_row["backup"]).is_dir())
        self.assertIn("v2", (Path(agents_row["backup"]) / "SKILL.md").read_text(encoding="utf-8"))

    def test_copy_containment_and_rollback_preserves_target(self):
        src = self.base / "src_rb" / "writer"
        src.mkdir(parents=True)
        (src / "SKILL.md").write_text(skill_text("writer", "new"), encoding="utf-8")
        managed_root = self.base / "managed"
        outside = self.base / "outside" / "writer"
        with self.assertRaises(installer.InstallError):
            installer._copy(src, outside, allowed_base=managed_root)

        dst = managed_root / "writer"
        dst.mkdir(parents=True)
        (dst / "SKILL.md").write_text(skill_text("writer", "existing"), encoding="utf-8")
        real_move = installer.shutil.move
        calls = {"n": 0}

        def fail_second_move(a, b):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("disk full")
            return real_move(a, b)

        with (
            mock.patch("runner.skillcenter.installer.shutil.move", side_effect=fail_second_move),
            self.assertRaises(OSError),
        ):
            installer._copy(src, dst, allowed_base=managed_root)
        # Bản cũ được khôi phục nguyên vẹn sau khi move hỏng!
        self.assertIn("existing", (dst / "SKILL.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
