"""AI Script Writing Studio — 3-panel modern PySide6 workspace.

Embedded inside `AgentsPage` (Viết kịch bản / Script Writing) while preserving the
existing CLI Workflow Runner in a companion tab.

Layout:
- Left Panel: Searchable project list (+New / Duplicate / Delete), 10 Production Presets,
  Production Config (topic, audience, duration, scene duration, aspect ratio, models, 5 languages),
  Reference Documents attachment.
- Center Panel: AI Chat with Markdown rendering, Copy, Continue, Regenerate, Stop, Provider selector,
  Attach Reference, non-blocking worker execution.
- Right Panel (Collapsible): Project Context, Outline & Chapters, Characters & Locations,
  Scene List + inline Per-Scene Editor, Version History (Save/Restore), Quality Check,
  Export MD/JSON, and 1-click handoff to Image Generation & AI Video Generation.
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..i18n import CONTENT_LANGUAGES, i18n, tr
from ..widgets import button, card, label


class ScriptStudioTab(QWidget):
    """3-panel AI Script Writing Studio widget."""

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.api = page.api
        self.window = page.window
        self._meta: dict = {}
        self._projects: list[dict] = []
        self._current_id: str = ""
        self._current_proj: dict = {}
        self._selected_scene_id: str = ""
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(8)

        # Top action bar
        top = QHBoxLayout()
        top.setSpacing(8)
        self.lbl_active = label("Chưa chọn dự án kịch bản" if i18n.locale == "vi_VN" else "No script project selected", "h3")
        top.addWidget(self.lbl_active, 1)
        self.btn_qc = button(tr("script.quality_check"), icon="check", slot=self._run_qc)
        self.btn_send_img = button(tr("script.send_images"), icon="image", slot=self._send_to_images)
        self.btn_send_vid = button(tr("script.send_videos"), primary=True, icon="film", slot=self._send_to_videos)
        self.btn_auto_v2 = button(tr("script.send_auto_v2"), icon="zap", slot=self._send_to_automation_v2)
        self.btn_toggle_right = button("Ẩn/Hiện Panel phải" if i18n.locale == "vi_VN" else "Toggle Inspector", icon="layers", slot=self._toggle_right)
        for b in (self.btn_qc, self.btn_send_img, self.btn_send_vid, self.btn_auto_v2, self.btn_toggle_right):
            top.addWidget(b)
        root.addLayout(top)

        # 3-panel QSplitter
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        # ================= LEFT PANEL =================
        left_w, left_l = card()
        left_l.setContentsMargins(10, 10, 10, 10)
        left_l.setSpacing(8)

        p_hdr = QHBoxLayout()
        p_hdr.addWidget(label(tr("script.projects"), "h3"), 1)
        self.btn_new = button(tr("script.new"), primary=True, icon="plus", slot=self._create_project)
        p_hdr.addWidget(self.btn_new)
        left_l.addLayout(p_hdr)

        self.proj_search = QLineEdit()
        self.proj_search.setPlaceholderText(tr("common.search"))
        self.proj_search.textChanged.connect(lambda _: self.refresh_projects())
        left_l.addWidget(self.proj_search)

        self.proj_list = QListWidget()
        self.proj_list.setMinimumHeight(140)
        self.proj_list.currentItemChanged.connect(self._on_project_selected)
        left_l.addWidget(self.proj_list, 1)

        p_act = QHBoxLayout()
        p_act.setSpacing(6)
        self.btn_dup = button(tr("common.duplicate"), icon="copy", slot=self._duplicate_project)
        self.btn_del = button(tr("common.delete"), danger=True, icon="trash", slot=self._delete_project)
        p_act.addWidget(self.btn_dup, 1)
        p_act.addWidget(self.btn_del, 1)
        left_l.addLayout(p_act)

        # Preset & Production Config
        left_l.addWidget(label(tr("script.config"), "h3"))
        cfg_form = QFormLayout()
        cfg_form.setSpacing(6)
        self.preset_cb = QComboBox()
        self.topic_edit = QLineEdit()
        self.topic_edit.setPlaceholderText("Chủ đề video…")
        self.ratio_cb = QComboBox()
        self.ratio_cb.addItems(["16:9", "9:16", "1:1", "4:3"])
        self.dur_spin = QSpinBox()
        self.dur_spin.setRange(10, 3600)
        self.dur_spin.setValue(180)
        self.dur_spin.setSuffix(" s")
        self.scene_dur_spin = QSpinBox()
        self.scene_dur_spin.setRange(2, 30)
        self.scene_dur_spin.setValue(6)
        self.scene_dur_spin.setSuffix(" s")
        self.script_lang_cb = QComboBox()
        self.prompt_lang_cb = QComboBox()
        for code, lbl in CONTENT_LANGUAGES:
            self.script_lang_cb.addItem(lbl, code)
            self.prompt_lang_cb.addItem(lbl, code)
        self.vid_model_cb = QComboBox()
        self.vid_model_cb.addItems(["muse", "veo"])

        cfg_form.addRow("Preset:", self.preset_cb)
        cfg_form.addRow("Chủ đề:", self.topic_edit)
        cfg_form.addRow("Tỷ lệ:", self.ratio_cb)
        cfg_form.addRow("Thời lượng:", self.dur_spin)
        cfg_form.addRow("Mỗi cảnh:", self.scene_dur_spin)
        cfg_form.addRow("Ngôn ngữ KB:", self.script_lang_cb)
        cfg_form.addRow("Ngôn ngữ Prompt:", self.prompt_lang_cb)
        cfg_form.addRow("Model Video:", self.vid_model_cb)
        left_l.addLayout(cfg_form)

        cfg_btns = QHBoxLayout()
        self.btn_save_cfg = button(tr("common.save"), icon="check", slot=self._save_config)
        self.btn_attach_ref = button(tr("script.chat.attach"), icon="file", slot=self._attach_reference)
        cfg_btns.addWidget(self.btn_save_cfg, 1)
        cfg_btns.addWidget(self.btn_attach_ref, 1)
        left_l.addLayout(cfg_btns)

        self.ref_list = QListWidget()
        self.ref_list.setMaximumHeight(90)
        left_l.addWidget(self.ref_list)

        # ================= CENTER PANEL (AI CHAT) =================
        center_w, center_l = card()
        center_l.setContentsMargins(10, 10, 10, 10)
        center_l.setSpacing(8)

        chat_hdr = QHBoxLayout()
        chat_hdr.addWidget(label("Hội thoại AI Viết kịch bản" if i18n.locale == "vi_VN" else "AI Script Writing Chat", "h3"), 1)
        self.provider_cb = QComboBox()
        self.provider_cb.addItem("Auto Provider", "")
        for pid, pname in (("gemini", "Gemini API"), ("openai", "OpenAI API"), ("claude", "Claude API"),
                           ("claude_cli", "Claude CLI"), ("codex_cli", "Codex CLI"), ("gemini_cli", "Gemini CLI")):
            self.provider_cb.addItem(pname, pid)
        chat_hdr.addWidget(self.provider_cb)
        self.btn_copy_chat = button(tr("common.copy"), icon="copy", slot=self._copy_last_reply)
        chat_hdr.addWidget(self.btn_copy_chat)
        center_l.addLayout(chat_hdr)

        self.chat_view = QTextBrowser()
        self.chat_view.setOpenExternalLinks(False)
        self.chat_view.setMinimumHeight(320)
        center_l.addWidget(self.chat_view, 1)

        self.chat_input = QPlainTextEdit()
        self.chat_input.setPlaceholderText(tr("script.chat.placeholder"))
        self.chat_input.setMaximumHeight(96)
        center_l.addWidget(self.chat_input)

        chat_act = QHBoxLayout()
        chat_act.setSpacing(6)
        self.btn_send = button(tr("script.chat.send"), primary=True, icon="send", slot=lambda: self._send_chat("chat"))
        self.btn_continue = button(tr("script.chat.continue"), icon="play", slot=lambda: self._send_chat("continue"))
        self.btn_regen = button(tr("script.chat.regenerate"), icon="refresh", slot=self._regenerate_last)
        self.btn_stop = button(tr("script.chat.stop"), danger=True, icon="x", slot=self._stop_chat)
        self.btn_stop.setEnabled(False)
        for b in (self.btn_send, self.btn_continue, self.btn_regen, self.btn_stop):
            chat_act.addWidget(b)
        chat_act.addStretch(1)
        self.status_lbl = label("", "muted")
        chat_act.addWidget(self.status_lbl)
        center_l.addLayout(chat_act)

        # ================= RIGHT PANEL (INSPECTOR) =================
        self.right_w, right_l = card()
        right_l.setContentsMargins(10, 10, 10, 10)
        right_l.setSpacing(8)

        self.right_tabs = QTabWidget()

        # Tab 1: Scenes + inline editor
        scenes_tab = QWidget()
        sl = QVBoxLayout(scenes_tab)
        sl.setContentsMargins(6, 6, 6, 6)
        sl.setSpacing(6)
        s_bar = QHBoxLayout()
        self.btn_add_scene = button("+ Cảnh" if i18n.locale == "vi_VN" else "+ Scene", icon="plus", slot=self._add_scene)
        self.btn_del_scene = button(tr("common.delete"), danger=True, icon="trash", slot=self._delete_scene)
        s_bar.addWidget(self.btn_add_scene)
        s_bar.addWidget(self.btn_del_scene)
        s_bar.addStretch(1)
        sl.addLayout(s_bar)

        self.scene_list = QListWidget()
        self.scene_list.setMaximumHeight(140)
        self.scene_list.currentRowChanged.connect(self._on_scene_selected)
        sl.addWidget(self.scene_list)

        sc_form = QFormLayout()
        sc_form.setSpacing(5)
        self.sc_title = QLineEdit()
        self.sc_camera = QLineEdit()
        self.sc_dur = QSpinBox()
        self.sc_dur.setRange(2, 60)
        self.sc_dur.setValue(6)
        self.sc_dur.setSuffix(" s")
        self.sc_narr = QPlainTextEdit()
        self.sc_narr.setMaximumHeight(54)
        self.sc_img_p = QPlainTextEdit()
        self.sc_img_p.setMaximumHeight(64)
        self.sc_vid_p = QPlainTextEdit()
        self.sc_vid_p.setMaximumHeight(64)
        self.sc_prov_cb = QComboBox()
        self.sc_prov_cb.addItem("Muse AI", "muse")
        self.sc_prov_cb.addItem("Google Flow", "google_flow")
        self.sc_prov_cb.addItem("Google Official API", "google_veo_api")
        self.sc_lock_cb = QCheckBox(tr("script.lock_prompt"))
        sc_form.addRow("Tiêu đề:", self.sc_title)
        sc_form.addRow("Góc máy:", self.sc_camera)
        sc_form.addRow("Thời lượng:", self.sc_dur)
        sc_form.addRow("Provider V2:", self.sc_prov_cb)
        sc_form.addRow("Voice-over:", self.sc_narr)
        sc_form.addRow("Image Prompt:", self.sc_img_p)
        sc_form.addRow("Video Prompt:", self.sc_vid_p)
        sl.addLayout(sc_form)
        sl.addWidget(self.sc_lock_cb)

        self.btn_save_scene = button("Lưu cảnh này" if i18n.locale == "vi_VN" else "Save Scene", primary=True, icon="check", slot=self._save_scene)
        sl.addWidget(self.btn_save_scene)
        self.right_tabs.addTab(scenes_tab, tr("script.right.scenes"))

        # Tab 2: Context / Outline / Bible
        ctx_tab = QWidget()
        cl = QVBoxLayout(ctx_tab)
        cl.setContentsMargins(6, 6, 6, 6)
        cl.setSpacing(6)
        self.ctx_style = QLineEdit()
        self.ctx_style.setPlaceholderText("Visual Style…")
        self.ctx_chars = QPlainTextEdit()
        self.ctx_chars.setPlaceholderText("Mỗi dòng 1 nhân vật (ngoại hình, trang phục cố định)…")
        self.ctx_chars.setMaximumHeight(90)
        self.ctx_locs = QPlainTextEdit()
        self.ctx_locs.setPlaceholderText("Mỗi dòng 1 bối cảnh / ánh sáng…")
        self.ctx_locs.setMaximumHeight(90)
        self.ctx_outline = QPlainTextEdit()
        self.ctx_outline.setPlaceholderText("Hook & Outline / Chapters…")
        cl.addWidget(label("Visual Style", "muted"))
        cl.addWidget(self.ctx_style)
        cl.addWidget(label("Characters (Continuity Bible)", "muted"))
        cl.addWidget(self.ctx_chars)
        cl.addWidget(label("Locations", "muted"))
        cl.addWidget(self.ctx_locs)
        cl.addWidget(label("Hook / Outline", "muted"))
        cl.addWidget(self.ctx_outline, 1)
        cl.addWidget(button("Lưu Ngữ cảnh & Bible" if i18n.locale == "vi_VN" else "Save Context & Bible", icon="check", slot=self._save_context))
        self.right_tabs.addTab(ctx_tab, tr("script.right.bible"))

        # Tab 3: Versions & Export
        ver_tab = QWidget()
        vl = QVBoxLayout(ver_tab)
        vl.setContentsMargins(6, 6, 6, 6)
        vl.setSpacing(6)
        self.ver_list = QListWidget()
        vl.addWidget(self.ver_list, 1)
        v_act = QHBoxLayout()
        v_act.addWidget(button("Lưu phiên bản" if i18n.locale == "vi_VN" else "Save Snapshot", icon="plus", slot=self._save_version))
        v_act.addWidget(button("Khôi phục" if i18n.locale == "vi_VN" else "Restore", icon="refresh", slot=self._restore_version))
        vl.addLayout(v_act)
        exp_act = QHBoxLayout()
        exp_act.addWidget(button(tr("script.export_md"), icon="download", slot=lambda: self._export("markdown")))
        exp_act.addWidget(button(tr("script.export_json"), icon="download", slot=lambda: self._export("json")))
        vl.addLayout(exp_act)
        self.qc_box = QPlainTextEdit()
        self.qc_box.setReadOnly(True)
        self.qc_box.setMaximumHeight(110)
        self.qc_box.setPlaceholderText("Kết quả kiểm duyệt chất lượng (Quality Review)…")
        vl.addWidget(self.qc_box)
        self.right_tabs.addTab(ver_tab, tr("script.right.versions"))

        right_l.addWidget(self.right_tabs, 1)

        self.splitter.addWidget(left_w)
        self.splitter.addWidget(center_w)
        self.splitter.addWidget(self.right_w)
        self.splitter.setSizes([270, 520, 360])
        root.addWidget(self.splitter, 1)

        i18n.languageChanged.connect(self.retranslate_ui)

    def retranslate_ui(self, _locale: str = ""):
        self.btn_qc.setText(tr("script.quality_check"))
        self.btn_send_img.setText(tr("script.send_images"))
        self.btn_send_vid.setText(tr("script.send_videos"))
        self.btn_auto_v2.setText(tr("script.send_auto_v2"))
        self.sc_lock_cb.setText(tr("script.lock_prompt"))
        self.btn_new.setText(tr("script.new"))
        self.btn_dup.setText(tr("common.duplicate"))
        self.btn_del.setText(tr("common.delete"))
        self.btn_send.setText(tr("script.chat.send"))
        self.btn_continue.setText(tr("script.chat.continue"))
        self.btn_regen.setText(tr("script.chat.regenerate"))
        self.btn_stop.setText(tr("script.chat.stop"))
        self.chat_input.setPlaceholderText(tr("script.chat.placeholder"))
        self.right_tabs.setTabText(0, tr("script.right.scenes"))
        self.right_tabs.setTabText(1, tr("script.right.bible"))
        self.right_tabs.setTabText(2, tr("script.right.versions"))

    def load_all(self):
        self.page.call(lambda: self.api.get("/api/script-studio/meta"), self._on_meta, quiet=True)
        self.refresh_projects()

    def _on_meta(self, data):
        if not isinstance(data, dict):
            return
        self._meta = data
        self.preset_cb.blockSignals(True)
        self.preset_cb.clear()
        for p in data.get("presets") or []:
            lbl = p.get("name_vi") if i18n.locale == "vi_VN" else p.get("name_en")
            self.preset_cb.addItem(lbl or p["id"], p["id"])
        self.preset_cb.blockSignals(False)

    def refresh_projects(self):
        q = self.proj_search.text().strip()
        path = f"/api/script-studio/projects?q={q}" if q else "/api/script-studio/projects"
        self.page.call(lambda: self.api.get(path), self._render_projects, quiet=True)

    def _render_projects(self, data):
        projs = list((data or {}).get("projects") or [])
        self._projects = projs
        self.proj_list.blockSignals(True)
        self.proj_list.clear()
        sel_row = -1
        for idx, p in enumerate(projs):
            it = QListWidgetItem(f"{p['name']} ({p['scene_count']} cảnh)")
            it.setData(Qt.UserRole, p["project_id"])
            self.proj_list.addItem(it)
            if p["project_id"] == self._current_id:
                sel_row = idx
        if sel_row >= 0:
            self.proj_list.setCurrentRow(sel_row)
        elif projs and not self._current_id:
            self.proj_list.setCurrentRow(0)
            self._current_id = projs[0]["project_id"]
            self._load_project(self._current_id)
        self.proj_list.blockSignals(False)

    def _on_project_selected(self, cur, _prev):
        if not cur:
            return
        pid = cur.data(Qt.UserRole)
        if pid and pid != self._current_id:
            self._current_id = pid
            self._load_project(pid)

    def _load_project(self, pid: str):
        self.page.call(lambda: self.api.get(f"/api/script-studio/project/{pid}"), self._render_project, quiet=True)

    def _render_project(self, proj):
        if not isinstance(proj, dict) or not proj.get("project_id"):
            return
        self._current_proj = proj
        self._current_id = proj["project_id"]
        self.lbl_active.setText(f"{proj['name']}  ·  {len(proj.get('scenes') or [])} scenes")

        cfg = proj.get("config") or {}
        idx = self.preset_cb.findData(proj.get("preset_id"))
        if idx >= 0:
            self.preset_cb.setCurrentIndex(idx)
        self.topic_edit.setText(str(cfg.get("topic") or ""))
        ridx = self.ratio_cb.findText(str(cfg.get("aspect_ratio") or "16:9"))
        if ridx >= 0:
            self.ratio_cb.setCurrentIndex(ridx)
        self.dur_spin.setValue(int(cfg.get("video_duration_seconds") or 180))
        self.scene_dur_spin.setValue(int(cfg.get("scene_duration_seconds") or 6))
        sidx = self.script_lang_cb.findData(str(cfg.get("script_language") or "vi"))
        if sidx >= 0:
            self.script_lang_cb.setCurrentIndex(sidx)
        pidx = self.prompt_lang_cb.findData(str(cfg.get("video_prompt_language") or "en"))
        if pidx >= 0:
            self.prompt_lang_cb.setCurrentIndex(pidx)
        vmidx = self.vid_model_cb.findText(str(cfg.get("video_model") or "muse"))
        if vmidx >= 0:
            self.vid_model_cb.setCurrentIndex(vmidx)

        # References
        self.ref_list.clear()
        for r in proj.get("references") or []:
            self.ref_list.addItem(f"[Ref] {r.get('title', '')}")

        # Chat Markdown
        md_parts = []
        for m in proj.get("messages") or []:
            who = "**Bạn**" if m.get("role") == "user" else f"**AI ({m.get('model') or 'Studio'})**"
            skills = m.get("skills") or []
            sk_note = f"  `skills: {', '.join(skills)}`" if skills else ""
            md_parts.append(f"### {who}{sk_note}\n\n{m.get('content', '')}\n\n---")
        if md_parts:
            self.chat_view.setMarkdown("\n".join(md_parts))
            sb = self.chat_view.verticalScrollBar()
            sb.setValue(sb.maximum())
        else:
            self.chat_view.setMarkdown(
                "*Dự án mới sẵn sàng. Nhập chủ đề hoặc yêu cầu viết kịch bản ở ô bên dưới, hoặc thêm cảnh trực tiếp ở Panel phải.*"
                if i18n.locale == "vi_VN"
                else "*Project ready. Enter your topic or script brief below, or add scenes directly in the right inspector.*"
            )

        # Context & Bible
        self.ctx_style.setText(str(proj.get("visual_style") or ""))
        self.ctx_chars.setPlainText("\n".join(str(c) for c in (proj.get("characters") or [])))
        self.ctx_locs.setPlainText("\n".join(str(x) for x in (proj.get("locations") or [])))
        outline = proj.get("outline") or {}
        self.ctx_outline.setPlainText(str(outline.get("hook") or ""))

        # Scenes
        scenes = proj.get("scenes") or []
        self.scene_list.blockSignals(True)
        self.scene_list.clear()
        for sc in scenes:
            self.scene_list.addItem(f"C{sc.get('chapter_index', 1)}·S{sc.get('scene_index', 1)}: {sc.get('title') or 'Untitled'} ({sc.get('duration_seconds', 6)}s)")
        self.scene_list.blockSignals(False)
        if scenes:
            self.scene_list.setCurrentRow(0)
            self._on_scene_selected(0)
        else:
            self._selected_scene_id = ""

        # Versions
        self.ver_list.clear()
        for v in proj.get("versions") or []:
            it = QListWidgetItem(f"v{v['version_number']} — {v['label']}")
            it.setData(Qt.UserRole, v["version_id"])
            self.ver_list.addItem(it)

        # Quality report
        qc = proj.get("quality") or {}
        if qc:
            lines = [f"Score: {qc.get('score', 0)}/100 ({'PASS' if qc.get('ok') else 'NEEDS REVIEW'})"]
            for iss in qc.get("issues") or []:
                lines.append(f"- [{iss.get('severity')}] {iss.get('message')}")
            self.qc_box.setPlainText("\n".join(lines))

    def _toggle_right(self):
        self.right_w.setVisible(not self.right_w.isVisible())

    def _create_project(self):
        name, ok = QInputDialog.getText(self, "Dự án kịch bản mới", "Tên dự án:")
        if not ok or not name.strip():
            return
        preset_id = self.preset_cb.currentData() or "cinematic_storytelling"
        self.page.call(
            lambda: self.api.post("/api/script-studio/create", {"name": name.strip(), "preset_id": preset_id}),
            lambda proj: (self._render_project(proj), self.refresh_projects(), self.window.toast("Đã tạo dự án kịch bản.")),
        )

    def _duplicate_project(self):
        if not self._current_id:
            return
        self.page.call(
            lambda: self.api.post("/api/script-studio/duplicate", {"project_id": self._current_id}),
            lambda proj: (self._render_project(proj), self.refresh_projects(), self.window.toast("Đã nhân bản dự án.")),
        )

    def _delete_project(self):
        if not self._current_id:
            return
        if QMessageBox.question(self, "Xóa dự án", "Xóa vĩnh viễn dự án kịch bản này?") != QMessageBox.Yes:
            return
        pid = self._current_id
        self._current_id = ""
        self.page.call(
            lambda: self.api.post("/api/script-studio/delete", {"project_id": pid}),
            lambda _: (self.refresh_projects(), self.window.toast("Đã xóa dự án.")),
        )

    def _save_config(self):
        if not self._current_id:
            return
        cfg = {
            "topic": self.topic_edit.text().strip(),
            "aspect_ratio": self.ratio_cb.currentText(),
            "video_duration_seconds": self.dur_spin.value(),
            "scene_duration_seconds": self.scene_dur_spin.value(),
            "script_language": self.script_lang_cb.currentData() or "vi",
            "voiceover_language": self.script_lang_cb.currentData() or "vi",
            "image_prompt_language": self.prompt_lang_cb.currentData() or "en",
            "video_prompt_language": self.prompt_lang_cb.currentData() or "en",
            "video_model": self.vid_model_cb.currentText(),
        }
        self.page.call(
            lambda: self.api.post("/api/script-studio/update", {
                "project_id": self._current_id,
                "preset_id": self.preset_cb.currentData() or "cinematic_storytelling",
                "config": cfg,
            }),
            lambda proj: (self._render_project(proj), self.window.toast("Đã lưu cấu hình sản xuất.")),
        )

    def _attach_reference(self):
        if not self._current_id:
            self.window.toast("Hãy chọn hoặc tạo dự án trước.", error=True)
            return
        path, _ = QFileDialog.getOpenFileName(self, "Chọn tài liệu tham chiếu", "", "Text / Markdown / JSON (*.txt *.md *.json);;All Files (*)")
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError as exc:
            self.window.toast(str(exc), error=True)
            return
        self.page.call(
            lambda: self.api.post("/api/script-studio/reference-add", {
                "project_id": self._current_id,
                "title": Path(path).name,
                "content": content,
                "source_path": path,
            }),
            lambda proj: (self._render_project(proj), self.window.toast("Đã đính kèm tài liệu tham chiếu.")),
        )

    def _send_chat(self, mode: str = "chat"):
        if not self._current_id:
            self.window.toast("Hãy tạo hoặc chọn dự án kịch bản trước.", error=True)
            return
        msg = self.chat_input.toPlainText().strip()
        if mode == "chat" and not msg:
            return
        if mode == "continue" and not msg:
            msg = "Tiếp tục viết phần kế tiếp."
        self.chat_input.clear()
        self._busy = True
        self.btn_send.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.status_lbl.setText("AI đang viết…" if i18n.locale == "vi_VN" else "Generating…")
        provider = self.provider_cb.currentData() or ""

        def done(res):
            self._busy = False
            self.btn_send.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.status_lbl.setText("")
            if isinstance(res, dict) and res.get("project"):
                self._render_project(res["project"])
                self.refresh_projects()

        def err(exc):
            self._busy = False
            self.btn_send.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.status_lbl.setText("")
            self.window.toast(str(exc), error=True)

        self.page.call(
            lambda: self.api.post("/api/script-studio/chat", {
                "project_id": self._current_id,
                "message": msg,
                "provider": provider,
                "mode": mode,
            }),
            done,
            on_error=err,
            refresh=False,
        )

    def _regenerate_last(self):
        msgs = [m for m in (self._current_proj.get("messages") or []) if m.get("role") == "user"]
        if not msgs:
            return
        self.chat_input.setPlainText(msgs[-1].get("content", ""))
        self._send_chat("chat")

    def _stop_chat(self):
        if self._current_id:
            self.page.call(lambda: self.api.post("/api/script-studio/stop", {"project_id": self._current_id}), lambda _: None, quiet=True)

    def _copy_last_reply(self):
        msgs = [m for m in (self._current_proj.get("messages") or []) if m.get("role") == "assistant"]
        if not msgs:
            return
        QGuiApplication.clipboard().setText(str(msgs[-1].get("content") or ""))
        self.window.toast("Đã sao chép phản hồi AI.")

    def _on_scene_selected(self, row: int):
        scenes = self._current_proj.get("scenes") or []
        if 0 <= row < len(scenes):
            sc = scenes[row]
            self._selected_scene_id = sc["scene_id"]
            self.sc_title.setText(str(sc.get("title") or ""))
            self.sc_camera.setText(str(sc.get("camera_direction") or ""))
            self.sc_dur.setValue(int(float(sc.get("duration_seconds") or 6)))
            self.sc_narr.setPlainText(str(sc.get("narration") or ""))
            self.sc_img_p.setPlainText(str(sc.get("image_prompt") or ""))
            self.sc_vid_p.setPlainText(str(sc.get("video_prompt") or ""))
            p_idx = self.sc_prov_cb.findData(sc.get("selected_provider") or "muse")
            self.sc_prov_cb.setCurrentIndex(max(0, p_idx))
            self.sc_lock_cb.setChecked(bool(sc.get("prompt_locked")))

    def _add_scene(self):
        if not self._current_id:
            return
        scenes = self._current_proj.get("scenes") or []
        next_idx = len(scenes) + 1
        self.page.call(
            lambda: self.api.post("/api/script-studio/scene-upsert", {
                "project_id": self._current_id,
                "scene": {"chapter_index": 1, "scene_index": next_idx, "title": f"Cảnh {next_idx}", "duration_seconds": self.scene_dur_spin.value()},
            }),
            lambda proj: (self._render_project(proj), self.window.toast(f"Đã thêm Cảnh {next_idx}.")),
        )

    def _save_scene(self):
        if not self._current_id or not self._selected_scene_id:
            return
        scenes = self._current_proj.get("scenes") or []
        cur = next((s for s in scenes if s["scene_id"] == self._selected_scene_id), {})
        payload = {
            "scene_id": self._selected_scene_id,
            "chapter_index": int(cur.get("chapter_index") or 1),
            "scene_index": int(cur.get("scene_index") or 1),
            "title": self.sc_title.text().strip(),
            "camera_direction": self.sc_camera.text().strip(),
            "duration_seconds": self.sc_dur.value(),
            "narration": self.sc_narr.toPlainText().strip(),
            "image_prompt": self.sc_img_p.toPlainText().strip(),
            "video_prompt": self.sc_vid_p.toPlainText().strip(),
            "selected_provider": str(self.sc_prov_cb.currentData() or "muse"),
            "prompt_locked": self.sc_lock_cb.isChecked(),
            "allow_locked_edit": True,  # Direct user save in Scene Inspector is an explicit edit
        }
        self.page.call(
            lambda: self.api.post("/api/script-studio/scene-upsert", {"project_id": self._current_id, "scene": payload}),
            lambda proj: (self._render_project(proj), self.window.toast("Đã lưu cảnh.")),
        )

    def _delete_scene(self):
        if not self._current_id or not self._selected_scene_id:
            return
        sid = self._selected_scene_id
        self.page.call(
            lambda: self.api.post("/api/script-studio/scene-delete", {"project_id": self._current_id, "scene_id": sid}),
            lambda proj: (self._render_project(proj), self.window.toast("Đã xóa cảnh.")),
        )

    def _save_context(self):
        if not self._current_id:
            return
        chars = [ln.strip() for ln in self.ctx_chars.toPlainText().splitlines() if ln.strip()]
        locs = [ln.strip() for ln in self.ctx_locs.toPlainText().splitlines() if ln.strip()]
        self.page.call(
            lambda: self.api.post("/api/script-studio/update", {
                "project_id": self._current_id,
                "visual_style": self.ctx_style.text().strip(),
                "characters": chars,
                "locations": locs,
                "outline": {"hook": self.ctx_outline.toPlainText().strip()},
                "snapshot_label": "Cập nhật Bible & Outline",
            }),
            lambda proj: (self._render_project(proj), self.window.toast("Đã lưu Ngữ cảnh & Continuity Bible.")),
        )

    def _save_version(self):
        if not self._current_id:
            return
        lbl, ok = QInputDialog.getText(self, "Lưu phiên bản", "Nhãn phiên bản:", text="Bản chốt")
        if not ok:
            return
        self.page.call(
            lambda: self.api.post("/api/script-studio/save-version", {"project_id": self._current_id, "label": lbl.strip() or "Snapshot"}),
            lambda _: (self._load_project(self._current_id), self.window.toast("Đã lưu phiên bản.")),
        )

    def _restore_version(self):
        it = self.ver_list.currentItem()
        if not self._current_id or not it:
            return
        vid = it.data(Qt.UserRole)
        self.page.call(
            lambda: self.api.post("/api/script-studio/restore-version", {"project_id": self._current_id, "version_id": vid}),
            lambda proj: (self._render_project(proj), self.window.toast("Đã khôi phục phiên bản.")),
        )

    def _run_qc(self):
        if not self._current_id:
            return
        self.page.call(
            lambda: self.api.post("/api/script-studio/quality-check", {"project_id": self._current_id}),
            lambda rep: (self._load_project(self._current_id), self.right_tabs.setCurrentIndex(2),
                         self.window.toast(f"Quality Score: {rep.get('score', 0)}/100 ({rep.get('issue_count', 0)} lưu ý)")),
        )

    def _export(self, fmt: str):
        if not self._current_id:
            return
        def done(res):
            ext = "json" if fmt == "json" else "md"
            out_path, _ = QFileDialog.getSaveFileName(self, "Xuất kịch bản", res.get("filename", f"script.{ext}"), f"*.{ext}")
            if out_path:
                Path(out_path).write_text(str(res.get("content") or ""), encoding="utf-8")
                self.window.toast(f"Đã xuất file: {Path(out_path).name}")
        self.page.call(lambda: self.api.post("/api/script-studio/export", {"project_id": self._current_id, "format": fmt}), done)

    def _send_to_images(self):
        if not self._current_id:
            return
        self.page.call(
            lambda: self.api.post("/api/script-studio/send-to-image", {"project_id": self._current_id}),
            lambda res: (self.window.toast(f"Đã gửi {res.get('sent_count', 0)} Image Prompts sang Tạo hình ảnh."),
                         self.window.show_page("references")),
        )

    def _send_to_videos(self):
        if not self._current_id:
            return
        self.page.call(
            lambda: self.api.post("/api/script-studio/send-to-video", {
                "project_id": self._current_id,
                "engine": self.vid_model_cb.currentText(),
            }),
            lambda res: (self.window.toast(f"Đã gửi {res.get('sent_count', 0)} Video Prompts vào hàng đợi Tạo video AI."),
                         self.window.show_page("studio")),
        )

    def _send_to_automation_v2(self):
        if not self._current_id:
            return
        prov = str(self.sc_prov_cb.currentData() or "muse")
        self.page.call(
            lambda: self.api.post("/api/automation/enqueue-scenes", {
                "project_id": self._current_id,
                "kind": "video",
                "provider": prov,
                "engine": "auto",
                "settings": {"aspect_ratio": self.ratio_cb.currentText()},
            }),
            lambda res: (
                self.window.toast(f"Đã đẩy {res.get('created_count', 0)} cảnh vào Hybrid Automation V2 ({prov})."),
                self.window.show_page("studio"),
            ),
        )
