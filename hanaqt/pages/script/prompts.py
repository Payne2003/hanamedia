"""Bước 03 · Viết Prompt: bảng cảnh (mã cảnh, chương, thời lượng, lời thoại, prompt, ảnh tham chiếu, trạng thái) + thao tác hàng loạt.

Dùng cùng API /api/skills/review* với bước Kiểm duyệt (mỗi lần lưu là một phiên bản mới, lịch sử + khôi phục do backend giữ).
Quy tắc theo ngách do Skill quyết định (Skill Picker «prompt»): giao diện KHÔNG cứng quy tắc ngách nào.
Viết lại bằng Agent dùng đúng API có sẵn: một cảnh = review-rewrite; nhiều cảnh / cả kịch bản = review-revise (ghi rõ cảnh nào
được viết lại, cảnh khóa phải giữ nguyên).
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QMenu, QToolButton, QVBoxLayout,
                               QWidget)

from ...components.skill_panel import SkillPanel, engine_combo, line, textedit
from ...components.skill_picker import SkillPicker
from ...services.script_checks import run_checks
from ...widgets import Pill, button, confirm, field, label, note, row, section

PAGE_SIZE = 50
STATUS_FILTERS = [("all", "Tất cả"), ("missing", "Thiếu prompt"), ("warn", "Có cảnh báo"), ("locked", "Đã khóa"), ("ok", "Đạt")]
SCOPES = [("all", "Toàn bộ kịch bản"), ("chapter", "Chương đang lọc"), ("selected", "Các cảnh đã chọn")]


def snippet(text, n=80):
    t = " ".join(str(text or "").split())
    return (t[:n] + "…") if len(t) > n else (t or "—")


def chapter_key(name):
    """Chương 2 đứng trước chương 10."""
    return (0, int(name), "") if str(name).isdecimal() else (1, 0, str(name))


def rewrite_note(numbers, locked, user_note, skill_name="", whole=False):
    """Ghi chú gửi Agent: nêu rõ cảnh nào viết lại, cảnh khóa giữ nguyên, Skill áp dụng."""
    keep = sorted(set(locked))
    parts = []
    if whole:
        parts.append("Viết lại prompt cho TOÀN BỘ kịch bản.")
    else:
        parts.append("Chỉ viết lại prompt của các cảnh: " + ", ".join(str(n) for n in sorted(numbers)) + ". Giữ nguyên mọi cảnh khác.")
    if keep:
        parts.append("Các cảnh đã KHÓA, tuyệt đối giữ nguyên: " + ", ".join(str(n) for n in keep) + ".")
    if skill_name:
        parts.append(f"Áp dụng kỹ năng «{skill_name}» để viết prompt.")
    if user_note.strip():
        parts.append("Yêu cầu thêm: " + user_note.strip())
    return " ".join(parts)


class PromptsPanel(SkillPanel):
    continue_requested = Signal()
    scene_changed = Signal()

    def __init__(self, window, state):
        super().__init__(window)
        self.state = state
        self.file = ""
        self.sel = set()
        self.page_no = 0
        self.filters = {"q": "", "status": "all", "chapter": ""}
        self.skill_picker = SkillPicker(window, "prompt", state)

    # ---- dữ liệu ----
    def set_project(self, file):
        self.file = file
        self.sel.clear()
        self.page_no = 0
        self.filters["chapter"] = ""     # chương của dự án trước không áp cho dự án này
        self.ui["review"] = file
        self.skill_picker.set_skill(self.state.skill("prompt", file) if file else "")
        if self.visible_now and self.info is not None:
            self.render()

    def _set_body(self, widget):
        """Ô chọn Skill sống lâu hơn từng lần dựng bảng: rút ra trước khi khung cũ bị hủy (không thì lần sau dùng ô đã hủy)."""
        picker = getattr(self, "skill_picker", None)
        if picker is not None and not widget.isAncestorOf(picker):
            picker.setParent(self)
            picker.hide()
        super()._set_body(widget)

    def load_data(self):
        if not self.file:
            return {"review": None, "missing": True, "empty": True}
        try:
            return {"review": self.c("review", {"file": self.file}), "missing": False}
        except Exception as e:  # noqa: BLE001
            if "chưa mở bản duyệt" not in str(e):
                raise                    # mất kết nối / tệp hỏng: hiện đúng lỗi, không mời «Mở bản duyệt»
            return {"review": None, "missing": True}

    def _scenes(self, d):
        return list((d.get("review") or {}).get("scenes") or [])

    def locked(self):
        return self.state.locked(self.file) if self.file and self.state.project(self.file) else set()

    # ---- giao diện ----
    def build(self, d):
        w, lay = self.page()
        if d.get("empty"):
            self.set_actions()
            lay.addWidget(note("Chọn hoặc tạo một dự án ở thanh trên (hoặc viết kịch bản ở bước 02) để có danh sách prompt.", "accent", "help"))
            lay.addStretch(1)
            return w
        v = d.get("review")
        if d.get("missing") or not v:
            self.set_actions()
            lay.addWidget(note("Dự án này chưa mở bản duyệt. Mở để sửa prompt, tạo phiên bản và duyệt (bản Agent gốc được giữ làm v0).", "warn", "alert"))
            lay.addWidget(row(self.pbtn("Mở bản duyệt", "edit_script", lambda: self.run(
                lambda: self.c("review-open", {"file": self.file}), "Đã mở bản duyệt.", lambda _r: self.render()), primary=True)))
            lay.addStretch(1)
            return w
        scenes = self._scenes(d)
        editable = self.can("edit_script")
        locked = self.locked()
        chapters = sorted({str(s.get("act")) for s in scenes if s.get("act") is not None}, key=chapter_key)
        checks = run_checks(scenes)
        per = checks["per_scene"]

        # thanh lọc + công cụ
        q = QLineEdit(self.filters["q"])
        q.setPlaceholderText("Tìm trong prompt / lời thoại…")
        q.setClearButtonEnabled(True)
        status = QComboBox()
        for k, t in STATUS_FILTERS:
            status.addItem(t, k)
        status.setCurrentIndex(max(0, status.findData(self.filters["status"])))
        chap = QComboBox()
        chap.addItem("Mọi chương", "")
        for c in chapters:
            chap.addItem(f"Chương {c}", c)
        chap.setCurrentIndex(max(0, chap.findData(self.filters["chapter"])))

        def refilter(*_):
            self.filters.update(q=q.text(), status=status.currentData(), chapter=chap.currentData())
            self.page_no = 0
            self.render(quiet=True)
        q.editingFinished.connect(refilter)
        status.currentIndexChanged.connect(refilter)
        chap.currentIndexChanged.connect(refilter)
        lay.addWidget(row(q, status, chap, stretch_end=False))

        def match(s):
            n = int(s.get("scene") or 0)
            text = (str(s.get("prompt") or "") + " " + str(s.get("dialogue") or "")).lower()
            if self.filters["q"].strip() and self.filters["q"].strip().lower() not in text:
                return False
            if self.filters["chapter"] and str(s.get("act")) != self.filters["chapter"]:
                return False
            st_f = self.filters["status"]
            lvl = per.get(n, "passed")
            if st_f == "missing":
                return not str(s.get("prompt") or "").strip()
            if st_f == "warn":
                return lvl in ("warning", "error")
            if st_f == "locked":
                return n in locked
            if st_f == "ok":
                return lvl in ("passed", "suggestion")
            return True
        shown = [s for s in scenes if match(s)]
        pages = max(1, -(-len(shown) // PAGE_SIZE))
        self.page_no = min(self.page_no, pages - 1)
        view = shown[self.page_no * PAGE_SIZE:(self.page_no + 1) * PAGE_SIZE]

        # công cụ hàng loạt
        scope = QComboBox()
        for k, t in SCOPES:
            scope.addItem(t, k)
        engine, user_note = engine_combo(), line(placeholder="Yêu cầu thêm cho Agent (tùy chọn)")
        chat = QCheckBox("cửa sổ chat")

        def bulk_rewrite():
            sc = scope.currentData()
            if sc == "selected":
                nums = set(self.sel)
            elif sc == "chapter":
                chapter = self.filters["chapter"]
                if not chapter:
                    return self.toast("Chọn một chương ở ô lọc «Mọi chương» phía trên trước.", True)
                nums = {int(s.get("scene") or 0) for s in scenes if str(s.get("act")) == chapter}
            else:
                nums = {int(s.get("scene") or 0) for s in scenes}
            nums -= locked
            if not nums:
                return self.toast("Không có cảnh nào để viết lại (cảnh khóa được giữ nguyên).", True)
            whole = sc == "all" and not locked
            text = rewrite_note(nums, locked, user_note.text(), self.skill_picker.current_name(), whole)
            token = self.state.claim(self.file)

            def after(r):
                self.ui["task"] = r.get("id")
                self.task_started.emit(str(r.get("id") or ""))
                if not r.get("chat"):
                    self.watch_task(r.get("id"), self.file, "Viết lại prompt", token)
            self.run(lambda: self.c("review-revise", {"file": self.file, "note": text, "engine": engine.currentData(), "chat": chat.isChecked()}),
                     lambda r: "Agent đang viết lại prompt (chạy nền). Xong tool tự lưu phiên bản mới." if not r.get("chat")
                     else "Đã mở cửa sổ chat. Agent ghi xong, bấm «Áp dụng bản sửa» trong Nhật ký chạy.", after)
        rw = self.pbtn("Viết lại bằng Agent", "edit_script", bulk_rewrite, enabled=self.can("run_workflow"), primary=True)
        add_btn = self.pbtn("Thêm cảnh", "edit_script", lambda: self._add_scene(scenes), enabled=editable)
        imp_btn = self.pbtn("Nhập prompt từ TXT", "edit_script", lambda: self._import_txt(scenes), enabled=editable)
        tools, tl = section("Viết prompt")
        tl.addWidget(row(label("Phạm vi", "fieldLabel", wrap=False), scope, engine, chat, rw, stretch_end=False))
        tl.addWidget(self.skill_picker)
        self.skill_picker.show()
        tl.addWidget(user_note)
        tl.addWidget(row(add_btn, imp_btn, button("Chọn tất cả (đang lọc)", slot=lambda: (self.sel.update(int(s.get("scene") or 0) for s in shown), self.render(quiet=True))),
                         button("Bỏ chọn", slot=lambda: (self.sel.clear(), self.render(quiet=True))), stretch_end=False))
        lay.addWidget(tools)

        # bảng
        headers = ["", "STT", "MÃ CẢNH", "CHƯƠNG", "GIÂY", "LỜI THOẠI", "PROMPT", "ẢNH", "TRẠNG THÁI", "THAO TÁC"]
        rows = []
        for s in view:
            n = int(s.get("scene") or 0)
            cb = QCheckBox()
            cb.setChecked(n in self.sel)
            cb.toggled.connect(lambda on, n=n: (self.sel.add(n) if on else self.sel.discard(n)))
            lvl = per.get(n, "passed")
            if n in locked:
                pill = Pill("Khóa", "info")
            elif lvl == "error":
                pill = Pill("Thiếu prompt", "danger")
            elif lvl == "warning":
                pill = Pill("Cảnh báo", "warn")
            else:
                pill = Pill("Đạt", "ok")
            tip = [f["message"] for f in checks["findings"] if f["scene"] == n]
            pill.setToolTip("\n".join(tip))
            rows.append([self.holder(cb), str(n), f"SC{n:03d}", str(s.get("act") if s.get("act") is not None else "—"),
                         f"{s.get('duration'):g}" if isinstance(s.get("duration"), (int, float)) else str(s.get("duration") or "—"),
                         snippet(s.get("dialogue"), 40), snippet(s.get("prompt"), 90), str(len(s.get("images") or [])),
                         pill, self._actions(s, scenes, locked, editable)])
        if rows:
            lay.addWidget(self.dtable(headers, rows, {0: 36, 1: 48, 2: 80, 3: 64, 4: 56, 5: 140, 7: 48, 8: 110, 9: 130}, stretch=6))
        else:
            lay.addWidget(label("Không có cảnh nào khớp bộ lọc.", "muted"))
        if pages > 1:
            prev = button("‹ Trước", slot=lambda: (setattr(self, "page_no", max(0, self.page_no - 1)), self.render(quiet=True)))
            nxt = button("Sau ›", slot=lambda: (setattr(self, "page_no", min(pages - 1, self.page_no + 1)), self.render(quiet=True)))
            prev.setEnabled(self.page_no > 0)
            nxt.setEnabled(self.page_no < pages - 1)
            lay.addWidget(row(prev, label(f"Trang {self.page_no + 1}/{pages} · {len(shown)} cảnh", "small", wrap=False), nxt, stretch_end=False))
        c = checks["counts"]
        lay.addWidget(label(f"{len(scenes)} cảnh · {c['error']} lỗi · {c['warning']} cảnh báo · v{v.get('version')}", "small"))
        go = button("Tiếp tục kiểm duyệt  →", primary=True, slot=self.continue_requested.emit)
        lay.addWidget(row(None, go, stretch_end=False))
        lay.addStretch(1)
        self.set_actions()
        return w

    # ---- thao tác từng hàng ----
    def _actions(self, s, scenes, locked, editable):
        n = int(s.get("scene") or 0)
        i = n - 1
        host = QWidget()
        hl = QHBoxLayout(host)
        hl.setContentsMargins(4, 0, 4, 0)
        hl.setSpacing(4)
        edit = button("Sửa", slot=lambda _=False, s=s: self._edit(s, scenes))
        edit.setProperty("small", True)
        edit.setEnabled(editable and n not in locked)
        edit.setToolTip("Cảnh đã khóa — mở khóa trước khi sửa." if n in locked else "")
        more = QToolButton()
        more.setText("⋯")
        more.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(more)
        menu.addAction("Mở khóa cảnh" if n in locked else "Khóa cảnh", lambda: (self.state.lock(n, n not in locked, self.file), self.render(quiet=True)))
        a_dup = menu.addAction("Nhân đôi", lambda: self._duplicate(scenes, i))
        a_up = menu.addAction("Lên", lambda: self._move(scenes, i, -1))
        a_down = menu.addAction("Xuống", lambda: self._move(scenes, i, 1))
        a_del = menu.addAction("Xóa cảnh", lambda: self._delete(scenes, i))
        for act in (a_dup, a_up, a_down, a_del):
            act.setEnabled(editable and n not in locked)
        more.setMenu(menu)
        hl.addWidget(edit)
        hl.addWidget(more)
        return host

    def _edit(self, s, scenes):
        n = int(s.get("scene") or 0)
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Sửa cảnh SC{n:03d}")
        dlg.setMinimumWidth(640)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        lay.addWidget(label(f"Cảnh SC{n:03d}", "h2"))
        prompt = textedit(s.get("prompt"), 150, placeholder="Prompt của cảnh")
        dialogue = textedit(s.get("dialogue"), 70, placeholder="Lời thoại / lời dẫn (không bắt buộc)")
        dur = line(s.get("duration") or "", "giây")
        act = line(s.get("act") if s.get("act") is not None else "", "chương")
        lay.addWidget(field("Prompt", prompt))
        lay.addWidget(field("Lời thoại", dialogue))
        lay.addWidget(row(field("Thời lượng (giây)", dur), field("Chương", act), stretch_end=False))
        lay.addWidget(label("Ảnh tham chiếu sửa ở bước 04 Kiểm duyệt (chọn từ thư viện / tải từ máy).", "small"))

        def save():
            ov = {"prompt": prompt.toPlainText(), "dialogue": dialogue.toPlainText()}
            ov["duration"] = dur.text().strip() or None      # xóa trắng ô = bỏ giá trị cũ
            ov["act"] = act.text().strip() or None
            # chỉ đóng hộp khi đã lưu: lưu lỗi thì chữ vừa gõ vẫn còn
            self._commit(scenes, [(k, ov if k == n - 1 else {}) for k in range(len(scenes))], f"Sửa prompt cảnh {n}", saved=dlg.accept)
        lay.addWidget(row(None, button("Hủy", slot=dlg.reject), button("Lưu phiên bản mới", primary=True, slot=save), stretch_end=False))
        dlg.exec()

    def _move(self, scenes, i, step):
        j = i + step
        if not 0 <= j < len(scenes):
            return
        order = list(range(len(scenes)))
        order[i], order[j] = order[j], order[i]
        self._commit(scenes, [(k, {}) for k in order], "Đổi thứ tự cảnh")

    def _delete(self, scenes, i):
        if len(scenes) <= 1:
            return self.toast("Kịch bản phải còn ít nhất một cảnh.", True)
        if confirm(self, f"Xóa cảnh {i + 1}? (tạo phiên bản mới, khôi phục được)"):
            order = [k for k in range(len(scenes)) if k != i]
            self._commit(scenes, [(k, {}) for k in order], f"Xóa cảnh {i + 1}")

    def _duplicate(self, scenes, i):
        plan = [(k, {}) for k in range(i + 1)] + [(i, {})] + [(k, {}) for k in range(i + 1, len(scenes))]
        self._commit(scenes, plan, f"Nhân đôi cảnh {i + 1}", no_lock={i + 1})

    def _add_scene(self, scenes):
        self._commit(scenes, [(k, {}) for k in range(len(scenes))] + [(None, {"prompt": "Cảnh mới: mô tả ngắn gọn điều xảy ra trong cảnh này."})],
                     "Thêm cảnh mới")

    def _import_txt(self, scenes):
        path, _ = QFileDialog.getOpenFileName(self, "Nhập prompt từ TXT (mỗi dòng một prompt)", "", "Văn bản (*.txt *.md);;Tất cả (*)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig") as f:
                lines = [t.strip() for t in f.read().splitlines() if t.strip()]
        except (OSError, UnicodeDecodeError) as e:
            return self.toast(f"Không đọc được tệp: {e}", True)
        if not lines:
            return self.toast("Tệp không có dòng prompt nào.", True)
        locked = self.locked()
        new = []
        for k in range(max(len(scenes), len(lines))):
            if k < len(scenes):
                n = k + 1
                new.append((k, {} if n in locked or k >= len(lines) else {"prompt": lines[k]}))
            else:
                new.append((None, {"prompt": lines[k]}))
        self._commit(scenes, new, f"Nhập {len(lines)} prompt từ TXT")

    def _commit(self, scenes, plan, note_text, no_lock=(), saved=None):
        """Lưu phiên bản mới. plan = [(chỉ số cảnh gốc hoặc None, trường đổi)]. Cảnh khóa đi theo cảnh khi đổi thứ tự."""
        out = []
        for n, (src, ov) in enumerate(plan):
            base = {} if src is None else {k: v for k, v in scenes[src].items() if k != "problems"}
            sc = dict(base, **ov, scene=n + 1)
            if src is not None:
                sc["_from"] = src
            out.append(sc)
        locked = self.locked()
        new_locked = {k + 1 for k, (src, _o) in enumerate(plan) if src is not None and k not in no_lock and (src + 1) in locked}
        new_sel = {k + 1 for k, (src, _o) in enumerate(plan) if src is not None and k not in no_lock and (src + 1) in self.sel}
        file = self.file     # người dùng có thể đổi dự án trong lúc đang lưu

        def after(_r):
            self.state.edited(file)
            if self.state.project(file):
                self.state.set("locked", sorted(new_locked), file)
            if self.file == file:
                self.sel.clear()
                self.sel.update(new_sel)   # số cảnh đổi khi xóa / đổi chỗ: ô đã chọn đi theo cảnh
            if saved:
                saved()
            self.scene_changed.emit()
            self.render(quiet=True)
        self.run(lambda: self.c("review-save", {"file": file, "scenes": out, "note": note_text}),
                 lambda r: f"Đã lưu phiên bản {r.get('version')}. Cần duyệt lại ở bước 04.", after)

    def watch_task(self, tid, file, text, token=None):
        """Theo dõi tác vụ Agent. Nếu trong lúc đó người dùng đã sửa tay (thế hệ đổi) thì KHÔNG tải đè màn hình."""
        def finished(t):
            if t.get("state") == "Completed":
                stale = token is not None and not self.state.still_current(token)
                self.toast(f"{text}: xong → phiên bản mới, cần duyệt lại." + (" Bạn đã sửa tay trong lúc Agent chạy — kiểm tra lịch sử phiên bản." if stale else ""))
            elif t.get("state") != "Chat":
                self.toast(f"{text}: không áp dụng được — {t.get('error') or 'xem Nhật ký chạy'}.", True)
            if self.visible_now and self.file == file and (token is None or self.state.still_current(token)):
                self.render(quiet=True)
            self.scene_changed.emit()
        self.poll_task(tid, finished, text)
