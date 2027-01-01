"""Chạy hàng loạt ảnh hoặc video của một dự án Claim Studio qua một bộ điều khiển Flow (`FlowDriver`).

Bộ điều khiển là một giao diện nhỏ, nên lõi này test được bằng Flow giả. Bộ điều khiển Flow thật (Chrome) làm ở bước sau.

Hành vi:
- Gửi nhiều cảnh cùng lúc, tối đa `parallel` (1–50). Các thao tác trên Flow vẫn lần lượt; chỉ phần chờ là song song.
- Flow báo quá nhiều lượt (`QuotaExceeded`): không mất việc, không gửi trùng, giảm số luồng về số đang chạy thật.
- Cảnh đã có tệp trong dự án thì bỏ qua. Không lưu trùng.
- Video: cần ảnh cùng số trong `Ảnh/`. Thiếu thì báo cảnh đó, không tạo.
- CAPTCHA, đăng nhập, hết credit (`Blocked`): dừng toàn bộ, cảnh chưa gửi quay về hàng chờ.
"""
from __future__ import annotations

import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from . import jobs as J
from .project import Project, ProjectError

MAX_PARALLEL = 50
MAX_ATTEMPTS = 3  # Flow hay tạo hỏng tạm thời: tự gửi lại, tổng cộng tối đa 3 lần mỗi cảnh
POLICY_RE = re.compile(r"vi phạm|chính sách|policy|violat", re.I)  # gửi lại cũng vô ích


class QuotaExceeded(Exception):
    """Flow báo quá nhiều lượt đang chạy hoặc giới hạn gửi. Cảnh này chưa gửi."""


class CapacityFull(QuotaExceeded):
    """Flow reports all concurrent generation slots in use before submit."""


class Blocked(Exception):
    """CAPTCHA, đăng nhập, hết credit, hoặc tài khoản sai. Phải dừng và báo người dùng."""


class SubmitUncertain(Exception):
    """Đã bấm Tạo nhưng không rõ Flow có nhận hay không."""


class FlowDriver(Protocol):
    def submit(self, job: J.SceneJob, prompt: str, aspect: str) -> str:
        """Gửi một prompt. Trả về mã ô kết quả. Raise QuotaExceeded / Blocked / SubmitUncertain / ValueError."""

    def poll(self, handle: str) -> str:
        """Trả về 'running', 'done' hoặc 'error:<lý do>'."""

    def fetch(self, handle: str, scene: int, dest_dir: Path) -> Path:
        """Đổi tên ô thành số cảnh rồi tải về `dest_dir`. Trả về đường dẫn tệp tải về."""


@dataclass
class RunReport:
    done: list[int] = field(default_factory=list)
    errors: dict[int, str] = field(default_factory=dict)
    uncertain: list[int] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)
    blocked: str = ""
    stopped: bool = False


class ClaimRunner:
    def __init__(self, project: Project, store: J.JobStore, driver: FlowDriver, *,
                 sleep: Callable[[float], None] = time.sleep, poll_seconds: float = 2.0,
                 quota_wait_seconds: float = 30.0):
        self.project = project
        self.store = store
        self.driver = driver
        self.sleep = sleep
        self.poll_seconds = poll_seconds
        self.quota_wait_seconds = quota_wait_seconds
        self.stop_event = threading.Event()
        self.after_image: Callable[[], None] | None = None
        self.on_capacity = None
        self.all_prompts = None

    def run(self, kind: str, prompts: dict[int, str], *, aspect: str = "16:9", parallel: int = 1,
            retry_uncertain: bool = False) -> RunReport:
        if kind not in J.KINDS:
            raise ValueError("Loại phải là image hoặc video.")
        if not 1 <= int(parallel) <= MAX_PARALLEL:
            raise ValueError(f"Số luồng phải từ 1 đến {MAX_PARALLEL}.")
        report = RunReport()
        self.store.ensure(kind, prompts.keys())
        if retry_uncertain:  # chỉ khi người dùng bấm Chạy: đồng ý gửi lại các cảnh chưa rõ
            self.store.requeue_uncertain(kind)
        for scene in sorted(prompts):  # cảnh đã có tệp thì đánh dấu xong, không gửi lại
            self._already_saved(kind, scene, report)
        limit = min(int(parallel), int(getattr(self.driver, "max_parallel", MAX_PARALLEL)))
        failures = 0  # số lần gửi hỏng liên tiếp
        attempts: dict[int, int] = {}
        inflight: dict[str, J.SceneJob] = {}
        staging = Path(tempfile.mkdtemp(prefix="claim-dl-"))
        try:
            while True:  # bấm Dừng: không gửi thêm, nhưng vẫn chờ và tải nốt các ảnh Flow đang tạo
                # 1. Gửi thêm cho đến khi đủ luồng.
                while len(inflight) < limit and not report.blocked and not self.stop_event.is_set():
                    batch = self.store.claim_waiting(kind, 1)
                    if not batch:
                        break
                    job = batch[0]
                    if self._already_saved(kind, job.scene, report):
                        continue
                    if kind == "video" and not self.project.has_image(job.scene):
                        self.store.set_state(kind, job.scene, J.ERROR, f"Thiếu ảnh cảnh {job.scene} trong Ảnh/.")
                        report.errors[job.scene] = "thiếu ảnh"
                        continue
                    try:
                        handle = self.driver.submit(job, (self.all_prompts or prompts)[job.scene], aspect)
                    except QuotaExceeded as error:
                        # Chưa gửi: trả về hàng chờ, giảm luồng về đúng số đang chạy thật, chờ rồi thử lại.
                        self.store.set_state(kind, job.scene, J.WAITING, "Flow đang bận, chờ gửi lại.")
                        if self.store.account:
                            report.blocked = str(error) or "Flow đang giới hạn lượt tạo."
                            if isinstance(error, CapacityFull) and self.on_capacity:
                                self.on_capacity(report.blocked)
                            break
                        limit = max(1, len(inflight))
                        self.sleep(self.quota_wait_seconds)
                        break
                    except Blocked as error:
                        self.store.set_state(kind, job.scene, J.WAITING, str(error))
                        report.blocked = str(error)
                        self.stop_event.set()
                        break
                    except SubmitUncertain as error:
                        self.store.set_state(kind, job.scene, J.UNCERTAIN, str(error))
                        report.uncertain.append(job.scene)
                        if self.after_image:
                            report.blocked = str(error)
                            break
                        continue
                    except ValueError as error:
                        self.store.set_state(kind, job.scene, J.ERROR, str(error))
                        report.errors[job.scene] = str(error)
                        continue
                    except Exception as error:  # noqa: BLE001 - lỗi trình duyệt ở một cảnh không làm chết cả đợt
                        reason = str(error)[:300]
                        if self.store.account:
                            self.store.set_state(kind, job.scene, J.UNCERTAIN, reason)
                            report.uncertain.append(job.scene)
                            report.blocked = reason or "Mất kết nối với Flow."
                            break
                        self.store.set_state(kind, job.scene, J.ERROR, reason)
                        report.errors[job.scene] = reason
                        failures += 1
                        if failures >= 3:  # hỏng liên tiếp: trang có vấn đề, đừng đốt hết các cảnh còn lại
                            report.blocked = f"Gửi prompt lỗi 3 lần liên tiếp: {reason}"
                            break
                        continue
                    failures = 0
                    self.store.set_state(kind, job.scene, J.RUNNING, "", handle=handle)
                    inflight[handle] = job
                if (report.blocked or self.stop_event.is_set()) and not inflight:
                    break
                if not inflight:
                    if self.store.counts(kind)[J.WAITING] == 0:
                        break  # hết việc
                    self.sleep(self.quota_wait_seconds)  # còn cảnh chờ (vừa bị Flow từ chối): thử lại
                # 2. Kiểm tra các ô đang chạy; ô xong thì tải và lưu.
                retry_pause = False
                for handle, job in list(inflight.items()):
                    status = self.driver.poll(handle)
                    if status == "running":
                        continue
                    del inflight[handle]
                    if status == "done":
                        self._finish(kind, job, handle, staging, report)
                        if self.after_image and not self.stop_event.is_set():
                            self.after_image()
                    else:
                        reason = status.split(":", 1)[-1][:300] or "Flow báo lỗi."
                        attempts[job.scene] = tries = attempts.get(job.scene, 0) + 1
                        if tries < MAX_ATTEMPTS and not POLICY_RE.search(reason):
                            self.store.set_state(kind, job.scene, J.WAITING, f"{reason} Tự gửi lại lần {tries + 1}.", handle="")
                            retry_pause = True
                            continue
                        self.store.set_state(kind, job.scene, J.ERROR, reason, handle=handle)
                        report.errors[job.scene] = reason
                if inflight:
                    self.sleep(self.poll_seconds)
                elif retry_pause and not self.stop_event.is_set():
                    self.sleep(self.quota_wait_seconds / 3)  # mọi ô đều hỏng: Flow đang trục trặc, nghỉ một chút
        finally:
            for f in staging.glob("*"):
                f.unlink(missing_ok=True)
            staging.rmdir()
        if self.stop_event.is_set():
            report.stopped = True
        return report

    def _already_saved(self, kind: str, scene: int, report: RunReport) -> bool:
        exists = self.project.has_image(scene) if kind == "image" else self.project.has_video(scene)
        if exists:
            self.store.set_state(kind, scene, J.DONE, "Đã có tệp, bỏ qua.")
            report.skipped.append(scene)
        return exists

    def _finish(self, kind: str, job: J.SceneJob, handle: str, staging: Path, report: RunReport) -> None:
        try:
            downloaded = self.driver.fetch(handle, job.scene, staging)
        except Exception as error:  # noqa: BLE001 - lỗi tải là lỗi của cảnh này, không dừng cả đợt
            self.store.set_state(kind, job.scene, J.ERROR, f"Tải về lỗi: {str(error)[:200]}", handle=handle)
            report.errors[job.scene] = "tải lỗi"
            return
        self.store.set_state(kind, job.scene, J.DOWNLOADED, "", handle=handle)
        try:
            with self.store.save_lock:
                self.project.save(job.scene, downloaded)
        except ProjectError as error:
            self.store.set_state(kind, job.scene, J.REVIEW, str(error), handle=handle)
            report.errors[job.scene] = str(error)
            return
        finally:
            Path(downloaded).unlink(missing_ok=True)
        self.store.set_state(kind, job.scene, J.DONE, "", handle=handle)
        report.done.append(job.scene)
