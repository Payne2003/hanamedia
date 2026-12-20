"""Bilingual PySide6 Control & Diagnostics Panel for Hybrid Automation Engine V2.0 (Sections XXII & XXIV).

Mounted cleanly inside `Tạo video hàng loạt` (`StudioPage`) and `Tạo hình ảnh` (`ImageStudioTab`).
Strict GUI Threading & Honesty Rules:
- All network/backend calls go through `page.call(...)` (`run_async`) — zero Selenium/Playwright calls on Qt GUI thread.
- Verified Engine Selector disables engines unsupported by the active provider or absent on the machine.
- Dynamic Model Discovery disables/hides model dropdown when `model_selector_supported=False` (e.g. Muse).
- Honest state-machine progress: uses indeterminate `QProgressBar(0, 0)` when `indeterminate_progress=True` (zero fake %).
- Separate `Retry (Unsent)`, `Retry Download Only`, `Resolve Unknown Submit`, and `Regenerate Copy` buttons.
- Collapsible Live Diagnostics Drawer with 1-click Redacted JSON Export.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from ..i18n import i18n, tr
from ..widgets import Pill, button, card, label


class AutomationEnginePanel(QWidget):
    """Collapsible Bilingual Hybrid Automation Engine V2.0 control, queue & diagnostics panel."""

    def __init__(self, page, *, kind: str = "video", collapsed_by_default: bool = True):
        super().__init__(page)
        self.page = page
        self.api = page.api
        self.window = page.window
        self.kind = "image" if str(kind).lower() == "image" else "video"
        self._health: dict = {}
        self._jobs: list[dict] = []
        self._models: list[dict] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        # Header bar (always visible)
        hdr_card, hdr_l = card()
        hdr_l.setContentsMargins(12, 8, 12, 8)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.title_lbl = label(tr("auto.title"), "h3")
        self.health_pill = Pill("Standby", "ok")
        self.engine_badge = Pill("Auto Router", "accent")
        self.btn_toggle = button(
            tr("auto.toggle.show" if collapsed_by_default else "auto.toggle.hide"),
            icon="layers",
            slot=self._toggle_body,
        )
        self.btn_refresh = button("", icon="refresh", slot=self.refresh_status, tip=tr("common.refresh"))
        bar.addWidget(self.title_lbl)
        bar.addWidget(self.health_pill)
        bar.addWidget(self.engine_badge)
        bar.addStretch(1)
        bar.addWidget(self.btn_refresh)
        bar.addWidget(self.btn_toggle)
        hdr_l.addLayout(bar)
        outer.addWidget(hdr_card)

        # Collapsible body
        self.body_card, body_l = card()
        body_l.setContentsMargins(12, 10, 12, 10)
        body_l.setSpacing(8)
        self.body_card.setVisible(not collapsed_by_default)

        top_split = QHBoxLayout()
        top_split.setSpacing(12)

        # Left column: Provider, Verified Engine, Dynamic Model & Capability-driven settings
        cfg_col = QVBoxLayout()
        cfg_col.setSpacing(6)
        form = QFormLayout()
        form.setSpacing(6)

        self.provider_cb = QComboBox()
        self.provider_cb.addItem("Muse AI", "muse")
        self.provider_cb.addItem("Google Flow (Veo / Imagen)", "google_flow")
        self.provider_cb.addItem("Google Official API", "google_veo_api")
        self.provider_cb.currentIndexChanged.connect(self._on_provider_changed)

        engine_row = QHBoxLayout()
        self.engine_cb = QComboBox()
        self._populate_engines(["auto", "playwright", "selenium", "official_api", "extension"], {})
        self.btn_install_ext = button(tr("auto.install_ext"), icon="link", slot=self._open_extension_installer)
        engine_row.addWidget(self.engine_cb, 1)
        engine_row.addWidget(self.btn_install_ext)

        model_row = QHBoxLayout()
        self.model_cb = QComboBox()
        self.model_cb.currentIndexChanged.connect(self._on_model_changed)
        self.btn_discover = button(tr("auto.discover"), icon="refresh", slot=self._discover_models)
        model_row.addWidget(self.model_cb, 1)
        model_row.addWidget(self.btn_discover)

        self.aspect_cb = QComboBox()
        self.aspect_cb.addItems(["16:9", "9:16", "1:1", "4:3", "3:4"])
        self.duration_cb = QComboBox()
        self.duration_cb.addItems(["5", "8", "6", "10"])
        self.resolution_cb = QComboBox()
        self.resolution_cb.addItems(["1080p", "720p", "4K"] if self.kind == "video" else ["1K", "2K"])
        self.credit_note = label("", "muted", wrap=True)

        self.lbl_prov = label(tr("auto.provider"), "muted")
        self.lbl_eng = label(tr("auto.engine"), "muted")
        self.lbl_mod = label(tr("auto.model"), "muted")
        form.addRow(self.lbl_prov, self.provider_cb)
        form.addRow(self.lbl_eng, engine_row)
        form.addRow(self.lbl_mod, model_row)
        form.addRow("Aspect Ratio:", self.aspect_cb)
        if self.kind == "video":
            form.addRow("Duration (s):", self.duration_cb)
        form.addRow("Resolution:", self.resolution_cb)
        cfg_col.addLayout(form)
        cfg_col.addWidget(self.credit_note)

        self.prompt_box = QPlainTextEdit()
        self.prompt_box.setMaximumHeight(66)
        self.prompt_box.setPlaceholderText(
            "Nhập prompt kiểm thử / tạo hàng loạt qua Hybrid Automation Engine V2.0…"
            if i18n.locale == "vi_VN"
            else "Enter prompt for Hybrid Automation Engine V2.0 batch queue…"
        )
        cfg_col.addWidget(self.prompt_box)

        q_btns = QHBoxLayout()
        self.btn_enqueue = button(tr("auto.enqueue"), primary=True, icon="plus", slot=self._enqueue_prompt)
        self.btn_import = button(tr("auto.import_file"), icon="folder", slot=self._import_batch_file)
        self.btn_start = button(tr("auto.start"), icon="play", slot=self._start_queue)
        self.btn_pause = button(tr("auto.pause"), icon="pause", slot=self._pause_queue)
        for b in (self.btn_enqueue, self.btn_import, self.btn_start, self.btn_pause):
            q_btns.addWidget(b)
        cfg_col.addLayout(q_btns)
        top_split.addLayout(cfg_col, 5)

        # Right column: State-Machine Queue + Honest Indeterminate Progress + Recovery controls
        queue_col = QVBoxLayout()
        queue_col.setSpacing(6)
        self.job_list = QListWidget()
        self.job_list.setMaximumHeight(140)
        self.job_list.currentRowChanged.connect(self._on_job_selected)
        queue_col.addWidget(self.job_list, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.job_state_lbl = label("Idle", "muted", wrap=True)
        queue_col.addWidget(self.progress_bar)
        queue_col.addWidget(self.job_state_lbl)

        rec_btns = QHBoxLayout()
        self.btn_retry = button(tr("auto.retry"), icon="refresh", slot=self._retry_selected)
        self.btn_retry_dl = button(tr("auto.retry_dl"), icon="download", slot=self._retry_download_selected)
        self.btn_resolve_unk = button(tr("auto.resolve_unknown"), icon="alert", slot=self._resolve_unknown_selected)
        self.btn_regen = button(tr("auto.regenerate"), icon="copy", slot=self._regenerate_selected)
        for b in (self.btn_retry, self.btn_retry_dl, self.btn_resolve_unk, self.btn_regen):
            b.setEnabled(False)
            rec_btns.addWidget(b)
        queue_col.addLayout(rec_btns)

        # Collapsible Diagnostics Strip
        diag_hdr = QHBoxLayout()
        self.btn_diag_toggle = button(tr("auto.diagnostics"), icon="terminal", slot=self._toggle_diagnostics)
        self.btn_diag_export = button(tr("auto.export_diag"), icon="download", slot=self._export_diagnostics)
        diag_hdr.addWidget(self.btn_diag_toggle)
        diag_hdr.addWidget(self.btn_diag_export)
        diag_hdr.addStretch(1)
        queue_col.addLayout(diag_hdr)

        self.diag_box = QPlainTextEdit()
        self.diag_box.setReadOnly(True)
        self.diag_box.setMaximumHeight(90)
        self.diag_box.setVisible(False)
        queue_col.addWidget(self.diag_box)

        top_split.addLayout(queue_col, 6)
        body_l.addLayout(top_split)
        outer.addWidget(self.body_card)

        i18n.languageChanged.connect(self.retranslate_ui)
        self._apply_model_selector_state(supported=False)

    def retranslate_ui(self, _locale: str = "") -> None:
        self.title_lbl.setText(tr("auto.title"))
        self.btn_toggle.setText(tr("auto.toggle.hide" if self.body_card.isVisible() else "auto.toggle.show"))
        self.lbl_prov.setText(tr("auto.provider"))
        self.lbl_eng.setText(tr("auto.engine"))
        self.lbl_mod.setText(tr("auto.model"))
        self.btn_install_ext.setText(tr("auto.install_ext"))
        self.btn_discover.setText(tr("auto.discover"))
        self.btn_enqueue.setText(tr("auto.enqueue"))
        self.btn_import.setText(tr("auto.import_file"))
        self.btn_start.setText(tr("auto.start"))
        self.btn_pause.setText(tr("auto.pause"))
        self.btn_retry.setText(tr("auto.retry"))
        self.btn_retry_dl.setText(tr("auto.retry_dl"))
        self.btn_resolve_unk.setText(tr("auto.resolve_unknown"))
        self.btn_regen.setText(tr("auto.regenerate"))
        self.btn_diag_toggle.setText(tr("auto.diagnostics"))
        self.btn_diag_export.setText(tr("auto.export_diag"))

    def _toggle_body(self) -> None:
        vis = not self.body_card.isVisible()
        self.body_card.setVisible(vis)
        self.btn_toggle.setText(tr("auto.toggle.hide" if vis else "auto.toggle.show"))
        if vis:
            self.refresh_status()

    def _toggle_diagnostics(self) -> None:
        self.diag_box.setVisible(not self.diag_box.isVisible())
        if self.diag_box.isVisible():
            self.refresh_status()

    def _populate_engines(self, supported: list[str], engine_avail: dict) -> None:
        cur = self.engine_cb.currentData() or "auto"
        self.engine_cb.blockSignals(True)
        self.engine_cb.clear()
        labels = {
            "auto": "Auto (Smart Router)",
            "playwright": "Playwright (Chrome)",
            "selenium": "Selenium 4 (Legacy Stable)",
            "official_api": "Official REST API",
            "extension": "Chrome Extension (MV3)",
        }
        self.engine_cb.addItem(labels["auto"], "auto")
        model = self.engine_cb.model()
        for eng_id in ("playwright", "selenium", "official_api", "extension"):
            if eng_id not in supported:
                continue
            avail_info = engine_avail.get(eng_id, {"available": True})
            is_ok = bool(avail_info.get("available", True))
            txt = labels.get(eng_id, eng_id) + ("" if is_ok else f" ({avail_info.get('reason') or 'unavailable'})")
            self.engine_cb.addItem(txt, eng_id)
            idx = self.engine_cb.count() - 1
            item = model.item(idx) if hasattr(model, "item") else None
            if item is not None and not is_ok:
                item.setEnabled(False)
        restore = self.engine_cb.findData(cur)
        self.engine_cb.setCurrentIndex(max(0, restore))
        self.engine_cb.blockSignals(False)

    def _apply_model_selector_state(self, *, supported: bool, models: list[dict] | None = None) -> None:
        self._models = models or []
        self.model_cb.blockSignals(True)
        self.model_cb.clear()
        if not supported:
            self.model_cb.addItem(tr("auto.model.unsupported"), "muse-default")
            self.model_cb.setEnabled(False)
        else:
            self.model_cb.setEnabled(True)
            for m in self._models:
                if self.kind == "image" and m.get("media_type") == "video":
                    continue
                if self.kind == "video" and m.get("media_type") == "image":
                    continue
                lbl = str(m.get("label") or m.get("id") or "")
                self.model_cb.addItem(lbl, m.get("id") or lbl)
        self.model_cb.blockSignals(False)
        self._on_model_changed()

    def _on_provider_changed(self) -> None:
        prov_id = str(self.provider_cb.currentData() or "muse")
        providers = (self._health.get("providers") or []) if isinstance(self._health, dict) else []
        eng_avail = (self._health.get("engines") or {}) if isinstance(self._health, dict) else {}
        matched = next((p for p in providers if p.get("provider_id") == prov_id), None)
        if matched:
            self._populate_engines(matched.get("supported_engines") or ["selenium"], eng_avail)
            self._apply_model_selector_state(
                supported=bool(matched.get("model_selector_supported")),
                models=matched.get("models") or [],
            )
            rec = matched.get("recommended_engine") or "auto"
            self.engine_badge.set(f"Router → {rec}", "accent")
        else:
            self._apply_model_selector_state(supported=(prov_id != "muse"))

    def _on_model_changed(self) -> None:
        mid = str(self.model_cb.currentData() or "")
        cap = next((m for m in self._models if str(m.get("id")) == mid), None)
        if not cap:
            self.credit_note.setText("")
            return
        aspects = cap.get("aspect_ratios") or ["16:9", "9:16"]
        self.aspect_cb.clear()
        self.aspect_cb.addItems([str(a) for a in aspects])
        if self.kind == "video":
            durs = cap.get("durations") or [5, 8]
            self.duration_cb.clear()
            self.duration_cb.addItems([str(d) for d in durs])
        res_list = cap.get("resolutions") or (["1080p", "720p"] if self.kind == "video" else ["1K", "2K"])
        self.resolution_cb.clear()
        self.resolution_cb.addItems([str(r) for r in res_list])
        credit = str(cap.get("displayed_credit_cost") or "").strip()
        src = str(cap.get("source") or "verified")
        self.credit_note.setText(f"Source: {src}" + (f" · Cost: {credit}" if credit else ""))

    def refresh_status(self) -> None:
        self.page.call(lambda: self.api.get("/api/automation/status"), self._on_status, quiet=True)
        self.page.call(lambda: self.api.get(f"/api/automation/jobs?kind={self.kind}&limit=40"), self._on_jobs, quiet=True)

    def _on_status(self, data: dict) -> None:
        if not isinstance(data, dict):
            return
        self._health = data.get("health") or {}
        queue = data.get("queue") or {}
        diag = data.get("diagnostics") or {}
        counts = queue.get("counts") or {}
        hw = queue.get("hardware") or {}
        running = sum(counts.get(k, 0) for k in ("OPENING_BROWSER", "SUBMITTING", "GENERATING", "DOWNLOADING"))
        queued = counts.get("QUEUED", 0)
        done = counts.get("COMPLETED", 0)
        self.health_pill.set(
            f"Q:{queued} · Run:{running} · Done:{done}",
            "warn" if hw.get("throttled") else "ok",
        )
        self._on_provider_changed()
        live = diag.get("live") or {}
        lines = [
            f"Active Engine: {live.get('active_engine', 'auto')} | Connected: {live.get('browser_connected')}",
            f"Network: {live.get('network_status', 'ok')} (HTTP {live.get('last_http_status', 0)}) | Console/JS Errors: {live.get('console_errors', 0)}/{live.get('js_exceptions', 0)}",
            f"RAM Free: {hw.get('free_ram_mb', '?')} MB | CPU Load: {hw.get('load_per_cpu', 0)} | Last Error: {live.get('last_error') or 'None'}",
        ]
        self.diag_box.setPlainText("\n".join(lines))

    def _on_jobs(self, data: dict) -> None:
        if not isinstance(data, dict):
            return
        self._jobs = data.get("jobs") or []
        prev_id = ""
        cur_item = self.job_list.currentItem()
        if cur_item is not None:
            prev_id = str(cur_item.data(Qt.UserRole) or "")
        self.job_list.blockSignals(True)
        self.job_list.clear()
        restore_row = -1
        for idx, j in enumerate(self._jobs):
            st = j.get("state", "QUEUED")
            eng = j.get("resolved_engine") or j.get("engine") or "auto"
            txt = f"[{st}] ({j.get('provider')}/{eng}) {str(j.get('prompt') or '')[:64]}"
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, j["job_id"])
            self.job_list.addItem(it)
            if j["job_id"] == prev_id:
                restore_row = idx
        self.job_list.blockSignals(False)
        if restore_row >= 0:
            self.job_list.setCurrentRow(restore_row)
        elif self._jobs:
            self.job_list.setCurrentRow(0)
        else:
            self._on_job_selected(-1)

    def _selected_job(self) -> dict | None:
        row = self.job_list.currentRow()
        if 0 <= row < len(self._jobs):
            return self._jobs[row]
        return None

    def _on_job_selected(self, row: int) -> None:
        if not (0 <= row < len(self._jobs)):
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self.job_state_lbl.setText("No job selected")
            for b in (self.btn_retry, self.btn_retry_dl, self.btn_resolve_unk, self.btn_regen):
                b.setEnabled(False)
            return

        j = self._jobs[row]
        st = j.get("state", "")
        # Honest progress bar: indeterminate (0, 0) while generating with no real provider %, NEVER fake 73%!
        if j.get("indeterminate_progress"):
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100 if st == "COMPLETED" else (85 if st in ("DOWNLOADING", "VALIDATING_MEDIA") else 0))

        err = j.get("error_detail") or ""
        self.job_state_lbl.setText(f"{j['job_id']} · {st}" + (f" — {err[:120]}" if err else ""))
        self.btn_retry.setEnabled(st in ("FAILED", "CANCELLED", "AUTH_REQUIRED", "MODEL_UNAVAILABLE", "SELECTOR_FAILED", "MANUAL_INTERVENTION"))
        self.btn_retry_dl.setEnabled(st in ("DOWNLOAD_FAILED", "OUTPUT_READY"))
        self.btn_resolve_unk.setEnabled(st == "SUBMISSION_UNKNOWN")
        self.btn_regen.setEnabled(st == "COMPLETED")

    def _discover_models(self) -> None:
        prov = str(self.provider_cb.currentData() or "muse")
        self.page.call(
            lambda: self.api.get(f"/api/automation/models?provider={prov}"),
            lambda res: (
                self._apply_model_selector_state(
                    supported=bool(res.get("model_selector_supported")),
                    models=res.get("models") or [],
                ),
                self.window.toast(f"Đã cập nhật danh sách model cho {prov}."),
            ),
        )

    def _enqueue_prompt(self) -> None:
        prompt = self.prompt_box.toPlainText().strip()
        if not prompt:
            self.window.toast("Hãy nhập prompt trước khi thêm vào hàng đợi V2.", True)
            return
        settings = {
            "aspect_ratio": self.aspect_cb.currentText(),
            "resolution": self.resolution_cb.currentText(),
        }
        if self.kind == "video":
            settings["duration"] = int(self.duration_cb.currentText() or 5)
        body = {
            "prompt": prompt,
            "kind": self.kind,
            "provider": str(self.provider_cb.currentData() or "muse"),
            "model": str(self.model_cb.currentData() or "") if self.model_cb.isEnabled() else "",
            "engine": str(self.engine_cb.currentData() or "auto"),
            "settings": settings,
        }
        self.page.call(
            lambda: self.api.post("/api/automation/enqueue", body),
            lambda res: (
                self.prompt_box.clear(),
                self.refresh_status(),
                self.window.toast(
                    "Đã chống trùng tác vụ sẵn có." if res.get("deduplicated") else f"Đã xếp hàng đợi: {res.get('job_id')}"
                ),
            ),
        )

    def _import_batch_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("auto.import_file"),
            "",
            "Batch Files (*.csv *.xlsx *.jsonl *.txt)",
        )
        if not path:
            return
        body = {
            "file_path": path,
            "kind": self.kind,
            "provider": str(self.provider_cb.currentData() or "muse"),
            "model": str(self.model_cb.currentData() or "") if self.model_cb.isEnabled() else "",
            "engine": str(self.engine_cb.currentData() or "auto"),
        }
        self.page.call(
            lambda: self.api.post("/api/automation/import-file", body),
            lambda res: (
                self.refresh_status(),
                self.window.toast(f"Đã nhập {res.get('created_count', 0)} tác vụ (bỏ trùng {res.get('deduplicated_count', 0)})."),
            ),
        )

    def _start_queue(self) -> None:
        self.page.call(
            lambda: self.api.post("/api/automation/start", {"headless": False}),
            lambda _: (self.refresh_status(), self.window.toast("Đã bật điều phối Hybrid Automation V2.")),
        )

    def _pause_queue(self) -> None:
        self.page.call(
            lambda: self.api.post("/api/automation/pause-queue", {}),
            lambda _: (self.refresh_status(), self.window.toast("Đã tạm dừng nhận tác vụ mới.")),
        )

    def _retry_selected(self) -> None:
        j = self._selected_job()
        if not j:
            return
        self.page.call(
            lambda: self.api.post("/api/automation/retry-job", {"job_id": j["job_id"]}),
            lambda _: (self.refresh_status(), self.window.toast("Đã đưa tác vụ trở lại hàng đợi.")),
        )

    def _retry_download_selected(self) -> None:
        j = self._selected_job()
        if not j:
            return
        self.page.call(
            lambda: self.api.post("/api/automation/retry-download", {"job_id": j["job_id"]}),
            lambda _: (self.refresh_status(), self.window.toast("Đã tải lại file thành công (không gửi lại prompt).")),
        )

    def _resolve_unknown_selected(self) -> None:
        j = self._selected_job()
        if not j:
            return
        choices = [
            "already_submitted — Đã thấy đang tạo trên web (chờ tải, KHÔNG bấm Tạo lại)",
            "not_submitted — Chưa gửi lên web (xếp lại hàng đợi)",
            "cancel — Hủy tác vụ này",
        ]
        picked, ok = QInputDialog.getItem(self, tr("auto.resolve_unknown"), "Chọn trạng thái thực tế trên provider:", choices, 0, False)
        if not ok or not picked:
            return
        decision = picked.split(" — ", 1)[0].strip()
        self.page.call(
            lambda: self.api.post("/api/automation/resolve-unknown", {"job_id": j["job_id"], "decision": decision}),
            lambda _: (self.refresh_status(), self.window.toast(f"Đã cập nhật trạng thái: {decision}")),
        )

    def _regenerate_selected(self) -> None:
        j = self._selected_job()
        if not j:
            return
        self.page.call(
            lambda: self.api.post("/api/automation/regenerate", {"job_id": j["job_id"]}),
            lambda res: (self.refresh_status(), self.window.toast(f"Đã tạo lượt mới {res.get('job_id')} (giữ nguyên file cũ).")),
        )

    def _export_diagnostics(self) -> None:
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            tr("auto.export_diag"),
            "hanamedia_automation_diagnostics.json",
            "JSON (*.json)",
        )
        if not out_path:
            return
        self.page.call(
            lambda: self.api.post("/api/automation/export-diagnostics", {"output_path": str(Path(out_path))}),
            lambda res: self.window.toast(f"Đã xuất báo cáo chẩn đoán an toàn: {Path(res.get('saved_to') or out_path).name}"),
        )

    def _open_extension_installer(self) -> None:
        """1-click auto-register Native Messaging Host & open guided Chrome Extension setup dialog."""
        self.page.call(
            lambda: self.api.post("/api/automation/install-extension", {}),
            self._show_extension_dialog,
        )

    def _show_extension_dialog(self, info: dict) -> None:
        self.refresh_status()
        ext_dir = str(info.get("extension_dir") or "")
        ext_id = str(info.get("extension_id") or "")
        connected = bool(info.get("connected"))

        dlg = QDialog(self)
        dlg.setWindowTitle("Cài đặt Chrome Extension (MV3) & Native Messaging Host")
        dlg.setMinimumWidth(560)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        lay.addWidget(label("Cài đặt HanaMedia Chrome Extension (MV3)", "h2"))
        status_txt = (
            "Trạng thái: ĐÃ KẾT NỐI TRỰC TIẾP VỚI CHROME (ON)"
            if connected
            else "Trạng thái: Đã tự động đăng ký Native Host vào hệ thống — chỉ cần nạp thư mục Extension vào Chrome bên dưới:"
        )
        status_lbl = label(status_txt, "ok" if connected else "muted", wrap=True)
        lay.addWidget(status_lbl)

        steps_card, steps_l = card()
        steps_l.setContentsMargins(12, 10, 12, 10)
        steps_l.setSpacing(6)
        steps_l.addWidget(
            label(
                "1. Bấm «Mở thư mục Extension» bên dưới.\n"
                "2. Mở Google Chrome → dán địa chỉ  chrome://extensions  vào thanh URL.\n"
                "3. Bật công tắc «Chế độ dành cho nhà phát triển» (Developer mode) ở góc phải trên.\n"
                "4. Bấm «Tải tiện ích đã giải nén» (Load unpacked) → chọn đúng thư mục vừa mở.\n"
                "5. Mở tab Muse AI hoặc Google Flow trên Chrome — biểu tượng Extension hiện chữ ON màu xanh!",
                "body",
                wrap=True,
            )
        )
        dir_box = QLineEdit(ext_dir)
        dir_box.setReadOnly(True)
        steps_l.addWidget(dir_box)

        row_actions = QHBoxLayout()
        btn_open_dir = button(
            "1. Mở thư mục Extension",
            primary=True,
            icon="folder",
            slot=lambda: self.page.call(
                lambda: self.api.post("/api/automation/open-extension-folder", {}),
                lambda _: self.window.toast("Đã mở thư mục Extension."),
            ),
        )
        btn_copy_url = button(
            "2. Sao chép chrome://extensions",
            icon="copy",
            slot=lambda: (
                QApplication.clipboard().setText("chrome://extensions"),
                self.window.toast("Đã chép chrome://extensions — hãy dán vào thanh địa chỉ Chrome."),
            ),
        )
        btn_copy_dir = button(
            "Sao chép đường dẫn thư mục",
            icon="copy",
            slot=lambda: (
                QApplication.clipboard().setText(ext_dir),
                self.window.toast("Đã chép đường dẫn thư mục Extension."),
            ),
        )
        row_actions.addWidget(btn_open_dir)
        row_actions.addWidget(btn_copy_url)
        row_actions.addWidget(btn_copy_dir)
        steps_l.addLayout(row_actions)
        lay.addWidget(steps_card)

        id_card, id_l = card()
        id_l.setContentsMargins(12, 10, 12, 10)
        id_l.setSpacing(6)
        id_l.addWidget(
            label(
                "Extension ID đã khóa tự động (chỉ chỉnh sửa nếu bạn nạp từ thư mục tùy chỉnh khác):",
                "muted",
                wrap=True,
            )
        )
        id_row = QHBoxLayout()
        id_input = QLineEdit(ext_id)
        id_input.setPlaceholderText("32 ký tự chữ thường a–p (ví dụ: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa)")

        def _update_custom_id() -> None:
            raw = id_input.text().strip()
            self.page.call(
                lambda: self.api.post("/api/automation/install-extension", {"extension_id": raw}),
                lambda res: (
                    self.refresh_status(),
                    self.window.toast(f"Đã cập nhật Native Host cho ID: {res.get('extension_id')}"),
                ),
            )

        btn_save_id = button("Cập nhật ID", icon="check", slot=_update_custom_id)
        id_row.addWidget(id_input, 1)
        id_row.addWidget(btn_save_id)
        id_l.addLayout(id_row)
        lay.addWidget(id_card)

        foot = QHBoxLayout()
        btn_recheck = button(
            "Kiểm tra kết nối ngay",
            icon="refresh",
            slot=lambda: self.page.call(
                lambda: self.api.post("/api/automation/extension-info", {}),
                lambda res: (
                    self.refresh_status(),
                    status_lbl.setText(
                        "Trạng thái: ĐÃ KẾT NỐI TRỰC TIẾP VỚI CHROME (ON)"
                        if res.get("connected")
                        else "Trạng thái: Đã cài Host — Hãy nạp Extension vào Chrome hoặc bấm icon Extension trên thanh công cụ Chrome."
                    ),
                    self.window.toast(
                        "Chrome Extension đã kết nối thành công!"
                        if res.get("connected")
                        else "Chưa nhận tín hiệu từ Chrome — hãy kiểm tra bước Load unpacked trên Chrome."
                    ),
                ),
            ),
        )
        btn_close = button("Đóng", slot=dlg.accept)
        foot.addWidget(btn_recheck)
        foot.addStretch(1)
        foot.addWidget(btn_close)
        lay.addLayout(foot)

        dlg.exec()

