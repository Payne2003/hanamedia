"""Kiểm thử toàn bộ tính năng «AI làm từ Link» + MCP điều khiển trực tiếp ứng dụng HanaMedia:
- Xác thực URL video an toàn (chỉ cho phép http/https)
- Cầu nối loopback nội bộ (.runtime_api.json chỉ cho 127.0.0.1/localhost)
- Bộ 13 công cụ MCP qua JSON-RPC 2.0 gọi trực tiếp AppServer thật (Proxy Pool, Tài khoản Muse, Tạo video AI, Hướng dẫn đa ngách)
- Autopilot tải link (yt_dlp mock) / file .mp4 thật, đo cắt cảnh FFmpeg, ghi .mcp.json, tạo câu lệnh AI
- Endpoint HTTP /api/autopilot/status, /api/autopilot/run và hộp thoại PySide6 AutopilotDialog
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

from runner import autopilot, style_remake
from runner.mcp_server import HanaMediaMCPTools, handle_jsonrpc_message


def _make_sample_video(path: Path, duration_s: float = 2.0) -> None:
    ff = style_remake.find_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c=navy:s=640x360:r=30:d={duration_s}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr}")


class AutopilotUnitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_validate_video_url_and_runtime_bridge_loopback_only(self):
        self.assertEqual(autopilot.validate_video_url("https://youtu.be/abc123"), "https://youtu.be/abc123")
        for bad in ("", "file:///etc/passwd", "javascript:alert(1)", "https://example.com/\nfoo", "not-a-url"):
            with self.assertRaises(ValueError):
                autopilot.validate_video_url(bad)

        # Runtime bridge must reject non-loopback origins
        (self.root / autopilot.RUNTIME_BRIDGE_FILE).write_text(
            json.dumps({"origin": "http://192.168.1.99:8765", "secret": "abc"}), encoding="utf-8"
        )
        self.assertIsNone(autopilot.read_runtime_bridge(self.root))

        autopilot.write_runtime_bridge(self.root, "http://127.0.0.1:8765", "tok-123")
        br = autopilot.read_runtime_bridge(self.root)
        self.assertIsNotNone(br)
        self.assertEqual(br["origin"], "http://127.0.0.1:8765")
        autopilot.clear_runtime_bridge(self.root)
        self.assertIsNone(autopilot.read_runtime_bridge(self.root))


class AutopilotLiveMCPAndUITests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_mcp_app_control_tools_and_autopilot_http_and_qt(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QMessageBox
        import app as backend
        from hanaqt.api import ApiClient
        from hanaqt.app import MainWindow
        from runner import paths

        sample_mp4 = self.root / "sample.mp4"
        _make_sample_video(sample_mp4, duration_s=2.4)

        srv_dir = self.root / "srv"
        ws_root = self.root / "ws"
        with patch.object(backend, "DATA", srv_dir), patch.object(paths, "data_root", return_value=srv_dir):
            server, engine, instance = backend.start_runner(0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                # start_runner must have written .runtime_api.json for MCP server
                self.assertIsNotNone(autopilot.read_runtime_bridge(srv_dir))

                tools = HanaMediaMCPTools(server.store, ws_root, data_dir=srv_dir)
                listed = handle_jsonrpc_message(tools, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                names = {t["name"] for t in listed["result"]["tools"]}
                for expected in (
                    "get_app_status",
                    "get_niche_guide",
                    "download_video_from_url",
                    "manage_proxies",
                    "manage_muse_accounts",
                    "queue_and_run_studio_videos",
                    "generate_voice_lines",
                    "style_remake_action",
                ):
                    self.assertIn(expected, names)

                def mcp_call(tool_name, arguments):
                    resp = handle_jsonrpc_message(
                        tools,
                        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}},
                    )
                    self.assertFalse(resp["result"].get("isError"), resp)
                    return json.loads(resp["result"]["content"][0]["text"])

                # 1. Read multi-niche guide
                guide = mcp_call("get_niche_guide", {"niche_id": "dong-vat"})
                self.assertEqual(guide["niche"]["id"], "dong-vat")

                # 2. Add Muse account & bulk import proxies -> assign Proxy Pool
                acc_res = mcp_call("manage_muse_accounts", {"action": "add", "emails": ["bot1@example.com", "bot2@example.com"]})
                self.assertEqual(len(acc_res["added"]), 2)

                px_imp = mcp_call("manage_proxies", {
                    "action": "bulk_import",
                    "text": "10.8.0.1:8080:u1:p1\n10.8.0.2:8080:u2:p2\n",
                    "prefix": "AutoPool",
                })
                self.assertEqual(px_imp["added_count"], 2)

                px_pool = mcp_call("manage_proxies", {"action": "assign_pool", "mode": "pool"})
                self.assertEqual(px_pool["updated"], 2)

                # 3. Queue Studio videos (start_now=False in unit test so no Chrome launches)
                q_res = mcp_call("queue_and_run_studio_videos", {
                    "prompts": [
                        "A majestic snow leopard stalking across a snowy mountain ridge at sunrise, cinematic wildlife footage",
                        "Close up of the snow leopard leaping over a rocky ravine in slow motion, ultra sharp 4K",
                    ],
                    "project": "BaoTuyetAuto",
                    "aspect": "16:9",
                    "merge": True,
                    "start_now": False,
                })
                self.assertTrue(q_res["ok"])
                self.assertEqual(q_res["queued"], 2)

                # 4. get_app_status reflects accounts, proxies, and queued jobs
                st = mcp_call("get_app_status", {})
                self.assertEqual(len(st["accounts"]), 2)
                self.assertEqual(st["proxy_summary"]["total"], 2)
                self.assertEqual(st["totals"].get("waiting"), 2)

                # 5. HTTP /api/autopilot/status & /api/autopilot/run (with local mp4 & mocked URL download)
                def req(method, path, body=None):
                    headers = {"Origin": server.origin, "X-Runner-Key": server.secret}
                    data = None
                    if body is not None:
                        data = json.dumps(body).encode("utf-8")
                        headers["Content-Type"] = "application/json"
                    r = urllib.request.Request(server.origin + path, data=data, headers=headers, method=method)
                    with urllib.request.urlopen(r, timeout=30) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                ap_st = req("GET", "/api/autopilot/status")
                self.assertEqual(ap_st["total_accounts"], 2)
                self.assertEqual(ap_st["proxy_count"], 2)

                fake_dl = autopilot.analyze_local_video(sample_mp4)
                fake_dl["source_url"] = "https://www.youtube.com/watch?v=demo123"
                with patch.object(autopilot, "download_video_url", return_value=fake_dl):
                    run_res = req("POST", "/api/autopilot/run", {
                        "video_url": "https://www.youtube.com/watch?v=demo123",
                        "niche": "dong-vat",
                        "aspect": "16:9",
                        "idea": "Đổi thành hổ trắng cứu đàn con",
                        "auto_run_studio": True,
                        "auto_voice": True,
                        "auto_style_remake": True,
                        "launch_cli": False,
                    })
                self.assertTrue(run_res["ok"])
                self.assertTrue(Path(run_res["mcp_config"]).is_file())
                self.assertIn("hanamedia", json.loads(Path(run_res["mcp_config"]).read_text(encoding="utf-8"))["mcpServers"])
                ws_path = Path(run_res["workspace"])
                self.assertIn("hanamedia", json.loads((ws_path / ".gemini" / "settings.json").read_text(encoding="utf-8"))["mcpServers"])
                self.assertIn("[mcp_servers.hanamedia]", (ws_path / ".codex" / "config.toml").read_text(encoding="utf-8"))
                self.assertIn("queue_and_run_studio_videos", run_res["prompt"])
                self.assertIn("style_remake_action", run_res["prompt"])
                self.assertIn("generate_voice_lines", run_res["prompt"])

                # 6. Verify AutopilotDialog opens cleanly from MainWindow
                qt_app = QApplication.instance() or QApplication([])
                assert qt_app is not None
                win = MainWindow(ApiClient(server.origin))
                try:
                    dlg = win.open_autopilot()
                    self.assertIsNotNone(dlg)
                    self.assertTrue(dlg.chk_studio.isChecked())
                    dlg.close()
                finally:
                    from PySide6.QtCore import QThreadPool
                    win.timer.stop()
                    win.feature_timer.stop()
                    if hasattr(win, "events"):
                        win.events.stop()
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                        win.close()
                    win.deleteLater()
                    qt_app.processEvents()
                    QThreadPool.globalInstance().waitForDone(3000)
                    qt_app.processEvents()
            finally:
                server.shutdown()
                backend.stop_runner(server, engine, instance, wait=5)
            # stop_runner must have cleaned up .runtime_api.json
            self.assertIsNone(autopilot.read_runtime_bridge(srv_dir))


if __name__ == "__main__":
    unittest.main()
