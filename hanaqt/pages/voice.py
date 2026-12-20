"""HanaMedia AI Voice (voiceView của bản web): văn bản → giọng nói (F5-TTS trên máy), nhân bản giọng, dự án nhiều dòng, lịch sử.

Chỉ hiện khi /api/features trả ai_voice. Payload lấy đúng theo web/app.js (loadVoice, renderVoice, vaGenerate, vaVoiceSave, …).
Cài đặt giọng (tốc độ, bước suy luận, …) lưu ở prefs "va-settings" — không chứa khóa hay thông tin đăng nhập.
"""
import os
import re
from urllib.parse import quote

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QPlainTextEdit, QProgressBar, QSlider, QVBoxLayout, QWidget)

from runner.paths import DISPLAY_NAME
from ..api import run_async
from .. import icons
from ..base import Page, scroll_page
from ..settings_store import prefs
from ..widgets import (FitStack, Pill, Segmented, StatCard, Switch, button, confirm, field, hline, label, note, page_header, row,
                       section, stat_row, themed)

try:  # phát âm thanh ngay trong app; máy thiếu QtMultimedia thì mở bằng trình duyệt
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except Exception:  # noqa: BLE001
    QMediaPlayer = None

VA_DEFAULT = {"speed": 1, "nfe": 32, "gap": .28, "format": "mp3", "split": "line", "voice": "", "music_id": "",
              "music_volume": .12, "normalize": True}
VA_STATUS = {"draft": "Sẵn sàng", "waiting": "Chờ", "running": "Đang tạo", "done": "Xong", "error": "Lỗi"}
VA_KIND = {"draft": "muted", "waiting": "warn", "running": "accent", "done": "ok", "error": "danger"}
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".webm")


def fmt_sec(s):
    s = round(s or 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def srt_to_text(t):
    blocks = re.split(r"\n\n+", "\n".join(t.splitlines()))
    out = []
    for b in blocks:
        text = " ".join(ln for ln in b.split("\n") if not re.fullmatch(r"\d+", ln.strip()) and "-->" not in ln).strip()
        if text:
            out.append(text)
    return "\n".join(out)


def read_text_file(path):
    try:
        with open(path, encoding="utf-8-sig", errors="strict") as fh:
            t = fh.read()
    except UnicodeDecodeError as err:
        raise ValueError(f"Tệp '{os.path.basename(path)}' không đúng bảng mã UTF-8 (vui lòng lưu lại dưới dạng UTF-8): {err}") from err
    return srt_to_text(t) if path.lower().endswith(".srt") else t


def slider(lo, hi, step, value):
    """QSlider số nguyên mô phỏng input range thập phân."""
    s = QSlider(Qt.Horizontal)
    n = round((hi - lo) / step)
    s.setRange(0, n)
    s.setValue(round((value - lo) / step))
    s.real = lambda: round(lo + s.value() * step, 4)
    s.set_real = lambda v: s.setValue(round((float(v) - lo) / step))
    return s


class VoicePage(Page):
    key = "voice"
    title = "AI Voice"

    def __init__(self, window):
        super().__init__(window)
        saved = prefs.get_json("va-settings", {}) or {}
        self.va = dict(VA_DEFAULT, **{k: v for k, v in saved.items() if k in VA_DEFAULT})
        self.pane = "tts"
        self.group = None
        self.editing = None
        self.data = None
        self.presets = []
        self.sounds = []
        self._sig = {}
        self._player = None
        self.voice_file = ""

        lay = scroll_page(self)
        self.engine_toggle = button("Cài Engine", icon="settings", slot=self.toggle_engine)
        lay.addWidget(page_header("Audio workspace", f"{DISPLAY_NAME} AI Voice",
                                  "Tạo giọng nói tự nhiên và quản lý dự án lời dẫn ngay trên máy.",
                                  [button("Quản lý giọng", icon="users", slot=lambda: self.show_pane("clone")), self.engine_toggle]))
        self.st_engine = StatCard("zap", "Engine", "—", "F5-TTS · Local")
        self.st_voices = StatCard("mic", "Giọng đã lưu", "0", "Profile cục bộ")
        self.st_files = StatCard("volume", "Tệp âm thanh", "0", "Lịch sử tạo")
        lay.addWidget(stat_row(self.st_engine, self.st_voices, self.st_files))

        body = QHBoxLayout()
        body.setSpacing(14)
        lay.addLayout(body)
        left = QVBoxLayout()
        left.setSpacing(14)
        body.addLayout(left, 1)

        # ---- văn bản đọc ----
        main, ml = section("Văn bản đọc")
        self.tabs = Segmented([("tts", "Tạo giọng nói"), ("project", "Dự án"), ("clone", "Nhân bản giọng")], "tts")
        self.tabs.changed.connect(self._tab)
        ml.addWidget(row(self.tabs))
        self.stack = FitStack()
        self.stack.addWidget(self._build_editor())
        self.stack.addWidget(self._build_project())
        self.stack.addWidget(self._build_clone())
        ml.addWidget(self.stack)
        self.main_section = main
        left.addWidget(main)

        # ---- lịch sử ----
        hist, hl = section("Lịch sử tạo", button("Dọn dự án cũ (> 7 ngày)", icon="trash", slot=self.clean_old,
                                                  tip="Xóa các dự án đã làm xong từ hơn 7 ngày trước"))
        self.history_box = QVBoxLayout()
        self.history_box.setSpacing(8)
        hl.addLayout(self.history_box)
        left.addWidget(hist)

        # ---- AI Engine (ẩn, mở bằng nút Cài Engine) ----
        self.engine_box = self._build_engine()
        self.engine_box.hide()
        left.addWidget(self.engine_box)
        left.addStretch(1)

        # ---- thiết lập giọng ----
        side = self._build_settings()
        side.setFixedWidth(330)
        body.addWidget(side, 0, Qt.AlignTop)
        lay.addStretch(1)

        self.timer = QTimer(self, interval=2500, timeout=self.load)
        self.render_controls()
        self.show_pane("tts")

    # ------------------------------------------------------------------ dựng giao diện
    def _build_editor(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        self.title_edit = QLineEdit()
        self.title_edit.setMaxLength(80)
        self.title_edit.setPlaceholderText("Tên tác vụ (tên tập tin tải xuống)")
        self.split_seg = Segmented([("sentence", "Chia theo câu"), ("line", "Mỗi dòng 1 file")], self.va["split"])
        self.split_seg.changed.connect(lambda k: self.set_va(split=k))
        lay.addWidget(row(self.title_edit, self.split_seg, stretch_end=False))
        self.text_caption = label("Nội dung", "fieldLabel", wrap=False)
        lay.addWidget(self.text_caption)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Nhập văn bản của bạn vào đây. Chèn [ngắt 1s] để tạm dừng. Bấm Nhập TXT / SRT để mở tệp.")
        self.text.setMinimumHeight(170)
        self.text.textChanged.connect(self.count)
        lay.addWidget(self.text)
        self.lang_pill = Pill("Tiếng Việt", "accent")
        self.count_label = label("0 ký tự", "small", wrap=False)
        lay.addWidget(row(self.lang_pill, self.count_label, None, button("Chuẩn hóa tiếng Việt", icon="pen", slot=self.normalize_text),
                          button("Thêm tạm dừng", icon="clock", slot=self.add_pause),
                          button("Nhập TXT / SRT", icon="upload", slot=self.upload_text), stretch_end=False))
        lay.addWidget(note("Mỗi đoạn văn có thể được tạo âm thanh riêng, dễ chỉnh sửa và ghép vào video "
                           "(chọn “Mỗi dòng 1 file”).", "accent", "mic"))
        self.generate_btn = button("Tạo giọng nói", primary=True, icon="zap", slot=self.generate)
        self.generate_btn.setMinimumHeight(38)
        lay.addWidget(self.generate_btn)
        return w

    def _build_project(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        self.project_title = label("Dự án mới", "h3", wrap=False)
        self.export_btn = button("Xuất", primary=True, icon="download", slot=lambda: self.download({"group": self.group}))
        back = button("", icon="chevron-left", slot=self.back, tip="Về Tạo giọng nói")
        back.setObjectName("topIcon")
        lay.addWidget(row(back, self.project_title, None, button("Tải lên", icon="upload", slot=self.project_upload),
                          button("Xóa dự án", danger=True, icon="trash", slot=lambda: self.group and self.delete_group(self.group)),
                          self.export_btn, stretch_end=False))
        self.progress = label("Hoàn thành: 0 / 0", "small")
        self.project_bar = QProgressBar()
        self.project_bar.setTextVisible(False)
        lay.addWidget(self.progress)
        lay.addWidget(self.project_bar)
        self.project_empty = label("Chưa mở dự án nào. Chọn “Mỗi dòng 1 file” rồi bấm Tạo, hoặc mở một dự án trong Lịch sử tạo.", "muted")
        lay.addWidget(self.project_empty)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(8)
        lay.addLayout(self.rows_box)
        self.project_count = label("", "small", wrap=False)
        self.project_go = button("Tạo giọng nói", primary=True, icon="zap", slot=self.project_generate)
        lay.addWidget(row(None, self.project_count, self.project_go, stretch_end=False))
        return w

    def _build_clone(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(label("Tải một đoạn giọng mẫu ngắn — F5-TTS học giọng ngay trên máy, không cần huấn luyện.", "muted"))
        self.voice_name = QLineEdit()
        self.voice_name.setMaxLength(60)
        self.voice_name.setPlaceholderText("Ví dụ: Giọng nam trầm kể chuyện")
        self.voice_file_label = label("WAV, MP3, M4A, FLAC · 5–12 giây", "small")
        self.voice_text = QPlainTextEdit()
        self.voice_text.setFixedHeight(70)
        self.voice_text.setPlaceholderText("Xin chào, hôm nay chúng ta cùng khám phá…")
        lay.addWidget(field("1. Tên giọng", self.voice_name))
        lay.addWidget(field("2. Giọng mẫu", row(button("Chọn file…", icon="upload", slot=self.pick_voice_file), self.voice_file_label)))
        lay.addWidget(field("3. Lời mẫu (khuyên dùng)", self.voice_text))
        lay.addWidget(label("Gõ đúng từng chữ trong đoạn mẫu — tạo nhanh và giống giọng hơn. Để trống thì engine tự nhận dạng (một lần).", "small"))
        self.voice_clean = QCheckBox("Tự chọn đoạn 8–12 giây rõ nhất & lọc ồn khi cần")
        self.voice_clean.setChecked(True)
        self.voice_consent = QCheckBox("Tôi xác nhận đây là giọng của tôi hoặc đã được chủ giọng đồng ý cho nhân bản.")
        lay.addWidget(self.voice_clean)
        lay.addWidget(self.voice_consent)
        self.voice_save_btn = button("Lưu hồ sơ giọng", primary=True, icon="sparkles", slot=self.save_voice)
        lay.addWidget(row(self.voice_save_btn))
        lay.addWidget(note("Mẹo: một người nói, không nhạc nền, không tiếng vọng · 5–12 giây · có lời mẫu chính xác · giọng mẫu đều, rõ.",
                           "accent", "help"))
        self.voices_title = label("Thư viện giọng", "h3")
        lay.addWidget(self.voices_title)
        self.voices_box = QVBoxLayout()
        self.voices_box.setSpacing(8)
        lay.addLayout(self.voices_box)
        return w

    def _build_settings(self):
        frame, lay = section("Thiết lập giọng")
        lay.setSpacing(8)
        # giọng đang chọn
        tile = QFrame()
        tile.setObjectName("refTile")
        tl = QHBoxLayout(tile)
        tl.setContentsMargins(12, 9, 12, 9)
        ic = QLabel()
        ic.setFixedSize(30, 30)
        ic.setObjectName("statIcon")
        ic.setAlignment(Qt.AlignCenter)
        themed(ic, lambda c: ic.setPixmap(icons.pixmap("user", c["accent_fg"], 16)))
        tl.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.voice_now = label("Chưa có giọng", "h3", wrap=False)
        self.voice_now_sub = label("Vào Nhân bản giọng để thêm", "small", wrap=False)
        col.addWidget(self.voice_now)
        col.addWidget(self.voice_now_sub)
        tl.addLayout(col, 1)
        self.voice_now_pill = Pill("", "accent")
        tl.addWidget(self.voice_now_pill)
        lay.addWidget(tile)
        self.voice_pick = QComboBox()
        self.voice_pick.activated.connect(lambda _i: self.set_va(voice=self.voice_pick.currentData() or ""))
        listen = button("", icon="play", slot=lambda: self.va["voice"] and self.play(f"/api/voice/ref/{self.va['voice']}"), tip="Nghe giọng mẫu")
        listen.setFixedWidth(40)
        lay.addWidget(field("Giọng đọc", row(self.voice_pick, listen, stretch_end=False)))
        self.preset = QComboBox()
        self.preset.activated.connect(self.apply_preset)
        delete = button("", icon="trash", slot=self.delete_preset, tip="Xóa mẫu đang chọn")
        delete.setFixedWidth(40)
        lay.addWidget(field("Mẫu cài đặt", row(self.preset, delete, stretch_end=False)))
        self.model_name = label("F5-TTS · trên máy", "small")
        lay.addWidget(label("THAM SỐ ĐỌC", "groupLabel", wrap=False))
        self.sliders = {}
        for key_, text, lo, hi, step in (("speed", "Tốc độ", 0.7, 1.3, 0.05), ("nfe", "Độ chi tiết (NFE)", 16, 64, 8),
                                         ("gap", "Khoảng nghỉ giữa câu", 0, 1.5, 0.02), ("music_volume", "Âm lượng nhạc nền", 0, 0.5, 0.01)):
            s = slider(lo, hi, step, float(self.va[key_]))
            name = label(text, "fieldLabel", wrap=False)
            val = label("", "small", wrap=False)
            s.valueChanged.connect(lambda _v, k=key_, s=s: self.set_va(**{k: int(s.real()) if k == "nfe" else s.real()}))
            self.sliders[key_] = (s, val, text, name)
            lay.addWidget(row(name, None, val, stretch_end=False))
            lay.addWidget(s)
        self.fmt = Segmented([("mp3", "MP3"), ("wav", "WAV")], self.va["format"])
        self.fmt.changed.connect(lambda k: self.set_va(format=k))
        lay.addWidget(field("Định dạng xuất", self.fmt))
        self.music = QComboBox()
        self.music.activated.connect(lambda _i: self.set_va(music_id=self.music.currentData() or ""))
        lay.addWidget(field("Nhạc nền", self.music))
        self.norm = Switch()
        self.norm.clicked.connect(lambda on: self.set_va(normalize=bool(on)))
        self.norm.setToolTip("Chuẩn hoá âm lượng −16 LUFS (mức YouTube / TikTok)")
        lay.addWidget(row(label("Chuẩn hóa âm lượng", wrap=False), None, self.norm, stretch_end=False))
        lay.addWidget(hline())
        lay.addWidget(button("Lưu mẫu cài đặt", icon="check", slot=self.save_preset))
        lay.addWidget(button("Đặt lại giá trị", icon="refresh", slot=self.reset))
        self.engine_note = note("AI Engine…", "muted", "check")
        self.engine_text = self.engine_note.text
        lay.addWidget(self.engine_note)
        lay.addWidget(self.model_name)
        for w in (self.voice_pick, self.preset, self.music):
            w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(8)
        return frame

    def _build_engine(self):
        box, bl = section("AI Engine & checkpoint")
        self.engine_chip = box.title
        self.facts = label("", "muted")
        bl.addWidget(self.facts)
        self.install_btn = button("Cài AI Engine", primary=True, slot=self.install)
        bl.addWidget(row(self.install_btn, button("Nạp lại mô hình", icon="refresh", slot=self.restart),
                         button("Mở thư mục", icon="folder", slot=lambda: self._post("/api/voice/open", {}))))
        self.install_info = label("", "small")
        bl.addWidget(self.install_info)
        bl.addWidget(note("Checkpoint chính thức F5TTS_v1_Base là CC BY-NC 4.0 (thử nghiệm, không thương mại) và đọc tiếng Việt chưa tốt. "
                          "Đọc tiếng Việt tốt cần checkpoint tiếng Việt — kiểm tra giấy phép của nó.", "warn", "alert"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.cfg_model, self.cfg_ckpt, self.cfg_vocab = QLineEdit(), QLineEdit(), QLineEdit()
        self.cfg_model.setPlaceholderText("F5TTS_v1_Base")
        self.cfg_ckpt.setPlaceholderText("để trống = checkpoint chính thức")
        self.cfg_parallel, self.cfg_mode = QComboBox(), QComboBox()
        for v, t in ((0, "Tự động theo bộ nhớ card"), (1, "1 luồng"), (2, "2 luồng"), (3, "3 luồng"), (4, "4 luồng")):
            self.cfg_parallel.addItem(t, v)
        self.cfg_mode.addItem("Development (thử nghiệm)", "development")
        self.cfg_mode.addItem("Commercial (checkpoint đã có quyền thương mại)", "commercial")
        for i, (cap, wdg) in enumerate((("Model", self.cfg_model), ("Checkpoint riêng", self.cfg_ckpt), ("File vocab", self.cfg_vocab),
                                        ("Số luồng đọc (GPU)", self.cfg_parallel), ("Chế độ", self.cfg_mode))):
            grid.addWidget(field(cap, wdg), i // 2, i % 2)
        bl.addLayout(grid)
        bl.addWidget(row(button("Lưu cấu hình", icon="check", slot=self.save_config)))
        bl.addWidget(label("Nhật ký cài đặt / engine", "fieldLabel"))
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setFixedHeight(170)
        bl.addWidget(self.log)
        return box

    def toggle_engine(self):
        self.engine_box.setVisible(not self.engine_box.isVisible())

    def _tab(self, key):
        if key == "project" and not self.group:
            groups = sorted({j.get("group"): float(j.get("created") or 0) for j in (self.data or {}).get("jobs") or [] if j.get("group")}.items(),
                            key=lambda kv: -kv[1])
            if groups:
                self.group = groups[0][0]
        self.show_pane(key)

    # ------------------------------------------------------------------ vòng đời
    def on_show(self):
        super().on_show()
        self.load_presets()
        run_async(lambda: self.api.post("/api/voice/warm", {}),
                  lambda r: r.get("started") and self.toast("Đang nạp sẵn mô hình giọng nói ở nền…"), lambda _e: None)
        self.load()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass

    def open_group(self, group):
        self.group = group
        self.load()
        self.show_pane("project")

    def _post(self, path, body, done=None, ok=None):
        def finished(r):
            if ok:
                self.toast(ok(r) if callable(ok) else ok)
            if done:
                done(r)
        return run_async(lambda: self.api.post(path, body), finished, lambda e: self.toast(e, True))

    def load(self):
        if getattr(self, "_loading", False):
            return
        self._loading = True

        def got(d):
            self._loading = False
            self.data = d
            self.render()

        def fail(e):
            self._loading = False
            self.engine_text.setText(str(e))
        run_async(lambda: self.api.post("/api/voice/status", {}), got, fail)

    # ------------------------------------------------------------------ cài đặt
    def save_va(self):
        prefs.set_json("va-settings", {k: self.va[k] for k in VA_DEFAULT})

    def set_va(self, **changes):
        self.va.update(changes)
        self.save_va()
        self.render_controls()
        if "voice" in changes:
            self.render()

    def settings(self):
        v = self.va
        return {"profile": v["voice"], "speed": v["speed"], "nfe": v["nfe"], "gap": v["gap"], "format": v["format"], "music_id": v["music_id"],
                "music_volume": v["music_volume"], "normalize": v["normalize"]}

    def render_controls(self):
        v = self.va
        for k, (s, lab, _text, _name) in self.sliders.items():
            val = v.get(k)
            if val is None:
                val = VA_DEFAULT[k]
                v[k] = val
            s.blockSignals(True)
            s.set_real(val)
            s.blockSignals(False)
            lab.setText({"speed": f"{float(v['speed']):.2f}×", "nfe": str(int(v["nfe"])), "gap": f"{float(v['gap']):.2f} giây",
                         "music_volume": f"{round(float(v['music_volume']) * 100)}%"}[k])
        for w in self.sliders["music_volume"][::3] + self.sliders["music_volume"][1:2]:
            w.setVisible(bool(v["music_id"]))
        i = self.music.findData(v["music_id"])
        if i >= 0:
            self.music.setCurrentIndex(i)
        self.norm.setChecked(v["normalize"] is not False)
        self.fmt.set_current(v["format"])
        self.split_seg.set_current(v["split"])
        self.generate_btn.setText("  Tạo dự án (mỗi dòng 1 file)" if v["split"] == "line" else "  Tạo giọng nói")
        self.count()

    def set_script_text(self, text, source=""):
        """Nhận lời thoại từ không gian Viết kịch bản (không tự đọc, người dùng bấm tạo giọng)."""
        self.text.setPlainText(str(text or ""))
        if source:
            self.toast(f"Đã nhận lời thoại từ «{source}». Chọn giọng rồi bấm tạo.")

    def count(self):
        t = self.text.toPlainText()
        lines = len([x for x in t.split("\n") if x.strip()])
        paras = len([x for x in re.split(r"\n\s*\n|\n", t) if x.strip()])
        self.text_caption.setText(f"Nội dung · {paras} đoạn" if paras else "Nội dung")
        self.count_label.setText(f"{len(t):,} ký tự".replace(",", ".")
                                 + (f" · {lines} dòng" if self.va["split"] == "line" else f" · ~{max(1, round(len(t) / 900))} phút đọc"))

    def reset(self):
        self.va.update(speed=1, nfe=32, gap=.28, format="mp3", music_id="", music_volume=.12, normalize=True)
        self.preset.setCurrentIndex(0)
        self.save_va()
        self.render_controls()

    def load_presets(self):
        def got(r):
            self.presets, self.sounds = r.get("presets") or [], r.get("sounds") or []
            keep = getattr(self, "_select_preset_id", None) or self.preset.currentData()
            self._select_preset_id = None
            self.preset.clear()
            self.preset.addItem("— Chọn mẫu —", "")
            for p in self.presets:
                self.preset.addItem(p.get("name"), p.get("id"))
            self.preset.setCurrentIndex(max(0, self.preset.findData(keep)))
            self.music.clear()
            self.music.addItem("Không có nhạc nền", "")
            for x in self.sounds:
                self.music.addItem(f"{x.get('name')}" + (f" · {x['tags']}" if x.get("tags") else ""), x.get("id"))
            if self.va["music_id"] and not any(x.get("id") == self.va["music_id"] for x in self.sounds):
                self.va["music_id"] = ""
            self.render_controls()
        run_async(lambda: self.api.post("/api/voice/presets", {}), got, lambda _e: None)

    def apply_preset(self, _i):
        p = next((x for x in self.presets if x.get("id") == self.preset.currentData()), None)
        if not p:
            return
        self.va.update(
            speed=p.get("speed") if p.get("speed") is not None else VA_DEFAULT["speed"],
            nfe=p.get("nfe") if p.get("nfe") is not None else VA_DEFAULT["nfe"],
            gap=p.get("gap") if p.get("gap") is not None else VA_DEFAULT["gap"],
            format=p.get("format") or VA_DEFAULT["format"],
            split=p.get("split") or self.va["split"],
            music_id=p.get("music_id") or "",
            music_volume=p.get("music_volume") if p.get("music_volume") is not None else VA_DEFAULT["music_volume"],
            normalize=p.get("normalize") is not False,
        )
        if p.get("voice") and any(v.get("id") == p["voice"] for v in (self.data or {}).get("profiles") or []):
            self.va["voice"] = p["voice"]
        self.save_va()
        self.render_controls()
        self.render()
        self.toast(f"Đã áp dụng mẫu “{p.get('name')}”.")

    def save_preset(self):
        cur = next((x for x in self.presets if x.get("id") == self.preset.currentData()), None)
        name, ok = QInputDialog.getText(self, "Mẫu cài đặt", "Tên mẫu cài đặt (vd Kể chuyện động vật):", text=(cur or {}).get("name") or "")
        if not ok or not name.strip():
            return
        name = name.strip()
        body = dict(id=cur["id"] if cur and cur.get("name") == name else "", name=name,
                    **{k: self.va[k] for k in ("voice", "speed", "gap", "nfe", "format", "split", "music_id", "music_volume", "normalize")})

        def done(r):
            self.presets = r.get("presets") or []
            saved = next((p for p in self.presets if p.get("name") == name), None)
            self._select_preset_id = saved.get("id") if saved else None
            self.load_presets()
        self._post("/api/voice/save-preset", body, done, "Đã lưu mẫu cài đặt.")

    def delete_preset(self):
        pid = self.preset.currentData()
        if not pid:
            return self.toast("Chọn mẫu cần xóa.", True)
        if confirm(self, "Xóa mẫu cài đặt này?"):
            self._post("/api/voice/delete-preset", {"id": pid}, lambda _r: self.load_presets())

    # ------------------------------------------------------------------ vẽ
    def show_pane(self, pane):
        self.pane = pane
        self.stack.setCurrentIndex({"tts": 0, "project": 1, "clone": 2}[pane])
        self.tabs.set_current(pane)
        self.main_section.title.setText({"tts": "Văn bản đọc", "project": "Dự án giọng", "clone": "Nhân bản giọng nói"}[pane])
        self.render()

    def render(self):
        d = self.data
        if not d:
            return
        stt = d.get("status") or {}
        cfg, ins, worker = stt.get("config") or {}, stt.get("install") or {}, stt.get("worker") or {}
        ready = stt.get("installed") and worker.get("running") and worker.get("ready")
        self.engine_text.setText(f"Đang cài AI Engine: {ins.get('phase')}" if ins.get("running") else "AI Engine chưa cài" if not stt.get("installed")
                                 else f"AI Engine sẵn sàng · {worker.get('device') or ''}" + (f" · {stt['parallel']} luồng" if (stt.get("parallel") or 1) > 1 else "")
                                 if ready else "Đang nạp mô hình…" if worker.get("loading") else "AI Engine đã cài")
        self.st_engine.set("Đang cài" if ins.get("running") else "Chưa cài" if not stt.get("installed") else "Sẵn sàng" if ready
                           else "Đang nạp" if worker.get("loading") else "Đã cài", f"F5-TTS · {worker.get('device') or 'Local'}")
        self.engine_note.setProperty("kind", "ok" if ready else "warn" if not stt.get("installed") else "muted")
        self.engine_note.style().unpolish(self.engine_note)
        self.engine_note.style().polish(self.engine_note)
        if not stt.get("installed") and not getattr(self, "_engine_opened", False):
            self._engine_opened = True
            self.engine_box.show()
        ckpt = str(cfg.get("ckpt") or "")
        self.model_name.setText("F5-TTS · " + (re.split(r"[\\/]", ckpt)[-1] if ckpt else f"{cfg.get('model')} · trên máy"))
        self.engine_chip.setText("AI Engine & checkpoint · " + ("Đang cài…" if ins.get("running") else "Đã cài" if stt.get("installed") else "Chưa cài"))
        facts = [("Python", stt.get("python") or "chưa có 3.10–3.12"), ("Card đồ hoạ", stt.get("gpu") or "không thấy NVIDIA (chạy CPU — chậm)"),
                 ("Checkpoint", re.split(r"[\\/]", ckpt)[-1] if ckpt else f"{cfg.get('model')} (chính thức · CC BY-NC)"),
                 ("Luồng đọc cùng lúc", f"{stt.get('parallel') or 1}" + (f" (card {stt['vram']} GB)" if stt.get("vram") else "") + f" · đang nạp {stt.get('workers') or 0}"),
                 ("Chế độ", "Thương mại" if cfg.get("mode") == "commercial" else "Thử nghiệm")]
        self.facts.setText("\n".join(f"{k}: {v}" for k, v in facts))
        self.install_btn.setText("Cài lại / cập nhật" if stt.get("installed") else "Cài AI Engine")
        self.install_btn.setEnabled(not ins.get("running"))
        self.install_info.setText(f"Đang cài: {ins.get('phase')} (lần đầu tải khoảng 3 GB, 10–30 phút)…" if ins.get("running")
                                  else f"Lỗi cài đặt: {ins['error']}" if ins.get("error") else f"Engine: {worker['error']}" if worker.get("error")
                                  else "Lần tạo đầu tiên engine tự tải checkpoint (~1,3 GB) rồi mới đọc." if stt.get("installed")
                                  else "Cần Python 3.10–3.12 trên máy. Có card NVIDIA thì nhanh hơn rất nhiều.")
        fw = self.focusWidget()
        if not (fw and self.engine_box.isAncestorOf(fw)):
            self.cfg_model.setText(cfg.get("model") or "")
            self.cfg_ckpt.setText(ckpt)
            self.cfg_vocab.setText(cfg.get("vocab") or "")
            self.cfg_mode.setCurrentIndex(max(0, self.cfg_mode.findData(cfg.get("mode"))))
            self.cfg_parallel.setCurrentIndex(max(0, self.cfg_parallel.findData(int(cfg.get("parallel") or 0))))
        log = (stt.get("install_log") or "") + (f"\n\n----- engine -----\n{stt['worker_log']}" if stt.get("worker_log") else "")
        if self.log.toPlainText() != log:
            bar = self.log.verticalScrollBar()
            at_end = bar.value() >= bar.maximum() - 20
            self.log.setPlainText(log)
            if at_end:
                bar.setValue(bar.maximum())
        # giọng
        profiles = d.get("profiles") or []
        self.st_voices.set(str(len(profiles)), "Profile cục bộ")
        if not any(p.get("id") == self.va["voice"] for p in profiles):
            self.va["voice"] = profiles[0].get("id") if profiles else ""
        cur = next((p for p in profiles if p.get("id") == self.va["voice"]), None)
        self.voice_now.setText(cur.get("name") if cur else "Chưa có giọng")
        self.voice_now_sub.setText(f"{cur.get('seconds')}s giọng mẫu" + (" · có lời mẫu" if cur.get("ref_text") else "") if cur
                                   else "Vào Nhân bản giọng để thêm")
        self.voice_now_pill.set("Đã chọn" if cur else "")
        if fw is not self.voice_pick:
            self.voice_pick.clear()
            for p in profiles:
                self.voice_pick.addItem(f"{p.get('name')} · {p.get('seconds')}s", p.get("id"))
            if not profiles:
                self.voice_pick.addItem("— chưa có giọng: vào Nhân bản giọng nói —", "")
            self.voice_pick.setCurrentIndex(max(0, self.voice_pick.findData(self.va["voice"])))
        self.voices_title.setText(f"Thư viện giọng · {len(profiles)} giọng" if profiles else "Thư viện giọng")
        self._paint("voices", self.voices_box, (profiles, self.va["voice"]), lambda: self._voice_items(profiles))
        # dự án
        jobs = d.get("jobs") or []
        self.st_files.set(str(sum(1 for j in jobs if j.get("status") == "done")), "Lịch sử tạo")
        self.project_empty.setVisible(not self.group)
        for w in (self.progress, self.project_bar, self.project_count, self.project_go, self.export_btn):
            w.setVisible(bool(self.group))
        if self.pane == "project" and self.group:
            rows = sorted([j for j in jobs if j.get("group") == self.group], key=lambda j: j.get("index") or 0)
            done = sum(1 for j in rows if j.get("status") == "done")
            self.project_title.setText((rows[0].get("group_title") if rows else None) or "Dự án")
            self.progress.setText(f"Hoàn thành: {done} / {len(rows)}")
            self.project_bar.setValue(round(100 * done / len(rows)) if rows else 0)
            busy_rows = any(j.get("status") in ("waiting", "running") for j in rows)
            self.export_btn.setEnabled(bool(done) and not busy_rows)
            self.project_count.setText(f"{sum(int(j.get('chars') or 0) for j in rows):,} ký tự · {len(rows)}/500 voice".replace(",", "."))
            if not (fw and isinstance(fw, (QLineEdit, QPlainTextEdit)) and fw.hasFocus() and self.stack.widget(1).isAncestorOf(fw)):
                self._paint("rows", self.rows_box, (rows, self.editing), lambda: [self._job_row(j) for j in rows])
        # lịch sử
        groups, singles = {}, []
        for j in jobs:
            if j.get("group"):
                groups.setdefault(j["group"], []).append(j)
            else:
                singles.append(j)
        items = [{"g": g, "list": lst, "created": max(float(x.get("created") or 0) for x in lst)} for g, lst in groups.items()]
        items += [{"j": j, "created": float(j.get("created") or 0)} for j in singles]
        items.sort(key=lambda it: -it["created"])
        self._paint("history", self.history_box, items, lambda: [self._hist_item(it) for it in items]
                    or [label("Chưa có lịch sử.", "muted")])

    def _paint(self, name, box, sig_value, build):
        sig = repr(sig_value)
        if self._sig.get(name) == sig:
            return
        self._sig[name] = sig
        while box.count():
            w = box.takeAt(0).widget()
            if w:
                w.deleteLater()
        widgets = build()
        if isinstance(widgets, QWidget):
            widgets = [widgets]
        for w in widgets:
            box.addWidget(w)
        box.addStretch(1)

    @staticmethod
    def _tile():
        box = QFrame()
        box.setObjectName("sceneRow")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(6)
        return box, lay

    @staticmethod
    def _small(text, slot, icon=None, danger=False, tip=None):
        b = button(text, slot=slot, icon=icon, danger=danger, tip=tip)
        b.setObjectName("small")
        return b

    def _voice_items(self, profiles):
        if not profiles:
            return [label("Chưa có giọng nào. Tải giọng mẫu ở trên để bắt đầu.", "muted")]
        out = []
        for p in profiles:
            box, bl = self._tile()
            using = p.get("id") == self.va["voice"]
            ref = p.get("ref_text") or ""
            tag = ("Lời mẫu tự nhận dạng" if p.get("ref_text_auto") else "Có lời mẫu") if ref else "Chưa có lời mẫu"
            bl.addWidget(row(label(str(p.get("name")), "h3", wrap=False), label(f"{p.get('seconds')}s · {tag}", "small", wrap=False), None,
                             Pill("Đang dùng" if using else "", "accent"), stretch_end=False))
            if ref:
                bl.addWidget(label(f"“{ref[:110]}{'…' if len(ref) > 110 else ''}”", "small"))
            btns = [self._small("Nghe", lambda _=False, i=p.get("id"): self.play(f"/api/voice/ref/{i}"), "play")]
            if not using:
                btns.append(self._small("Dùng giọng này", lambda _=False, i=p.get("id"): (self.set_va(voice=i), self.toast("Đã chọn giọng đọc.")), "check"))
            btns.append(self._small("Xóa", lambda _=False, i=p.get("id"): self.delete_profile(i), "trash", danger=True))
            bl.addWidget(row(*btns))
            out.append(box)
        return out

    def _job_row(self, j):
        box, bl = self._tile()
        jid = j.get("id")
        if self.editing == jid:
            name, text = QLineEdit(j.get("title") or ""), QPlainTextEdit(j.get("full_text") or j.get("text") or "")
            text.setFixedHeight(80)
            bl.addWidget(row(label(f"#{j.get('index')}", "sceneNo", wrap=False), name, stretch_end=False))
            bl.addWidget(text)
            bl.addWidget(row(button("Lưu", primary=True, slot=lambda: self.save_edit(jid, name.text(), text.toPlainText())),
                             button("Hủy", slot=lambda: self.set_editing(None))))
            return box
        st = j.get("status")
        status = VA_STATUS.get(st, st) + (f" {j.get('done')}/{j.get('total')}" if st == "running" else "")
        bl.addWidget(row(label(f"{int(j.get('index') or 0):02d}", "sceneNo", wrap=False), label(str(j.get("title") or ""), "h3", wrap=False), None,
                         Pill(status, VA_KIND.get(st, "muted")), stretch_end=False))
        bl.addWidget(label(str(j.get("text") or ""), "small"))
        if j.get("error"):
            bl.addWidget(label(str(j["error"]), "error"))
        btns = []
        if st == "done":
            btns.append(self._small("Phát", lambda: self.play(f"/api/voice/file/{jid}"), "play"))
            btns.append(self._small("Lưu tệp", lambda: self.download({"id": jid}), "download", tip="Tải về (lưu vào Downloads/HanaMedia Voice)"))
        if st != "running":
            btns.append(self._small("Sửa", lambda: self.set_editing(jid), "pen"))
        if st == "error":
            btns.append(self._small("Thử lại", lambda: self._post("/api/voice/retry", {"id": jid, "again": False}, lambda _r: self.load()), "refresh"))
        if btns:
            bl.addWidget(row(*btns))
        return box

    def _hist_item(self, it):
        box, bl = self._tile()
        if it.get("g"):
            lst, g = it["list"], it["g"]
            done = sum(1 for x in lst if x.get("status") == "done")
            running = any(x.get("status") in ("waiting", "running") for x in lst)
            kind = ("Đang tạo", "accent") if running else ("Xong", "ok") if done == len(lst) else (f"{done}/{len(lst)}", "muted")
            bl.addWidget(row(label(str(lst[0].get("group_title") or "Dự án"), "h3", wrap=False), None, Pill(*kind), stretch_end=False))
            bl.addWidget(label(f"Dự án · {len(lst)}/500 voice · xong {done}/{len(lst)}", "small"))
            if running and lst:
                bar = QProgressBar()
                bar.setTextVisible(False)
                bar.setValue(round(100 * done / len(lst)))
                bl.addWidget(bar)
            delete = self._small("Xóa", lambda: self.delete_group(g), "trash", danger=True, tip="Xóa dự án này")
            delete.setEnabled(not running)
            bl.addWidget(row(self._small("Mở dự án", lambda: self.open_group(g), "chevron-right"), delete))
            return box
        j = it["j"]
        jid, status = j.get("id"), j.get("status")
        pct = round(100 * (j.get("done") or 0) / j["total"]) if j.get("total") else 0
        text = VA_STATUS.get(status, status) + (f" {pct}%" if status in ("running", "waiting") and j.get("total") else "")
        bl.addWidget(row(label(str(j.get("title")), "h3", wrap=False), None, Pill(text, VA_KIND.get(status, "muted")), stretch_end=False))
        bl.addWidget(label(f"{j.get('profile_name') or ''} · {int(j.get('chars') or 0):,} ký tự".replace(",", ".")
                           + (f" · {fmt_sec(j['seconds'])}" if j.get("seconds") else ""), "small"))
        if status in ("running", "waiting"):
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setValue(pct)
            bl.addWidget(bar)
        if j.get("error"):
            bl.addWidget(label(str(j["error"]), "error"))
        elif j.get("note"):
            bl.addWidget(label(str(j["note"]), "small"))
        btns = []
        if status == "done":
            btns.append(self._small("Phát", lambda: self.play(f"/api/voice/file/{jid}"), "play"))
            btns.append(self._small("Lưu tệp", lambda: self.download({"id": jid}), "download"))
        if status in ("error", "done"):
            again = status == "done"
            btns.append(self._small("Tạo bản mới" if again else "Thử lại",
                                    lambda: self._post("/api/voice/retry", {"id": jid, "again": again}, lambda _r: self.load()), "refresh",
                                    tip="Tạo bản mới (seed khác, đọc lại từ đầu) — bấm vài lần rồi chọn bản giống nhất" if again else None))
        if status in ("waiting", "running"):
            btns.append(self._small("Dừng", lambda: self._post("/api/voice/cancel", {"id": jid, "again": False}, lambda _r: self.load()), "pause"))
        btns.append(self._small("Thư mục", lambda: self._post("/api/voice/open", {"id": jid, "again": False}), "folder",
                                tip="Mở thư mục: nghe từng đoạn chunk_0000.wav…"))
        if status != "running":
            btns.append(self._small("Xóa", lambda: confirm(self, "Xóa tác vụ và file âm thanh?") and self._post(
                "/api/voice/delete", {"id": jid, "again": False}, lambda _r: self.load()), "trash", danger=True))
        bl.addWidget(row(*btns))
        return box

    # ------------------------------------------------------------------ thao tác
    def play(self, path):
        url = QUrl(self.api.origin + path)
        if QMediaPlayer is None:
            QDesktopServices.openUrl(url)
            return
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._player.setAudioOutput(self._audio)
            self._player.errorOccurred.connect(lambda *_: QDesktopServices.openUrl(self._player.source()))
        self._player.stop()
        self._player.setSource(url)
        self._player.play()

    def download(self, body):
        if body.get("group") and not self.export_btn.isEnabled():
            return self.toast("Chưa có dòng nào tạo xong.", True)
        self._post("/api/voice/save", body, ok=lambda r: f"Đã lưu: {r.get('path')}")

    def upload_text(self):
        path, _ = QFileDialog.getOpenFileName(self, "Tải tệp văn bản", "", "Văn bản (*.txt *.srt)")
        if not path:
            return
        try:
            content = read_text_file(path)
        except ValueError as err:
            return self.toast(str(err), True)
        self.text.setPlainText(content)
        if not self.title_edit.text():
            self.title_edit.setText(re.sub(r"\.(txt|srt)$", "", os.path.basename(path), flags=re.I))
        if path.lower().endswith(".srt"):
            self.set_va(split="line")
        self.count()

    def normalize_text(self):
        t = self.text.toPlainText()
        if not t.strip():
            return

        def done(r):
            self.text.setPlainText(r.get("text") or "")
        self._post("/api/voice/normalize", {"text": t}, done, "Đã chuẩn hóa: số, ngày tháng, giờ, %, tiền, đơn vị, viết tắt → chữ.")

    def add_pause(self):
        sec, ok = QInputDialog.getText(self, "Tạm dừng", "Tạm dừng bao nhiêu giây?", text="1")
        if ok and sec:
            self.text.insertPlainText(f" [ngắt {sec.replace(',', '.')}s] ")
            self.text.setFocus()

    def generate(self):
        if not self.va["voice"]:
            return self.toast("Chưa có giọng. Vào “Nhân bản giọng nói” để thêm giọng.", True)
        text = self.text.toPlainText()
        if not text.strip():
            return self.toast("Nhập văn bản cần đọc.", True)
        if self.va["split"] == "line":
            def done(r):
                self.group = r.get("group")
                self.load()
                self.show_pane("project")
                self.toast(f"Đã tạo dự án {len(r.get('jobs') or [])} dòng. Sửa nếu cần rồi bấm Tạo giọng nói.")
            self._post("/api/voice/batch", dict(self.settings(), text=text, title=self.title_edit.text() or "Dự án mới"), done)
        else:
            def done(r):
                job = r.get("job") or {}
                self.toast(f"Đã thêm “{job.get('title')}” ({job.get('total')} đoạn) vào hàng đợi. Xem tab Lịch sử.")
                self.load()
            self._post("/api/voice/create", dict(self.settings(), text=text, title=self.title_edit.text(), split="sentence"), done)

    def back(self):
        self.group = None
        self.editing = None
        self.show_pane("tts")

    def project_generate(self):
        if not self.va["voice"]:
            return self.toast("Chưa chọn giọng.", True)
        self._post("/api/voice/start-group", {"group": self.group, "settings": self.settings()}, lambda _r: self.load(),
                   lambda r: f"Đang tạo {r.get('started')} dòng.")

    def project_upload(self):
        path, _ = QFileDialog.getOpenFileName(self, "Tải tệp văn bản", "", "Văn bản (*.txt *.srt)")
        if path:
            try:
                content = read_text_file(path)
            except ValueError as err:
                return self.toast(str(err), True)
            self._post("/api/voice/batch", dict(self.settings(), text=content, group=self.group), lambda _r: self.load(),
                       lambda r: f"Đã thêm {len(r.get('jobs') or [])} dòng.")

    def set_editing(self, jid):
        self.editing = jid
        self._sig.pop("rows", None)
        self.render()

    def save_edit(self, jid, name, text):
        def done(_r):
            self.editing = None
            self._sig.pop("rows", None)
            self.load()
        self._post("/api/voice/edit", {"id": jid, "name": name, "text": text}, done)

    def delete_group(self, group):
        rows = [j for j in (self.data or {}).get("jobs") or [] if j.get("group") == group]
        title = (rows[0].get("group_title") if rows else None) or "Dự án"
        if not confirm(self, f"Xóa dự án “{title}” ({len(rows)} voice) và toàn bộ file âm thanh của nó? Không khôi phục được."):
            return

        def done(_r):
            if self.group == group:
                self.group = None
                self.show_pane("tts")
            self.load()
        self._post("/api/voice/delete-group", {"group": group}, done, lambda r: f"Đã xóa dự án ({r.get('deleted')} voice).")

    def clean_old(self):
        if confirm(self, "Xóa mọi dự án đã làm xong từ hơn 7 ngày trước (kể cả file âm thanh)? Dự án đang chạy hoặc còn dòng chờ được giữ lại."):
            self._post("/api/voice/delete-old", {"days": 7}, lambda _r: self.load(),
                       lambda r: f"Đã dọn {r['projects']} dự án cũ ({r.get('voices')} voice)." if r.get("projects") else "Không có dự án nào cũ hơn 7 ngày.")

    def pick_voice_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Chọn giọng mẫu", "", "Âm thanh (" + " ".join("*" + e for e in AUDIO_EXT) + ")")
        if path:
            self.voice_file = path
            self.voice_file_label.setText(f"{os.path.basename(path)} · {os.path.getsize(path) / 1048576:.1f} MB")

    def save_voice(self):
        path = self.voice_file
        if not path:
            return self.toast("Chọn file giọng mẫu.", True)
        if not self.voice_consent.isChecked():
            return self.toast("Cần tick xác nhận quyền dùng giọng.", True)
        self.voice_save_btn.setEnabled(False)
        headers = {"Content-Type": "application/octet-stream", "X-Voice-File": quote(os.path.basename(path)),
                   "X-Voice-Name": quote(self.voice_name.text()), "X-Voice-Text": quote(self.voice_text.toPlainText()),
                   "X-Voice-Consent": "1", "X-Voice-Clean": "1" if self.voice_clean.isChecked() else "0"}

        def work():
            with open(path, "rb") as fh:
                raw = fh.read()
            return self.api.call("POST", "/api/voice/upload", raw=raw, headers=headers)

        def done(r):
            self.voice_save_btn.setEnabled(True)
            p = r.get("profile") or {}
            self.va["voice"] = p.get("id") or self.va["voice"]
            self.save_va()
            self.toast(f"Đã lưu giọng “{p.get('name')}” ({p.get('seconds')}s) và chọn làm giọng đọc.")
            self.voice_name.clear()
            self.voice_text.clear()
            self.voice_consent.setChecked(False)
            self.voice_file = ""
            self.voice_file_label.setText("WAV, MP3, M4A, FLAC · 5–12 giây")
            self.load()

        def fail(e):
            self.voice_save_btn.setEnabled(True)
            self.toast(e, True)
        run_async(work, done, fail)

    def delete_profile(self, pid):
        if confirm(self, "Xóa hồ sơ giọng này?"):
            self._post("/api/voice/delete-profile", {"id": pid}, lambda _r: self.load())

    def install(self):
        if confirm(self, "Cài AI Engine (PyTorch + F5-TTS) vào thư mục dữ liệu của tool? Lần đầu tải khoảng 3 GB."):
            self._post("/api/voice/install", {}, lambda _r: self.load(), "Đang cài AI Engine. Theo dõi trong Nhật ký cài đặt.")

    def restart(self):
        self._post("/api/voice/restart", {}, lambda _r: self.load(), "Lần tạo tới sẽ nạp lại mô hình.")

    def save_config(self):
        self._post("/api/voice/config", {"model": self.cfg_model.text(), "ckpt": self.cfg_ckpt.text(), "vocab": self.cfg_vocab.text(),
                                         "mode": self.cfg_mode.currentData(), "parallel": int(self.cfg_parallel.currentData() or 0)},
                   lambda _r: self.load(), "Đã lưu cấu hình engine.")

