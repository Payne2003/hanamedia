"""Tạo ảnh hàng loạt bằng Veo 3 (Google Flow trong Chrome) thay cho Muse Network.

Dùng lại bộ chạy Flow đã có cho ảnh tham chiếu (`reference_veo.FlowImages`): mỗi tác vụ ảnh là một prompt gửi vào Flow
ở chế độ Hình ảnh, chờ, tải ảnh về rồi ghi vào kho ảnh hàng loạt. Một cửa sổ Chrome, làm lần lượt từng ảnh.

Quy ước an toàn giữ nguyên như Muse: chưa gửi thì trả về hàng chờ; đã bấm Tạo mà không rõ kết quả thì đánh dấu cần kiểm tra,
KHÔNG tự gửi lại.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path


def _safe_filename(job_id: str, suffix: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", str(job_id or "img"))[:40] or "img"
    ext = suffix if suffix in (".png", ".jpg", ".jpeg", ".webp") else ".png"
    return f"flow-{base}{ext}"


class BatchFlowRefs:
    """Cầu nối: các lời gọi của bộ chạy Flow → trạng thái trong kho ảnh hàng loạt (`BatchImageStore`)."""

    def __init__(self, images, save_root, verify, on_status=lambda text: None):
        self.images = images
        self.save_root = save_root  # () -> Path thư mục lưu ảnh của tác vụ
        self.verify = verify  # (path) -> (ok, reason)
        self.on_status = on_status
        self.done_ids: set[str] = set()

    def phase(self, task_id, text, pct=0, url=""):
        self.on_status(f"{text}")

    def submitting(self, task_id, label=""):
        # Ngay trước khi bấm Tạo: ghi nhận đang gửi (nếu mất kết nối sau bước này thì đánh dấu "chưa rõ").
        self.images.mark_sending([str(task_id)])
        self.images.mark_sent([str(task_id)], chat_url="")

    def unsubmit(self, task_id):
        # Chắc chắn chưa gửi: đưa về hàng chờ.
        self.images.mark_unsent_requeue([str(task_id)], reason="Chưa gửi được lên Google Flow.")

    def fail(self, task_id, message, unsent=False, uncertain=False):
        jid = str(task_id)
        if unsent:
            self.images.mark_unsent_requeue([jid], reason=str(message)[:300])
        elif uncertain:
            self.images.mark_uncertain([jid], reason=str(message)[:300])
        else:
            self.images.mark_error(jid, str(message)[:300])

    def complete(self, task_id, data, filename):
        jid = str(task_id)
        folder = Path(self.save_root())
        folder.mkdir(parents=True, exist_ok=True)
        suffix = Path(filename).suffix.lower()
        path = folder / _safe_filename(jid, suffix)
        n = 2
        while path.exists():  # không ghi đè ảnh cũ
            path = folder / f"{path.stem}-{n}{path.suffix}"
            n += 1
        path.write_bytes(data)
        ok, reason = self.verify(path)
        if not ok:
            path.unlink(missing_ok=True)
            self.images.mark_download_failed(jid, reason, attempts=1, source_url="flow")
            return
        sha = hashlib.sha256(data).hexdigest()
        self.images.mark_done(jid, str(path), file_sha256=sha, worker_name="Google Flow", source_url="flow", attempts=1)
        self.done_ids.add(jid)


def run_flow_jobs(jobs, images, open_session, save_root, verify, stop=lambda: False, status=lambda text: None,
                  flow_factory=None):
    """Chạy lần lượt các tác vụ `jobs` (dict có id, prompt, aspect, ref_paths) trên Google Flow.

    Trả về tập id đã tải xong. `open_session(folder)` mở cửa sổ Flow (FlowImageSession).
    """
    from .reference_veo import FlowImages

    refs = BatchFlowRefs(images, save_root, verify, on_status=status)
    queue = list(jobs)

    def claim():
        if not queue:
            return None
        job = queue.pop(0)
        return [{
            "id": str(job["id"]),
            "kind": "image",
            "prompt": str(job["prompt"]),
            "aspect": str(job.get("aspect") or "16:9"),
            "input_files": list(job.get("ref_paths") or []),
        }]

    factory = flow_factory or FlowImages
    runner = factory(refs, claim, open_session, status=status, stop=stop)
    runner.run()
    return set(refs.done_ids)
