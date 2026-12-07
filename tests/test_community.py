"""Trang Cộng đồng: nhóm/video do người dùng thêm (chỉ link https), chỉ mở được link đã lưu."""
import shutil
import tempfile
import unittest
from pathlib import Path

from runner.store import Store


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.store = Store(self.root / "t.db")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_save_validate_and_known_links(self):
        self.assertEqual(self.store.community(), {"groups": [], "videos": []})
        data = self.store.save_community([{"name": " Nhóm 1  Zalo ", "url": "https://zalo.me/g/abc123"}],
                                         [{"name": "Demo", "url": "https://www.facebook.com/reel/1"}])
        self.assertEqual(data["groups"], [{"name": "Nhóm 1 Zalo", "url": "https://zalo.me/g/abc123"}])
        self.assertEqual(Store(self.root / "t.db").community(), data)
        self.assertTrue(self.store.community_link("https://zalo.me/g/abc123"))
        self.assertFalse(self.store.community_link("https://evil.example/"))
        for groups in ([{"name": "x", "url": "http://zalo.me/g/a"}], [{"name": "x", "url": "javascript:alert(1)"}],
                       [{"name": "", "url": "https://zalo.me/g/a"}], [{"name": "x", "url": 'https://a.b/"onmouseover'}],
                       [{"name": "x", "url": "https://a.b"}] * 51, "x"):
            with self.subTest(groups=str(groups)[:40]), self.assertRaises(ValueError):
                self.store.save_community(groups, [])

if __name__ == "__main__":
    unittest.main()
