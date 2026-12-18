"""Kiểm thử tích hợp nối skill video-style-remake với HanaMedia:
- Khớp clip Studio (Cảnh 01.mp4, Cảnh 01 (2).mp4, bỏ qua video đã ghép)
- Bảo vệ thư mục chỉ-đọc (Video Mẫu, Soucre, nguồn Hana)
- Chạy end-to-end với FFmpeg thật + Playwright nền trong suốt (omit_background=True)
- Cổng dừng xem ảnh duyệt (preview -> approve -> Final/<dự-án>/<tên>_v01.mp4, _v02.mp4 không ghi đè)
- Trộn thoại + nhạc nền chuẩn loudnorm -14 LUFS
- API HTTP /api/style-remake/* và hộp thoại PySide6 StyleRemakeDialog
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from runner import style_remake


def _make_video(path: Path, color: str, duration_s: float = 2.0, size: str = "640x360", fps: int = 30) -> None:
    ff = style_remake.find_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s={size}:r={fps}:d={duration_s}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError(f"make_video failed: {r.stderr}")


def _make_tone(path: Path, freq: int, duration_s: float = 2.5, amp: float = 0.25) -> None:
    ff = style_remake.find_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration_s}",
            "-af", f"volume={amp}", "-ac", "2", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError(f"make_tone failed: {r.stderr}")


class StyleRemakeUnitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_clip_matching_handles_vietnamese_studio_names_and_ignores_merged(self):
        clips_dir = self.root / "clips"
        clips_dir.mkdir()
        for fname in ("Cảnh 01.mp4", "Cảnh 01 (2).mp4", "Scene_02.mp4", "03_ket.mp4", "du-an_ghep.mp4", "final_v01.mp4"):
            (clips_dir / fname).write_bytes(b"fake")

        found = style_remake.scan_media_files(clips_dir, style_remake.VID_EXTS, exclude_merged=True)
        names = [p.name for p in found]
        self.assertNotIn("du-an_ghep.mp4", names)
        self.assertNotIn("final_v01.mp4", names)
        self.assertIn("Cảnh 01 (2).mp4", names)

        scenes = [
            {"scene": 1, "duration": 2.0, "dialogue": "Mở đầu"},
            {"scene": 2, "duration": 2.0, "dialogue": "Cao trào"},
            {"scene": 3, "duration": 2.0, "dialogue": "Kết"},
        ]
        matched = style_remake.match_clips_to_scenes(scenes, found)
        self.assertEqual(Path(matched[0]["clip"]).name, "Cảnh 01 (2).mp4")
        self.assertEqual(matched[0]["matched_by"], "name_latest")
        self.assertEqual(len(matched[0]["candidates"]), 2)
        self.assertEqual(Path(matched[1]["clip"]).name, "Scene_02.mp4")
        self.assertEqual(Path(matched[2]["clip"]).name, "03_ket.mp4")

    def test_readonly_protection_blocks_writing_into_sources(self):
        sample_dir = self.root / "Video Mẫu"
        source_dir = self.root / "Soucre"
        hana_dir = self.root / "HanaMedia" / "output" / "proj"
        for d in (sample_dir, source_dir, hana_dir):
            d.mkdir(parents=True)
        with self.assertRaises(PermissionError):
            style_remake.assert_safe_output_path(sample_dir / "bad.mp4", [sample_dir])
        with self.assertRaises(PermissionError):
            style_remake.assert_safe_output_path(source_dir / "bad.json", [source_dir])
        with self.assertRaises(PermissionError):
            style_remake.assert_safe_output_path(hana_dir / "bad.json", [hana_dir])


class StyleRemakeEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _build_fixture(self):
        work_root = self.root / "Edit"
        sample_mp4 = work_root / "Video Mẫu" / "mau.mp4"
        style_dir = work_root / "Style" / "01_mau"
        hana_dir = self.root / "HanaMedia" / "output" / "bao-me"
        clips_dir = self.root / "StudioClips" / "bao-me"
        voice_dir = self.root / "Voice"
        music_dir = self.root / "Music"

        _make_video(sample_mp4, "navy", duration_s=3.6, size="640x360", fps=30)
        _make_video(clips_dir / "Cảnh 01.mp4", "crimson", duration_s=2.2, size="640x360", fps=30)
        _make_video(clips_dir / "Cảnh 02.mp4", "forestgreen", duration_s=2.2, size="640x360", fps=30)
        _make_video(clips_dir / "Cảnh 03.mp4", "royalblue", duration_s=2.2, size="640x360", fps=30)
        _make_tone(voice_dir / "001_thoai.wav", 440, duration_s=2.5, amp=0.35)
        _make_tone(music_dir / "nhac_thuong_mai.wav", 220, duration_s=4.0, amp=0.20)

        style_dir.mkdir(parents=True, exist_ok=True)
        (style_dir / "source.txt").write_text(str(sample_mp4), encoding="utf-8")
        (style_dir / "style_dna.json").write_text(json.dumps({
            "schema_version": "1.0",
            "source": {"file": str(sample_mp4)},
            "video": {"width": 640, "height": 360, "fps": 30, "duration_s": 3.6, "aspect_ratio": "16:9"},
            "cuts": {"count": 2, "times_s": [1.1, 2.3], "shot_lengths_s": [1.1, 1.2, 1.3], "mean_shot_s": 1.2},
            "palette": [{"hex": "#0f172a", "share": 0.5}, {"hex": "#FD780F", "share": 0.3}],
            "visual_notes": {"font_guess": "Inter", "material": "glass", "mood": "dramatic"},
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        hana_dir.mkdir(parents=True, exist_ok=True)
        (hana_dir / "hanamedia_bao-me.json").write_text(json.dumps({
            "project": "bao-me",
            "title": "Báo mẹ bảo vệ đàn con",
            "aspect": "16:9",
            "scenes": [
                {"scene": 1, "duration": 2.0, "dialogue": "Báo mẹ phát hiện nguy hiểm trên đồng cỏ"},
                {"scene": 2, "duration": 2.0, "dialogue": "Cuộc đối đầu nghẹt thở diễn ra ngay lập tức"},
                {"scene": 3, "duration": 2.0, "dialogue": "Đàn con an toàn trở về bên mẹ"},
            ],
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        return {
            "work_root": work_root,
            "sample": sample_mp4,
            "style_dir": style_dir,
            "hana_dir": hana_dir,
            "clips_dir": clips_dir,
            "voice_dir": voice_dir,
            "music_dir": music_dir,
        }

    def test_full_pipeline_preview_gate_playwright_overlay_loudnorm_and_versioning(self):
        from PIL import Image

        fx = self._build_fixture()
        setup_res = style_remake.setup_hana_job(
            sample=fx["sample"],
            hana_dir=fx["hana_dir"],
            clips_dir=fx["clips_dir"],
            voice_dir=fx["voice_dir"],
            music_dir=fx["music_dir"],
            work_root=fx["work_root"],
            overlay_label="TẬP 1 · ĐỘNG VẬT",
            overlay_cta="Đăng ký kênh ngay",
        )
        self.assertEqual(setup_res["matched_scenes"], 3)
        self.assertEqual(setup_res["missing_scenes"], [])
        self.assertTrue(Path(setup_res["job_path"]).is_file())
        self.assertIn("Dùng skill video-style-remake", setup_res["claude_prompt"])
        self.assertIn("hana_job.json", setup_res["claude_prompt"])

        # Bắt buộc dừng ở preview: chưa duyệt thì KHÔNG cho xuất video
        with self.assertRaisesRegex(RuntimeError, "Chưa duyệt ảnh xem trước"):
            style_remake.assemble_final(setup_res["job_path"], work_root=fx["work_root"])

        # Xuất ảnh xem trước (dùng Playwright omit_background nếu có Chrome)
        prev = style_remake.generate_previews(setup_res["job_path"], work_root=fx["work_root"])
        self.assertEqual(len(prev["previews"]), 3)
        self.assertTrue(Path(prev["contact_sheet"]).is_file())
        self.assertIn(prev["overlay_renderer"], ("playwright", "pillow_fallback"))
        # Xác minh lớp HTML overlay thực sự là PNG RGBA có nền trong suốt
        ov0 = Path(prev["final_dir"]) / "_work" / "overlays" / "overlay_000.png"
        self.assertTrue(ov0.is_file())
        with Image.open(ov0) as im:
            self.assertEqual(im.mode, "RGBA")
            # Góc trên phải hoặc chính giữa khung hình phải có alpha == 0 (trong suốt)
            self.assertEqual(im.getpixel((im.width // 2, im.height // 2))[3], 0)

        # Sau khi người dùng duyệt -> xuất _v01.mp4
        marker = style_remake.approve_preview(setup_res["job_path"], work_root=fx["work_root"])
        self.assertTrue(marker.is_file())
        out1 = style_remake.assemble_final(setup_res["job_path"], work_root=fx["work_root"], preset="ultrafast")
        p1 = Path(out1["output"])
        self.assertTrue(p1.is_file())
        self.assertTrue(p1.name.endswith("_v01.mp4"))
        self.assertGreater(out1["size_bytes"], 1000)
        self.assertTrue(out1["has_audio"])
        self.assertTrue(out1["audio"]["ducking"])
        self.assertEqual(out1["audio"]["target_lufs"], -14.0)
        # Tổng thời lượng bám đúng nhịp style_dna.json (1.1 + 1.2 + 1.3 = 3.6s)
        self.assertAlmostEqual(out1["duration_s"], 3.6, delta=0.45)

        # Xuất lần 2 -> _v02.mp4, KHÔNG ghi đè _v01.mp4
        out2 = style_remake.assemble_final(setup_res["job_path"], work_root=fx["work_root"], preset="ultrafast")
        p2 = Path(out2["output"])
        self.assertTrue(p2.is_file())
        self.assertTrue(p2.name.endswith("_v02.mp4"))
        self.assertTrue(p1.is_file())

    def test_http_endpoints_and_qt_dialog(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QMessageBox
        import app as backend
        from hanaqt.api import ApiClient
        from hanaqt.app import MainWindow
        from runner import paths

        fx = self._build_fixture()
        srv_dir = self.root / "srv"
        with patch.object(backend, "DATA", srv_dir), patch.object(paths, "data_root", return_value=srv_dir):
            server, engine, instance = backend.start_runner(0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                def req(method, path, body=None):
                    headers = {"Origin": server.origin, "X-Runner-Key": server.secret}
                    data = None
                    if body is not None:
                        data = json.dumps(body).encode("utf-8")
                        headers["Content-Type"] = "application/json"
                    r = urllib.request.Request(server.origin + path, data=data, headers=headers, method=method)
                    with urllib.request.urlopen(r, timeout=60) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                defs = req("GET", "/api/style-remake/defaults")
                self.assertIn("work_root", defs)

                setup = req("POST", "/api/style-remake/setup", {
                    "sample": str(fx["sample"]),
                    "hana_dir": str(fx["hana_dir"]),
                    "clips_dir": str(fx["clips_dir"]),
                    "voice_dir": str(fx["voice_dir"]),
                    "music_dir": str(fx["music_dir"]),
                    "work_root": str(fx["work_root"]),
                    "overlay_label": "TEST",
                })
                self.assertTrue(setup["ok"])
                self.assertEqual(setup["matched_scenes"], 3)

                prev = req("POST", "/api/style-remake/preview", {
                    "job_path": setup["job_path"],
                    "work_root": str(fx["work_root"]),
                })
                self.assertTrue(prev["ok"])
                self.assertEqual(len(prev["previews"]), 3)

                rend = req("POST", "/api/style-remake/render", {
                    "job_path": setup["job_path"],
                    "work_root": str(fx["work_root"]),
                    "approve": True,
                })
                self.assertTrue(rend["ok"])
                self.assertTrue(Path(rend["output"]).name.endswith("_v01.mp4"))

                app = QApplication.instance() or QApplication([])
                assert app is not None
                win = MainWindow(ApiClient(server.origin, server.secret))
                try:
                    dlg = win.open_style_remake()
                    self.assertIsNotNone(dlg)
                    self.assertFalse(dlg.btn_approve_render.isEnabled())
                    dlg._render_match_table(setup)
                    self.assertEqual(dlg.match_table.rowCount(), 3)
                    dlg.close()
                finally:
                    win.timer.stop()
                    win.feature_timer.stop()
                    if hasattr(win, "events"):
                        win.events.stop()
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                        win.close()
                    win.deleteLater()
            finally:
                server.shutdown()
                backend.stop_runner(server, engine, instance, wait=5)


if __name__ == "__main__":
    unittest.main()
