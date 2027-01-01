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
import time
from random import randint
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from . import batch as B
from . import jobs as J
from . import prompts as P
from .flow_driver import FlowClaimDriver
from .project import Project, ProjectError
from .runner import MAX_PARALLEL, ClaimRunner, RunReport


@dataclass
class _Run:
    """Lần chạy hiện tại hoặc gần nhất."""
    path: Path
    is_batch: bool
    prompts: dict[int, str]
    store: J.JobStore
    runner: ClaimRunner | None = None
    stop: threading.Event = field(default_factory=threading.Event)
    workers: dict = field(default_factory=dict)
    wake: dict = field(default_factory=dict)
    active: dict = field(default_factory=dict)
    full: set = field(default_factory=set)
    paced: bool = False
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
        self._checking = set()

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
        if self._checking:
            raise RuntimeError("Đợi kiểm tra đăng nhập Flow hoàn tất.")
        if self.running:
            raise RuntimeError("Claim Studio đang chạy. Bấm Dừng trước khi chạy lại.")

    @staticmethod
    def _check_accounts(accounts):
        if accounts is not None:
            if not isinstance(accounts, list) or not accounts or any(type(i) is not int or not 1 <= i <= 10 for i in accounts):
                raise ValueError("Chọn tài khoản Flow từ 1 đến 10.")
            if len(set(accounts)) != len(accounts):
                raise ValueError("Tài khoản Flow bị trùng.")

    def start(self, folder: str, kind: str, quality: str, parallel: int, *, accounts=None, paced=False) -> dict:
        """Chạy một dự án có `du_an.json`."""
        count = self._check_options(kind, parallel)
        self._check_accounts(accounts)
        path = Path(folder).expanduser()
        with self._lock:
            self._check_idle()
            prompts = self._load(path)
            project = Project.open_or_create(path.parent, path.name)
            store = J.JobStore(path / B.JOBS_FILE)
            self._launch(path, False, prompts, project, store, quality, count, accounts=accounts, project_key=path.name,
                         aspect=self._aspect(path), paced=paced)
            return {"ok": True, "running": True, "total": len(prompts)}

    def start_batch(self, text: str, folder: str, quality: str = "1k", parallel: int = 1, kind: str = "image",
                    *, accounts=None, paced=False) -> dict:
        """Chạy danh sách prompt dán vào; ảnh lưu trong thư mục con theo ngày giờ của `folder`."""
        count = self._check_options(kind, parallel)
        self._check_accounts(accounts)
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
            self._launch(path, True, prompts, project, store, quality, count, accounts=accounts,
                         project_key=B.project_key(path), paced=paced)
            return {"ok": True, "running": True, "total": len(prompts), "folder": str(path)}

    def profile(self, account):
        if type(account) is not int or not 1 <= account <= 10:
            raise ValueError("Tài khoản Flow không hợp lệ.")
        if account == 1:
            return self.flow_profile
        return self.downloads.parent / f"flow-{account}" / "chrome" / "Default"

    def accounts(self):
        """Current or most recent run, including the original single-profile runner."""
        with self._lock:
            run = self._run
            running = self.running
            workers = dict(run.workers) if run else {}
            checking = set(self._checking)
        if run and not workers:
            workers[1] = {"state": "running" if running else "finished"}
        rows = {}
        for number in range(1, 11):
            profile = self.profile(number)
            exists = (profile.parent / "Local State").is_file()
            worker = workers.get(number, {})
            status = worker.get("state", "idle")
            if number in checking:
                status = "checking"
            rows[number] = {"id": number, "exists": exists, "state": status,
                            "reason": worker.get("reason", ""), "done": 0, "error": 0, "review": 0}
        if run:
            for job in run.store.list("image"):
                if job.scene not in run.prompts:
                    continue
                number = job.account if run.workers else 1
                if number in rows and job.state in (J.DONE, J.ERROR, J.REVIEW, J.UNCERTAIN):
                    field_name = "review" if job.state in (J.REVIEW, J.UNCERTAIN) else job.state
                    rows[number][field_name] += 1
        return {"accounts": list(rows.values()), "running": running}

    def check_login(self, account):
        from runner.flow import FlowImageSession, JS_FLOW_PAGE
        profile = self.profile(account)
        with self._lock:
            if self.running or account in self._checking:
                raise ValueError("Đợi Claim hoặc lượt kiểm tra hiện tại hoàn tất.")
            if not (profile.parent / "Local State").is_file():
                return {"status": "Cần đăng nhập"}
            self._checking.add(account)
        try:
            session = FlowImageSession(profile, self.downloads.parent / f"flow-{account}" / "check")
            try:
                for _ in range(20):
                    page = session.driver.execute_script(JS_FLOW_PAGE) or {}
                    if page.get("signIn"):
                        return {"status": "Cần đăng nhập"}
                    if not page.get("loading") and page.get("host") in ("flow.google.com", "labs.google"):
                        info = session.driver.execute_script(r"""
                            const labels = Array.from(document.querySelectorAll('[aria-label], [title]'),
                                e => e.getAttribute('aria-label') || e.title || '');
                            const account = labels.find(s => /Google Account|Tài khoản Google/i.test(s));
                            const email = account?.match(/[\w.+-]+@[\w.-]+\.[a-z]+/i)?.[0];
                            const ready = /Dự án mới|New project/i.test(document.body.innerText);
                            return {email, ready};
                        """) or {}
                        if info.get("email") or info.get("ready"):
                            return {"status": "Đã đăng nhập", "email": info.get("email") or ""}
                    time.sleep(0.5)
                return {"status": "Chưa xác định"}
            finally:
                session.close()
        finally:
            with self._lock:
                self._checking.discard(account)

    def login(self, account):
        import subprocess
        from runner.flow import FLOW_URL, chrome_profile_arguments
        from runner.gemini_web import chrome_executable
        profile = self.profile(account)
        with self._lock:
            if account in self._checking:
                raise ValueError("Đang kiểm tra tài khoản này.")
            if self.running and self._run.workers.get(account, {}).get("state") != "waiting":
                raise ValueError("Chỉ đăng nhập lại tài khoản đang chờ phục hồi.")
            profile.mkdir(parents=True, exist_ok=True)
            subprocess.Popen([chrome_executable(), *chrome_profile_arguments(profile), "--no-first-run", FLOW_URL])
        return {"ok": True}

    def resume(self, account):
        self.profile(account)
        with self._lock:
            run = self._run
            if not self.running or run.stop.is_set() or run.workers.get(account, {}).get("state") != "waiting":
                raise ValueError("Tài khoản này không chờ phục hồi.")
            run.workers[account] = {"state": "running"}
            run.full.discard(account)
            run.wake[account].set()
        return {"ok": True}

    def _worker(self, run, account, project, quality, parallel, project_key, aspect):
        from runner.flow import FlowImageSession
        store = run.store.for_account(account)
        downloads = self.downloads if account == 1 else self.downloads.parent / f"flow-{account}" / "downloads"
        remaining = randint(20, 30) if run.paced else 0
        next_send = 0.0
        pause_state = "delay"

        def transfer(reason):
            with self._lock:
                run.full.add(account)
                targets = [i for i, worker in run.workers.items()
                           if i not in run.full and worker["state"] in ("running", "finished", "delay", "break")]
                if run.stop.is_set() or not targets:
                    return
                targets.sort(key=lambda i: run.workers[i]["state"] != "finished")
                for target in store.transfer_waiting(targets):
                    if run.workers[target]["state"] == "finished":
                        run.workers[target] = {"state": "running"}
                        run.wake[target].set()
                run.workers[account] = {"state": "full", "reason": reason}

        def wait_for_slot(seconds):
            if seconds <= 0:
                return
            run.workers[account] = {"state": pause_state, "until": next_send}
            run.stop.wait(seconds)
            run.workers[account] = {"state": "running"}

        def after_image():
            nonlocal remaining, next_send, pause_state
            remaining -= 1
            batch_end = remaining == 0
            if batch_end:
                remaining = randint(20, 30)
            seconds = randint(300, 600) if batch_end else randint(15, 30)
            next_send = time.monotonic() + seconds
            pause_state = "break" if batch_end else "delay"
            if not run.stop.is_set() and store.counts("image")[J.WAITING]:
                wait_for_slot(seconds)

        while not run.stop.is_set():
            with self._lock:
                idle = not store.counts("image")[J.WAITING]
                if idle:
                    if account not in run.full:
                        run.workers[account] = {"state": "finished"}
                    if not any(w["state"] in ("running", "delay", "break", "waiting") for w in run.workers.values()):
                        for wake in run.wake.values():
                            wake.set()
                        return
            if idle:
                run.wake[account].wait()
                run.wake[account].clear()
                if not store.counts("image")[J.WAITING]:
                    break
                continue
            if run.paced:
                wait_for_slot(next_send - time.monotonic())
                if run.stop.is_set():
                    break
            session = None
            try:
                downloads.mkdir(parents=True, exist_ok=True)
                profile = self.profile(account)
                if run.paced and not (profile.parent / "Local State").is_file():
                    raise RuntimeError(f"Chọn Flow {account}, bấm Đăng nhập và đóng cửa sổ Chrome trước khi tiếp tục.")
                session = FlowImageSession(profile, downloads)
                driver = FlowClaimDriver(session, downloads, quality=quality, project_key=project_key,
                                         project_store=downloads.parent / "flow-projects.json")
                runner = ClaimRunner(project, store, driver)
                runner.on_capacity = transfer
                runner.all_prompts = run.prompts
                if run.paced:
                    driver.single_tab = True
                    runner.after_image = after_image
                with self._lock:
                    if run.stop.is_set():
                        break
                    run.active[account] = runner
                prompts = {j.scene: run.prompts[j.scene] for j in store.list("image")
                           if j.account == account and j.state == J.WAITING}
                report = runner.run("image", prompts, aspect=aspect, parallel=parallel)
                reason = report.blocked
            except Exception as error:
                reason = str(error)[:400] or type(error).__name__
                for job in store.list("image"):
                    if job.account == account and job.state in (J.SENDING, J.RUNNING):
                        store.set_state("image", job.scene, J.UNCERTAIN, reason)
            finally:
                if session:
                    session.close()
                with self._lock:
                    run.active.pop(account, None)
            if not reason or not store.counts("image")[J.WAITING]:
                continue
            with self._lock:
                if run.stop.is_set():
                    break
                run.workers[account] = {"state": "waiting", "reason": reason}
            run.wake[account].wait()
            run.wake[account].clear()
        with self._lock:
            if run.stop.is_set():
                run.workers[account] = {"state": "stopped"}

    def _group(self, run, groups, project, quality, parallel, project_key, aspect):
        threads = []
        for account in groups:
            thread = threading.Thread(target=self._worker, name=f"claim-flow-{account}", daemon=True,
                                      args=(run, account, project, quality, parallel, project_key, aspect))
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join()
        report = RunReport(stopped=run.stop.is_set())
        for job in run.store.list("image"):
            if job.state == J.DONE:
                report.done.append(job.scene)
            elif job.state == J.UNCERTAIN:
                report.uncertain.append(job.scene)
            elif job.state in (J.ERROR, J.REVIEW):
                report.errors[job.scene] = job.detail
        run.report = report

    def _launch(self, path, is_batch, prompts, project, store, quality, parallel, *, accounts, project_key,
                aspect="16:9", paced=False) -> None:
        from runner.flow import FlowImageSession  # import muộn: chỉ cần khi thật sự chạy Flow

        if paced:
            accounts = accounts or [1]
            parallel = 1
        if accounts:
            run = _Run(path, is_batch, prompts, store, paced=paced)
            for job in store.list("image"):
                if job.scene not in prompts:
                    continue
                if project.has_image(job.scene):
                    store.set_state("image", job.scene, J.DONE)
                elif job.state in (J.ERROR, J.DONE):
                    store.set_state("image", job.scene, J.WAITING)
            groups = store.distribute(prompts, accounts)
            run.workers = {i: {"state": "running"} for i in accounts}
            run.wake = {i: threading.Event() for i in accounts}
            run.thread = threading.Thread(target=self._group, daemon=True,
                                          args=(run, groups, project, quality, parallel, project_key, aspect))
            self._run = run
            run.thread.start()
            return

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
        with self._lock:
            run = self._run
            if run:
                run.stop.set()
                if run.runner:
                    run.runner.stop_event.set()
                for runner in run.active.values():
                    runner.stop_event.set()
                for wake in run.wake.values():
                    wake.set()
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

        owners = {}
        if current and (running or current.workers):
            try:
                jobs = current.store.list("image")
                known = {j.scene: (j.state, j.detail) for j in jobs}
                if current.workers:
                    owners = {j.scene: j.account for j in jobs}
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
            if owners.get(scene):
                row["account"] = owners[scene]
            if is_batch:
                row["prompt"] = prompts[scene]
            rows.append(row)
        # Với một đợt khác đợt đang chạy, không gán nhầm trạng thái và lỗi của lần chạy kia. Dự án giữ cách cũ.
        shown = current if is_batch else run
        return {
            "ok": True,
            "running": bool(running and shown),
            "rows": rows,
            "workers": {i: {"state": worker["state"], "seconds": max(0, round(worker["until"] - time.monotonic()))}
                        if "until" in worker else worker for i, worker in current.workers.items()} if current else {},
            "error": shown.error if shown else "",
            "report": _report_json(shown.report) if shown else None,
            **where,
        }
