"""Chọn Skill dùng chung cho các mô-đun sản xuất (sườn, kịch bản, prompt, kiểm duyệt, ảnh, video, lời dẫn, giọng đọc).

- Cùng nguồn dữ liệu với AI Skill Center (POST /api/skills/library), chỉ liệt kê Skill đang dùng (Published) đúng nhóm của mô-đun.
- Lựa chọn nhớ theo từng dự án (ProjectState). Mô-đun không dùng được Skill thì KHÔNG đặt SkillPicker (không có ô giả).
- Chưa cài Skill nào: có nút «Cài Skill…» mở hộp nhập gói; đóng hộp là quay lại đúng chỗ, không mất dữ liệu.
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QHBoxLayout, QVBoxLayout, QWidget

from ..api import run_async
from ..widgets import button, field, label, row

# Mô-đun → nhóm kỹ năng (category trong Skill Registry) mà mô-đun có thể dùng.
MODULE_CATEGORIES = {
    "outline": ("content",), "script": ("content",), "prompt": ("prompt", "rendering", "character"), "review": ("qc",),
    "image": ("character",), "video": ("rendering", "prompt"), "narration": ("narration",), "voice": ("narration",),
}
MODULE_TITLES = {"outline": "Sườn kịch bản", "script": "Viết kịch bản", "prompt": "Viết Prompt", "review": "Kiểm duyệt",
                 "image": "Tạo hình ảnh", "video": "Tạo video", "narration": "Thoại phim", "voice": "AI Voice"}


def skills_for(module, skills):
    cats = MODULE_CATEGORIES.get(module, ())
    return [s for s in skills or [] if s.get("state") == "Published" and (not cats or s.get("category") in cats)]


class SkillPicker(QWidget):
    skill_changed = Signal(str, str)     # (mô-đun, id Skill — "" = mặc định)

    def __init__(self, window, module, state=None, parent=None):
        if module not in MODULE_CATEGORIES:
            raise ValueError(f"Mô-đun «{module}» không dùng Skill.")
        super().__init__(parent)
        self.window, self.api, self.module, self.state = window, window.api, module, state
        self.skills = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.combo = QComboBox()
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(18)
        self.combo.setToolTip("Skill dùng cho bước này (nhớ theo dự án). Quản lý Skill ở AI Skill Center.")
        self.combo.currentIndexChanged.connect(self._changed)
        self.install_btn = button("Cài Skill…", slot=self.install_dialog)
        lay.addWidget(label("Skill", "fieldLabel", wrap=False))
        lay.addWidget(self.combo, 1)
        lay.addWidget(self.install_btn)
        self.reload()

    def reload(self, *_):
        def ok(r):
            self.skills = skills_for(self.module, (r or {}).get("skills"))
            self._fill()

        def fail(e):
            self.skills = []
            self._fill(str(e))
        run_async(lambda: self.api.post("/api/skills/library", {}), ok, fail)

    def _fill(self, error=""):
        keep = self.state.skill(self.module) if self.state is not None and self.state.project() else ""
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("Mặc định của bước" if self.skills else "Chưa cài Skill nào", "")
        for s in self.skills:
            self.combo.addItem(f"{s.get('name')} · v{s.get('version')}", s.get("id"))
        self.combo.setCurrentIndex(max(0, self.combo.findData(keep)))
        self.combo.blockSignals(False)
        self.combo.setEnabled(bool(self.skills))
        self.install_btn.setVisible(not self.skills)
        if error:
            self.combo.setToolTip(error)

    def current_skill(self):
        return self.combo.currentData() or ""

    def current_name(self):
        return self.combo.currentText() if self.current_skill() else ""

    def set_skill(self, skill_id):
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(max(0, self.combo.findData(skill_id or "")))
        self.combo.blockSignals(False)

    def _changed(self, _i):
        sid = self.current_skill()
        if self.state is not None and self.state.project():
            self.state.set_skill(self.module, sid)
        self.skill_changed.emit(self.module, sid)

    def install_dialog(self):
        """Nhập gói Skill (.zip / thư mục) vào hàng chờ kiểm thử của Skill Center. Hủy = không đổi gì."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Cài Skill")
        dlg.setMinimumWidth(520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.addWidget(label("Cài Skill", "h2"))
        lay.addWidget(label("Chọn gói Skill (.zip). Gói vào hàng chờ kiểm thử; duyệt & phát hành ở AI Skill Center. "
                            "Đóng hộp này là quay lại bước đang làm, không mất dữ liệu.", "muted"))
        wf = QComboBox()
        for w in (("wildlife", "Wildlife"), ("kich-ban", "Kịch bản theo sườn"), ("thoai-phim", "Thoại phim")):
            wf.addItem(w[1], w[0])
        lay.addWidget(field("Workflow", wf))

        def pick():
            path, _ = QFileDialog.getOpenFileName(dlg, "Chọn gói Skill", "", "Gói Skill (*.zip);;Tất cả (*)")
            if not path:
                return
            dlg.accept()

            def ok(r):
                self.window.toast("Đã nhập gói Skill vào hàng chờ kiểm thử.")
                self.reload()

            run_async(lambda: self.api.post("/api/skills/import", {"workflow": wf.currentData(), "source": path}),
                      ok, lambda e: self.window.toast(e, True))
        lay.addWidget(row(None, button("Hủy", slot=dlg.reject), button("Chọn gói…", primary=True, slot=pick), stretch_end=False))
        dlg.exec()
