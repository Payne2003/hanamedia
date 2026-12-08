"""HanaMedia Short trong tool (port bộ test HMS: FFmpeg thật, không cần Chrome / Flow / CapCut)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from runner.hana_short import flow
from runner.hana_short import jobs as J
from runner.hana_short.config import load_config
from runner.hana_short.jobs import Job

HERE = Path(__file__).resolve().parent
BRIEF = """# Sản phẩm: Bình giữ nhiệt HanaCup 500ml
- Giữ nóng 12 giờ
- Giữ lạnh 24 giờ
- Thép không gỉ 304
Giá khuyến mãi: 199.000đ
"""
SCHEMA = """CREATE TABLE media (media_id TEXT PRIMARY KEY, media_type TEXT, source_type TEXT, display_name TEXT,
 original_filename TEXT DEFAULT '', storage_root TEXT DEFAULT '', relative_path TEXT, mime_type TEXT,
 file_size INTEGER DEFAULT 0, width INTEGER, height INTEGER, sha256 TEXT DEFAULT '', category TEXT,
 created_at REAL, updated_at REAL, linked_character_id TEXT, linked_job_id TEXT, linked_scene_id TEXT,
 hidden INTEGER DEFAULT 0)"""


def script(extra_claim=None):
    sc = [
        {"scene_id": "s1_hook", "role": "hook", "duration": 8, "dialogue": "Cà phê sáng vẫn nóng tới chiều, bạn tin không?",
         "veo_prompt": "Medium close-up, the woman from the reference image holds a steel tumbler...",
         "reference_images": ["character", "product"], "claims": ["Giữ nóng 12 giờ"],
         "review_criteria": ["Nhân vật giống ảnh tham chiếu", "Thấy rõ bình HanaCup trong tay"],
         "sfx_cues": [{"at": 0.3, "tag": "whoosh"}]},
        {"scene_id": "s2_demo", "role": "demo", "duration": 8, "dialogue": "Thép không gỉ 304, giữ lạnh tới 24 giờ.",
         "veo_prompt": "She pours ice water into the tumbler...", "reference_images": ["character", "product"],
         "claims": ["Thép không gỉ 304", "Giữ lạnh 24 giờ"],
         "review_criteria": ["Hành động rót nước rõ", "Bình giữ đúng màu"], "sfx_cues": [{"at": 4.0, "tag": "pop"}]},
        {"scene_id": "s3_cta", "role": "cta", "duration": 8, "dialogue": "Chỉ 199.000đ, đặt ngay hôm nay!",
         "veo_prompt": "She smiles to camera, raises the tumbler...", "reference_images": ["character"],
         "claims": ["199.000đ"], "review_criteria": ["Nhìn thẳng camera", "Kết thúc dứt khoát"],
         "sfx_cues": [{"at": 6.5, "tag": "ding"}]},
    ]
    if extra_claim:
        sc[0]["claims"].append(extra_claim)
    return {"title": "HanaCup test", "aspect_ratio": "9:16", "language": "Vietnamese",
            "character_bible": "Vietnamese woman, late 20s, shoulder-length black hair, white blouse", "scenes": sc}


class _BaseMixin:
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="hana_test_"))
        cls.sfx = cls.tmp / "sfx"
        (cls.tmp / "drafts").mkdir()
        cfg_file = cls.tmp / "config.json"
        cfg_file.write_text(json.dumps({
            "jobs_dir": str(cls.tmp / "jobs"), "downloads_dir": str(cls.tmp / "dl"), "sfx_dir": str(cls.sfx),
            "export_dir": str(cls.tmp / "export"), "review": {"max_retries_per_scene": 1},
            "ffprobe": str(cls.tmp / "khong-co-ffprobe"),  # như máy khách: tool không kèm ffprobe → đọc bằng ffmpeg
            "capcut": {"draft_root": str(cls.tmp / "drafts"), "template_file": str(cls.tmp / "capcut_template.json")},
        }), encoding="utf-8")
        cls.cfg = load_config(cfg_file)
        inp = cls.tmp / "in"
        inp.mkdir()
        import subprocess
        import imageio_ffmpeg
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=512x768:d=1",
                        "-frames:v", "1", str(inp / "char.png")], check=True)
        shutil.copy(inp / "char.png", inp / "prod.png")
        (inp / "brief.md").write_text(BRIEF, encoding="utf-8")
        cls.inp = inp

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def new_job(self, jid):
        job = Job(self.cfg, jid)
        job.create(self.inp / "char.png", self.inp / "brief.md", self.inp / "prod.png")
        p = self.tmp / f"{jid}_script.json"
        p.write_text(json.dumps(script(), ensure_ascii=False), encoding="utf-8")
        job.set_script(p)
        return job


class FlowStateMachineTests(_BaseMixin, unittest.TestCase):
    def test_claim_presubmit_unknown_never_resent(self):
        job = self.new_job("flowsm")
        t = flow.claim_task(self.cfg, "flowsm")["task"]
        self.assertEqual(t["scene_id"], "s1_hook")
        self.assertEqual(len(t["refs"]), 2)
        self.assertIn("9:16", t["prompt"])
        self.assertIsNone(flow.claim_task(self.cfg, "flowsm")["task"])  # một cảnh đang làm mỗi job
        self.assertTrue(flow.pre_submit(self.cfg, t["token"])["ok"])
        self.assertFalse(flow.pre_submit(self.cfg, t["token"])["ok"])  # bấm lần hai bị từ chối
        changed = flow.recover_orphans(self.cfg, active_token=None)  # app tắt giữa lúc bấm Tạo
        self.assertEqual(changed[0]["to"], J.BLOCKED)
        self.assertEqual(Job.scene(job.load(), "s1_hook")["block"]["reason"], "unknown_submit")
        t2 = flow.claim_task(self.cfg, "flowsm")["task"]
        self.assertEqual(t2["scene_id"], "s2_demo")
        flow.blocked(self.cfg, "ui_changed", "test", t2["token"])  # trước pre_submit → về READY
        self.assertEqual(Job.scene(job.load(), "s2_demo")["status"], J.READY)
        flow.clear_global_block(self.cfg)
        job.resolve("s1_hook", "await-download")
        self.assertTrue(flow.claim_task(self.cfg, "flowsm")["task"]["resume"])

    def test_global_block_quota(self):
        self.new_job("quota")
        t = flow.claim_task(self.cfg, "quota")["task"]
        flow.pre_submit(self.cfg, t["token"])
        flow.blocked(self.cfg, "quota", "Hết tín dụng", t["token"])
        self.assertEqual(Job.scene(Job(self.cfg, "quota").load(), "s1_hook")["status"], J.BLOCKED)
        self.assertEqual(flow.claim_task(self.cfg)["blocked"]["reason"], "quota")
        flow.clear_global_block(self.cfg)


class FakeDriver:
    """Giả trang Flow: trả lời các hàm window.__hana theo kịch bản của test."""
    def __init__(self, test, confirm=True):
        self.test, self.confirm, self.calls, self.current_url = test, confirm, [], "https://flow.google.com/project/1"

    def set_script_timeout(self, s):
        pass

    def execute_script(self, js, *a):
        return "complete"

    def execute_async_script(self, js, *args):
        if "mainWorldUpload" in js and "window.__hana[name]" not in js:
            self.calls.append("upload")
            self.chips = len(args[0])
            return {"ok": True}
        name, a = args[0], args[1]
        self.calls.append(name)
        res = {"state": {"login": False, "captcha": False, "quota": False, "onProject": True},
               "applySettings": {"ok": True, "summary": "Video crop_9_16 x1", "cost": "20 tín dụng"},
               "promptChips": getattr(self, "chips", 0), "setPrompt": {"ok": True}, "snapshot": {"count": 0, "keys": []},
               "watch": {"state": "done", "tile": {"key": "m1"}}, "download": {"ok": True, "option": "Kích thước gốc"}}
        if name == "clickGenerateAndConfirm":
            sc = Job.scene(Job(self.test.cfg, "veo").load(), "s1_hook")
            self.test.assertEqual(sc["status"], J.SUBMITTING)  # đã ghi SUBMITTING trước khi bấm
            return {"ok": True, "result": {"ok": True, "evidence": {"after_count": 1, "url": self.current_url}}
                    if self.confirm else {"ok": False, "unknown": True, "reason": "no_evidence", "detail": "x"}}
        if name == "download":
            import subprocess
            import imageio_ffmpeg
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=s=320x568:d=8:r=24", "-pix_fmt", "yuv420p",
                            str(Path(self.test.cfg["_downloads"]) / "flow_clip.mp4")], check=True)
        return {"ok": True, "result": res[name]}


class VeoDriverTests(_BaseMixin, unittest.TestCase):
    def test_selenium_sequence_and_unknown_submit(self):
        from runner.hana_short.veo import FlowVeo, Stop
        self.cfg["_downloads"] = str(self.tmp / "dl")
        Path(self.cfg["_downloads"]).mkdir(exist_ok=True)
        self.new_job("veo")
        session = type("S", (), {})()
        session.driver = FakeDriver(self)
        session.close = lambda: None
        veo = FlowVeo(self.cfg, lambda: session)
        task = veo.run_once("veo")
        self.assertEqual(task["scene_id"], "s1_hook")
        self.assertEqual(Job.scene(Job(self.cfg, "veo").load(), "s1_hook")["status"], J.DOWNLOADED)
        order = session.driver.calls
        self.assertLess(order.index("upload"), order.index("clickGenerateAndConfirm"))
        # không có bằng chứng Flow nhận → BLOCKED unknown_submit, không gửi lại
        session.driver = FakeDriver(self, confirm=False)
        with self.assertRaises(Stop):
            veo.run_once("veo")
        sc = Job.scene(Job(self.cfg, "veo").load(), "s2_demo")
        self.assertEqual((sc["status"], sc["block"]["reason"]), (J.BLOCKED, "unknown_submit"))
        self.assertEqual(flow.claim_task(self.cfg, "veo")["task"]["scene_id"], "s3_cta")


if __name__ == "__main__":
    unittest.main()
