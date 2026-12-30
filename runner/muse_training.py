"""Huấn luyện Muse: gửi CÙNG một tin nhắn (kiến thức, quy tắc, danh sách công cụ…) cho từng tài khoản Muse đã chọn.

Mỗi tài khoản = một lượt (bảng muse_training_runs). Bộ chạy nền lần lượt nhận lượt khi tài khoản rảnh (không tranh
tài khoản đang tạo video / ảnh), mở Muse của tài khoản đó, gửi tin nhắn và đợi Muse trả lời, lưu lại câu trả lời.

An toàn:
- Gửi tin nhắn chữ, không tạo video / ảnh. Muse chỉ "nhớ" nếu tài khoản bật bộ nhớ / cá nhân hóa của Muse.
- Ghi "đã gửi" ngay trước khi bấm gửi. Lỗi / tắt app sau khi đã gửi → "chưa rõ", KHÔNG tự gửi lại (tránh gửi trùng).
"""
import time
import uuid

from .muse import MuseBrowser, MuseFailure, prompt_marker

SCHEMA = """
CREATE TABLE IF NOT EXISTS muse_training (
    id TEXT PRIMARY KEY, text TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS muse_training_runs (
    id TEXT PRIMARY KEY, training_id TEXT NOT NULL, account_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'waiting',
    submitted INTEGER NOT NULL DEFAULT 0, reply TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS muse_training_runs_status ON muse_training_runs(status);
"""
MAX_TEXT = 20000
STATUS_NAMES = {"waiting": "Chờ lượt", "running": "Đang gửi", "done": "Đã trả lời", "error": "Lỗi, chưa gửi",
                "uncertain": "Chưa rõ", "cancelled": "Đã hủy"}


class MuseTraining:
    def __init__(self, store):
        self.store = store

    def start(self, text, account_ids=None):
        text = str(text or "").strip()
        if not text:
            raise ValueError("Nhập nội dung huấn luyện trước.")
        if len(text) > MAX_TEXT:
            raise ValueError(f"Nội dung dài quá {MAX_TEXT:,} ký tự. Chia thành nhiều lần.".replace(",", "."))
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id,enabled FROM accounts ORDER BY rowid").fetchall()
            known = {r["id"]: r["enabled"] for r in rows}
            if account_ids is None:
                ids = [i for i, on in known.items() if on]
            else:
                if not isinstance(account_ids, list) or any(i not in known for i in account_ids):
                    raise ValueError("Có tài khoản Muse không còn tồn tại. Tải lại danh sách.")
                ids = list(dict.fromkeys(account_ids))
            if not ids:
                raise ValueError("Chưa có tài khoản Muse nào đang bật để huấn luyện.")
            now = time.time()
            training = uuid.uuid4().hex
            db.execute("INSERT INTO muse_training(id,text,created) VALUES(?,?,?)", (training, text, now))
            db.executemany("""INSERT INTO muse_training_runs(id,training_id,account_id,status,created,updated)
                              VALUES(?,?,?,'waiting',?,?)""", [(uuid.uuid4().hex, training, i, now, now) for i in ids])
        return {"id": training, "accounts": len(ids)}

    def claim(self):
        """Một lượt đang chờ có tài khoản rảnh → (run + text, account), đánh dấu tài khoản bận. Không thì None."""
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT r.*, t.text, a.id AS acc FROM muse_training_runs r
                                JOIN muse_training t ON t.id=r.training_id JOIN accounts a ON a.id=r.account_id
                                WHERE r.status='waiting' AND a.enabled=1 AND a.state IN ('new','ready')
                                ORDER BY r.created, r.rowid LIMIT 1""").fetchone()
            if not row:
                return None
            now = time.time()
            db.execute("UPDATE muse_training_runs SET status='running',error='',updated=? WHERE id=?", (now, row["id"]))
            db.execute("UPDATE accounts SET state='busy',detail='Đang huấn luyện Muse',last_used=? WHERE id=?", (now, row["acc"]))
            account = dict(db.execute("SELECT * FROM accounts WHERE id=?", (row["acc"],)).fetchone())
            return dict(row), account

    def submitting(self, run_id):
        with self.store.connect() as db:
            db.execute("UPDATE muse_training_runs SET submitted=1,updated=? WHERE id=?", (time.time(), run_id))

    def url(self, run_id, url):
        with self.store.connect() as db:
            db.execute("UPDATE muse_training_runs SET url=?,updated=? WHERE id=?", (str(url)[:500], time.time(), run_id))

    def complete(self, run_id, reply):
        with self.store.connect() as db:
            db.execute("UPDATE muse_training_runs SET status='done',reply=?,error='',updated=? WHERE id=?",
                       (str(reply or "")[:4000], time.time(), run_id))
        self._briefed(run_id, True)

    def _briefed(self, run_id, ok):
        """Chạy theo lượt: lượt huấn luyện kịch bản xong → tài khoản bắt đầu nhận prompt (lỗi chưa gửi → nhường lượt)."""
        hook = getattr(self.store, "briefed", None)
        if not callable(hook):
            return
        with self.store.connect() as db:
            row = db.execute("SELECT account_id,training_id FROM muse_training_runs WHERE id=?", (run_id,)).fetchone()
            rotation = self.store.setting("account_rotation", None) or {}
            brief = rotation.get("brief_id") or ""
            # Câu hỏi hạn mức / bài huấn luyện khác vừa xong trong khi bản kịch bản còn chờ gửi: tài khoản CHƯA học xong.
            if row and row["training_id"] != brief and db.execute(
                    """SELECT 1 FROM muse_training_runs WHERE training_id=? AND account_id=? AND status IN ('waiting','running')
                       LIMIT 1""", (brief, row["account_id"])).fetchone():
                return
        if row:
            try:
                hook(row[0], ok or not rotation.get("on"))  # đã tắt Chạy theo lượt: không đưa về hàng chờ lượt (sẽ không ai gọi lại)
            except Exception:
                pass

    def fail(self, run_id, message):
        """Chưa gửi → lỗi (bấm Gửi lại); đã gửi → chưa rõ (không tự gửi lại)."""
        with self.store.connect() as db:
            sent = db.execute("SELECT submitted FROM muse_training_runs WHERE id=?", (run_id,)).fetchone()
            status = "uncertain" if sent and sent[0] else "error"
            db.execute("UPDATE muse_training_runs SET status=?,error=?,updated=? WHERE id=?",
                       (status, str(message or "Lỗi.")[:400], time.time(), run_id))
        self._briefed(run_id, status == "uncertain")  # đã gửi bản huấn luyện thì coi như đã học

    def release_account(self, account_id, state="ready", detail=""):
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET state=?,detail=? WHERE id=? AND state='busy'", (state, detail, account_id))

    def retry(self, run_id):
        """Chỉ lượt lỗi CHƯA gửi được gửi lại; lượt chưa rõ phải mở Muse kiểm tra (tránh gửi trùng)."""
        with self.store.connect() as db:
            row = db.execute("SELECT status FROM muse_training_runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise ValueError("Không tìm thấy lượt huấn luyện.")
            if row["status"] != "error":
                raise ValueError("Chỉ gửi lại được lượt lỗi chưa gửi.")
            db.execute("UPDATE muse_training_runs SET status='waiting',error='',updated=? WHERE id=?", (time.time(), run_id))

    def cancel(self):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            runs = [r[0] for r in db.execute("SELECT id FROM muse_training_runs WHERE status='waiting'")]
            db.execute("UPDATE muse_training_runs SET status='cancelled',updated=? WHERE status='waiting'", (time.time(),))
        for run_id in runs:  # tài khoản đang chờ học kịch bản: chia lượt lại (xếp huấn luyện mới), nếu không sẽ kẹt «Đang huấn luyện» mãi
            self._briefed(run_id, False)
        return len(runs)

    def recover(self):
        now = time.time()
        with self.store.connect() as db:
            sent = [r[0] for r in db.execute("SELECT id FROM muse_training_runs WHERE status='running' AND submitted=1")]
            db.execute("""UPDATE muse_training_runs SET status='waiting',updated=? WHERE status='running' AND submitted=0""", (now,))
            db.execute("""UPDATE muse_training_runs SET status='uncertain',error='Tool tắt sau khi đã gửi; mở Muse để xem.',
                          updated=? WHERE status='running' AND submitted=1""", (now,))
        for run_id in sent:  # đã gửi thì coi như đã học (giống fail): tài khoản không kẹt ở «Đang huấn luyện kịch bản»
            self._briefed(run_id, True)

    def overview(self, limit=5):
        with self.store.connect() as db:
            from .muse_quota import QUESTION  # câu hỏi hạn mức tự động không hiện trong danh sách huấn luyện
            trainings = [dict(r) for r in db.execute(
                "SELECT * FROM muse_training WHERE text<>? ORDER BY created DESC LIMIT ?", (QUESTION, limit))]
            for t in trainings:
                t["runs"] = [dict(r) for r in db.execute(
                    """SELECT r.id,r.account_id,r.status,r.reply,r.error,r.url,r.updated,COALESCE(a.email,'(đã xóa)') AS email
                       FROM muse_training_runs r LEFT JOIN accounts a ON a.id=r.account_id
                       WHERE r.training_id=? ORDER BY r.rowid""", (t["id"],))]
                for r in t["runs"]:
                    r["status_name"] = STATUS_NAMES.get(r["status"], r["status"])
                t["counts"] = {s: sum(r["status"] == s for r in t["runs"]) for s in STATUS_NAMES}
        return {"trainings": trainings, "max_text": MAX_TEXT}


def send_training(browser, text, before_submit, timeout=300, poll=3.0, sleep=time.sleep, clock=time.monotonic):
    """Gửi tin nhắn huấn luyện vào ô chat Muse và đợi Muse trả lời xong. Trả câu trả lời (chữ)."""
    browser.guard()
    if browser.named("button", {"Dừng"}):
        browser.wait_previous()
    box = browser.composer()
    if not box:
        raise MuseFailure("Phiên đăng nhập đã hết hạn hoặc ô nhập Muse thay đổi. Chưa gửi.", state="attention", unsent=True)
    browser.clear_attachments()
    marker = prompt_marker(text)
    with browser.exclusive():
        browser.type_and_send(box, text, text, marker, [], before_submit, True)
    browser.phase("Muse đang trả lời")
    deadline, last, stable = clock() + timeout, "", 0
    while clock() < deadline:
        sleep(poll)
        reply = browser.reply_text(marker)
        busy = bool(browser.named("button", {"Dừng"}))
        stable = stable + 1 if reply and reply == last and not busy else 0
        if stable >= 2:
            return reply
        last = reply
    raise MuseFailure("Đã gửi nhưng chưa thấy Muse trả lời xong. Mở Muse của tài khoản để xem; không tự gửi lại.", pending=True)


MuseBrowser.send_training = lambda self, text, before_submit, timeout=300: send_training(self, text, before_submit, timeout)
