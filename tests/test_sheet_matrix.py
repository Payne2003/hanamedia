"""Unit & integration tests for Contact Sheet Matrix Prompt Engine (3 frames = 1 video prompt)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from runner import agent_rules, authz
from runner.ai_providers import ProviderAdapterRegistry
from runner.sheet_matrix import (
    SheetMatrixManager,
    build_pack_matrix_manifest,
    inspect_sheets,
)
from runner.skillcenter.v3.skills_catalog import builtin_skills_v3


def _make_contact_sheet(dest: Path, *, rows: int = 3, cols: int = 6, active_groups: int = 5, partial_last: bool = False) -> Path:
    """Create a realistic HanaMedia 256x144 contact sheet with 4px black padding and distinct colored tiles."""
    tw, th, pad = 256, 144, 4
    w = cols * tw + (cols - 1) * pad
    h = rows * th + (rows - 1) * pad
    sheet = Image.new("RGB", (w, h), (0, 0, 0))
    palette = [
        (210, 60, 50),
        (50, 170, 90),
        (60, 110, 220),
        (220, 165, 45),
        (170, 75, 200),
        (65, 190, 195),
    ]
    for grp in range(active_groups):
        row = grp // 2
        half = grp % 2
        frames = 2 if (partial_last and grp == active_groups - 1) else 3
        for f_idx in range(frames):
            c = half * 3 + f_idx
            base = palette[grp % len(palette)]
            color = tuple(min(255, ch + f_idx * 15) for ch in base)
            tile = Image.new("RGB", (tw, th), color)
            x0 = c * (tw + pad)
            y0 = row * (th + pad)
            sheet.paste(tile, (x0, y0))
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest, format="JPEG", quality=92)
    return dest


class TestSheetMatrixPromptEngine(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_inspect_hanamedia_6x3_sheet_skips_trailing_black_and_preserves_partial(self):
        sheet_path = _make_contact_sheet(self.root / "pack" / "sheets" / "s01.jpg", rows=3, cols=6, active_groups=5, partial_last=True)
        (self.root / "pack" / "shots.txt").write_text(
            "1\t0.00\t4.50\t4.50\n"
            "2\t4.50\t9.20\t4.70\n"
            "3\t9.20\t15.00\t5.80\n"
            "4\t15.00\t22.50\t7.50\n"
            "5\t22.50\t25.00\t2.50\n",
            encoding="utf-8",
        )
        manifest = inspect_sheets(
            [self.root / "pack"],
            cols=6,
            rows=0,
            frames_per_prompt=3,
            slice_dir=self.root / "slices",
        )
        self.assertEqual(manifest["total_sheets"], 1)
        self.assertEqual(manifest["sheets"][0]["rows"], 3)
        self.assertEqual(manifest["sheets"][0]["padding_px"], 4)
        self.assertEqual(manifest["total_groups"], 5)

        coords = [(g["row"], g["col_start"], g["col_end"], g["valid_frames"]) for g in manifest["groups"]]
        self.assertEqual(
            coords,
            [
                (1, 1, 3, 3),
                (1, 4, 6, 3),
                (2, 1, 3, 3),
                (2, 4, 6, 3),
                (3, 1, 3, 2),
            ],
        )
        self.assertAlmostEqual(manifest["groups"][0]["duration"], 4.5, places=1)
        for g in manifest["groups"]:
            self.assertTrue(Path(g["strip_path"]).is_file())
            self.assertTrue(Path(g["first_frame_path"]).is_file())
            self.assertEqual(g["sheet_path"], str(sheet_path.resolve()))

    def test_generate_all_prompts_1_to_1_with_continuity_and_clean_output(self):
        reg = ProviderAdapterRegistry(self.root / "data")
        mgr = SheetMatrixManager(self.root / "data", provider_registry=reg)

        seen_user_prompts: list[str] = []
        seen_images: list[int] = []

        def fake_list_providers():
            return [{"provider_id": "gemini", "name": "Google Gemini API", "available": True, "model": "gemini-2.5-flash"}]

        def fake_invoke(group, *, system_prompt, user_prompt, image_bytes=None, timeout_sec=75, allow_network=False, provider_override=None):
            idx = len(seen_user_prompts) + 1
            seen_user_prompts.append(user_prompt)
            seen_images.append(len(image_bytes or b""))
            payload_obj = {
                "prompt": (
                    f"SCENE {idx} | Duration 8s | Snow leopard on a steep rocky ridge, medium tracking shot, realistic like BBC. "
                    f"1. The snow leopard crouches low in frame one of cell {idx}. "
                    f"2. It lunges forward rapidly across the rocks. "
                    f"3. Dust flies as it lands cleanly."
                ),
                "best_ref_frame": 2,
                "subject": "snow leopard",
                "action_summary": f"leopard leaps across ridge in scene {idx}",
                "camera": "medium tracking shot",
            }
            return {
                "ok": True,
                "provider_id": "gemini",
                "content": json.dumps(payload_obj),
                "parsed": payload_obj,
            }

        # Place the sheet inside workspace/input/leopard_pack/sheets/ to test auto input cleanup + ScriptReview Reviewing!
        ws = self.root / "HanaMedia"
        pack_sheet = _make_contact_sheet(ws / "input" / "leopard_pack" / "sheets" / "s01.jpg", rows=2, cols=6, active_groups=4)
        (ws / "input" / "leopard.mp4").write_bytes(b"fake-video")
        (ws / "input" / "leopard_cuts.txt").write_text("4.0\n8.0\n", encoding="utf-8")

        from runner.skillcenter.script_review import ScriptReview
        review = ScriptReview(lambda: ws)

        with mock.patch.object(reg, "list_providers", side_effect=fake_list_providers), \
             mock.patch.object(reg, "invoke_structured", side_effect=fake_invoke):
            st = mgr.start_generate(
                [pack_sheet],
                cols=6,
                rows=0,
                frames_per_prompt=3,
                provider="auto",
                style_hint="BBC wildlife documentary",
                project_name="Leopard Sheet",
                output_root=ws / "output",
                workspace_root=ws,
                on_review_register=lambda p: review.require(p, "Reviewing", actor="sheet_matrix"),
                background=False,
            )

        self.assertEqual(st["status"], "completed")
        self.assertEqual(st["total"], 4)
        self.assertEqual(st["done"], 4)
        self.assertEqual(st["failed"], 0)
        self.assertEqual(st["review_state"], "Reviewing")
        self.assertTrue(all(sz > 500 for sz in seen_images))
        self.assertIn("Continuity from previous scene", seen_user_prompts[1])

        out_json = Path(st["output_json"])
        out_txt = Path(st["output_txt"])
        self.assertTrue(out_json.is_file())
        self.assertTrue(out_txt.is_file())
        self.assertEqual(review.status(out_json), "Reviewing")  # Bắt buộc ở trạng thái Chưa duyệt!

        # Verify every scene carries its auto-extracted reference image inside output/<slug>/anh-tham-chieu/
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(len(data["scenes"]), 4)
        for idx, sc in enumerate(data["scenes"], start=1):
            self.assertNotIn("SCENE ", sc["prompt"])
            self.assertNotIn("Duration 8s", sc["prompt"])
            self.assertEqual(sc["best_ref_frame"], 2)
            self.assertEqual(sc["images"], [f"anh-tham-chieu/scene_{idx:03d}.jpg"])
            self.assertTrue((out_json.parent / sc["images"][0]).is_file())

        # Verify processed input project was deleted permanently and input-done/ was NEVER created!
        self.assertFalse((ws / "input" / "leopard.mp4").exists())
        self.assertFalse((ws / "input" / "leopard_pack").exists())
        self.assertFalse((ws / "input-done").exists())
        self.assertEqual(len(out_txt.read_text(encoding="utf-8").strip().splitlines()), 4)

    def test_refuses_fake_prompts_when_no_provider_available(self):
        sheet_path = _make_contact_sheet(self.root / "s01.jpg", rows=1, cols=6, active_groups=2)
        reg = ProviderAdapterRegistry(self.root / "data_empty")
        mgr = SheetMatrixManager(self.root / "data_empty", provider_registry=reg)
        with mock.patch.object(reg, "list_providers", return_value=[]):
            with self.assertRaises(ValueError) as ctx:
                mgr.start_generate([sheet_path], background=False)
        self.assertIn("AI Provider", str(ctx.exception))

    def test_pack_matrix_manifest_skill_catalog_and_rbac(self):
        shots = [(i * 4.0, (i + 1) * 4.0) for i in range(16)]
        mf = build_pack_matrix_manifest(shots, sheet_scenes=14)
        self.assertEqual(mf["total_groups"], 16)
        self.assertEqual(mf["groups"][0]["sheet"], "s01.jpg")
        self.assertEqual((mf["groups"][0]["row"], mf["groups"][0]["col_start"], mf["groups"][0]["col_end"]), (1, 1, 3))
        self.assertEqual((mf["groups"][1]["row"], mf["groups"][1]["col_start"], mf["groups"][1]["col_end"]), (1, 4, 6))
        self.assertEqual(mf["groups"][14]["sheet"], "s02.jpg")
        self.assertEqual((mf["groups"][14]["row"], mf["groups"][14]["col_start"], mf["groups"][14]["col_end"]), (1, 1, 3))

        # Built-in V3/V4 skills & workflow bridge: ALL skills upgraded with combined Deep 3-Image Matrix Prompting
        from runner.skillcenter.v3 import workflow_bridge
        from hanaqt.pages.agents import AgentsPage

        self.assertFalse(hasattr(AgentsPage, "_build_sheet_matrix"))
        skills = builtin_skills_v3()
        ids = {s["skill_id"] for s in skills}
        self.assertIn("sheet-matrix-prompt-v3", ids)
        for sk in skills:
            self.assertIn(sk["version"], ("3.1.0", "4.1.0"), f"{sk['skill_id']} not upgraded: {sk['version']}")
            self.assertIn("3-Image Matrix", sk["instructions"], f"{sk['skill_id']} missing 3-Image Matrix upgrade")
            self.assertIn("Frame 1", sk["instructions"])
            self.assertIn("Frame 2", sk["instructions"])
            self.assertIn("Frame 3", sk["instructions"])

        for wname, (ver, sids, _note) in workflow_bridge.WORKFLOW_SKILL_UPGRADES.items():
            self.assertIn(ver, ("3.1.0", "4.1.0"), f"Workflow skill {wname} version not bumped")
            self.assertIn("sheet-matrix-prompt-v3", sids, f"Workflow skill {wname} missing sheet-matrix-prompt-v3")
        for cname, (ver, sids, _note) in workflow_bridge.CATEGORY_UPGRADES.items():
            self.assertIn(ver, ("3.1.0", "4.1.0"), f"Category {cname} version not bumped")
            self.assertIn("sheet-matrix-prompt-v3", sids, f"Category {cname} missing sheet-matrix-prompt-v3")

        self.assertIn("sheet_matrix", agent_rules.BLOCKS)
        for role in ("analyst", "writer", "conductor", "prompt"):
            self.assertIn("Ma trận 3 ảnh", agent_rules.render(role))
        self.assertEqual(authz.required_permission("POST", "/api/settings/muse-proxy"), "create_jobs")
        self.assertEqual(authz.required_permission("POST", "/api/video-review/settings"), "create_jobs")


if __name__ == "__main__":
    unittest.main()
