"""Máy khách: Động vật hoang dã luôn có Yêu cầu thay đổi + chạy; Kịch bản theo sườn chỉ khi Super Admin tick quyền."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from runner.license import FEATURES, PERMISSION_NAMES, PERMISSIONS
from runner.store import Store


class CustomerWorkflowAccess(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.root), "USERPROFILE": str(self.root)})
        self.env.start()
        from app import AppServer
        store = Store(self.root / "queue.db")
        store.save_setting("claude_folder", str(self.root / "claude"))
        engine = type("Idle", (), {"snapshot": lambda self: {}, "changed": threading.Event()})()
        self.server = AppServer(0, store, engine)
        self.server.license.issuer_context = lambda: None  # không phải máy Super Admin
        self.granted = set()
        self.server.license.allows = lambda p: p in self.granted
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.env.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def post(self, path, body):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Origin": self.server.origin, "Content-Type": "application/json", "X-Runner-Key": self.server.secret}
        connection.request("POST", path, body=json.dumps(body), headers=headers)
        response = connection.getresponse()
        data = json.loads(response.read() or b"{}")
        connection.close()
        return response.status, data

    def test_permission_exists(self):
        self.assertIn("story_outline", PERMISSIONS)
        self.assertIn("story_outline", FEATURES)
        self.assertIn("Kịch bản theo sườn", PERMISSION_NAMES["story_outline"])

    def test_customer_gets_wildlife_requests_and_outline_only_when_ticked(self):
        status, data = self.post("/api/workflows/list", {})
        self.assertEqual((status, data["limited"]), (200, True))
        self.assertEqual([w["slug"] for w in data["workflows"]], ["wildlife"])
        status, data = self.post("/api/workflows/request", {"slug": "wildlife", "text": "Giữ đồng nhất nhân vật."})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.post("/api/workflows/request", {"slug": "kich-ban", "text": "x"})[0], 403)
        self.assertEqual(self.post("/api/workflows/save", {"slug": "wildlife"})[0], 403)  # máy khách không sửa workflow
        self.assertFalse(self.post("/api/features", {})[1]["story_outline"])

        self.granted.add("story_outline")
        slugs = [w["slug"] for w in self.post("/api/workflows/list", {})[1]["workflows"]]
        self.assertEqual(set(slugs), {"wildlife", "kich-ban"})
        self.assertEqual(self.post("/api/workflows/request", {"slug": "kich-ban", "text": "Hồi 2 dài hơn."})[0], 200)
        self.assertTrue(self.post("/api/features", {})[1]["story_outline"])


if __name__ == "__main__":
    unittest.main()
