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
    auto_requested = Signal(dict)    # «Chạy tự động»: {slug, topic, characters, seconds}
    engine_options = staticmethod(lambda: [])   # [(tên, mã)] các Agent đã cài; không gian Viết kịch bản gắn vào
    engine_hint = staticmethod(lambda: "")   # không gian Viết kịch bản gắn: tên Agent sẽ chạy (Claude Code / Codex / Gemini CLI)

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

    def _keep_edits(self):
        """Nhớ bản đang sửa dở trước khi bảng dựng lại (đổi bước, chọn sườn khác, giao việc cho Agent) để không mất chữ."""
        editor, self._editor = getattr(self, "_editor", None), None
        if editor is None:
            return
        key, read, original = editor
        try:
            now = read()
        except RuntimeError:      # khung sửa đã bị hủy
            return
        if now == original:
            self._edits.pop(key, None)
        else:
            self._edits[key] = now

    def _saved_edits(self, key):
        self._edits.pop(key, None)
        self._editor = None

    def build(self, d):
        if not hasattr(self, "_edits"):
            self._edits = {}      # (sườn, phiên bản) -> nội dung sửa chưa lưu
            self._originals = {}  # (sườn, phiên bản) -> nội dung lúc chưa sửa
        self._keep_edits()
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
            ll.addWidget(label("Chưa có sườn. Thêm sườn mới hoặc bấm «Tách sườn từ kịch bản» bên dưới.", "muted"))
        add = self.pbtn("  Thêm sườn mới", "edit_outline", lambda: (self.ui.__setitem__("outline", "__new"), self.render()), primary=True)
        set_icon(add, "plus", "accent_text")
        ll.addWidget(add)
        extract = self.pbtn("  Tách sườn từ kịch bản", "run_workflow", self._outline_extract_dialog, enabled=self.can("run_workflow"))
        extract.setToolTip("Agent đọc một kịch bản / câu chuyện và tách thành sườn theo hồi, lưu vào thư viện.")
        set_icon(extract, "sparkles", "text")
        ll.addWidget(extract)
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

        lay.insertWidget(0, self._auto_card(slug, o or {}))
        lay.addStretch(1)
        return w

    def _auto_card(self, slug, o):
        """Một khối duy nhất để chạy cả quy trình: chọn sườn (bên dưới) → nhập chủ đề → Chạy tự động."""
        frame, fl = section("Viết kịch bản tự động")
        fl.addWidget(label("Chọn sườn trong thư viện, nhập chủ đề rồi bấm một nút: Agent viết kịch bản + prompt theo từng hồi, "
                           "tự kiểm theo sườn và dừng ở bước Kiểm duyệt. Bạn chỉ cần xem lại và chuyển sang Tạo video hàng loạt.", "small"))
        if not slug:
            fl.addWidget(note("Chưa chọn sườn đã lưu. Bấm một sườn trong thư viện bên dưới (hoặc lưu sườn mới) để chạy tự động.",
                              "warn", "alert"))
        else:
            fl.addWidget(label(f"Sườn: <b>{esc(o.get('name') or slug)}</b>" + (f" · {len(o.get('acts') or [])} hồi" if o.get("acts") else ""),
                               "muted"))
        topic = textedit(self.ui.get("topic") or "", 64)
        topic.setFixedHeight(76)
        topic.setPlaceholderText("Chủ đề / ý tưởng câu chuyện mới. Ví dụ: Chú hổ con lạc mẹ giữa mùa lũ, học cách tự săn mồi và tìm về đàn.")
        topic.textChanged.connect(lambda: self.ui.__setitem__("topic", topic.toPlainText()))
        fl.addWidget(topic)
        chars = line(self.ui.get("chars") or "", placeholder="Để trống = Agent tự đặt nhân vật phù hợp chủ đề")
        chars.textChanged.connect(lambda t: self.ui.__setitem__("chars", t))
        secs = QSpinBox()
        secs.setRange(10, 7200)
        secs.setSingleStep(10)
        secs.setSuffix(" giây")
        try:
            default = int(float(o.get("duration") or 120))
        except (TypeError, ValueError):
            default = 120
        secs.setValue(int(self.ui.get("seconds") or default))
        secs.valueChanged.connect(lambda v: self.ui.__setitem__("seconds", v))
        more = QWidget()
        ml = QVBoxLayout(more)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.addWidget(row(field("Nhân vật (tùy chọn)", chars), field("Thời lượng mục tiêu", secs), stretch_end=False))
        fl.addWidget(self.collapsible("Nhân vật và thời lượng", more))
        fl.addWidget(more)

        eng = QComboBox()
        eng.setToolTip("Chọn Agent sẽ viết kịch bản.")
        eng_lbl = label("Agent:", "small", wrap=False)
        self._eng, self._eng_lbl = eng, eng_lbl
        eng.currentIndexChanged.connect(lambda _i: eng.currentData() and self.ui.__setitem__("engine", eng.currentData()))

        def go():
            text = topic.toPlainText().strip()
            if not text:
                topic.setFocus()
                return self.toast("Nhập chủ đề / ý tưởng câu chuyện mới.", True)
            self.auto_requested.emit({"slug": slug, "topic": text, "characters": chars.text().strip(), "seconds": secs.value(),
                                      "engine": eng.currentData() or ""})
        run = self.pbtn("  Chạy tự động", "run_workflow", go, enabled=bool(slug), primary=True)
        set_icon(run, "play", "accent_text")
        fl.addWidget(row(run, eng_lbl, eng, stretch_end=True))
        self.refresh_engines()
        return frame

    def refresh_engines(self):
        """Điền ô chọn Agent bằng các Agent đã cài (gọi lại khi danh sách engine tải xong); không có cái nào thì ẩn ô và báo."""
        eng = getattr(self, "_eng", None)
        if eng is None:
            return
        try:
            opts = self.engine_options()
            eng.blockSignals(True)
            eng.clear()
            for name, key in opts:
                eng.addItem(name, key)
            eng.setCurrentIndex(max(0, eng.findData(self.ui.get("engine") or "")))
            eng.blockSignals(False)
            eng.setVisible(bool(opts))
            self._eng_lbl.setText("Agent:" if opts else "Chưa thấy Claude Code / Codex / Gemini CLI")
        except RuntimeError:   # widget đã bị dựng lại
            self._eng = None

    def outline_editor(self, lay, o, slug, draft_id, warnings):
        key = (self.ui["outline"], o.get("version"))
        unsaved = self._edits.get(key)
        if unsaved:
            o = dict(o, **unsaved)
            lay.addWidget(row(label("Có chỉnh sửa chưa lưu.", "small"),
                              button("Bỏ chỉnh sửa", slot=lambda: (self._saved_edits(key), self.render(quiet=True)))))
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
                                     lambda _r: (self._saved_edits(key), self.render()))), stretch_end=False))
        if slug:
            al.addWidget(row(self.pbtn("Xóa sườn (chuyển vào _deleted)", "edit_outline", lambda: self._outline_delete(slug), danger=True)))

        def read():
            lines = lambda t: [s.strip() for s in t.toPlainText().split("\n") if s.strip()]

            def num(s):
                s = s.replace(",", ".").rstrip("% ")     # «12,5» và «25%»: trước đây mất luôn con số khi lưu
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
                lambda r: (self._saved_edits(key), self.ui.__setitem__("outline", r.get("slug")), self.render())), primary=True)
        else:
            save = self.pbtn("  Lưu phiên bản", "edit_outline", lambda: self.run(
                lambda: self.c("outline-save", {"data": read(), "slug": slug or None, "note": f["note"].text()}),
                lambda r: f"Đã lưu sườn v{r.get('version')}." + (" Lưu ý: " + "; ".join(r["warnings"]) if r.get("warnings") else ""),
                lambda r: (self._saved_edits(key), self.ui.__setitem__("outline", r.get("slug")), self.render())), primary=True)
        set_icon(save, "check", "accent_text")
        add = self.pbtn("  Thêm hồi", "edit_outline", lambda: add_act({"title": f"Hồi {len(acts) + 1}"}, opened=True))
        set_icon(add, "plus", "text")
        lay.addWidget(row(add, save))
        lay.addWidget(self.collapsible("Tùy chọn nâng cao", adv))
        lay.addWidget(adv)
        if not unsaved:
            self._originals[key] = read()
        self._editor = (key, read, self._originals[key])

    def _outline_extract_dialog(self):
        ex_text = textedit(self.ui.get("extract_text") or "", height=160, placeholder="Dán kịch bản, đoạn chat, câu chuyện… Hồi 1: … Hồi 2: …")
        ex_file, ex_engine = line(placeholder="input/cau-chuyen.txt"), engine_combo()
        ex_chat = QCheckBox("Mở cửa sổ trò chuyện (chat tiếp với Agent)")

        def extract():
            chat = ex_chat.isChecked()
            self.ui["extract_text"] = ex_text.toPlainText()    # chạy lỗi (chưa cài Agent…): mở lại hộp vẫn còn văn bản đã dán
            self.run(lambda: self.c("outline-extract", {"engine": ex_engine.currentData(), "text": ex_text.toPlainText(),
                                                        "file": ex_file.text().strip(), "chat": chat}),
                     lambda r: "Đã mở cửa sổ trò chuyện. Agent ghi sườn xong sẽ hiện trong Thư viện sườn (Chờ lưu)." if r.get("chat")
                     else "Agent đang tách sườn (chạy nền). Theo dõi ở khung Tiến độ phía trên.",
                     lambda r: (self.ui.pop("extract_text", None), self._task_given(r)))
        self.form_dialog("Tách sườn từ kịch bản", [("Văn bản", ex_text), ("Hoặc file trong input/ (txt, md, json, srt)", ex_file),
                                                    ("Engine", ex_engine), ("", ex_chat)], "Chạy tách sườn", extract,
                         "Thông tin xác thực trong văn bản bị che trước khi gửi cho engine.")

    def _outline_delete(self, slug):
        if confirm(self, "Xóa sườn này? (chuyển vào outlines/_deleted, khôi phục tay được)"):
            self.run(lambda: self.c("outline-delete", {"slug": slug}), "Đã xóa.", lambda _r: (self.ui.__setitem__("outline", ""), self.render()))
