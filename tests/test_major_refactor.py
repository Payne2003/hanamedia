"""Comprehensive verification tests for HanaMedia Major Refactoring & AI Content Studio Upgrade."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class MajorRefactorRemovalAndMigrationTests(unittest.TestCase):
    def test_editor_and_proxy_store_files_permanently_removed(self):
        removed = [
            ROOT / "runner" / "editor",
            ROOT / "hanaqt" / "studio",
            ROOT / "hanaqt" / "pages" / "editor.py",
            ROOT / "hanaqt" / "pages" / "editor_widgets.py",
            ROOT / "proxy_store_server",
            ROOT / "runner" / "proxy_store_client.py",
            ROOT / "hanaqt" / "pages" / "proxy.py",
            ROOT / "requirements-computer-use.txt",
        ]
        for path in removed:
            self.assertFalse(path.exists(), f"Deprecated path still exists: {path}")

        # Network proxy configuration and AI video generation MUST remain intact
        self.assertTrue((ROOT / "runner" / "proxy_profiles.py").is_file())
        self.assertTrue((ROOT / "runner" / "proxy_bridge.py").is_file())
        self.assertTrue((ROOT / "runner" / "muse.py").is_file())
        self.assertTrue((ROOT / "runner" / "veo_api.py").is_file())

    def test_safe_legacy_backup_and_schema_v5_migration(self):
        from runner.db_schema import integrity_check, migrate_remove_legacy_features
        from runner.store import Store

        tmp = Path(tempfile.mkdtemp(prefix="hana-mig-"))
        try:
            legacy_ed = tmp / "editor"
            legacy_ed.mkdir()
            (legacy_ed / "old_proj.json").write_text('{"name":"old"}', encoding="utf-8")

            store = Store(tmp / "studio.sqlite3")
            store.save_setting("proxy_store_url", "https://legacy-store.example")
            store.save_setting("keep_me", "preserved-value")

            res1 = migrate_remove_legacy_features(tmp, store)
            self.assertTrue(res1["migrated"])
            self.assertFalse(legacy_ed.exists())
            self.assertIsNone(store.setting("proxy_store_url"))
            self.assertEqual(store.setting("keep_me"), "preserved-value")
            self.assertTrue((tmp / "backups" / "pre_content_studio_v5" / "editor" / "old_proj.json").is_file())
            self.assertTrue((tmp / "backups" / "pre_content_studio_v5" / "deprecated_settings.json").is_file())

            # Second run must be idempotent
            res2 = migrate_remove_legacy_features(tmp, store)
            self.assertFalse(res2["migrated"])
            self.assertTrue(res2["already_done"])

            with store.connect() as db:
                chk = integrity_check(db)
            self.assertTrue(chk["ok"])
            self.assertEqual(chk["schema_versions"].get("studio"), 5)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ScriptStudioAndWorkflowLinkageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hana-ss-"))
        from runner.store import Store
        from runner.script_studio import ScriptStudioService

        self.store = Store(self.tmp / "studio.sqlite3")
        self.svc = ScriptStudioService(self.store)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_presets_pipeline_isolation_versions_and_handoff(self):
        self.assertEqual(len(self.svc.presets()), 10)
        self.assertEqual(len(self.svc.pipeline_steps()), 21)

        p1 = self.svc.create_project("Kịch bản Wildlife", preset_id="wildlife_documentary")
        p2 = self.svc.create_project("Kịch bản Engineering", preset_id="mega_engineering")
        self.assertNotEqual(p1["project_id"], p2["project_id"])
        self.assertEqual(p1["config"]["genre"], "Documentary")
        self.assertEqual(p2["config"]["genre"], "Engineering Documentary")

        # Smart skill routing never dumps all skills
        routed = self.svc.route_skills("wildlife_documentary", "Viết kịch bản và kiểm tra nhất quán")
        self.assertGreaterEqual(len(routed), 2)
        self.assertLessEqual(len(routed), 6)
        self.assertNotIn("video-editing-v3", [s["skill_id"] for s in routed])

        # Upsert scene + version snapshot + restore
        p1 = self.svc.upsert_scene(p1["project_id"], {
            "chapter_index": 1,
            "scene_index": 1,
            "title": "Eagle Dawn",
            "narration": "At sunrise in 1998 the eagle dives at 120 km/h.",
            "camera_direction": "Telephoto tracking shot",
            "duration_seconds": 6,
            "image_prompt": "Golden eagle perched on alpine cliff at sunrise, 200mm telephoto",
            "video_prompt": "Golden eagle spreads wings and dives off sunlit cliff, smooth telephoto tracking",
        })
        self.assertEqual(len(p1["scenes"]), 1)
        snap = self.svc.save_version(p1["project_id"], "Bản 1 cảnh")
        self.svc.delete_scene(p1["project_id"], p1["scenes"][0]["scene_id"])
        self.assertEqual(len(self.svc.get_project(p1["project_id"])["scenes"]), 0)
        restored = self.svc.restore_version(p1["project_id"], snap["version_id"])
        self.assertEqual(len(restored["scenes"]), 1)

        # Quality check detects unverified numeric claim when no reference attached
        qc = self.svc.run_quality_check(p1["project_id"])
        self.assertIn("score", qc)
        self.assertTrue(any(i["code"] == "unverified_claim" for i in qc["issues"]))

        # Duplicate & Export
        dup = self.svc.duplicate_project(p1["project_id"])
        self.assertEqual(len(dup["scenes"]), 1)
        exp_md = self.svc.export_project(p1["project_id"], "markdown")
        self.assertIn("Eagle Dawn", exp_md["content"])

        # End-to-end handoff to AI Video Generation Queue
        vid_res = self.svc.send_to_video_generation(p1["project_id"], engine_name="muse")
        self.assertTrue(vid_res["ok"])
        self.assertEqual(vid_res["sent_count"], 1)
        self.assertEqual(len(vid_res["job_ids"]), 1)

    def test_chat_uses_provider_adapter_registry_invoke_structured(self):
        from unittest import mock
        from runner.ai_providers import ProviderAdapterRegistry
        from runner.script_studio import ScriptStudioService

        reg = ProviderAdapterRegistry(self.tmp)
        svc = ScriptStudioService(self.store, ai_providers=reg)
        proj = svc.create_project("Test AI Chat", preset_id="cinematic_storytelling")

        fake_reply = (
            "Đây là kịch bản mẫu.\n```json\n"
            '{"outline":{"hook":"Opening hook"},'
            '"scenes":[{"chapter_index":1,"scene_index":1,"title":"Intro","narration":"Hello",'
            '"camera_direction":"Wide shot","duration_seconds":5,"image_prompt":"Wide mountain","video_prompt":"Slow drone flyover"}]}\n```'
        )
        with mock.patch.object(reg, "invoke_structured", return_value={
            "ok": True, "provider": "gemini", "provider_id": "gemini", "model": "gemini-2.5-flash", "content": fake_reply, "parsed": {}
        }) as mocked:
            res = svc.chat(proj["project_id"], "Viết 1 cảnh mở đầu", provider="gemini")
            self.assertTrue(mocked.called)
            self.assertEqual(res["model"], "gemini-2.5-flash")
            self.assertEqual(len(res["project"]["scenes"]), 1)
            self.assertEqual(res["project"]["scenes"][0]["title"], "Intro")


class ImageAssistantAndDesignSystemTests(unittest.TestCase):
    def test_capabilities_and_prompt_assistant(self):
        tmp = Path(tempfile.mkdtemp(prefix="hana-img-"))
        try:
            from runner.image_assistant import ImagePromptAssistant, provider_capabilities
            from runner.store import Store

            store = Store(tmp / "studio.sqlite3")
            caps = provider_capabilities(store)
            ids = {c["id"] for c in caps}
            self.assertEqual(ids, {"muse", "veo"})
            muse_cap = next(c for c in caps if c["id"] == "muse")
            self.assertFalse(muse_cap["supports_seed"])
            self.assertFalse(muse_cap["supports_negative_prompt"])

            pa = ImagePromptAssistant()
            out = pa.optimize(
                "A lone snow leopard on a Himalayan ridge",
                mode="cinematic",
                model="muse",
                aspect_ratio="16:9",
                camera="Low Angle",
                lighting="Golden Hour",
                lens="200mm Telephoto Wildlife",
            )
            self.assertIn("snow leopard", out["prompt"])
            self.assertIn("Low Angle", out["prompt"])
            self.assertIn("Golden Hour", out["prompt"])
            self.assertEqual(out["engine"], "structured_builder")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_design_tokens_and_i18n(self):
        from hanaqt import theme
        from hanaqt.i18n import i18n, tr

        self.assertEqual(theme.DARK["bg"], "#101114")
        self.assertEqual(theme.DARK["panel"], "#181A20")
        self.assertEqual(theme.DARK["panel2"], "#20232B")
        self.assertEqual(theme.DARK["border"], "#2A2D35")
        self.assertEqual(theme.DARK["text"], "#F1F3F5")
        self.assertEqual(theme.DARK["muted"], "#A0A7B4")
        self.assertEqual(theme.DARK["accent"], "#6366F1")
        self.assertEqual(theme.DARK["success"], "#22C55E")
        self.assertEqual(theme.DARK["warn"], "#F59E0B")
        self.assertEqual(theme.DARK["danger"], "#EF4444")

        qss = theme.stylesheet("dark")
        self.assertIn("qproperty-drawBase: 0", qss)

        i18n.set_locale("vi_VN", persist=False)
        self.assertEqual(tr("nav.agents"), "Viết kịch bản")
        i18n.set_locale("en_US", persist=False)
        self.assertEqual(tr("nav.agents"), "Script Writing")
        i18n.set_locale("vi_VN", persist=False)


class HeadlessQtNavigationTests(unittest.TestCase):
    def test_main_window_navigation_and_live_retranslation(self):
        import subprocess
        import sys

        code = r"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from hanaqt.app import MainWindow
from hanaqt.i18n import i18n

app = QApplication([])

class DummyApi:
    ready = False
    def state(self): return {}
    def get(self, _p): return {}
    def post(self, _p, _b=None): return {"ok": True}

win = MainWindow(DummyApi())
for k in ("home", "agents", "references", "studio", "media", "history", "settings"):
    assert k in win.pages, f"Missing page: {k}"
for k in ("editor", "proxy"):
    assert k not in win.pages, f"Removed page still exists: {k}"

i18n.set_locale("en_US", persist=False)
assert win.nav_buttons["agents"].text() == "Script Writing"
assert win.nav_buttons["references"].text() == "Image Generation"
assert win.nav_buttons["studio"].text() == "AI Video Generation"

i18n.set_locale("vi_VN", persist=False)
assert win.nav_buttons["agents"].text() == "Viết kịch bản"
assert win.nav_buttons["references"].text() == "Tạo hình ảnh"
assert win.nav_buttons["studio"].text() == "Tạo video AI"

for t in win.findChildren(QTimer):
    t.stop()
print("NAV_I18N_OK", flush=True)
os._exit(0)
"""
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
        res = subprocess.run([sys.executable, "-c", code, str(ROOT)], env=env, capture_output=True, text=True, timeout=45)
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertIn("NAV_I18N_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
