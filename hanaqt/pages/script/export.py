"""Bước 05 · Xuất kết quả: chuyển sang Tạo video hàng loạt / Ảnh tham chiếu / AI Voice, hoặc xuất TXT + JSON.

Định dạng tệp do `services.script_export` quyết định (hàm thuần, có test). Chuyển sang Tạo video hàng loạt đi qua
`services.studio_transfer` — cùng dịch vụ với bước Kiểm duyệt — và chỉ chạy khi kịch bản đã được duyệt (review_required).
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QFileDialog

from ...components.skill_panel import SkillPanel
from ...services import script_export as sx
from ...services.studio_transfer import PrefsResume, apply_target, package_from_read, studio_target, transfer
from ...widgets import button, card, field, label, note, row

SCOPE_LABELS = {"project": "Cả dự án", "chapter": "Một chương", "selected": "Các cảnh đang chọn", "approved": "Các cảnh đã duyệt"}


class ExportPanel(SkillPanel):
    sent_to_studio = Signal(str)

    def __init__(self, window, state):
        super().__init__(window)
        self.state = state
        self.file = ""
        self.scope = "project"
        self.chapter = ""
        self.numbered = False
        self.selection = lambda: set()      # workspace gắn: các cảnh đang chọn ở bước Prompt
        self._resume = None

    def set_project(self, file):
        self.file = file
        self.ui["review"] = file
        if self.visible_now and self.info is not None:
            self.render()

    def load_data(self):
        if not self.file:
            return {"review": None, "empty": True}
        try:
            return {"review": self.c("review", {"file": self.file})}
        except Exception:  # noqa: BLE001 - chưa mở bản duyệt
            return {"review": None}

    # ---- chọn cảnh theo phạm vi ----
    def chosen(self, v):
        scenes = list((v or {}).get("scenes") or [])
        locked = self.state.locked(self.file) if self.file and self.state.project(self.file) else set()
        return sx.select_scenes(scenes, self.scope, self.chapter, self.selection(), (v or {}).get("state") == "Approved", locked)

    def build(self, d):
        w, lay = self.page()
        self.set_actions()
        v = d.get("review")
        if d.get("empty") or not v:
            lay.addWidget(note("Chưa có dự án để xuất. Hãy tạo hoặc mở dự án ở các bước trước, và mở bản duyệt ở bước Kiểm duyệt.", "warn", "alert"))
            lay.addStretch(1)
            return w
        approved = v.get("state") == "Approved"
        scenes = list(v.get("scenes") or [])
        chapters = sorted({str(s.get("act")) for s in scenes if s.get("act") is not None})

        scope = QComboBox()
        for k, text in SCOPE_LABELS.items():
            scope.addItem(text, k)
        scope.setCurrentIndex(max(0, scope.findData(self.scope)))
        chap = QComboBox()
        chap.addItems(chapters or [""])
        if self.chapter in chapters:
            chap.setCurrentText(self.chapter)
        else:
            self.chapter = chap.currentText()
        chap.setEnabled(self.scope == "chapter" and bool(chapters))
        num = QCheckBox("Đánh số dòng (1. 2. 3.) trong Prompt TXT")
        num.setChecked(self.numbered)

        scope.currentIndexChanged.connect(lambda _i: (setattr(self, "scope", scope.currentData()), self.render()))
        chap.currentTextChanged.connect(lambda t: (setattr(self, "chapter", t), self.render()))
        num.toggled.connect(lambda on: setattr(self, "numbered", bool(on)))

        pick = self.chosen(v)
        card_scope, cl = card()
        cl.addWidget(label("Phạm vi xuất", "h2", wrap=False))
        cl.addWidget(row(field("Phạm vi", scope), field("Chương", chap), num, None))
        cl.addWidget(label(f"{len(pick)}/{len(scenes)} cảnh sẽ được xuất." + ("" if pick else " Chưa có cảnh nào trong phạm vi này."),
                           "muted" if pick else "error"))
        lay.addWidget(card_scope)

        # ---- chuyển đi ----
        card_go, gl = card()
        gl.addWidget(label("Chuyển sang module khác", "h2", wrap=False))
        if not approved:
            gl.addWidget(note("Kịch bản chưa được duyệt nên chưa chuyển sang Tạo video hàng loạt được (review_required). "
                              "Sang bước Kiểm duyệt để duyệt. Xuất tệp bên dưới vẫn dùng được.", "warn", "alert"))
        to_video = self.pbtn("→ Tạo video hàng loạt", "edit_script", lambda: self.to_video(v), enabled=approved and bool(pick), primary=True)
        to_video.setToolTip("Chuyển prompt + ảnh tham chiếu của phạm vi đã chọn sang hàng đợi (không tự chạy).")
        to_refs = button("→ Ảnh tham chiếu", slot=lambda: self.window.show_page("references"))
        to_refs.setToolTip("Mở Reference Studio. Cảnh xuất hiện ở đó sau khi chuyển sang Tạo video hàng loạt.")
        to_voice = button("→ AI Voice (thoại)", slot=lambda: self.to_voice(v, pick))
        to_voice.setEnabled(any(sx.one_line(s.get("dialogue")) for s in pick))
        gl.addWidget(row(to_video, to_refs, to_voice, None))
        gl.addWidget(label("Chuyển trực tiếp trong ứng dụng, không cần xuất rồi nhập tệp. Hàng đợi chỉ chạy khi bạn bấm bắt đầu.", "muted"))
        lay.addWidget(card_go)

        # ---- tệp ----
        card_file, fl = card()
        fl.addWidget(label("Xuất tệp", "h2", wrap=False))
        files = [("Prompt TXT", "prompt"), ("Thoại TXT", "dialogue"), ("Kịch bản TXT", "script"), ("Dự án JSON", "project")]
        btns = []
        for text, kind in files:
            b = button(text, slot=lambda _=False, k=kind: self.save_file(v, k))
            b.setEnabled(bool(pick))
            btns.append(b)
        copy_p = button("Chép Prompt", slot=lambda: self.copy(sx.prompt_txt(pick, self.numbered), "prompt"))
        copy_d = button("Chép Thoại", slot=lambda: self.copy(sx.dialogue_txt(pick), "lời thoại"))
        copy_p.setEnabled(bool(pick))
        copy_d.setEnabled(bool(pick))
        fl.addWidget(row(*btns, None))
        fl.addWidget(row(copy_p, copy_d, None))
        fl.addWidget(label("Prompt TXT: UTF-8, mỗi prompt một dòng, không dòng trống, đúng thứ tự cảnh, không tiêu đề.", "muted"))
        lay.addWidget(card_file)
        lay.addStretch(1)
        return w

    # ---- hành động ----
    def text_for(self, v, kind, pick=None):
        pick = self.chosen(v) if pick is None else pick
        if kind == "prompt":
            return sx.prompt_txt(pick, self.numbered)
        if kind == "dialogue":
            return sx.dialogue_txt(pick)
        if kind == "script":
            return sx.script_txt(pick)
        return sx.project_json(v, pick)

    def save_file(self, v, kind):
        name = sx.filename(v.get("name"), kind)
        path, _ = QFileDialog.getSaveFileName(self, "Lưu tệp", name, "JSON (*.json)" if kind == "project" else "Văn bản (*.txt)")
        if not path:
            return
        try:
            sx.write_text(path, self.text_for(v, kind))
        except OSError as e:
            return self.toast(f"Không lưu được tệp: {e}", True)
        self.toast(f"Đã lưu {path}")

    def copy(self, text, what):
        QApplication.clipboard().setText(text)
        self.toast(f"Đã chép {what} vào bộ nhớ tạm.")

    def to_voice(self, v, pick):
        voice = (getattr(self.window, "pages", None) or {}).get("voice")
        if voice is None or not hasattr(voice, "set_script_text"):
            return self.toast("Không tìm thấy trang AI Voice.", True)
        voice.set_script_text(sx.dialogue_txt(pick), v.get("name") or "")
        self.window.show_page("voice")

    def to_video(self, v):
        """Chuyển các cảnh trong phạm vi sang Tạo video hàng loạt qua dịch vụ chung. Chỉ chạy khi đã duyệt."""
        studio = (getattr(self.window, "pages", None) or {}).get("studio")
        if studio is None:
            return self.toast("Không tìm thấy trang Tạo video hàng loạt.", True)
        file = self.file
        scenes = list(v.get("scenes") or [])
        want = {id(s) for s in self.chosen(v)}
        keep = {i for i, s in enumerate(scenes) if id(s) in want}
        options = dict(studio.video_options())
        cost = float(studio.cost.value() or 1)
        accounts = (self.window.state or {}).get("accounts") or []
        valid = {a.get("id") for a in accounts if a.get("id")}
        if self._resume is None:
            self._resume = PrefsResume()
        resume = self._resume

        target = studio_target(studio)

        def work():
            r = self.api.post("/api/claude/read", {"path": file, "aspect": options.get("aspect") or "16:9",
                                                   "duration": options.get("duration") or 8})
            pkg = apply_target(package_from_read(r, file, options), target)
            if len(keep) != len(pkg.scenes):
                pkg.scenes = [s for i, s in enumerate(pkg.scenes) if i in keep]
            res = transfer(self.api, pkg, options=options, cost=cost, valid_accounts=valid, resume=resume, veo_method=target["veo_method"],
                           mark=(lambda: self.api.post("/api/claude/mark", {"signature": r.get("signature"), "folder_key": r.get("folder_key")}))
                           if len(keep) == len(scenes) else None)
            res["name"] = r.get("name")
            return res

        def done(_res):
            self.render()
            if hasattr(self.window, "refresh"):
                self.window.refresh()
            self.sent_to_studio.emit(file)

        self.run(work, lambda r: f"Đã chuyển {r['count']} prompt của «{r['name']}» sang Tạo video hàng loạt (chưa chạy).", done)
