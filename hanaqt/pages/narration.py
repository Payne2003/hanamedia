"""Thoại phim (workflow thoai-phim): bài thoại theo mốc giây, thiết lập lần chạy, huấn luyện thể loại, đưa sang AI Voice
và ghép giọng vào video. Payload các endpoint giống web/app.js (nr*) và trang Không gian Agent cũ."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget

from ..base import Page, scroll_page
from ..settings_store import prefs
from ..visuals import SceneArt
from ..widgets import (Pill, Segmented, StatCard, Switch, button, confirm, field, label, note, page_header, row, section,
                       stat_row, table, fill)
from .agents import NR_SLUG, fmt_time, va_settings

VOICE_STATUS = {"done": ("Có giọng", "ok"), "running": ("Đang đọc", "accent"), "waiting": ("Chờ đọc", "warn"), "draft": ("Nháp", "muted"), "error": ("Lỗi", "danger")}


def clock(sec):
    try:
        sec = float(sec)
    except (TypeError, ValueError):
        return "—"
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


def base_name(path):
    return str(path or "").replace("\\", "/").split("/")[-1]


class NarrationPage(Page):
    key = "narration"
    title = "Thoại phim"

    def __init__(self, window):
        super().__init__(window)
        self.nr = None
        self.nr_busy = False
        self.flows = {"owner": False, "list": [], "engines": {}, "status": None}
        self.selected = ""
        self._sig = None

        lay = scroll_page(self)
        self.send_btn = button("Gửi video", primary=True, icon="upload", slot=lambda: self.send_video())
        self.header = page_header("Agent workspace / Narration", "Thoại phim",
                                  "Đồng bộ lời dẫn với mốc thời gian của từng cảnh, tạo giọng và ghép vào video.",
                                  [self.send_btn, button("Mở thư mục", icon="folder",
                                                         slot=lambda: self._async(lambda: self.api.post("/api/claude/folder", {"action": "open"})))])
        lay.addWidget(self.header)
        self.tabs = Segmented([(NR_SLUG, "Thoại phim")], NR_SLUG)
        self.tabs.changed.connect(self.switch_workflow)
        self.grant = Pill("", "ok")
        lay.addWidget(row(self.tabs, None, self.grant, stretch_end=False))
        self.locked = note("Máy này chưa được cấp quyền Thoại phim. Super Admin bật quyền trong Bản quyền.", "warn", "lock")
        self.locked.hide()
        lay.addWidget(self.locked)

        self.content = QWidget()
        cl = QVBoxLayout(self.content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(14)
        lay.addWidget(self.content)
        self.st_count = StatCard("file", "Bài thoại", "0", "Kịch bản đã nhận")
        self.st_time = StatCard("clock", "Thời lượng", "—", "Video nguồn")
        self.st_voice = StatCard("mic", "Đã tạo giọng", "—", "Chưa đưa sang AI Voice")
        cl.addWidget(stat_row(self.st_count, self.st_time, self.st_voice))

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        cl.addLayout(grid)
        left = QVBoxLayout()
        left.setSpacing(14)
        right = QVBoxLayout()
        right.setSpacing(14)
        grid.addLayout(left, 0, 0)
        grid.addLayout(right, 0, 1)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)

        # ---- tiến độ bài thoại ----
        self.pick = QComboBox()
        self.pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pick.setMinimumContentsLength(16)
        self.pick.activated.connect(self._picked)
        prog, pl = section("Tiến độ bài thoại", self.pick)
        self.p_name = label("Chưa có bài thoại", "h3", wrap=False)
        self.p_state = Pill("", "muted")
        pl.addWidget(row(self.p_name, None, self.p_state, stretch_end=False))
        self.p_bar = QProgressBar()
        self.p_bar.setRange(0, 100)
        self.p_bar.setTextVisible(False)
        pl.addWidget(self.p_bar)
        self.p_meta = label("", "small")
        pl.addWidget(self.p_meta)
        self.lines = table(["MỐC THỜI GIAN", "LỜI DẪN", "THỜI LƯỢNG", "TRẠNG THÁI"], stretch_col=1)
        self.lines.setMinimumHeight(160)
        self.lines.setAlternatingRowColors(False)
        self.lines.verticalHeader().setDefaultSectionSize(42)
        self.lines.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lines.setShowGrid(False)
        pl.addWidget(self.lines)
        self.p_empty = label("Chưa có bài thoại nào. Gửi video, lưu thiết lập rồi bấm Chạy workflow.", "muted")
        pl.addWidget(self.p_empty)
        self.p_error = label("", "error")
        self.p_error.hide()
        pl.addWidget(self.p_error)
        self.b_reveal = button("Mở file", icon="file", slot=lambda: self._reveal())
        self.b_voice = button("Đưa sang AI Voice", primary=True, icon="mic", slot=lambda: self._to_voice())
        self.b_group = button("Mở dự án giọng", icon="volume", slot=lambda: self._open_group())
        self.b_mux = button("Ghép vào video", icon="film", slot=lambda: self._mux())
        pl.addWidget(row(self.b_reveal, self.b_voice, self.b_group, self.b_mux))
        self.p_notes = label("", "error")
        self.p_notes.hide()
        pl.addWidget(self.p_notes)
        left.addWidget(prog)

        src, sl = section("Nguồn video")
        self.art = SceneArt(height=150, round_bottom=True)
        sl.addWidget(self.art)
        left.addWidget(src)
        left.addStretch(1)

        # ---- thiết lập lần chạy ----
        setup, su = section("Thiết lập lần chạy")
        self.nr_genre = QComboBox()
        self.nr_genre.currentIndexChanged.connect(self._genre_info)
        self.nr_language = QComboBox()
        self.nr_profile = QComboBox()
        self.nr_profile.activated.connect(self.nr_profile_changed)
        self.nr_note = QPlainTextEdit()
        self.nr_note.setFixedHeight(54)
        self.nr_note.setPlaceholderText("Ghi chú: nhân vật chính là báo mẹ tên Sara, kết bằng câu hỏi mở.")
        su.addWidget(field("Thể loại", self.nr_genre))
        su.addWidget(field("Ngôn ngữ thoại", self.nr_language))
        su.addWidget(field("Giọng đọc", self.nr_profile))
        su.addWidget(field("Ghi chú", self.nr_note))
        self.nr_auto = Switch()
        self.nr_auto.clicked.connect(self.nr_auto_toggled)
        su.addWidget(row(label("Tự tạo giọng và ghép vào video", wrap=False), None, self.nr_auto, stretch_end=False))
        self.nr_auto_info = label("", "small")
        su.addWidget(self.nr_auto_info)
        self.run_btn = button("Chạy workflow", primary=True, icon="play", slot=lambda: self.run_workflow())
        su.addWidget(row(button("Lưu thiết lập", icon="check", slot=lambda: self.nr_save_brief()), self.run_btn, stretch_end=False))
        self.run_info = label("", "small")
        su.addWidget(self.run_info)
        right.addWidget(setup)

        # ---- huấn luyện thể loại ----
        train, tl = section("Huấn luyện thể loại")
        self.g_name = label("—", "h3", wrap=False)
        self.g_sub = label("", "small", wrap=False)
        self.g_pill = Pill("", "ok")
        g_col = QVBoxLayout()
        g_col.setSpacing(1)
        g_col.addWidget(self.g_name)
        g_col.addWidget(self.g_sub)
        g_box = QWidget()
        g_box.setObjectName("refTile")
        g_lay = QHBoxLayout(g_box)
        g_lay.setContentsMargins(12, 9, 12, 9)
        g_lay.addLayout(g_col, 1)
        g_lay.addWidget(self.g_pill)
        tl.addWidget(g_box)
        self.nr_sample = QPlainTextEdit()
        self.nr_sample.setPlaceholderText("Dán nguyên một bài thoại của thể loại đang chọn… (AI bắt chước nhịp và cách kể, không chép câu)")
        self.nr_sample.setFixedHeight(84)
        tl.addWidget(self.nr_sample)
        self.nr_sample_title = QLineEdit()
        self.nr_sample_title.setMaxLength(60)
        self.nr_sample_title.setPlaceholderText("Tên mẫu (không bắt buộc)")
        tl.addWidget(row(self.nr_sample_title, button("Thêm mẫu", icon="plus", slot=lambda: self.nr_add_sample()), stretch_end=False))
        self.nr_new_genre = QLineEdit()
        self.nr_new_genre.setMaxLength(60)
        self.nr_new_genre.setPlaceholderText("Tên thể loại mới (vd: Hài hước động vật)")
        tl.addWidget(row(self.nr_new_genre, button("Thêm thể loại", icon="plus", slot=lambda: self.nr_add_genre()), stretch_end=False))
        tl.addWidget(row(button("Mở thư mục thể loại", icon="folder", slot=lambda: self.nr_open_genre())))
        tl.addWidget(note("Agent học theo gói thể loại và lời dẫn mẫu. Giữ đúng thời lượng từng cảnh.", "accent", "help"))
        right.addWidget(train)

        # ---- kết quả ----
        res, self.res_lay = section("Kết quả")
        self.res_empty = label("Chưa có file kết quả cho bài thoại này.", "muted")
        self.res_lay.addWidget(self.res_empty)
        self.res_rows = QVBoxLayout()
        self.res_rows.setSpacing(8)
        self.res_lay.addLayout(self.res_rows)
        right.addWidget(res)
        right.addStretch(1)
        lay.addWidget(label("Mọi thay đổi được lưu cục bộ trên máy.", "small"))
        lay.addStretch(1)

        for w in (self.nr_genre, self.nr_language, self.nr_profile, self.pick, self.nr_sample_title, self.nr_new_genre):
            w.setMinimumHeight(36)
        self.timer = QTimer(self, interval=5000, timeout=self.refresh)

    # ------------------------------------------------------------------ vòng đời
    def on_show(self):
        super().on_show()
        self.load_workflows()
        self.refresh()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()

    def _async(self, fn, done=None, fail=None):
        from ..api import run_async
        return run_async(fn, done or (lambda _r: None), fail or (lambda e: self.toast(e, True)))

    def allowed(self):
        return bool(self.window.features.get("narration")) and any(w.get("slug") == NR_SLUG for w in self.flows["list"])

    def load_workflows(self):
        def ok(r):
            self.flows.update(owner=True, list=r.get("workflows") or [], engines=r.get("engines") or {})
            self._apply()

        def fail(_e):
            self.flows.update(owner=False, list=[])
            self._apply()
        self._async(lambda: self.api.post("/api/workflows/list", {}), ok, fail)

    def _apply(self):
        ok = self.allowed()
        self.content.setVisible(ok)
        self.locked.setVisible(not ok)
        self.send_btn.setEnabled(ok)
        self.grant.set("Được cấp quyền" if ok else "")
        self.tabs.set_options([(w.get("slug"), w.get("name") or w.get("slug")) for w in self.flows["list"]] or [(NR_SLUG, "Thoại phim")],
                              NR_SLUG)
        eng = self.flows["engines"]
        self.run_btn.setEnabled(ok and bool(eng.get("claude") or eng.get("codex") or eng.get("gemini")))
        self.run_btn.setToolTip("" if self.run_btn.isEnabled() else "Máy này chưa có Claude Code, Codex hay Gemini CLI.")
        if ok:
            self.refresh()

    def switch_workflow(self, slug):
        if slug == NR_SLUG:
            return
        self.tabs.set_current(NR_SLUG)
        agents = self.window.pages.get("agents")
        prefs.set("hq-workflow", slug)
        if agents is not None:
            agents.wf["slug"] = slug
            agents.script_key = ("", 0)
        self.window.show_page("agents")

    def refresh(self):
        if not self.visible_now or not self.api.ready or not self.allowed():
            return
        if not self.nr_busy:
            self._async(lambda: self.api.post("/api/narration/status", {}), self._got, lambda _e: None)
        self._async(lambda: self.api.post("/api/workflows/status", {"slug": NR_SLUG}), self._got_status, lambda _e: None)

    def _got(self, r):
        self.nr = r
        self.render()

    def _got_status(self, r):
        was = (self.flows["status"] or {}).get("running")
        st = self.flows["status"] = r.get("status") or {}
        eng = "Claude Code" if st.get("engine") == "claude" else "Codex"
        if st.get("running"):
            self.run_info.setText(f"Đang chạy bằng {eng} · từ {fmt_time(st.get('started'), False)}. Nhật ký ở Không gian Agent.")
        elif st.get("engine"):
            self.run_info.setText(f"Lần chạy gần nhất: {eng} · kết thúc mã {st.get('code')}{' (thành công)' if st.get('code') == 0 else ''}")
        else:
            self.run_info.setText("")
        self.run_btn.setText("  Đang chạy…" if st.get("running") else "  Chạy workflow")
        if was and not st.get("running"):
            self.toast("Workflow Thoại phim đã chạy xong." if st.get("code") == 0 else f"Workflow dừng (mã {st.get('code')}).", st.get("code") != 0)

    # ------------------------------------------------------------------ hiển thị
    def current(self):
        results = (self.nr or {}).get("results") or []
        return next((r for r in results if r.get("path") == self.selected), results[0] if results else None)

    def _picked(self, _i):
        self.selected = self.pick.currentData() or ""
        self._sig = None
        self.render()

    def render(self):
        nr = self.nr
        if not nr:
            return
        brief = nr.get("brief") or {}
        if not self.nr_genre.hasFocus():
            v = self.nr_genre.currentData() or brief.get("genre") or ""
            self.nr_genre.blockSignals(True)
            self.nr_genre.clear()
            for g in nr.get("genres") or []:
                self.nr_genre.addItem(g.get("name") or g.get("slug"), g.get("slug"))
            i = self.nr_genre.findData(v)
            self.nr_genre.setCurrentIndex(i if i >= 0 else 0)
            self.nr_genre.blockSignals(False)
        if not self.nr_language.count():
            for k, v in (nr.get("languages") or {}).items():
                self.nr_language.addItem(v, k)
            self.nr_language.setCurrentIndex(max(0, self.nr_language.findData(brief.get("language") or "vi")))
            self.nr_note.setPlainText(brief.get("note") or "")
        self._genre_info()
        auto = nr.get("auto") or {}
        if not self.nr_profile.hasFocus():
            v = self.nr_profile.currentData() or ""
            self.nr_profile.clear()
            for p in nr.get("profiles") or []:
                self.nr_profile.addItem(p.get("name"), p.get("id"))
            if not self.nr_profile.count():
                self.nr_profile.addItem("(chưa có giọng — vào AI Voice để nhân bản)", "")
            if auto.get("enabled") and auto.get("profile") and self.nr_profile.findData(auto["profile"]) >= 0:
                v = auto["profile"]
            if self.nr_profile.findData(v) >= 0:
                self.nr_profile.setCurrentIndex(self.nr_profile.findData(v))
        if not self.nr_auto.hasFocus():
            self.nr_auto.setChecked(bool(auto.get("enabled")))
        self.nr_auto_info.setText("" if not auto.get("enabled") else
                                  "Chưa cài AI Engine trong AI Voice — cài xong tool mới tự đọc được." if not nr.get("voice_installed") else
                                  f"Đang bật: bài thoại mới từ {fmt_time(auto.get('since') or 0)} sẽ tự đọc và tự ghép. Bài cũ hơn vẫn bấm tay.")
        results = nr.get("results") or []
        sig = repr((results, self.selected))
        if sig == self._sig:
            return
        self._sig = sig
        self.pick.blockSignals(True)
        self.pick.clear()
        for r in results:
            self.pick.addItem(str(r.get("name")), r.get("path"))
        self.pick.setCurrentIndex(max(0, self.pick.findData(self.selected)))
        self.pick.blockSignals(False)
        self.pick.setVisible(len(results) > 1)
        self.st_count.set(str(len(results)), "Kịch bản đã nhận")
        self._render_current(self.current())

    def _render_current(self, r):
        has = bool(r)
        self.lines.setVisible(has and not (r or {}).get("error"))
        self.p_empty.setVisible(not has)
        for b in (self.b_reveal, self.b_voice, self.b_group, self.b_mux):
            b.setVisible(has)
        self._fill_results(r)
        if not has:
            self.p_name.setText("Chưa có bài thoại")
            self.p_state.set("")
            self.p_bar.setValue(0)
            self.p_meta.setText("")
            self.p_error.hide()
            self.p_notes.hide()
            self.st_time.set("—", "Video nguồn")
            self.st_voice.set("—", "Chưa đưa sang AI Voice")
            self.art.set("status", status_icon="film", status_text="Chưa có video nguồn")
            return
        self.p_name.setText(str(r.get("name")))
        self.art.set("status", status_icon="film", caption=str(r.get("name")),
                     status_text="Có video gốc trong input/" if r.get("has_video") else "Không thấy video gốc trong input/ hoặc input-done/")
        if r.get("error"):
            self.p_state.set("Lỗi", "danger")
            self.p_error.setText(str(r["error"]))
            self.p_error.show()
            self.p_bar.setValue(0)
            self.p_meta.setText("")
            self.b_voice.hide()
            self.b_group.hide()
            self.b_mux.hide()
            self.p_notes.hide()
            return
        self.p_error.hide()
        total, done = int(r.get("voice_total") or 0), int(r.get("voice_done") or 0)
        group = bool(r.get("group"))
        if r.get("muxed"):
            state = ("Đã ghép video", "ok")
        elif group and total and done == total:
            state = ("Đủ giọng · chờ ghép", "info")
        elif group:
            state = ("Đang tạo giọng", "accent")
        else:
            state = ("Chờ đưa sang AI Voice", "warn")
        self.p_state.set(*state)
        self.p_bar.setValue(round(100 * done / total) if total else 0)
        self.p_bar.setProperty("kind", "ok" if r.get("muxed") else "")
        self.p_bar.style().unpolish(self.p_bar)
        self.p_bar.style().polish(self.p_bar)
        self.p_meta.setText(f"{r.get('lines')} đoạn · {r.get('spoken')}s có thoại" + (f" / {r.get('duration')}s" if r.get("duration") else "")
                            + (f" · {r.get('genre')}" if r.get("genre") else "") + (" · Tự động" if r.get("auto") else ""))
        rows = []
        for x in r.get("timeline") or []:
            st = x.get("voice") or ""
            text, kind = VOICE_STATUS.get(st, (st, "muted")) if st else ("Chưa có giọng", "muted")
            pill = Pill(text, kind)
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(6, 0, 6, 0)
            hl.addWidget(pill)
            hl.addStretch(1)
            dur = max(0.0, float(x.get("end") or 0) - float(x.get("start") or 0))
            rows.append([f"{clock(x.get('start'))} – {clock(x.get('end'))}", x.get("text") or "", f"{dur:g} giây", holder])
        fill(self.lines, rows)
        for i in range(len(rows)):
            self.lines.setRowHeight(i, max(42, self.lines.rowHeight(i)))
        self.lines.setFixedHeight(min(460, self.lines.horizontalHeader().height() + 4 + sum(self.lines.rowHeight(i) for i in range(len(rows)))))
        self.st_time.set(clock(r.get("duration")) if r.get("duration") else "—", "Video nguồn")
        self.st_voice.set(f"{done}/{total}" if group else "—",
                          "Đã ghép vào video" if r.get("muxed") else "Đang đồng bộ" if group else "Chưa đưa sang AI Voice")
        self.b_voice.setText("  Đưa lại sang AI Voice" if group else "  Đưa sang AI Voice")
        self.b_group.setVisible(group)
        self.b_mux.setVisible(group)
        self.b_mux.setEnabled(group and done == total and bool(r.get("has_video")))
        self.b_mux.setToolTip("Ghép giọng vào video đúng mốc giây, giữ nhạc nền (hạ nhỏ)" if r.get("has_video")
                              else "Không thấy video gốc trong input/ hoặc input-done/")
        notes = []
        if r.get("auto_error"):
            notes.append(f"Không tự tạo giọng được: {r['auto_error']}")
        if r.get("mux_error"):
            notes.append(f"Ghép tự động lỗi: {r['mux_error']} — bấm Ghép vào video để thử lại.")
        self.p_notes.setText("\n".join(notes))
        self.p_notes.setVisible(bool(notes))

    def _fill_results(self, r):
        while self.res_rows.count():
            w = self.res_rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        items = []
        if r and r.get("muxed"):
            items.append(("film", base_name(r["muxed"]), "Video đã ghép thoại", "Mở", lambda: self._reveal(r["muxed"])))
        if r and r.get("group"):
            items.append(("volume", f"Dự án giọng · {r.get('name')}", f"AI Voice · {r.get('voice_done')}/{r.get('voice_total')} dòng có giọng",
                          "Mở", self._open_group))
        if r and not r.get("error"):
            items.append(("file", base_name(r.get("path")), "Bài thoại (JSON)", "Mở", lambda: self._reveal()))
        self.res_empty.setVisible(not items)
        for icon_name, title, sub, act, slot in items:
            box = QWidget()
            box.setObjectName("refTile")
            h = QHBoxLayout(box)
            h.setContentsMargins(12, 9, 12, 9)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(label(title, "h3", wrap=False))
            col.addWidget(label(sub, "small", wrap=False))
            ic = button("", icon=icon_name)
            ic.setObjectName("topIcon")
            ic.setEnabled(False)
            h.addWidget(ic)
            h.addLayout(col, 1)
            b = button(act, slot=lambda _=False, s=slot: s())
            b.setObjectName("small")
            h.addWidget(b)
            self.res_rows.addWidget(box)

    def _genre_info(self, *_):
        nr = self.nr or {}
        cur = next((g for g in nr.get("genres") or [] if g.get("slug") == self.nr_genre.currentData()), None)
        self.g_name.setText(cur.get("name") if cur else "Chưa chọn thể loại")
        n = int((cur or {}).get("samples") or 0)
        self.g_sub.setText(f"{n} mẫu lời dẫn" if cur else "")
        self.g_pill.set(("Đã nạp" if n else "Chưa có mẫu") if cur else "", "ok" if n else "warn")

    # ------------------------------------------------------------------ thao tác
    def nr_call(self, path, body, done=None):
        if self.nr_busy:
            return
        self.nr_busy = True

        def ok(r):
            self.nr_busy = False
            self.nr = r
            self._sig = None
            self.render()
            if done:
                done(r)

        def fail(e):
            self.nr_busy = False
            self.toast(e, True)
        self._async(lambda: self.api.post(path, body), ok, fail)

    def send_video(self):
        agents = self.window.pages.get("agents")
        if agents is not None:
            agents.send_video(workflow=NR_SLUG, btn=self.send_btn)

    def run_workflow(self):
        eng = self.flows["engines"]
        engine = "claude" if eng.get("claude") else ("codex" if eng.get("codex") else "gemini")

        def done(r):
            self._got_status(r)
            self.toast("Đã bắt đầu chạy workflow Thoại phim. Bài thoại hiện ở đây khi xong.")
        self._async(lambda: self.api.post("/api/workflows/run", {"slug": NR_SLUG, "engine": engine, "mode": "run"}), done)

    def nr_save_brief(self):
        self.nr_call("/api/narration/brief", {"genre": self.nr_genre.currentData() or "", "language": self.nr_language.currentData() or "vi",
                                              "note": self.nr_note.toPlainText()[:600]},
                     lambda _r: self.toast("Đã lưu thiết lập. Bấm Chạy workflow để viết thoại."))

    def nr_open_genre(self):
        genre = self.nr_genre.currentData() or ""
        self._async(lambda: self.api.post("/api/narration/open-genre", {"genre": genre}))

    def nr_add_sample(self):
        def done(r):
            self.nr_sample.clear()
            self.nr_sample_title.clear()
            self.toast(f"Đã lưu mẫu {r.get('saved')} vào thể loại. Lần chạy tới AI sẽ đọc mẫu này.")
        self.nr_call("/api/narration/sample", {"genre": self.nr_genre.currentData() or "", "text": self.nr_sample.toPlainText()[:60000],
                                               "title": self.nr_sample_title.text()}, done)

    def nr_add_genre(self):
        def done(r):
            self.nr_new_genre.clear()
            i = self.nr_genre.findData(r.get("created"))
            if i >= 0:
                self.nr_genre.setCurrentIndex(i)
            self.toast("Đã thêm thể loại. Dán vài kịch bản mẫu rồi mở thư mục để sửa phong-cach.md nếu muốn.")
        self.nr_call("/api/narration/genre", {"name": self.nr_new_genre.text()}, done)

    @staticmethod
    def _voice_settings():
        s = va_settings()
        return {"speed": s["speed"], "nfe": s["nfe"], "gap": s["gap"], "format": s["format"]}

    def _reveal(self, path=None):
        r = self.current()
        target = path or (r or {}).get("path")
        if target:
            self._async(lambda: self.api.post("/api/narration/reveal", {"path": target}))

    def _to_voice(self):
        r = self.current()
        if not r:
            return
        profile = self.nr_profile.currentData()
        if not profile:
            return self.toast("Chưa có giọng đọc. Vào AI Voice để nhân bản giọng trước.", True)
        if r.get("group") and not confirm(self, "Tạo lại dự án giọng mới từ bài thoại này? (Dự án cũ vẫn còn trong AI Voice.)"):
            return
        self.nr_call("/api/narration/to-voice", {"path": r.get("path"), "profile": profile, "settings": self._voice_settings()},
                     lambda res: self.toast(f"Đã tạo dự án “{res['made'].get('title')}” ({res['made'].get('lines')} dòng) trong AI Voice. "
                                            "Sửa chữ nếu cần rồi bấm Tạo giọng nói."))

    def _mux(self):
        r = self.current()
        if not r:
            return
        self.toast("Đang ghép giọng vào video…")

        def done(res):
            m = res.get("muxed") or {}
            late, over = m.get("late") or [], m.get("over")
            out = base_name(m.get("output"))
            self.toast(f"Đã ghép xong: {out}" + (f" · đã nén nhẹ {len(m['fitted'])} câu cho vừa cảnh" if m.get("fitted") else "")
                       + (f" · dòng {', '.join(str(x) for x in late[:8])} vẫn trễ — nên viết ngắn lại" if late else "")
                       + (f" · giọng dài hơn video {over}s (phần cuối bị cắt)" if over else ""), bool(late or over))
        self.nr_call("/api/narration/mux", {"path": r.get("path")}, done)

    def _open_group(self):
        r = self.current()
        if not r or not r.get("group"):
            return
        voice = self.window.pages.get("voice")
        self.window.show_page("voice")
        if voice is not None and hasattr(voice, "open_group"):
            voice.open_group(r["group"])

    def nr_auto_toggled(self, on):
        if on and not self.nr_profile.currentData():
            self.nr_auto.setChecked(False)
            return self.toast("Chọn giọng đọc trước (nhân bản giọng trong AI Voice).", True)
        self.nr_call("/api/narration/auto", {"enabled": bool(on), "profile": self.nr_profile.currentData() or "", "settings": self._voice_settings()},
                     lambda _r: self.toast("Đã bật tự động: bài thoại mới sẽ tự đọc và tự ghép vào video." if on else "Đã tắt tự động."))

    def nr_profile_changed(self, *_):
        if self.nr_auto.isChecked():
            self.nr_call("/api/narration/auto", {"enabled": True, "profile": self.nr_profile.currentData() or "", "settings": self._voice_settings()})

    def on_features(self, features):
        nav = self.window.nav_buttons.get("narration")
        if nav is not None:
            nav.setVisible(bool(features.get("narration")))
        if self.visible_now:
            self._apply()
