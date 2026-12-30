"""Persistent prompt-to-video queue using the existing Google Flow Chrome driver."""
import re
import tempfile
import threading
import time
import uuid
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from .flow import FLOW_URL, FlowImageSession
from .hana_short.veo import FlowVeo, try_flow_direct_mp4_fetch, wait_download
from .muse import valid_mp4
from . import veo_api
from .simple_prompt import strip_header


def flow_home_url(value):
    if value in (None, ""):
        return FLOW_URL
    if isinstance(value, str) and re.fullmatch(
        r"https://flow\.google\.com(?:/u/[0-9]+)?/?(?:\?pli=1)?", value.strip(), re.IGNORECASE
    ):
        return value.strip()
    raise ValueError("Nhập liên kết trang dự án như https://flow.google.com/u/2/?pli=1.")


class VeoBatch:
    def __init__(self, store, engine, license_manager, data, key_vault=None):
        self.store = store
        self.engine = engine
        self.license = license_manager
        self.key_vault = key_vault
        self.output = Path(data) / "veo"
        self.lock = threading.Lock()
        self.running = False
        self.paused = threading.Event()
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS veo_jobs (
                id TEXT PRIMARY KEY, prompt TEXT NOT NULL, model TEXT NOT NULL, aspect TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'waiting', detail TEXT NOT NULL DEFAULT '')""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(veo_jobs)")}
            if "provider" not in columns:
                db.execute("ALTER TABLE veo_jobs ADD COLUMN provider TEXT NOT NULL DEFAULT 'chrome'")
            if "operation" not in columns:
                db.execute("ALTER TABLE veo_jobs ADD COLUMN operation TEXT NOT NULL DEFAULT ''")
            if "batch" not in columns:
                db.execute("ALTER TABLE veo_jobs ADD COLUMN batch TEXT NOT NULL DEFAULT ''")
            if "ordinal" not in columns:
                db.execute("ALTER TABLE veo_jobs ADD COLUMN ordinal INTEGER NOT NULL DEFAULT 0")
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_veo_jobs_batch_ordinal "
                "ON veo_jobs(batch, ordinal) WHERE batch <> ''"
            )
            db.execute("UPDATE veo_jobs SET status='waiting', detail='' WHERE status='preparing'")
            db.execute("""UPDATE veo_jobs SET status='uncertain', detail='Kiểm tra dự án Flow: ' || detail
                          WHERE status='submitted' AND (provider='chrome' OR operation='')""")
            db.execute("UPDATE veo_jobs SET detail='Đã lưu mã tác vụ API. Bấm Chạy để tiếp tục.' WHERE status='submitted' AND provider='api' AND operation<>''")

    def enqueue(self, text=None, model="Veo 3.1 - Fast", aspect="16:9", provider="chrome", *, prompts=None, expected_count=None, batch=None):
        if prompts is not None:
            if not isinstance(prompts, (list, tuple)):
                raise ValueError("Danh sách prompt Veo không hợp lệ.")
            clean_prompts = [str(p).strip() for p in prompts if str(p).strip()]
        else:
            clean_prompts = [line.strip() for line in text.splitlines() if line.strip()] if isinstance(text, str) else []
        if expected_count is not None:
            try:
                expected = int(expected_count)
            except (TypeError, ValueError):
                raise ValueError("Số lượng prompt Veo không hợp lệ.") from None
            if len(clean_prompts) != expected:
                raise ValueError(f"Số lượng prompt Veo ({len(clean_prompts)}) không khớp dự kiến ({expected}).")
        if not 1 <= len(clean_prompts) <= 200 or any(len(prompt) > 20000 for prompt in clean_prompts):
            raise ValueError("Nhập 1–200 prompt, mỗi dòng tối đa 20.000 ký tự.")
        if model not in ("Veo 3.1 - Fast", "Veo 3.1 - Quality", "Veo 3.1 - Lite") or aspect not in ("16:9", "9:16"):
            raise ValueError("Mô hình hoặc tỉ lệ khung hình không hợp lệ.")
        if provider not in ("chrome", "api"):
            raise ValueError("Phương thức Veo không hợp lệ.")
        if provider == "api" and model not in veo_api.MODELS:
            raise ValueError("API hỗ trợ Veo 3.1 Fast và Quality.")
        batch_id = str(batch or "").strip()
        import sqlite3
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if batch_id and db.execute("SELECT 1 FROM veo_jobs WHERE batch=? LIMIT 1", (batch_id,)).fetchone():
                return {"added": 0, "duplicate": True}
            try:
                db.executemany(
                    "INSERT INTO veo_jobs (id,prompt,model,aspect,provider,batch,ordinal) VALUES (?,?,?,?,?,?,?)",
                    [(uuid.uuid4().hex, prompt, model, aspect, provider, batch_id, idx) for idx, prompt in enumerate(clean_prompts)],
                )
            except sqlite3.IntegrityError:
                return {"added": 0, "duplicate": True}
        return {"added": len(clean_prompts)}

    def status(self):
        with self.store.connect() as db:
            jobs = [dict(row) for row in db.execute("SELECT * FROM veo_jobs ORDER BY rowid DESC")]
        return {"jobs": jobs, "running": self.running, "pausing": self.running and self.paused.is_set(),
                "flow_status": self.engine.flow_status}

    def start(self, flow_url=FLOW_URL, provider="chrome"):
        with self.lock:
            if self.running:
                return
            if provider not in ("chrome", "api"):
                raise ValueError("Phương thức Veo không hợp lệ.")
            if provider == "api" and (not self.key_vault or not self.key_vault.credential("gemini")[0]):
                raise ValueError("Hãy lưu Google API key trong Cài đặt Veo 3.")
            with self.store.connect() as db:
                if not db.execute(
                    "SELECT 1 FROM veo_jobs WHERE provider=? AND "
                    "(status='waiting' OR (status IN ('submitted','download_failed') AND operation<>'')) LIMIT 1",
                    (provider,),
                ).fetchone():
                    raise ValueError("Hàng đợi Veo chưa có prompt chờ.")
            if provider == "api":  # video Google đã làm xong nhưng tải lỗi: bấm Chạy là tải lại (trước đây không có gì xảy ra)
                with self.store.connect() as db:
                    db.execute("UPDATE veo_jobs SET status='submitted' WHERE provider='api' AND status='download_failed' "
                               "AND operation<>''")
            self.paused.clear()
            self.running = True
            try:
                if provider == "api":
                    threading.Thread(target=self.run_api, daemon=True).start()
                else:
                    self.engine.queue_flow(partial(self.run, flow_url))
            except Exception:
                self.running = False
                raise

    def pause(self):
        self.paused.set()

    def update(self, job, status, detail=""):
        with self.store.connect() as db:
            db.execute("UPDATE veo_jobs SET status=?, detail=? WHERE id=?", (status, detail, job))

    def delete(self, job):
        with self.store.connect() as db:
            if not db.execute("DELETE FROM veo_jobs WHERE id=? AND status IN ('waiting','error','uncertain','download_failed')",
                              (job,)).rowcount:
                raise ValueError("Chỉ có thể xóa tác vụ chờ, lỗi hoặc chưa rõ kết quả.")

    def retry(self, job):
        with self.store.connect() as db:
            row = db.execute("SELECT status, provider, operation FROM veo_jobs WHERE id=?", (job,)).fetchone()
            if not row or row["status"] not in ("error", "download_failed"):
                raise ValueError("Chỉ có thể thử lại tác vụ đã báo lỗi.")
            if row["status"] == "download_failed" and row["provider"] == "api" and row["operation"]:
                db.execute("UPDATE veo_jobs SET status='submitted', detail='Đã giữ mã tác vụ API để tải lại video.' WHERE id=?", (job,))
            else:
                db.execute("UPDATE veo_jobs SET status='waiting', detail='', operation='' WHERE id=?", (job,))

    def claim(self):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM veo_jobs WHERE status='waiting' AND provider='chrome' ORDER BY rowid LIMIT 1").fetchone()
            if job:
                db.execute("UPDATE veo_jobs SET status='preparing', detail='' WHERE id=?", (job["id"],))
        return job

    def run(self, flow_url, cancel=False):
        try:
            if cancel:
                return
            self.output.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="flow-", dir=self.output) as folder:
                flow = FlowVeo({}, lambda: FlowImageSession(self.engine.flow_profile, folder, flow_url))
                try:
                    self.process(flow, Path(folder), flow_url)
                finally:
                    flow.close()
        except Exception as error:
            self.engine.flow_status = str(error)[:500]
        finally:
            with self.lock:
                self.running = False

    def process(self, flow, folder, flow_url=FLOW_URL):
        project = ""
        applied_spec = None
        account_path = urlsplit(flow_url).path.rstrip("/")
        while not self.paused.is_set() and not self.engine.closing:
            job = self.claim()
            if not job:
                return
            job_id = job["id"]
            submitted = False
            try:
                self.license.check("create_jobs")
                self.engine.flow_status = "Đang mở dự án và chuẩn bị prompt Veo"
                state = flow.call("state")
                self.check_page(state)
                if not project:
                    current = urlsplit(state.get("url", ""))
                    if account_path and (current.hostname != "flow.google.com" or current.path.rstrip("/") != account_path):
                        raise ValueError("Flow không mở đúng tài khoản trong liên kết. Kiểm tra tài khoản trong cửa sổ đăng nhập.")
                    opened = flow.call("openNewProject")
                    if not opened.get("ok"):
                        if flow.looks_signed_out():
                            raise ValueError("Hãy đăng nhập Google Flow rồi đóng cửa sổ Chrome đăng nhập.")
                        raise ValueError(opened.get("detail") or "Không mở được dự án Flow.")
                    project = opened["url"]
                    applied_spec = None
                elif not state.get("onProject") or state.get("url") != project:
                    raise ValueError("Chrome đã rời dự án Veo đang chạy.")
                drv = getattr(flow, "driver", None) if getattr(flow, "session", None) is not None else None
                is_pw = getattr(drv, "engine_id", "") == "playwright"
                want_spec = (job["model"], job["aspect"])
                if not (is_pw and applied_spec == want_spec):
                    settings = flow.call("applySettings", {
                        "model": job["model"], "aspect_ratio": job["aspect"], "outputs": "x1", "duration_label": "8 giây",
                    })
                    if not settings.get("ok"):
                        raise ValueError(settings.get("detail") or "Flow chưa áp dụng cài đặt Veo.")
                    if is_pw and settings.get("summary"):
                        applied_spec = want_spec
                prompt = flow.call("setPrompt", strip_header(job["prompt"]))
                if not prompt.get("ok"):
                    raise ValueError(prompt.get("detail") or "Flow chưa nhận prompt.")
                before = flow.call("snapshot")
                state = flow.call("state")
                self.check_page(state)
                if state.get("url") != project:
                    raise ValueError("Chrome đã rời dự án Veo đang chạy.")
                if self.paused.is_set() or self.engine.closing:
                    self.update(job_id, "waiting")
                    return
                reserved = self.license.reserve_jobs(1)
                try:
                    self.update(job_id, "submitted", project)
                except Exception:
                    self.license.refund_jobs(reserved, 1)
                    raise
                submitted = True
                if drv is None and getattr(flow, "session", None) is not None:
                    drv = getattr(flow, "driver", None)
                    is_pw = getattr(drv, "engine_id", "") == "playwright"
                if is_pw and hasattr(drv, "mark_page_media_baseline"):
                    drv.mark_page_media_baseline()
                self.engine.flow_status = "Đã gửi prompt, đang chờ video từ Google Flow"
                result = flow.call("clickGenerateAndConfirm", 60, before)
                if not result.get("ok"):
                    submitted = result.get("unknown") is not False
                    if not submitted:
                        self.license.refund_jobs(reserved, 1)
                    raise ValueError(result.get("detail") or "Flow chưa xác nhận yêu cầu.")
                evidence = result["evidence"]
                deadline = time.monotonic() + 900
                while time.monotonic() < deadline and not self.engine.closing:
                    self.check_page(flow.call("state"))
                    watched = flow.call("watch", evidence, before["keys"], 4)
                    if watched["state"] != "running":
                        break
                else:
                    raise ValueError("Đã dừng chờ kết quả Flow. Kiểm tra dự án trước khi tạo lại.")
                if watched["state"] == "failed":
                    self.update(job_id, "error", watched.get("detail") or "Flow báo tạo video thất bại.")
                    continue
                tile = watched.get("tile") or {}
                if watched["state"] != "done" or not tile.get("key") or not tile.get("isVideo"):
                    raise ValueError(watched.get("detail") or "Chưa xác định được video của prompt này.")
                new_keys = set(flow.call("snapshot")["keys"]) - set(before["keys"])
                if new_keys != {tile["key"]}:
                    raise ValueError("Không xác định được duy nhất một video mới cho prompt này.")
                path = try_flow_direct_mp4_fetch(drv, tile, folder, allow_intercepted=(len(new_keys) == 1)) if is_pw else None
                if path is None:
                    files = {file.name for file in folder.iterdir()}
                    if is_pw and hasattr(drv, "clear_page_downloads"):
                        drv.clear_page_downloads()
                    download = flow.call("download", tile["key"], 0)
                    if not download.get("ok"):
                        raise ValueError(download.get("detail") or "Không tải được video.")
                    path = wait_download(folder, files, 120, drv)
                if not path or not valid_mp4(path):
                    raise ValueError("Flow chưa tải về một video MP4 hợp lệ.")
                path.replace(self.output / f"{job_id}.mp4")
                self.update(job_id, "done")
                self.engine.flow_status = "Đã tải video Veo"
            except Exception as error:
                detail = str(error)[:450]
                if submitted and project:
                    detail = f"{detail} · Kiểm tra dự án Flow: {project}"
                self.update(job_id, "uncertain" if submitted else "error", detail)
                self.engine.flow_status = detail
                return

    def run_api(self):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            while not self.paused.is_set() and not self.engine.closing:
                with self.store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    job = db.execute("SELECT * FROM veo_jobs WHERE provider='api' AND (status='waiting' OR (status='submitted' AND operation<>'')) ORDER BY rowid LIMIT 1").fetchone()
                    if job and job["status"] == "waiting":
                        db.execute("UPDATE veo_jobs SET status='preparing', detail='' WHERE id=?", (job['id'],))
                if not job:
                    return
                job_id, operation = job['id'], job['operation']
                self.engine.flow_status = 'Đang xử lý video bằng Google API'
                submitted = bool(operation)
                try:
                    self.license.check('create_jobs')
                    key = self.key_vault.credential('gemini')[0]
                    if not key:
                        raise ValueError('Hãy lưu Google API key trong Cài đặt Veo 3.')
                    if not operation:
                        if job['model'] not in veo_api.MODELS:
                            raise ValueError('API hỗ trợ Veo 3.1 Fast và Quality.')
                        if self.paused.is_set() or self.engine.closing:
                            self.update(job_id, 'waiting')
                            return
                        reserved = self.license.reserve_jobs(1)
                        try:
                            self.update(job_id, 'submitted', 'Đang gửi đến Google API')
                        except Exception:
                            self.license.refund_jobs(reserved, 1)
                            raise
                        submitted = True
                        operation = veo_api.start(key, job['model'], job['aspect'], job['prompt'])
                        with self.store.connect() as db:
                            db.execute("UPDATE veo_jobs SET operation=?, detail=? WHERE id=?", (operation, 'Google API đang tạo video', job_id))
                    deadline = time.monotonic() + 1800
                    transient_polls = 0
                    result = {}
                    while not self.engine.closing and not self.paused.is_set() and time.monotonic() < deadline:
                        try:
                            result = veo_api.poll(key, operation)
                            transient_polls = 0
                        except Exception as poll_err:
                            code = getattr(poll_err, 'code', 0)
                            if code in (429, 500, 502, 503, 504) and transient_polls < 5:
                                transient_polls += 1
                                delay = getattr(poll_err, 'retry_after', None) or min(16.0, 2.0 ** transient_polls)
                                self.engine.flow_status = f'Google API tạm bận (HTTP {code}), thử kiểm tra lại sau {int(delay)}s…'
                                if self.paused.wait(delay):
                                    break
                                continue
                            if code in (404, 410):  # 400 còn là khóa API sai: giữ tác vụ, sửa khóa rồi chạy tiếp
                                # Google không còn giữ tác vụ này: hỏi lại mãi vô ích và chặn mọi prompt phía sau.
                                result = {'lost': code}
                                break
                            raise
                        if result.get('done'):
                            break
                        if self.paused.wait(2.5):
                            break
                    else:
                        if not self.paused.is_set():
                            raise ValueError('Video đang xử lý. Bấm Chạy để tiếp tục theo dõi.')
                    if self.paused.is_set() or self.engine.closing:
                        self.update(job_id, 'submitted', 'Đã tạm dừng theo dõi; bấm Chạy để tiếp tục.')
                        return
                    if result.get('lost'):
                        detail = (f"Google không còn tìm thấy tác vụ này (HTTP {result['lost']}); không lấy được video. "
                                  f"Xóa tác vụ rồi thêm lại prompt nếu cần. Mã: {operation}")
                        self.update(job_id, 'uncertain', detail)
                        self.engine.flow_status = detail
                        continue
                    if result.get('error'):
                        self.update(job_id, 'error', 'Google API báo tạo video thất bại.')
                        continue
                    try:
                        veo_api.download(key, result, self.output / (job_id + '.mp4'))
                    except Exception as dl_err:
                        dl_detail = f"Đã tạo video nhưng tải về lỗi (giữ mã {operation}): {str(dl_err)[:320]}"
                        self.update(job_id, 'download_failed', dl_detail)
                        self.engine.flow_status = dl_detail
                        continue
                    self.update(job_id, 'done')
                    self.engine.flow_status = 'Đã tải video Veo từ Google API'
                except Exception as error:
                    detail = str(error)[:450]
                    # A known operation is safe to poll again, but an unknown submission must never be resent automatically.
                    self.update(job_id, 'submitted' if operation else ('uncertain' if submitted else 'error'), detail)
                    self.engine.flow_status = detail
                    return
        finally:
            with self.lock:
                self.running = False

    def stop(self):
        self.paused.set()

    @staticmethod
    def check_page(state):
        if state.get("login"):
            raise ValueError("Hãy đăng nhập Google Flow rồi đóng cửa sổ Chrome đăng nhập.")
        if state.get("captcha"):
            raise ValueError("Flow yêu cầu xác minh CAPTCHA trong Chrome.")
        if state.get("quota"):
            raise ValueError("Flow báo hết lượt hoặc tín dụng.")
