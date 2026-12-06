"""Mọi máy khách: Động vật hoang dã + Kịch bản theo sườn luôn có Yêu cầu thay đổi + chạy; Thoại phim theo quyền tick."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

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

    def test_every_customer_gets_wildlife_and_outline_with_requests(self):
        status, data = self.post("/api/workflows/list", {})
        self.assertEqual((status, data["limited"]), (200, True))
        self.assertEqual({w["slug"] for w in data["workflows"]}, {"wildlife", "kich-ban"})  # không cần tick quyền
        for slug, text in (("wildlife", "Giữ đồng nhất nhân vật."), ("kich-ban", "Hồi 2 dài hơn.")):
            status, data = self.post("/api/workflows/request", {"slug": slug, "text": text})
            self.assertEqual(status, 200, data)
        self.assertEqual(self.post("/api/workflows/request", {"slug": "thoai-phim", "text": "x"})[0], 403)
        self.assertEqual(self.post("/api/workflows/save", {"slug": "wildlife"})[0], 403)  # máy khách không sửa workflow
        self.granted.add("narration")
        slugs = {w["slug"] for w in self.post("/api/workflows/list", {})[1]["workflows"]}
        self.assertEqual(slugs, {"wildlife", "kich-ban", "thoai-phim"})

if __name__ == "__main__":
    unittest.main()
