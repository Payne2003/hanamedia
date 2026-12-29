"""Dịch vụ Claim Studio chạy trong server: nhận lệnh Chạy/Dừng từ giao diện, mở Chrome bằng profile Flow của app,
chạy ClaimRunner ở luồng nền và trả trạng thái từng cảnh.

Chỉ ảnh được nối. Video trả lỗi rõ ràng.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from . import jobs as J
from . import prompts as P
from .flow_driver import FlowClaimDriver
from .project import Project, ProjectError
from .runner import MAX_PARALLEL, ClaimRunner


class ClaimStudioService:
    def __init__(self, flow_profile, data_dir):
        self.flow_profile = Path(flow_profile)
        self.downloads = Path(data_dir) / "claim-studio" / "downloads"
        self._lock = threading.Lock()
        self._runner: ClaimRunner | None = None
        self._thread: threading.Thread | None = None
        self._project: Path | None = None
        self._kind = "image"
        self._report = None
        self._error = ""

    @staticmethod
    def _load(folder: Path):
        data_file = folder / "du_an.json"
        if not data_file.is_file():
            raise ProjectError(f"Thư mục này chưa có du_an.json: {folder}")
        data = json.loads(data_file.read_text(encoding="utf-8-sig"))
        scenes, _total = P.build_scenes(data)
        return {int(s.number): s.image_prompt for s in scenes}

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, folder: str, kind: str, quality: str, parallel: int) -> dict:
        if kind != "image":
            raise ValueError("Tạo video chưa được nối trong bản này. Chọn Ảnh để chạy.")
        if not 1 <= int(parallel) <= MAX_PARALLEL:
            raise ValueError(f"Số luồng phải từ 1 đến {MAX_PARALLEL}.")
        path = Path(folder).expanduser()
        with self._lock:
            if self.running:
                raise RuntimeError("Claim Studio đang chạy. Bấm Dừng trước khi chạy lại.")
            prompts = self._load(path)
            project = Project.open_or_create(path.parent, path.name)
            store = J.JobStore(path / "claim_jobs.sqlite3")
            from runner.flow import FlowImageSession  # import muộn: chỉ cần khi thật sự chạy Flow

            self.downloads.mkdir(parents=True, exist_ok=True)
            session = FlowImageSession(self.flow_profile, self.downloads)
            driver = FlowClaimDriver(session, self.downloads, quality=quality,
                                     project_key=path.name, project_store=self.downloads.parent / "flow-projects.json")
            runner = ClaimRunner(project, store, driver)
            self._runner, self._project, self._kind = runner, path, kind
            self._report, self._error = None, ""

            def work():
                try:
                    self._report = runner.run(kind, prompts, aspect="16:9", parallel=int(parallel), retry_uncertain=True)
                except Exception as error:  # noqa: BLE001 - hiện lỗi cho người dùng, không làm chết server
                    self._error = str(error)
                finally:
                    session.close()

            self._thread = threading.Thread(target=work, name="claim-studio", daemon=True)
            self._thread.start()
            return {"ok": True, "running": True, "total": len(prompts)}

    def stop(self) -> dict:
        if self._runner:
            self._runner.stop_event.set()
        return {"ok": True, "stopping": self.running}

    def state(self, folder: str | None = None) -> dict:
        path = Path(folder).expanduser() if folder else self._project
        if not path or not (path / "du_an.json").is_file():
            return {"ok": True, "running": False, "rows": [], "message": ""}
        prompts = self._load(path)
        store = J.JobStore(path / "claim_jobs.sqlite3")
        project = Project(path.parent, path.name)
        known = {j.scene: j for j in store.list("image")}
        rows = []
        for scene in sorted(prompts):
            job = known.get(scene)
            state = job.state if job else J.WAITING
            if project.has_image(scene):
                state = J.DONE
            rows.append({"scene": scene, "state": state, "detail": job.detail if job else ""})
        report = self._report
        return {
            "ok": True,
            "running": self.running,
            "rows": rows,
            "error": self._error,
            "report": None if report is None else {
                "done": list(report.done), "errors": {str(k): v for k, v in report.errors.items()},
                "uncertain": list(report.uncertain), "blocked": report.blocked, "stopped": report.stopped,
            },
        }
