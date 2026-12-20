"""Bước 01 · Sườn kịch bản: thư viện sườn, sửa sườn (hồi), tách sườn từ kịch bản / video, giao Agent viết.

Chuyển nguyên logic từ tab «Sườn kịch bản» của AI Skill Center sang không gian Viết kịch bản (production không còn phải mở Skill Center).
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QSpinBox, QVBoxLayout, QWidget

from ...components.skill_panel import ClickRow, SkillPanel, engine_combo, esc, fmt_num, line, textedit, when
from ...widgets import Pill, button, confirm, field, label, note, row, section, set_icon


class OutlinePanel(SkillPanel):
    """Thư viện sườn + trình sửa sườn. Dùng cùng API /api/skills/outline* với Skill Center."""
    outline_selected = Signal(str)   # slug sườn đang chọn (dự án dùng sườn này)
    continue_requested = Signal()    # "Tiếp tục viết kịch bản"

    def _task_given(self, r):
        self.ui["task"] = r.get("id")
        self.task_started.emit(str(r.get("id") or ""))
        self.render()

    def load_data(self):
        d = {"list": self.c("outlines"), "outline": None}
        outs = d["list"].get("outlines") or []
        if not self.ui["outline"] and outs:
            self.ui["outline"] = outs[0].get("slug") or ""
        o = self.ui["outline"]
        if o and o != "__new" and not o.startswith("draft:"):
            try:
                d["outline"] = self.c("outline", {"slug": o})
            except Exception:  # noqa: BLE001 — sườn đã bị xóa
                self.ui["outline"] = ""
        return d

    def build(self, d):
        self.set_actions()
        w, lay = self.page()
        data = d["list"]
        drafts = data.get("drafts") or []
        left, ll = section("Thư viện sườn")
        sel = self.ui["outline"]
        for o in data.get("outlines") or []:
            dur = o.get("duration")
            sub = f"v{o.get('version')} · {o.get('acts')} hồi" + (f" · {fmt_num(dur)} giây" if dur else "")
            pill = ("Đang chọn", "accent") if o.get("slug") == sel else None
            t = self._tile("file", str(o.get("name") or o.get("slug")), sub, pill)
            ll.addWidget(self.tile_button(t, lambda s=o.get("slug"): (self.ui.__setitem__("outline", s), self.render())))
        for x in drafts:
            name = (x.get("outline") or {}).get("name") or x.get("id")
            t = self._tile("sparkles", f"{name}", f"Bản AI trích · {x.get('engine') or ''} {when(x.get('created'))}",
                           ("Lỗi", "danger") if x.get("error") else (("Đang chọn", "accent") if sel == "draft:" + str(x.get("id")) else ("Chờ lưu", "warn")))
            t.setToolTip(str(x.get("error") or ""))
            if x.get("outline"):
                self.tile_button(t, lambda i=x.get("id"): (self.ui.__setitem__("outline", "draft:" + str(i)), self.render()))
            ll.addWidget(t)
        if not data.get("outlines") and not drafts:
            ll.addWidget(label("Chưa có sườn. Thêm sườn mới hoặc chạy tách sườn bên dưới.", "muted"))
        add = self.pbtn("  Thêm sườn mới", "edit_outline", lambda: (self.ui.__setitem__("outline", "__new"), self.render()), primary=True)
        set_icon(add, "plus", "accent_text")
        ll.addWidget(add)
        ll.addStretch(1)

        right, rl = section("Chỉnh sửa sườn")
        o, slug, draft_id, warnings = None, None, "", []
        if sel == "__new":
            o = {"name": "", "acts": [{"title": "Hồi 1", "share": 25}, {"title": "Hồi 2", "share": 50}, {"title": "Hồi 3", "share": 25}]}
        elif sel.startswith("draft:"):
            draft = next((x for x in drafts if "draft:" + str(x.get("id")) == sel), None)
            if draft:
                o, draft_id, warnings = draft.get("outline"), draft.get("id"), draft.get("warnings") or []
        elif sel:
            o, slug = d["outline"], sel
        if o:
            self.outline_editor(rl, o, slug, draft_id, warnings)
        else:
            rl.addWidget(label("Chọn một sườn, hoặc bấm «Thêm sườn mới».", "muted"))
        rl.addStretch(1)
        for box in (left, right):  # nội dung dài không làm hai cột rộng hơn màn hình
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            box.setMinimumWidth(200)  # bề rộng tối thiểu tường minh: bỏ qua bề rộng tối thiểu do nội dung bên trong đòi
        lay.addWidget(self.hbox((left, 2), (right, 5)))

        # Tác vụ Agent: tách sườn từ kịch bản / câu chuyện
        box1, b1 = section("Tác vụ Agent")
        b1.addWidget(self._tile("sparkles", "Tách sườn từ kịch bản", "Claude Code / Codex",
                                ("Sẵn sàng", "ok") if self.can("run_workflow") else ("Không có quyền", "muted")))
        run_ex = self.pbtn("Chạy tách sườn", "edit_outline", self._outline_extract_dialog, enabled=self.can("run_workflow"))
        set_icon(run_ex, "play", "text")
        b1.addWidget(run_ex)
        box2, b2 = section("Viết kịch bản theo sườn")
        ok_write = bool(slug) and self.can("run_workflow")
        b2.addWidget(self._tile("pen", "Tạo kịch bản mới", "Dựa trên sườn đã chọn" if slug else "Lưu sườn vào thư viện trước",
                                ("Sẵn sàng", "ok") if ok_write else ("Chưa sẵn sàng", "muted")))
        go = self.pbtn("  Giao Agent viết", "run_workflow", lambda: self._outline_write_dialog(slug, o or {}), enabled=ok_write, primary=True)
        set_icon(go, "sparkles", "accent_text")
        b2.addWidget(go)
        for box in (box1, box2):
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            box.setMinimumWidth(200)
        lay.addWidget(self.hbox((box1, 1), (box2, 1)))
        lay.addStretch(1)
        return w

    def outline_editor(self, lay, o, slug, draft_id, warnings):
        if draft_id:
            lay.addWidget(note("Bản AI trích (chưa lưu). Kiểm tra rồi bấm «Lưu vào thư viện».", "warn", "alert"))
        warn = list(warnings) + list(o.get("warnings") or [])
        if warn:
            lay.addWidget(note(esc(" · ".join(warn)), "warn", "alert"))
        f = {"name": line(o.get("name")), "genre": line(o.get("genre")), "duration": line(fmt_num(o.get("duration")) if o.get("duration") else ""),
             "hook": textedit(o.get("hook"), 64), "ending": line(o.get("ending")), "source": line((o.get("source") or {}).get("title") or ""),
             "rules": textedit("\n".join(o.get("rules") or []), 70),
             "characters": textedit("\n".join(f"{c.get('role') or ''} | {c.get('description') or ''}" for c in o.get("characters") or []), 70),
             "tags": line(", ".join(o.get("tags") or [])), "note": line(placeholder="vd: thêm hồi hậu truyện")}
        f["duration"].setPlaceholderText("giây")
        lay.addWidget(row(field("Tên sườn", f["name"]), field("Mục tiêu thời lượng (giây)", f["duration"]), stretch_end=False))
        lay.addWidget(field("Logline / mở đầu", f["hook"]))
        acts_box = QVBoxLayout()
        acts_box.setSpacing(8)
        lay.addLayout(acts_box)
        acts = []
        total = o.get("duration")

        def add_act(a, opened=False):
            frame = QFrame()
            frame.setObjectName("sceneRow")
            fl = QVBoxLayout(frame)
            fl.setContentsMargins(12, 8, 12, 8)
            fl.setSpacing(6)
            n = len(acts) + 1
            num = QLabel(str(n))
            num.setObjectName("sceneNo")
            num.setFixedWidth(22)
            w = {"title": line(a.get("title")), "share": line(a.get("share") if a.get("share") is not None else ""),
                 "purpose": line(a.get("purpose")), "events": textedit("\n".join(a.get("events") or []), 50), "frame": frame}
            head_title = label(str(a.get("title") or f"Hồi {n}"), "strong")
            sub_txt = " · ".join(x for x in (a.get("purpose"), (a.get("events") or [""])[0]) if x)
            head_sub = label(sub_txt or "Bấm để sửa mục đích và sự kiện", "small")
            chevron = label("Sửa ▾", "small", wrap=False)
            for lb in (head_title, head_sub, num, chevron):
                # Chữ ở đầu thẻ không bắt chuột (trước đây chữ cho bôi đen nên bấm vào thẻ không mở ra để sửa) và tự xuống
                # dòng theo bề rộng (dòng dài không còn đẩy khung tràn ra ngoài màn hình).
                lb.setTextInteractionFlags(Qt.NoTextInteraction)
                lb.setAttribute(Qt.WA_TransparentForMouseEvents)
            head_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            head_sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            secs = ""
            try:
                if a.get("share") and total:
                    secs = f"{round(float(total) * float(a['share']) / 100)}s"
                elif a.get("share"):
                    secs = f"{fmt_num(a['share'])}%"
            except (TypeError, ValueError):
                secs = ""
            hl = QHBoxLayout()
            hl.setSpacing(10)
            hl.addWidget(num)
            tc = QVBoxLayout()
            tc.setSpacing(1)
            tc.addWidget(head_title)
            tc.addWidget(head_sub)
            hl.addLayout(tc, 1)
            if secs:
                pill = Pill(secs, "muted")
                pill.setAttribute(Qt.WA_TransparentForMouseEvents)
                hl.addWidget(pill)
            hl.addWidget(chevron)
            header = ClickRow()
            header.setLayout(hl)
            hl.setContentsMargins(0, 0, 0, 0)
            header.setCursor(Qt.PointingHandCursor)
            header.setToolTip("Bấm để mở / thu gọn phần sửa hồi này")
            fl.addWidget(header)
            body = QWidget()
            bl2 = QVBoxLayout(body)
            bl2.setContentsMargins(32, 4, 0, 4)
            bl2.setSpacing(6)
            bl2.addWidget(row(field("Tên hồi", w["title"]), field("Tỉ lệ thời lượng (%)", w["share"]), stretch_end=False))
            bl2.addWidget(field("Mục đích", w["purpose"]))
            bl2.addWidget(field("Sự kiện (mỗi dòng một)", w["events"]))
            bl2.addWidget(row(button("Bỏ hồi này", icon="trash", slot=lambda: (acts.remove(w), frame.deleteLater())), stretch_end=True))
            def toggle(show=None):  # noqa: E306
                show = body.isHidden() if show is None else show
                body.setVisible(show)
                chevron.setText("Thu gọn ▴" if show else "Sửa ▾")
                if show:
                    w["title"].setFocus()

            toggle(opened)
            header.clicked.connect(lambda: toggle())
            w["toggle"] = toggle
            fl.addWidget(body)
            acts.append(w)
            acts_box.addWidget(frame)
        for a in o.get("acts") or []:
            add_act(a)

        adv = QWidget()
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        al.addWidget(row(field("Thể loại", f["genre"]), field("Kết", f["ending"]), stretch_end=False))
        al.addWidget(field("Nguồn học được", f["source"]))
        al.addWidget(field("Luật bắt buộc (mỗi dòng một)", f["rules"]))
        al.addWidget(field("Vai nhân vật (vai | mô tả)", f["characters"]))
        al.addWidget(row(field("Thẻ (cách nhau dấu phẩy)", f["tags"]), field("Ghi chú phiên bản", f["note"]), stretch_end=False))
        versions = o.get("versions") or []
        if versions:
            al.addWidget(label(f"PHIÊN BẢN ({len(versions)})", "groupLabel", wrap=False))
            for v in versions:
                al.addWidget(row(label(f"v{v.get('version')} · {when(v.get('at'))} · {v.get('by') or ''} {v.get('note') or ''}", "small"), None,
                                 self.pbtn("Khôi phục", "edit_outline", lambda _=False, n=v.get("version"): self.run(
                                     lambda: self.c("outline-revert", {"slug": slug, "version": int(n)}), lambda r: f"Đã khôi phục → v{r.get('version')}.",
                                     lambda _r: self.render())), stretch_end=False))
        if slug:
            al.addWidget(row(self.pbtn("Xóa sườn (chuyển vào _deleted)", "edit_outline", lambda: self._outline_delete(slug), danger=True)))

        def read():
            lines = lambda t: [s.strip() for s in t.toPlainText().split("\n") if s.strip()]

            def num(s):
                try:
                    return float(s) if "." in s else int(s)
                except ValueError:
                    return None
            chars = []
            for ln in lines(f["characters"]):
                role, _, rest = ln.partition("|")
                chars.append({"role": role.strip(), "description": rest.strip()})
            out_acts = []
            for a in acts:
                act = {"title": a["title"].text().strip(), "purpose": a["purpose"].text().strip(), "events": lines(a["events"])}
                share = num(a["share"].text().strip())
                if share:
                    act["share"] = share
                out_acts.append(act)
            src = f["source"].text().strip()
            return {"name": f["name"].text().strip(), "genre": f["genre"].text().strip(), "duration": num(f["duration"].text().strip()) or 0,
                    "hook": f["hook"].toPlainText().strip(), "ending": f["ending"].text().strip(), "source": {"title": src} if src else {},
                    "rules": lines(f["rules"]), "tags": [s.strip() for s in f["tags"].text().split(",") if s.strip()],
                    "characters": chars, "acts": out_acts}

        if draft_id:
            save = self.pbtn("  Lưu vào thư viện", "edit_outline", lambda: self.run(
                lambda: self.c("outline-promote", {"draft": draft_id, "data": read()}), "Đã lưu sườn vào thư viện.",
                lambda r: (self.ui.__setitem__("outline", r.get("slug")), self.render())), primary=True)
        else:
            save = self.pbtn("  Lưu phiên bản", "edit_outline", lambda: self.run(
                lambda: self.c("outline-save", {"data": read(), "slug": slug or None, "note": f["note"].text()}),
                lambda r: f"Đã lưu sườn v{r.get('version')}." + (" Lưu ý: " + "; ".join(r["warnings"]) if r.get("warnings") else ""),
                lambda r: (self.ui.__setitem__("outline", r.get("slug")), self.render())), primary=True)
        set_icon(save, "check", "accent_text")
        add = self.pbtn("  Thêm hồi", "edit_outline", lambda: add_act({"title": f"Hồi {len(acts) + 1}"}, opened=True))
        set_icon(add, "plus", "text")
        lay.addWidget(row(add, save))
        lay.addWidget(self.collapsible("Tùy chọn nâng cao", adv))
        lay.addWidget(adv)

    def _outline_extract_dialog(self):
        ex_text = textedit(height=160, placeholder="Dán kịch bản, đoạn chat, câu chuyện… Hồi 1: … Hồi 2: …")
        ex_file, ex_engine = line(placeholder="input/cau-chuyen.txt"), engine_combo()
        ex_chat = QCheckBox("Mở cửa sổ trò chuyện (chat tiếp với Agent)")

        def extract():
            chat = ex_chat.isChecked()
            self.run(lambda: self.c("outline-extract", {"engine": ex_engine.currentData(), "text": ex_text.toPlainText(),
                                                        "file": ex_file.text().strip(), "chat": chat}),
                     lambda r: "Đã mở cửa sổ trò chuyện. Agent ghi sườn xong sẽ hiện trong Thư viện sườn (Chờ lưu)." if r.get("chat")
                     else "Agent đang tách sườn (chạy nền). Theo dõi ở khung Tiến độ phía trên.",
                     lambda r: self._task_given(r))
        self.form_dialog("Tách sườn từ kịch bản", [("Văn bản", ex_text), ("Hoặc file trong input/ (txt, md, json, srt)", ex_file),
                                                    ("Engine", ex_engine), ("", ex_chat)], "Chạy tách sườn", extract,
                         "Thông tin xác thực trong văn bản bị che trước khi gửi cho engine.")

    def _outline_write_dialog(self, slug, o):
        topic, chars, dur = line(), line(placeholder="Linh: cô bé chăn trâu"), QSpinBox()
        dur.setRange(10, 100000)
        try:
            dur.setValue(int(float(o.get("duration") or 60)))
        except (TypeError, ValueError):
            dur.setValue(60)
        lang = QComboBox()
        lang.addItem("Tiếng Việt", "vi")
        lang.addItem("English", "en")
        eng, note_w = engine_combo(), line()
        chat = QCheckBox("Mở cửa sổ trò chuyện (xong bấm «Lấy kết quả» trong Nhật ký chạy)")

        def write():
            body = {"slug": slug, "engine": eng.currentData(), "topic": topic.text(), "characters": chars.text(), "duration": dur.value(),
                    "language": lang.currentData(), "note": note_w.text(), "chat": chat.isChecked()}
            self.run(lambda: self.c("outline-write", body), lambda r: f"Agent đang viết dự án «{r.get('project')}». Xong sẽ dừng ở bước 04 Kiểm duyệt.",
                     lambda r: self._task_given(r))
        self.form_dialog("Viết kịch bản theo sườn", [("Chủ đề / câu chuyện mới", topic), ("Nhân vật", chars), ("Thời lượng (giây)", dur),
                                                     ("Ngôn ngữ", lang), ("Engine", eng), ("Ghi chú thêm", note_w), ("", chat)],
                         "Giao Agent viết", write,
                         "Reelix gọi Claude Code / Codex trên máy bạn với sườn + kỹ năng story-outline-writer. Kết quả dừng ở Duyệt kịch bản.")

    def _outline_delete(self, slug):
        if confirm(self, "Xóa sườn này? (chuyển vào outlines/_deleted, khôi phục tay được)"):
            self.run(lambda: self.c("outline-delete", {"slug": slug}), "Đã xóa.", lambda _r: (self.ui.__setitem__("outline", ""), self.render()))
