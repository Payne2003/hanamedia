"""Claim Studio: dán prompt ảnh, bấm một nút, ảnh được tạo hàng loạt trên Google Flow và lưu vào thư mục đã chọn.

Hai chế độ:
- Dán prompt: gửi nguyên văn ô prompt và thư mục lưu; server tự chia prompt và tạo thư mục cho đợt chạy.
- Dự án: mở thư mục có `du_an.json`; ảnh vào thư mục Ảnh của dự án, cảnh đã có ảnh được bỏ qua.
Sửa nội dung ô prompt khi đang ở chế độ dự án sẽ chuyển về chế độ dán prompt.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QHeaderView, QLineEdit, QSpinBox, QTextEdit

from runner.claim_studio import jobs as J
from runner.claim_studio import prompts as P
from runner.claim_studio.project import IMAGE_DIR, ProjectError
from runner.claim_studio.flow_driver import MAX_FLOW_PARALLEL

from ..base import Page, scroll_page
from ..settings_store import prefs
from .flow_accounts import profile_names, save_selection, selected_profiles
from ..widgets import button, field, fill, label, note, page_header, row, section, table

FOLDER_PREF = "hana-claim-studio-folder"
DEFAULT_PARALLEL = 4
PROMPT_PREVIEW = 160  # số ký tự hiện trong bảng; prompt đầy đủ nằm ở tooltip
QUALITY = [("1k", "1K (gốc)"), ("2k", "2K"), ("4k", "4K")]
STATE_TEXT = {
    J.WAITING: "Chờ", J.SENDING: "Đang gửi", J.RUNNING: "Đang tạo", J.DOWNLOADED: "Đã tải",
    J.DONE: "Xong", J.ERROR: "Lỗi", J.UNCERTAIN: "Cần kiểm tra", J.REVIEW: "Cần kiểm tra",
}


def load_project_data(folder: Path) -> dict:
    """Đọc `du_an.json` trong thư mục dự án. Không có thì báo rõ."""
    data_file = folder / "du_an.json"
    if not data_file.is_file():
        raise ProjectError(f"Thư mục này chưa có du_an.json: {folder}")
    return json.loads(data_file.read_text(encoding="utf-8-sig"))


def _wide_row(first, text):
    """Hàng có nhãn chữ chiếm hết phần còn lại, để câu dài không bị bẻ thành cột hẹp."""
    w = row(first, text, stretch_end=False)
    w.layout().setStretch(1, 1)
    return w


class ClaimStudioPage(Page):
    key = "claim_studio"
    title = "Claim Studio"

    def __init__(self, window):
        super().__init__(window)
        self.project_path: Path | None = None        # khác None: chế độ dự án
        self.save_folder = str(prefs.get(FOLDER_PREF, "") or "")
        self.scene_prompts: dict[int, str] = {}      # số thứ tự -> prompt, để hiện trong bảng
        self.batch_folder = ""                       # thư mục thật của đợt dán prompt gần nhất
        self._target: tuple[str, str] | None = None  # ("folder" | "project", đường dẫn) đang theo dõi
        self._draft = False      # bảng đang hiện prompt chưa chạy: không để kết quả đợt cũ ghi đè
        self._show_result = True  # kết quả server trả về có thuộc thứ đang hiện không
        self._starting = False   # đã gửi lệnh chạy, chờ server trả lời
        self._running = False
        self._stopping = False
        self._polling = False
        self._epoch = 0          # tăng khi đổi thứ theo dõi, để bỏ câu trả lời cũ về muộn
        self._last_text = ""
        self._last_rows: list[list[str]] | None = None

        lay = scroll_page(self)
        lay.addWidget(page_header("Claim Studio", "Claim Studio",
                                  "Dán prompt, bấm Tạo ảnh hàng loạt. Ảnh được tạo trên Google Flow và tự lưu vào thư mục bạn chọn."))

        # 1. Prompt
        self.project_btn = button("Lấy từ dự án…", icon="folder", slot=self.choose_project)
        prompt_frame, prompt = section("1. Prompt", self.project_btn)
        self.prompt_box = QTextEdit()
        self.prompt_box.setAcceptRichText(False)
        self.prompt_box.setPlaceholderText("Dán prompt ảnh vào đây…")
        self.prompt_box.setMinimumHeight(240)
        self.prompt_box.textChanged.connect(self._on_text_changed)
        prompt.addWidget(self.prompt_box)
        self.count_label = label("0 prompt", "h3", wrap=False)
        self.mode_label = label("", "muted")
        prompt.addWidget(_wide_row(self.count_label, self.mode_label))
        prompt.addWidget(label("Mỗi dòng là một prompt. Nếu prompt dài nhiều dòng, để một dòng trống giữa các prompt.", "muted"))
        lay.addWidget(prompt_frame)

        # 2. Lưu ảnh và chạy
        run_frame, run = section("2. Lưu ảnh và chạy")
        self.folder_edit = QLineEdit()
        self.folder_edit.setReadOnly(True)
        self.folder_edit.setPlaceholderText("Chưa chọn thư mục lưu ảnh")
        self.folder_edit.setMinimumWidth(360)
        run.addWidget(field("Thư mục lưu ảnh", self.folder_edit))
        self.folder_btn = button("Chọn thư mục…", icon="folder", slot=self.choose_folder)
        self.open_folder_btn = button("Mở thư mục", icon="folder", slot=self.open_folder)
        run.addWidget(row(self.folder_btn, self.open_folder_btn))
        self.quality = QComboBox()
        for value, text in QUALITY:
            self.quality.addItem(text, value)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, MAX_FLOW_PARALLEL)
        self.parallel.setValue(DEFAULT_PARALLEL)
        self.parallel.setToolTip(f"Số ảnh tạo cùng lúc, từ 1 đến {MAX_FLOW_PARALLEL}. Flow báo quá nhiều lượt thì tự giảm.")
        run.addWidget(row(field("Chất lượng", self.quality), field("Số ảnh cùng lúc mỗi tài khoản", self.parallel)))
        self.paced = QCheckBox("Chạy tuần tự · 1 ảnh mỗi lần trên từng hồ sơ Flow")
        self.paced.setChecked(prefs.get_json("claim-paced", True))
        self.paced.toggled.connect(self._pace_changed)
        run.addWidget(self.paced)
        run.addWidget(label("Chế độ tuần tự chờ 15–30 giây giữa hai ảnh và nghỉ 5–10 phút sau mỗi 20–30 ảnh.", "muted"))
        self._parallel_before_pacing = DEFAULT_PARALLEL
        run.addWidget(label("Chọn tài khoản chạy. Flow 1 dùng hồ sơ Google Flow hiện tại. "
                            "Đăng nhập từng hồ sơ mới rồi đóng cửa sổ đăng nhập.", "muted"))
        self.accounts = {}
        self.profile = QComboBox()
        selected = selected_profiles()
        for number in range(1, 11):
            check = QCheckBox(f"Flow {number}")
            check.setChecked(number in selected)
            check.toggled.connect(self._save_profiles)
            self.accounts[number] = check
            self.profile.addItem(f"Flow {number}", number)
        boxes = list(self.accounts.values())
        run.addWidget(row(*boxes[:5]))
        run.addWidget(row(*boxes[5:]))
        self.workers = {}
        self.login_btn = button("Đăng nhập", slot=lambda: self._account_action("login"))
        self.resume_btn = button("Tiếp tục tài khoản", slot=lambda: self._account_action("resume"))
        self.profile.currentIndexChanged.connect(self._account_controls)
        run.addWidget(row(self.profile, self.login_btn, self.resume_btn,
                          button("Quản lý tài khoản", slot=lambda: self.window.show_page("flow_accounts"))))
        self.account_status = label("", "muted")
        run.addWidget(self.account_status)
        self.run_btn = button("Tạo ảnh hàng loạt", primary=True, icon="zap", slot=self.toggle_run)
        self.status_label = label("", "muted")
        run.addWidget(_wide_row(self.run_btn, self.status_label))
        self.error_note = note("", "danger")
        self.error_note.setVisible(False)
        run.addWidget(self.error_note)
        lay.addWidget(run_frame)

        # 3. Tiến độ
        progress_frame, progress = section("3. Tiến độ")
        self.summary_label = label("Chưa có ảnh nào.", "muted")
        progress.addWidget(self.summary_label)
        self.table = table(["Số", "Prompt", "Trạng thái", "Chi tiết"], stretch_col=1)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setMinimumHeight(300)
        progress.addWidget(self.table)
        lay.addWidget(progress_frame)

        self.timer = QTimer(self, interval=1500, timeout=self._poll)
        self._update_mode()

    def on_show(self):
        super().on_show()
        names = profile_names()
        selected = selected_profiles()
        hidden = prefs.get_json("flow-profile-hidden", [])
        previous = self.profile.currentData()
        self.profile.clear()
        for number, box in self.accounts.items():
            box.blockSignals(True)
            box.setChecked(number in selected)
            box.blockSignals(False)
            box.setVisible(number not in hidden)
            box.setToolTip(names.get(number, ""))
            if number not in hidden:
                name = names.get(number, "")
                self.profile.addItem(f"Flow {number}" + (f" · {name}" if name else ""), number)
        self.profile.setCurrentIndex(max(0, self.profile.findData(previous)))
        self._account_controls()
        self._poll()  # đợt chạy có thể đang dở từ trước

    def _save_profiles(self):
        save_selection(i for i, box in self.accounts.items() if box.isChecked())

    # ---- prompt và chế độ ----
    @staticmethod
    def _parse(text: str) -> list[str]:
        from runner.claim_studio.batch import parse_prompts

        return parse_prompts(text)

    def _on_text_changed(self):
        text = self.prompt_box.toPlainText()
        if text == self._last_text:
            return
        self._last_text = text
        self.project_path = None
        self._target = None
        self.batch_folder = ""
        self._draft = True
        self._epoch += 1
        self.scene_prompts = dict(enumerate(self._parse(text), 1))
        self._show_error("")
        self.status_label.setText("")
        self._fill_rows_waiting()
        self._update_mode()

    def _update_mode(self):
        self.count_label.setText(f"{len(self.scene_prompts)} prompt")
        if self.project_path:
            self.mode_label.setText(f"Dự án: {self.project_path.name}. Cảnh đã có ảnh sẽ được bỏ qua. "
                                    "Sửa prompt sẽ chuyển sang chế độ dán prompt.")
            self.folder_edit.setText(str(self.project_path / IMAGE_DIR))
        else:
            self.mode_label.setText("Chế độ dán prompt: ảnh lưu vào thư mục ở mục 2.")
            self.folder_edit.setText(self.save_folder)
        self.folder_edit.setToolTip(self.folder_edit.text())
        self._update_controls()

    def _pace_changed(self, checked):
        if checked:
            self._parallel_before_pacing = self.parallel.value()
        else:
            self.parallel.setValue(self._parallel_before_pacing)
        prefs.set_json("claim-paced", checked)
        self._update_controls()

    def _update_controls(self):
        idle = not (self._running or self._starting)
        for box in self.accounts.values():
            box.setEnabled(idle)
        self._account_controls()
        self.prompt_box.setReadOnly(not idle)
        for widget in (self.project_btn, self.quality, self.paced):
            widget.setEnabled(idle)
        if self.paced.isChecked():
            self.parallel.setValue(1)
        self.parallel.setEnabled(idle and not self.paced.isChecked())
        self.folder_btn.setEnabled(idle and self.project_path is None)
        self.run_btn.setText("  Dừng" if self._running else "  Tạo ảnh hàng loạt")
        self.run_btn.setEnabled(not (self._stopping or self._starting))

    def _account_controls(self):
        waiting = self.workers.get(str(self.profile.currentData()), {}).get("state") == "waiting"
        available = self.profile.currentData() is not None and not self._starting and not self._stopping
        self.login_btn.setEnabled(available and (not self._running or waiting))
        self.resume_btn.setEnabled(available and self._running and waiting)

    def _account_action(self, action):
        account = self.profile.currentData()
        message = ("Đăng nhập Google Flow rồi đóng cửa sổ Chrome vừa mở." if action == "login"
                   else f"Đang mở lại Flow {account}.")
        self.call(lambda: self.api.post(f"/api/claim-studio/{action}", {"account": account}),
                  done=lambda _: self.toast(message), refresh=False)

    # ---- dự án ----
    def choose_project(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục dự án có du_an.json")
        if folder:
            self.open_project(Path(folder))

    def open_project(self, folder: Path):
        try:
            scenes, _total = P.build_scenes(load_project_data(folder))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.toast(f"Không mở được dự án: {error}", error=True)
            return
        self.scene_prompts = {int(s.number): s.image_prompt for s in scenes}
        # đặt trước khi đổi ô prompt để không bị hiểu là người dùng sửa
        self._last_text = "\n\n".join(self.scene_prompts.values())
        self.prompt_box.setPlainText(self._last_text)
        self._last_text = self.prompt_box.toPlainText()
        self.project_path = folder
        self.batch_folder = ""
        self._watch("project", str(folder), show_result=False)
        self._show_error("")
        self.status_label.setText("")
        self._fill_rows_waiting()
        self._update_mode()
        self._poll()

    # ---- thư mục lưu ----
    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu ảnh", self.save_folder)
        if not folder:
            return
        self.save_folder = folder
        self.batch_folder = ""
        prefs.set(FOLDER_PREF, folder)
        self._update_mode()

    def open_folder(self):
        folder = self.batch_folder or self.folder_edit.text()
        if not folder or not Path(folder).is_dir():
            self.toast("Thư mục ảnh chưa có trên máy." if folder else "Chưa chọn thư mục lưu ảnh.", error=True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    # ---- chạy / dừng ----
    def _start_body(self) -> dict | None:
        """Nội dung lệnh chạy; None nếu còn thiếu gì đó (đã báo người dùng)."""
        options = {"quality": self.quality.currentData(), "parallel": self.parallel.value()}
        if self.paced.isChecked():
            options.update(paced=True, parallel=1)
        accounts = [i for i, box in self.accounts.items() if box.isChecked()]
        if not accounts:
            self.toast("Chọn ít nhất một tài khoản Flow.", error=True)
            return None
        save_selection(accounts)
        if accounts != [1]:
            options["accounts"] = accounts
        if self.project_path:
            return {"project": str(self.project_path), "kind": "image", **options}
        self.scene_prompts = dict(enumerate(self._parse(self.prompt_box.toPlainText()), 1))
        if not self.scene_prompts:
            self.toast("Hãy dán ít nhất một prompt.", error=True)
            return None
        if not self.save_folder:
            self.toast("Hãy chọn thư mục lưu ảnh trước.", error=True)
            return None
        if not Path(self.save_folder).is_dir():
            self.toast(f"Không tìm thấy thư mục lưu ảnh: {self.save_folder}. Hãy chọn lại.", error=True)
            return None
        return {"prompts": self.prompt_box.toPlainText(), "folder": self.save_folder, **options}

    def toggle_run(self):
        if self._running:
            self._stopping = True
            self._update_controls()
            self.status_label.setText("Đang dừng, chờ các ảnh đang tạo dở về nốt…")
            self.call(lambda: self.api.post("/api/claim-studio/stop", {}), refresh=False, on_error=self._stop_failed)
            return
        body = self._start_body()
        if body is None:
            return
        self._show_error("")
        self.status_label.setText("Đang khởi động…")
        self._starting = True  # khoá để không gửi hai lần và không đổi prompt giữa chừng
        self._epoch += 1
        self._update_controls()
        self.call(lambda: self.api.post("/api/claim-studio/start", body), done=self._started, refresh=False,
                  on_error=self._start_failed)

    def _stop_failed(self, error):
        self._stopping = False
        self._update_controls()
        self.status_label.setText("Chưa dừng được.")
        self.toast(error, error=True)

    def _start_failed(self, error):
        self._starting = False
        self._update_controls()
        self.status_label.setText("Chưa chạy được.")
        self._show_error(str(error))
        self.toast(error, error=True)

    def _started(self, result):
        self._starting = False
        if self.project_path:
            self._watch("project", str(self.project_path))
        else:
            self.batch_folder = str((result or {}).get("folder") or "")
            self._watch("folder", self.batch_folder)
        self._fill_rows_waiting()
        self._set_running()
        self._poll()

    def _set_running(self):
        self._running = True
        self._stopping = False
        self._draft = False
        self._show_result = True
        self.status_label.setText(f"Đang tạo ảnh, lưu vào {self.batch_folder}" if self.batch_folder else "Đang tạo ảnh…")
        self._update_controls()
        self.timer.start()

    # ---- tiến độ ----
    def _watch(self, kind: str, path: str, show_result: bool = True):
        self._target = (kind, path) if path else None
        self._show_result = show_result
        self._draft = False
        self._epoch += 1

    def _state_path(self) -> str:
        # chưa biết đợt nào thì hỏi server đợt đang chạy
        return "/api/claim-studio/state" + (f"?{self._target[0]}={quote(self._target[1], safe='')}" if self._target else "")

    def _poll(self):
        if self._polling or self._starting:
            return
        self._polling = True
        path, epoch = self._state_path(), self._epoch

        def finish(apply, value):
            self._polling = False
            if epoch == self._epoch:
                apply(value)
            else:
                self._poll()  # câu trả lời thuộc đợt trước: hỏi lại đúng đợt hiện tại

        self.call(lambda: self.api.get(path), done=lambda state: finish(self._render, state), quiet=True, refresh=False,
                  on_error=lambda error: finish(self._poll_failed, error))

    def _poll_failed(self, error):
        if self._running:
            self.status_label.setText(f"Chưa đọc được tiến độ, đang thử lại: {error}")

    def _fill_rows_waiting(self):
        self._show_rows([{"scene": n, "state": J.WAITING} for n in sorted(self.scene_prompts)])

    def _show_rows(self, rows):
        values = []
        for r in rows:
            prompt = self.scene_prompts.get(int(r["scene"])) or str(r.get("prompt") or "")
            prefix = f"Flow {r['account']} · " if r.get("account") else ""
            values.append([str(r["scene"]), prompt, STATE_TEXT.get(r["state"], r["state"]), prefix + str(r.get("detail") or "")])
        if values != self._last_rows:  # không vẽ lại khi chưa có gì đổi
            self._last_rows = values
            fill(self.table, [[n, p if len(p) <= PROMPT_PREVIEW else p[:PROMPT_PREVIEW] + "…", s, d] for n, p, s, d in values])
            for index, (_n, prompt, _s, _d) in enumerate(values):
                self.table.item(index, 1).setToolTip(prompt)
        states = [r["state"] for r in rows]
        text = f"Xong {states.count(J.DONE)}/{len(states)} · lỗi {states.count(J.ERROR)}"
        check = states.count(J.UNCERTAIN) + states.count(J.REVIEW)
        if check:
            text += f" · cần kiểm tra {check}"
        self.summary_label.setText(text if states else "Chưa có ảnh nào.")

    def _show_error(self, message: str):
        self.error_note.text.setText(html.escape(message).replace("\n", "<br>"))
        self.error_note.setVisible(bool(message))

    @staticmethod
    def _project_prompts(folder) -> dict[int, str]:
        """Prompt của dự án đang chạy dở (đợt dán prompt thì server đã gửi kèm prompt trong từng dòng)."""
        try:
            scenes, _total = P.build_scenes(load_project_data(Path(folder))) if folder else ([], 0)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}  # chỉ thiếu chữ trong bảng, tiến độ vẫn hiện
        return {int(s.number): s.image_prompt for s in scenes}

    def _render(self, state):
        self.workers = state.get("workers") or {}
        labels = {"running": "Đang chạy", "waiting": "Chờ phục hồi", "finished": "Đã kết thúc", "stopped": "Đã dừng",
                  "full": "Đầy lượt tạo, đã chuyển cảnh chờ"}
        lines = []
        for number, worker in self.workers.items():
            message = labels.get(worker["state"], "")
            if worker["state"] in ("break", "delay"):
                minutes, seconds = divmod(worker["seconds"], 60)
                phase = "Nghỉ giữa đợt" if worker["state"] == "break" else "Chờ ảnh tiếp theo"
                message = f"{phase} · {minutes:02d}:{seconds:02d}"
            if worker.get("reason"):
                message += " · " + worker["reason"]
            lines.append(f"Flow {number} — {message}")
        self.account_status.setText("\n".join(lines))
        self._account_controls()
        running = bool(state.get("running"))
        finished = self._running and not running
        if running and not self._running:  # mở trang khi server đang chạy dở
            if self._target is None:
                self.batch_folder = str(state.get("folder") or "")
                self.scene_prompts = self._project_prompts(state.get("project"))  # không phải nội dung ô prompt
            self._set_running()
        elif running and not self._stopping:
            self._set_running()  # xoá thông báo mất kết nối tạm thời, nếu có
        elif not running and not finished and self._draft:
            return
        rows = state.get("rows") or []
        if rows:
            self._show_rows(rows)
        report = state.get("report") or {}
        if finished:
            self._running = self._stopping = False
            self.timer.stop()
            self._update_controls()
        if not self._show_result:
            return
        reason = str(state.get("error") or report.get("blocked") or "")
        self._show_error(reason)
        if finished:
            if reason:
                text = "Đã dừng vì có lỗi."
            elif report.get("stopped"):
                text = "Đã dừng."
            else:
                text = "Đã chạy xong."
            if self.batch_folder:
                text += f" Ảnh lưu tại {self.batch_folder}"
                if any(r["state"] != J.DONE for r in rows):
                    text += ". Bấm Tạo ảnh hàng loạt lần nữa để tạo tiếp ảnh còn thiếu."
            self.status_label.setText(text)
