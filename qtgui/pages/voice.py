"""HanaMedia AI Voice (voiceView của bản web): văn bản → giọng nói (F5-TTS trên máy), nhân bản giọng, dự án nhiều dòng, lịch sử.

Chỉ hiện khi /api/features trả ai_voice. Payload lấy đúng theo web/app.js (loadVoice, renderVoice, vaGenerate, vaVoiceSave, …).
Cài đặt giọng (tốc độ, bước suy luận, …) lưu ở prefs "va-settings" — không chứa khóa hay thông tin đăng nhập.
"""
import os
import re
from urllib.parse import quote

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QInputDialog, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSplitter, QStackedWidget, QTabWidget,
                               QVBoxLayout, QWidget)

from ..api import run_async
from ..base import Page
from ..settings_store import prefs
from ..widgets import button, card, confirm, label, row

try:  # phát âm thanh ngay trong app; máy thiếu QtMultimedia thì mở bằng trình duyệt
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except Exception:  # noqa: BLE001
    QMediaPlayer = None

VA_DEFAULT = {"speed": 1, "nfe": 32, "gap": .28, "format": "mp3", "split": "sentence", "voice": "", "music_id": "",
              "music_volume": .12, "normalize": True}
VA_STATUS = {"draft": "Sẵn sàng", "waiting": "Chờ", "running": "Đang tạo", "done": "Xong", "error": "Lỗi"}
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".webm")


def fmt_sec(s):
    s = round(s or 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def srt_to_text(t):
    blocks = re.split(r"\n\n+", t.replace("\r", ""))
    out = []
    for b in blocks:
        text = " ".join(ln for ln in b.split("\n") if not re.fullmatch(r"\d+", ln.strip()) and "-->" not in ln).strip()
        if text:
            out.append(text)
    return "\n".join(out)


def read_text_file(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        t = fh.read()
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

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Horizontal)
        outer.addWidget(split)

        # ---- cột trái ----
        nav = QFrame()
        nav.setObjectName("sidebar")
        nl = QVBoxLayout(nav)
        nl.addWidget(label("HanaMedia AI Voice", "h2"))
        nl.addWidget(label("F5-TTS chạy trên máy · tài khoản được cấp quyền", "muted"))
        nl.addWidget(label("CÔNG CỤ GIỌNG NÓI", "muted"))
        self.nav_group = QButtonGroup(self)
        self.nav_tts = QPushButton("Chuyển văn bản thành giọng nói")
        self.nav_clone = QPushButton("Nhân bản giọng nói")
        for b, pane in ((self.nav_tts, "tts"), (self.nav_clone, "clone")):
            b.setCheckable(True)
            b.setProperty("tab", True)
            b.clicked.connect(lambda _=False, p=pane: self.show_pane(p))
            self.nav_group.addButton(b)
            nl.addWidget(b)
        self.voice_count = label("Giọng nói: 0", "muted")
        nl.addWidget(self.voice_count)
        nl.addStretch(1)
        self.engine_text = label("AI Engine…", "muted")
        nl.addWidget(self.engine_text)
        split.addWidget(nav)

        # ---- giữa ----
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_editor())
        self.stack.addWidget(self._build_project())
        self.stack.addWidget(self._build_clone())
        split.addWidget(self.stack)

        # ---- cột phải ----
        self.side = QTabWidget()
        self.side.addTab(self._scroll(self._build_settings()), "⚙ Cài đặt")
        self.side.addTab(self._build_history(), "🕘 Lịch sử")
        split.addWidget(self.side)
        split.setSizes([220, 640, 360])

        self.timer = QTimer(self, interval=2500, timeout=self.load)
        self.render_controls()
        self.show_pane("tts")

    # ------------------------------------------------------------------ dựng giao diện
    @staticmethod
    def _scroll(widget):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(widget)
        return area

    def _build_editor(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.title_edit = QLineEdit()
        self.title_edit.setMaxLength(80)
        self.title_edit.setPlaceholderText("🏷 Tên tác vụ (tên tập tin tải xuống)")
        self.split_line = button("Tách bằng dấu xuống dòng", slot=lambda: self.set_va(split="line"))
        self.split_sentence = button("✂ Chia theo câu", slot=lambda: self.set_va(split="sentence"))
        for b in (self.split_line, self.split_sentence):
            b.setCheckable(True)
        lay.addWidget(row(self.title_edit, self.split_line, self.split_sentence, stretch_end=False))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Nhập văn bản của bạn vào đây. Chèn [ngắt 1s] để tạm dừng. Bấm 📂 để mở tệp .txt hoặc .srt.")
        self.text.textChanged.connect(self.count)
        lay.addWidget(self.text, 1)
        self.count_label = label("0 ký tự", "muted", wrap=False)
        self.generate_btn = button("✦ Tạo giọng nói", primary=True, slot=self.generate)
        lay.addWidget(row(button("📂", slot=self.upload_text, tip="Tải tệp .txt / .srt"),
                          button("✎ Chuẩn hóa tiếng Việt", slot=self.normalize_text), button("⏱ Thêm tạm dừng", slot=self.add_pause),
                          None, self.count_label, self.generate_btn, stretch_end=False))
        return w

    def _build_project(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.project_title = label("Dự án mới", "h2", wrap=False)
        self.export_btn = button("⇩ Xuất", primary=True, slot=lambda: self.download({"group": self.group}))
        lay.addWidget(row(button("←", slot=self.back), self.project_title, None, button("⇪ Tải lên", slot=self.project_upload),
                          button("🗑 Xóa dự án", danger=True, slot=lambda: self.group and self.delete_group(self.group)), self.export_btn,
                          stretch_end=False))
        self.progress = label("Hoàn thành: 0 / 0", "muted")
        lay.addWidget(self.progress)
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        lay.addWidget(self._scroll(holder), 1)
        self.project_count = label("", "muted", wrap=False)
        lay.addWidget(row(None, self.project_count, button("✦ Tạo giọng nói", primary=True, slot=self.project_generate), stretch_end=False))
        return w

    def _build_clone(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addWidget(label("🎙 Nhân bản giọng nói", "h1"))
        lay.addWidget(label("Tải một đoạn giọng mẫu ngắn — F5-TTS học giọng ngay trên máy, không cần huấn luyện.", "muted"))
        box, bl = card()
        form = QFormLayout()
        self.voice_name = QLineEdit()
        self.voice_name.setMaxLength(60)
        self.voice_name.setPlaceholderText("Ví dụ: Giọng nam trầm kể chuyện")
        self.voice_file_label = label("WAV, MP3, M4A, FLAC · 5–12 giây", "muted")
        self.voice_text = QPlainTextEdit()
        self.voice_text.setMaximumHeight(80)
        self.voice_text.setPlaceholderText("Xin chào, hôm nay chúng ta cùng khám phá…")
        form.addRow("1. Tên giọng", self.voice_name)
        form.addRow("2. Giọng mẫu", row(button("Chọn file…", slot=self.pick_voice_file), self.voice_file_label, stretch_end=False))
        form.addRow("3. Lời mẫu (khuyên dùng)", self.voice_text)
        bl.addLayout(form)
        bl.addWidget(label("Gõ đúng từng chữ trong đoạn mẫu — tạo nhanh và giống giọng hơn. Để trống thì engine tự nhận dạng (một lần).", "muted"))
        self.voice_clean = QCheckBox("Tự chọn đoạn 8–12 giây rõ nhất & lọc ồn khi cần")
        self.voice_clean.setChecked(True)
        self.voice_consent = QCheckBox("Tôi xác nhận đây là giọng của tôi hoặc đã được chủ giọng đồng ý cho nhân bản.")
        bl.addWidget(self.voice_clean)
        bl.addWidget(self.voice_consent)
        self.voice_save_btn = button("✦ Lưu hồ sơ giọng", primary=True, slot=self.save_voice)
        bl.addWidget(row(self.voice_save_btn))
        bl.addWidget(label("Mẹo: một người nói, không nhạc nền, không tiếng vọng · 5–12 giây · có lời mẫu chính xác · giọng mẫu đều, rõ.", "muted"))
        lay.addWidget(box)
        self.voices_title = label("Thư viện giọng", "h2")
        lay.addWidget(self.voices_title)
        self.voices_box = QVBoxLayout()
        lay.addLayout(self.voices_box)
        lay.addStretch(1)
        return self._scroll(inner)

    def _build_settings(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.preset = QComboBox()
        self.preset.activated.connect(self.apply_preset)
        lay.addWidget(label("Mẫu cài đặt", "muted"))
        lay.addWidget(row(self.preset, button("💾", slot=self.save_preset, tip="Lưu cài đặt hiện tại thành mẫu"),
                          button("🗑", slot=self.delete_preset, tip="Xóa mẫu đang chọn"), stretch_end=False))
        self.model_name = label("⚡ F5-TTS · trên máy", "muted")
        lay.addWidget(self.model_name)
        self.voice_pick = QComboBox()
        self.voice_pick.activated.connect(lambda _i: self.set_va(voice=self.voice_pick.currentData() or ""))
        lay.addWidget(label("Chọn giọng nói", "muted"))
        lay.addWidget(row(self.voice_pick, button("▶", slot=lambda: self.va["voice"] and self.play(f"/api/voice/ref/{self.va['voice']}"),
                                                  tip="Nghe giọng mẫu"), stretch_end=False))
        self.sliders = {}
        for key_, text, lo, hi, step in (("speed", "Tốc độ", 0.7, 1.3, 0.05), ("nfe", "Chất lượng (bước suy luận)", 16, 64, 8),
                                         ("gap", "Khoảng nghỉ giữa câu", 0, 1.5, 0.02), ("music_volume", "Âm lượng nhạc nền", 0, 0.5, 0.01)):
            s = slider(lo, hi, step, float(self.va[key_]))
            lab = label(text, "muted")
            s.valueChanged.connect(lambda _v, k=key_, s=s: self.set_va(**{k: int(s.real()) if k == "nfe" else s.real()}))
            self.sliders[key_] = (s, lab, text)
            lay.addWidget(lab)
            lay.addWidget(s)
        self.fmt_mp3 = button("MP3", slot=lambda: self.set_va(format="mp3"))
        self.fmt_wav = button("WAV", slot=lambda: self.set_va(format="wav"))
        for b in (self.fmt_mp3, self.fmt_wav):
            b.setCheckable(True)
        lay.addWidget(row(label("Định dạng", wrap=False), self.fmt_mp3, self.fmt_wav))
        self.music = QComboBox()
        self.music.activated.connect(lambda _i: self.set_va(music_id=self.music.currentData() or ""))
        lay.addWidget(label("Nhạc nền", "muted"))
        lay.addWidget(self.music)
        self.norm = QCheckBox("Chuẩn hoá âm lượng −16 LUFS (mức YouTube / TikTok)")
        self.norm.clicked.connect(lambda on: self.set_va(normalize=bool(on)))
        lay.addWidget(self.norm)
        lay.addWidget(row(button("↺ Đặt lại giá trị", slot=self.reset)))

        box, bl = card()
        self.engine_chip = label("AI Engine & checkpoint · —", "h2")
        bl.addWidget(self.engine_chip)
        self.facts = label("", "muted")
        bl.addWidget(self.facts)
        self.install_btn = button("Cài AI Engine", primary=True, slot=self.install)
        bl.addWidget(row(self.install_btn, button("Nạp lại mô hình", slot=self.restart),
                         button("Mở thư mục", slot=lambda: self._post("/api/voice/open", {}))))
        self.install_info = label("", "muted")
        bl.addWidget(self.install_info)
        bl.addWidget(label("Checkpoint chính thức F5TTS_v1_Base là CC BY-NC 4.0 (thử nghiệm, không thương mại) và đọc tiếng Việt chưa tốt. "
                           "Đọc tiếng Việt tốt cần checkpoint tiếng Việt — kiểm tra giấy phép của nó.", "muted"))
        form = QFormLayout()
        self.cfg_model, self.cfg_ckpt, self.cfg_vocab = QLineEdit(), QLineEdit(), QLineEdit()
        self.cfg_model.setPlaceholderText("F5TTS_v1_Base")
        self.cfg_ckpt.setPlaceholderText("để trống = checkpoint chính thức")
        self.cfg_parallel, self.cfg_mode = QComboBox(), QComboBox()
        for v, t in ((0, "Tự động theo bộ nhớ card"), (1, "1 luồng"), (2, "2 luồng"), (3, "3 luồng"), (4, "4 luồng")):
            self.cfg_parallel.addItem(t, v)
        self.cfg_mode.addItem("Development (thử nghiệm)", "development")
        self.cfg_mode.addItem("Commercial (checkpoint đã có quyền thương mại)", "commercial")
        form.addRow("Model", self.cfg_model)
        form.addRow("Checkpoint riêng", self.cfg_ckpt)
        form.addRow("File vocab", self.cfg_vocab)
        form.addRow("Số luồng đọc (GPU)", self.cfg_parallel)
        form.addRow("Chế độ", self.cfg_mode)
        bl.addLayout(form)
        bl.addWidget(row(button("Lưu cấu hình", slot=self.save_config)))
        bl.addWidget(label("Nhật ký cài đặt / engine", "muted"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(160)
        bl.addWidget(self.log)
        self.engine_box = box
        lay.addWidget(box)
        lay.addStretch(1)
        return w

    def _build_history(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.history_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.history_box)
        lay.addWidget(self._scroll(holder), 1)
        lay.addWidget(row(button("🧹 Dọn dự án cũ (> 7 ngày)", slot=self.clean_old, tip="Xóa các dự án đã làm xong từ hơn 7 ngày trước")))
        return w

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
        def got(d):
            self.data = d
            self.render()
        run_async(lambda: self.api.post("/api/voice/status", {}), got, lambda e: self.engine_text.setText(str(e)))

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
        for k, (s, lab, text) in self.sliders.items():
            s.blockSignals(True)
            s.set_real(v[k])
            s.blockSignals(False)
            val = {"speed": f"{float(v['speed']):.2f}", "nfe": str(int(v["nfe"])), "gap": f"{float(v['gap']):.2f}s",
                   "music_volume": f"{round(float(v['music_volume']) * 100)}%"}[k]
            lab.setText(f"{text}: {val}")
        vol = self.sliders["music_volume"]
        vol[0].setVisible(bool(v["music_id"]))
        vol[1].setVisible(bool(v["music_id"]))
        i = self.music.findData(v["music_id"])
        if i >= 0:
            self.music.setCurrentIndex(i)
        self.norm.setChecked(v["normalize"] is not False)
        self.fmt_mp3.setChecked(v["format"] == "mp3")
        self.fmt_wav.setChecked(v["format"] == "wav")
        self.split_line.setChecked(v["split"] == "line")
        self.split_sentence.setChecked(v["split"] == "sentence")
        self.generate_btn.setText("☰ Tạo dự án (mỗi dòng 1 file)" if v["split"] == "line" else "✦ Tạo giọng nói")
        self.count()

    def count(self):
        t = self.text.toPlainText()
        lines = len([x for x in t.split("\n") if x.strip()])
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
            keep = self.preset.currentData()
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
        self.va.update(speed=p.get("speed"), nfe=p.get("nfe"), gap=p.get("gap"), format=p.get("format"), split=p.get("split") or self.va["split"],
                       music_id=p.get("music_id") or "", music_volume=p.get("music_volume") if p.get("music_volume") is not None else .12,
                       normalize=p.get("normalize") is not False)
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
            self.load_presets()
            if saved:
                QTimer.singleShot(400, lambda: self.preset.setCurrentIndex(max(0, self.preset.findData(saved.get("id")))))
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
        (self.nav_clone if pane == "clone" else self.nav_tts).setChecked(True)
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
        ckpt = str(cfg.get("ckpt") or "")
        self.model_name.setText("⚡ F5-TTS · " + (re.split(r"[\\/]", ckpt)[-1] if ckpt else f"{cfg.get('model')} · trên máy"))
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
        self.voice_count.setText(f"Giọng nói: {len(profiles)}")
        if not any(p.get("id") == self.va["voice"] for p in profiles):
            self.va["voice"] = profiles[0].get("id") if profiles else ""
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
        if self.pane == "project" and self.group:
            rows = sorted([j for j in jobs if j.get("group") == self.group], key=lambda j: j.get("index") or 0)
            done = sum(1 for j in rows if j.get("status") == "done")
            self.project_title.setText((rows[0].get("group_title") if rows else None) or "Dự án")
            self.progress.setText(f"Hoàn thành: {done} / {len(rows)}")
            self.export_btn.setEnabled(bool(done))
            self.project_count.setText(f"{sum(int(j.get('chars') or 0) for j in rows):,} ký tự · {len(rows)}/500 voice".replace(",", "."))
            if not (fw and isinstance(fw, (QLineEdit, QPlainTextEdit)) and self.stack.widget(1).isAncestorOf(fw)):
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

    def _voice_items(self, profiles):
        if not profiles:
            return [label("🎙 Chưa có giọng nào. Tải giọng mẫu ở trên để bắt đầu.", "muted")]
        out = []
        for p in profiles:
            box, bl = card()
            using = p.get("id") == self.va["voice"]
            ref = p.get("ref_text") or ""
            tag = ("Lời mẫu tự nhận dạng" if p.get("ref_text_auto") else "Có lời mẫu") if ref else "Chưa có lời mẫu"
            bl.addWidget(label(f"{p.get('name')} · {p.get('seconds')}s · {tag}" + (" · Đang dùng" if using else ""), "h2"))
            if ref:
                bl.addWidget(label(f"“{ref[:110]}{'…' if len(ref) > 110 else ''}”", "muted"))
            btns = [button("▶ Nghe", slot=lambda _=False, i=p.get("id"): self.play(f"/api/voice/ref/{i}"))]
            if not using:
                btns.append(button("Dùng giọng này", slot=lambda _=False, i=p.get("id"): (self.set_va(voice=i), self.toast("Đã chọn giọng đọc."))))
            btns.append(button("Xóa", danger=True, slot=lambda _=False, i=p.get("id"): self.delete_profile(i)))
            bl.addWidget(row(*btns))
            out.append(box)
        return out

    def _job_row(self, j):
        box, bl = card()
        jid = j.get("id")
        if self.editing == jid:
            name, text = QLineEdit(j.get("title") or ""), QPlainTextEdit(j.get("text") or "")
            text.setMaximumHeight(80)
            bl.addWidget(row(label(f"#{j.get('index')}", wrap=False), name, stretch_end=False))
            bl.addWidget(text)
            bl.addWidget(row(button("Lưu", primary=True, slot=lambda: self.save_edit(jid, name.text(), text.toPlainText())),
                             button("Hủy", slot=lambda: self.set_editing(None))))
            return box
        status = VA_STATUS.get(j.get("status"), j.get("status")) + (f" {j.get('done')}/{j.get('total')}" if j.get("status") == "running" else "")
        bl.addWidget(label(f"#{j.get('index')} · {j.get('title')} · {status}", "h2" if j.get("status") != "error" else "error"))
        bl.addWidget(label(str(j.get("text") or "")))
        if j.get("error"):
            bl.addWidget(label(str(j["error"]), "error"))
        btns = []
        if j.get("status") == "done":
            btns.append(button("▶ Nghe", slot=lambda: self.play(f"/api/voice/file/{jid}")))
            btns.append(button("⇩", slot=lambda: self.download({"id": jid}), tip="Tải về (lưu vào Downloads/HanaMedia Voice)"))
        if j.get("status") != "running":
            btns.append(button("✎", slot=lambda: self.set_editing(jid), tip="Sửa"))
        if j.get("status") == "error":
            btns.append(button("↻", slot=lambda: self._post("/api/voice/retry", {"id": jid, "again": False}, lambda _r: self.load()), tip="Thử lại"))
        if btns:
            bl.addWidget(row(*btns))
        return box

    def _hist_item(self, it):
        box, bl = card()
        if it.get("g"):
            lst, g = it["list"], it["g"]
            done = sum(1 for x in lst if x.get("status") == "done")
            running = any(x.get("status") in ("waiting", "running") for x in lst)
            bl.addWidget(label(f"☰ {lst[0].get('group_title') or 'Dự án'}", "h2"))
            bl.addWidget(label(f"{len(lst)}/500 voice · xong {done}/{len(lst)}" + (" · đang tạo…" if running else ""), "muted"))
            delete = button("🗑 Xóa", danger=True, slot=lambda: self.delete_group(g), tip="Xóa dự án này")
            delete.setEnabled(not running)
            bl.addWidget(row(button("Mở dự án", slot=lambda: self.open_group(g)), delete))
            return box
        j = it["j"]
        jid, status = j.get("id"), j.get("status")
        bl.addWidget(label(str(j.get("title")), "h2"))
        bl.addWidget(label(f"{j.get('profile_name') or ''} · {int(j.get('chars') or 0):,} ký tự".replace(",", ".")
                           + (f" · {fmt_sec(j['seconds'])}" if j.get("seconds") else ""), "muted"))
        pct = round(100 * (j.get("done") or 0) / j["total"]) if j.get("total") else 0
        bl.addWidget(label(VA_STATUS.get(status, status) + (f" {j.get('done')}/{j.get('total')} ({pct}%)" if status in ("running", "waiting") else ""),
                           "ok" if status == "done" else "error" if status == "error" else None))
        if j.get("error"):
            bl.addWidget(label(str(j["error"]), "error"))
        elif j.get("note"):
            bl.addWidget(label(str(j["note"]), "muted"))
        btns = []
        if status == "done":
            btns.append(button("▶ Nghe", slot=lambda: self.play(f"/api/voice/file/{jid}")))
            btns.append(button("⇩ Tải về", slot=lambda: self.download({"id": jid})))
        if status in ("error", "done"):
            again = status == "done"
            btns.append(button("Tạo bản mới" if again else "Thử lại", slot=lambda: self._post("/api/voice/retry", {"id": jid, "again": again}, lambda _r: self.load()),
                               tip="Tạo bản mới (seed khác, đọc lại từ đầu) — bấm vài lần rồi chọn bản giống nhất" if again else None))
        if status in ("waiting", "running"):
            btns.append(button("Dừng", slot=lambda: self._post("/api/voice/cancel", {"id": jid, "again": False}, lambda _r: self.load())))
        btns.append(button("Thư mục", slot=lambda: self._post("/api/voice/open", {"id": jid, "again": False}),
                           tip="Mở thư mục: nghe từng đoạn chunk_0000.wav…"))
        if status != "running":
            btns.append(button("Xóa", danger=True, slot=lambda: confirm(self, "Xóa tác vụ và file âm thanh?") and self._post(
                "/api/voice/delete", {"id": jid, "again": False}, lambda _r: self.load())))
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
        self.text.setPlainText(read_text_file(path))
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
                self.side.setCurrentIndex(1)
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
            self._post("/api/voice/batch", dict(self.settings(), text=read_text_file(path), group=self.group), lambda _r: self.load(),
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

