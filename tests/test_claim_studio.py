"""Claim Studio bước 1: dự án trên đĩa và bộ ghép prompt (port từ plugin claim-studio)."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from runner.claim_studio import prompts
from runner.claim_studio.project import Project, ProjectError, safe_project_name

MAU = Path(__file__).resolve().parent / "fixtures" / "claim_mau.json"


def _png(path: Path, payload: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.project = Project.open_or_create(self.root, "Chuyến đò cuối cùng")
        self.src = self.root / "src"
        self.src.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_creates_folders_with_vietnamese_name(self):
        self.assertTrue((self.root / "Chuyến đò cuối cùng" / "Ảnh").is_dir())
        self.assertTrue((self.root / "Chuyến đò cuối cùng" / "Video").is_dir())
        self.assertTrue((self.root / "Chuyến đò cuối cùng" / "Prompt").is_dir())

    def test_safe_name_strips_windows_characters_and_reserved_names(self):
        self.assertEqual(safe_project_name('a<b>:c"d'), "a b c d")
        self.assertEqual(safe_project_name("CON"), "CON (kịch bản)")
        with self.assertRaises(ProjectError):
            safe_project_name("   ")

    def test_save_scene_uses_scene_number_as_name(self):
        tep = _png(self.src / "tep_vua_tai.png", b"anh-1")
        saved = self.project.save(1, tep)
        self.assertEqual(saved.name, "1.png")
        self.assertTrue(self.project.has_image(1))
        self.assertEqual(self.project.missing_scenes(3), [2, 3])

    def test_same_file_cannot_be_used_for_two_scenes(self):
        tep = _png(self.src / "a.png", b"cung-noi-dung")
        self.project.save(1, tep)
        with self.assertRaises(ProjectError):
            self.project.save(2, tep)

    def test_existing_scene_needs_replace_and_old_copy_is_archived(self):
        self.project.save(3, _png(self.src / "v1.png", b"v1"))
        with self.assertRaises(ProjectError):
            self.project.save(3, _png(self.src / "v2.png", b"v2"))
        self.project.save(3, _png(self.src / "v2.png", b"v2"), replace=True)
        archived = list((self.project.path / "Bản cũ" / "Ảnh").iterdir())
        self.assertEqual([f.name for f in archived], ["3 (1).png"])
        self.assertEqual((self.project.path / "Ảnh" / "3.png").read_bytes(), b"v2")

    def test_check_reports_scene_above_total_and_bad_names(self):
        self.project.save(2, _png(self.src / "x.png", b"x"))
        _png(self.project.path / "Ảnh" / "ghi chu.png", b"y")
        result = self.project.check(total=1)
        self.assertTrue(any("vượt quá 1" in e for e in result.errors))
        self.assertTrue(any("tên phải là số cảnh" in e for e in result.errors))

    def test_unsupported_extension_and_empty_file_are_rejected(self):
        empty = self.src / "rong.png"
        empty.write_bytes(b"")
        with self.assertRaises(ProjectError):
            self.project.save(1, empty)
        txt = _png(self.src / "a.txt", b"x")
        with self.assertRaises(ProjectError):
            self.project.save(1, txt)


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(MAU.read_text(encoding="utf-8"))

    def test_style_and_character_blocks_are_verbatim_in_every_scene(self):
        scenes, _ = prompts.build_scenes(self.data)
        for scene in scenes:
            self.assertIn(self.data["style"].rstrip("."), scene.image_prompt)
            self.assertIn("No text, no captions, no logo, no watermark", scene.image_prompt)

    def test_clip_length_rounds_up_to_veo_lengths(self):
        scenes, total = prompts.build_scenes(self.data)
        self.assertEqual([s.clip_seconds for s in scenes], [4, 4])
        # Cảnh 1 ghi giay=4; cảnh 2 không ghi, tự tính từ số từ (11 từ / 3.5 → 4 giây).
        self.assertEqual(total, 4 + 4)

    def test_too_long_line_is_reported_not_guessed(self):
        bad = copy.deepcopy(self.data)
        del bad["canh"][0]["giay"]
        bad["canh"][0]["loi"] = " ".join(["từ"] * 30)
        with self.assertRaises(ProjectError) as ctx:
            prompts.build_scenes(bad)
        self.assertIn("hãy chia thành hai cảnh", str(ctx.exception))

    def test_unknown_character_code_is_reported(self):
        bad = copy.deepcopy(self.data)
        bad["canh"][0]["nhan_vat"] = ["KHONG_CO"]
        with self.assertRaises(ProjectError) as ctx:
            prompts.build_scenes(bad)
        self.assertIn("KHONG_CO", str(ctx.exception))

    def test_export_writes_all_six_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            prompts.export(self.data, Path(tmp))
            names = sorted(p.name for p in Path(tmp).iterdir())
        self.assertEqual(names, ["00_tong_hop.md", "01_prompt_anh.txt", "02_prompt_video.txt",
                                 "03_loi_doc.txt", "04_phu_de.srt", "05_bang_canh.csv"])


if __name__ == "__main__":
    unittest.main()
