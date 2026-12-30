"""Dịch vụ Claim Studio chạy trong server: nhận lệnh Chạy/Dừng từ giao diện, mở Chrome bằng profile Flow của app,
chạy ClaimRunner ở luồng nền và trả trạng thái từng cảnh.

Hai kiểu chạy: theo dự án (`du_an.json`) hoặc theo đợt prompt dán vào (`batch.py`).
Chỉ ảnh được nối. Video trả lỗi rõ ràng.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import batch as B
from . import jobs as J
from . import prompts as P
from .flow_driver import FlowClaimDriver
from .project import Project, ProjectError
from .runner import MAX_PARALLEL, ClaimRunner


@dataclass
class _Run:
    """Lần chạy hiện tại hoặc gần nhất."""
    path: Path
    is_batch: bool
    prompts: dict[int, str]
    store: J.JobStore
    runner: ClaimRunner
    thread: threading.Thread | None = None
    report: object = None
    error: str = ""


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _read_jobs(path: Path) -> dict[int, tuple[str, str]]:
    """Đọc trạng thái đã lưu của một thư mục không chạy, chỉ SELECT.

    Không tạo JobStore ở đây: hàm dựng của nó ghi lại các cảnh đang gửi/chạy thành 'cần kiểm tra'.
    """
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path, timeout=5)) as db:
            rows = db.execute("SELECT scene, state, detail FROM scene_jobs WHERE kind='image'").fetchall()
    except sqlite3.Error as error:
        if "no such table" in str(error):
            return {}
        raise RuntimeError(f"Không đọc được trạng thái trong {path}: {error}") from error
    interrupted = "Lần chạy trước dừng khi đang gửi. Kiểm tra Flow trước khi tạo lại."
    return {int(scene): (J.UNCERTAIN, interrupted) if state in (J.SENDING, J.RUNNING) else (state, detail or "")
            for scene, state, detail in rows}


def _report_json(report) -> dict | None:
    if report is None:
        return None
    return {
        "done": list(getattr(report, "done", None) or []),
        "errors": {str(k): str(v or "") for k, v in (getattr(report, "errors", None) or {}).items()},
        "uncertain": list(getattr(report, "uncertain", None) or []),
        "blocked": getattr(report, "blocked", "") or "",
        "stopped": bool(getattr(report, "stopped", False)),
    }


class ClaimStudioService:
    def __init__(self, flow_profile, data_dir):
        self.flow_profile = Path(flow_profile)
        self.downloads = Path(data_dir) / "claim-studio" / "downloads"
        self._lock = threading.Lock()
        self._run: _Run | None = None

    @staticmethod
    def _load(folder: Path):
        data_file = folder / "du_an.json"
        if not data_file.is_file():
            raise ProjectError(f"Thư mục này chưa có du_an.json: {folder}")
        data = json.loads(data_file.read_text(encoding="utf-8-sig"))
        scenes, _total = P.build_scenes(data)
        return {int(s.number): s.image_prompt for s in scenes}

    @staticmethod
    def _aspect(folder: Path) -> str:
        """Khung hình của dự án: prompt ghi 9:16 thì Flow cũng phải tạo 9:16."""
        return json.loads((folder / "du_an.json").read_text(encoding="utf-8-sig")).get("ti_le") or "16:9"

    @property
    def running(self) -> bool:
        run = self._run
        return bool(run and run.thread and run.thread.is_alive())

    @staticmethod
    def _check_options(kind: str, parallel) -> int:
        if kind != "image":
            raise ValueError("Tạo video chưa được nối trong bản này. Chọn Ảnh để chạy.")
        try:
            count = int(parallel)
        except (TypeError, ValueError):
            count = 0
        if not 1 <= count <= MAX_PARALLEL:
            raise ValueError(f"Số luồng phải từ 1 đến {MAX_PARALLEL}.")
        return count

    def _check_idle(self) -> None:
        if self.running:
            raise RuntimeError("Claim Studio đang chạy. Bấm Dừng trước khi chạy lại.")

    def start(self, folder: str, kind: str, quality: str, parallel: int) -> dict:
        """Chạy một dự án có `du_an.json`."""
        count = self._check_options(kind, parallel)
        path = Path(folder).expanduser()
        with self._lock:
            self._check_idle()
            prompts = self._load(path)
            project = Project.open_or_create(path.parent, path.name)
            store = J.JobStore(path / B.JOBS_FILE)
            self._launch(path, False, prompts, project, store, quality, count, project_key=path.name,
                         aspect=self._aspect(path))
            return {"ok": True, "running": True, "total": len(prompts)}

    def start_batch(self, text: str, folder: str, quality: str = "1k", parallel: int = 1, kind: str = "image") -> dict:
        """Chạy danh sách prompt dán vào; ảnh lưu trong thư mục con theo ngày giờ của `folder`."""
        count = self._check_options(kind, parallel)
        parsed = B.parse_prompts(text)
        if not parsed:
            raise ValueError("Chưa có prompt nào. Dán ít nhất một prompt rồi chạy.")
        with self._lock:
            self._check_idle()
            path = B.open_batch(folder, parsed)
            prompts = dict(enumerate(parsed, 1))
            project = B.BatchFolder(path)
            try:
                store = J.JobStore(path / B.JOBS_FILE)
                # Bấm Chạy lại đợt còn thiếu: cảnh lỗi hoặc mất tệp quay về hàng chờ (cảnh "cần kiểm tra" do runner lo).
                for job in store.list("image"):
                    if job.state in (J.ERROR, J.REVIEW, J.DOWNLOADED, J.DONE) and not project.has_image(job.scene):
                        store.set_state("image", job.scene, J.WAITING, "Tạo lại ảnh còn thiếu.")
            except sqlite3.Error as error:
                raise ValueError(f"Không ghi được trạng thái vào thư mục {path}: {error}") from error
            self._launch(path, True, prompts, project, store, quality, count, project_key=B.project_key(path))
            return {"ok": True, "running": True, "total": len(prompts), "folder": str(path)}

    def _launch(self, path, is_batch, prompts, project, store, quality, parallel, *, project_key, aspect="16:9") -> None:
        from runner.flow import FlowImageSession  # import muộn: chỉ cần khi thật sự chạy Flow

        self.downloads.mkdir(parents=True, exist_ok=True)
        session = FlowImageSession(self.flow_profile, self.downloads)
        try:
            driver = FlowClaimDriver(session, self.downloads, quality=quality, project_key=project_key,
                                     project_store=self.downloads.parent / "flow-projects.json")
            run = _Run(path, is_batch, prompts, store, ClaimRunner(project, store, driver))
        except Exception:
            session.close()
            raise

        def work():
            try:
                run.report = run.runner.run("image", prompts, aspect=aspect, parallel=parallel, retry_uncertain=True)
            except Exception as error:  # noqa: BLE001 - hiện lỗi cho người dùng, không làm chết server
                run.error = str(error) or type(error).__name__
            finally:
                session.close()

        run.thread = threading.Thread(target=work, name="claim-studio", daemon=True)
        run.thread.start()
        self._run = run

    def stop(self) -> dict:
        if self._run:
            self._run.runner.stop_event.set()
        return {"ok": True, "stopping": self.running}

    def state(self, project: str | None = None, *, folder: str | None = None) -> dict:
        """Trạng thái của một đợt (`folder`), một dự án (`project`), hoặc lần chạy hiện tại/gần nhất nếu bỏ trống."""
        run = self._run
        running = self.running  # đọc trước các dòng: báo đã dừng thì các dòng chắc chắn là kết quả cuối
        if folder:
            path, is_batch = Path(folder).expanduser(), True
        elif project:
            path, is_batch = Path(project).expanduser(), False
        elif run:
            path, is_batch = run.path, run.is_batch
        else:
            path, is_batch = None, False
        where = {"folder": str(path) if path and is_batch else None,
                 "project": str(path) if path and not is_batch else None}
        current = run if run and path and run.is_batch == is_batch and _same_path(run.path, path) else None

        prompts = None
        if path and is_batch:
            data = B.read_batch(path)
            prompts = dict(enumerate(data["prompts"], 1)) if data else None
        elif path and (path / "du_an.json").is_file():
            prompts = self._load(path)
        if prompts is None:
            if not (current and running):
                return {"ok": True, "running": False, "rows": [], "message": "", **where}
            prompts = current.prompts  # tệp danh sách bị xóa giữa chừng nhưng việc vẫn đang chạy

        if current and running:
            try:
                known = {j.scene: (j.state, j.detail) for j in current.store.list("image")}
            except sqlite3.Error as error:
                raise RuntimeError(f"Không đọc được trạng thái trong {path}: {error}") from error
        else:
            known = _read_jobs(path / B.JOBS_FILE)
        files = B.BatchFolder(path) if is_batch else Project(path.parent, path.name)
        rows = []
        for scene in sorted(prompts):
            state, detail = known.get(scene, (J.WAITING, ""))
            if files.has_image(scene):
                state = J.DONE
            elif is_batch and state == J.DONE:
                state, detail = J.WAITING, "Không còn tệp ảnh. Bấm Chạy để tạo lại."
            row = {"scene": scene, "state": state, "detail": detail}
            if is_batch:
                row["prompt"] = prompts[scene]
            rows.append(row)
        # Với một đợt khác đợt đang chạy, không gán nhầm trạng thái và lỗi của lần chạy kia. Dự án giữ cách cũ.
        shown = current if is_batch else run
        return {
            "ok": True,
            "running": bool(running and shown),
            "rows": rows,
            "error": shown.error if shown else "",
            "report": _report_json(shown.report) if shown else None,
            **where,
        }
