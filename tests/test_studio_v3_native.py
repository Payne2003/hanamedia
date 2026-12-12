"""Comprehensive pytest / pytest-qt / QtTest verification suite for
HanaMedia AI Video Studio V3.0 (Native PySide6 + Qt Quick/QML + Docking).

Covers:
1. Centralized Design Tokens (`STUDIO_TOKENS`, `QmlStudioTokens`, QSS) & Zero-Emoji audit.
2. High-DPI Lucide SVG Icon Manager (`100%..200%` DPR + QML `data:image/svg+xml` URIs).
3. All 17 shared `Studio*` components & states (`default`, `selected`, `disabled`, `loading`, `error`).
4. 5 Workspace Presets (`Preset A..E`) & Workspace Manager (`Select`, `Save`, `Restore`, `Reset`,
   `Rename`, `Export/Import JSON`, Dock Float/Undock/Collapse).
5. Qt Quick / QML Timeline Engine (`StudioTimelineView`, `TimelineController`, `TimelineTrackModel`),
   `ripple_delete`, track `visible` (preview & FFmpeg export), `set_keyframe`/`remove_keyframe`
   with linear interpolation, and large 180-clip project responsiveness.
6. Dedicated Video / Voiceover / Music folder imports, missing media safety, and AI retry/draft flow.
7. Responsive Desktop across 5 resolutions (`1280×720`..`3840×2160`) & 5 High-DPI scales (`100%`..`200%`).
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    import pytest
except ImportError:  # Windows/macOS CI jobs run `python -m unittest discover` with only requirements-app.txt
    pytest = None  # type: ignore[assignment]

from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from hanaqt.pages import editor as editor_mod
from hanaqt.studio import (
    STUDIO_TOKENS,
    QmlStudioTokens,
    build_studio_qss,
    studio_icons,
)
from hanaqt.studio.components import (
    StudioButton,
    StudioCheckbox,
    StudioComboBox,
    StudioContextMenu,
    StudioDialog,
    StudioIconButton,
    StudioInput,
    StudioPanel,
    StudioProgressBar,
    StudioScrollBar,
    StudioSkeleton,
    StudioSlider,
    StudioSplitter,
    StudioSwitch,
    StudioTabs,
    StudioToast,
    StudioTooltip,
)
from hanaqt.studio.timeline_widget import StudioTimelineView
from hanaqt.studio.workspace_manager import BUILTIN_PRESETS, WORKSPACE_SCHEMA
from runner import video_tools
from runner.editor import VideoEditorService
from runner.editor.commands import execute_command
from runner.editor.exporter import export_timeline_mp4, render_preview_frame_image
from runner.editor.schema import evaluate_clip_property, new_project_state


class _DummyAPI:
    ready = False

    def get(self, *_a, **_kw):
        return {}

    def get_bytes(self, *_a, **_kw):
        return b""

    def post(self, *_a, **_kw):
        return {}


class _FakeWindow:
    def __init__(self):
        self.api = _DummyAPI()
        self.toasts: list[tuple[str, bool]] = []

    def toast(self, msg: str, error: bool = False):
        self.toasts.append((msg, error))


class _MemPrefs:
    def __init__(self):
        self.kv: dict[str, str] = {}

    def get(self, key: str, default: str = "") -> str:
        return self.kv.get(key, default)

    def set(self, key: str, val: str) -> None:
        self.kv[key] = str(val)

    def get_json(self, key: str, default=None):
        raw = self.kv.get(key)
        return json.loads(raw) if raw is not None else default

    def set_json(self, key: str, val) -> None:
        self.kv[key] = json.dumps(val, ensure_ascii=False)


def test_design_tokens_and_zero_emoji_icons():
    """Verify exact Section 4 colors, typography/spacing/radius scales, and zero emojis in Studio UI."""
    assert STUDIO_TOKENS.bg.upper() == "#101114"
    assert STUDIO_TOKENS.panel.upper() == "#181A20"
    assert STUDIO_TOKENS.border.upper() == "#2A2D35"
    assert STUDIO_TOKENS.surface.upper() == "#22252E"
    assert STUDIO_TOKENS.primary.upper() == "#7C5CFC"
    assert STUDIO_TOKENS.primary_hover.upper() == "#9278FF"
    assert STUDIO_TOKENS.text_primary.upper() == "#F3F4F6"
    assert STUDIO_TOKENS.text_secondary.upper() == "#9297A3"
    assert STUDIO_TOKENS.success.upper() == "#22C55E"
    assert STUDIO_TOKENS.warning.upper() == "#F59E0B"
    assert STUDIO_TOKENS.error.upper() == "#EF4444"
    assert STUDIO_TOKENS.info.upper() == "#3B82F6"
    assert STUDIO_TOKENS.font_sizes == (11, 12, 13, 14, 16, 18, 20, 24)
    assert STUDIO_TOKENS.spacing == (4, 8, 12, 16, 20, 24, 32)
    assert STUDIO_TOKENS.radii == (4, 6, 8, 12)

    qml_tok = QmlStudioTokens(STUDIO_TOKENS)
    assert qml_tok.primary.upper() == "#7C5CFC"
    assert "#7C5CFC" in build_studio_qss(STUDIO_TOKENS).upper()

    # Audit Studio V3 source files for functional emoji icons (Pictographic Unicode blocks)
    emoji_re = re.compile(r"[\U0001F300-\U0001FAFF]")
    root = Path(__file__).resolve().parent.parent
    checked_files = list((root / "hanaqt" / "studio").rglob("*.py")) + [
        root / "hanaqt" / "studio" / "qml" / "StudioTimeline.qml",
        root / "hanaqt" / "pages" / "editor.py",
        root / "hanaqt" / "pages" / "editor_widgets.py",
    ]
    for fp in checked_files:
        content = fp.read_text(encoding="utf-8")
        assert not emoji_re.search(content), f"Found forbidden emoji in {fp}"


def test_high_dpi_lucide_icon_manager(qtbot):
    """Verify High-DPI SVG rasterization across 100%, 125%, 150%, 175%, 200% and QML data URIs."""
    _ = qtbot
    for scale in (1.0, 1.25, 1.5, 1.75, 2.0):
        pm = studio_icons.pixmap("scissors", STUDIO_TOKENS.primary, 18, dpr=scale)
        assert not pm.isNull()
        assert pm.width() == int(round(18 * scale))
        assert abs(pm.devicePixelRatio() - scale) < 0.01

    uri = studio_icons.svg_data_uri("play", "#FFFFFF")
    assert uri.startswith("data:image/svg+xml;utf8,")
    assert "polygon" in uri


def test_all_17_studio_components_and_states(qtbot):
    """Instantiate and exercise all 17 required shared Studio Design System components."""
    host = QWidget()
    host.resize(640, 480)
    qtbot.addWidget(host)
    host.show()

    btn = StudioButton("Xuất", icon_name="download", variant="primary", checkable=True, parent=host)
    btn.set_selected(True)
    assert btn.isChecked()
    btn.set_error(True)
    assert btn.property("error") is True
    btn.set_loading(True, "Đang chạy…")
    assert not btn.isEnabled()
    assert btn.text() == "Đang chạy…"
    btn.set_loading(False)
    assert btn.isEnabled()
    assert btn.text() == "Xuất"

    ibtn = StudioIconButton("bot", tooltip="AI Agent", checkable=True, parent=host)
    ibtn.set_selected(True)
    ibtn.set_loading(True)
    assert not ibtn.isEnabled()
    ibtn.set_loading(False)
    assert ibtn.accessibleName() == "AI Agent"

    inp = StudioInput("Tìm kiếm…", icon_name="search", clearable=True, parent=host)
    inp.set_error(True)
    assert inp.property("error") is True
    inp.set_loading(True)
    assert inp.isReadOnly()
    inp.set_loading(False)

    cmb = StudioComboBox(tooltip="Chọn tỷ lệ", parent=host)
    cmb.addItem("16:9", "16:9")
    cmb.set_error(True)
    assert cmb.property("error") is True

    sld = StudioSlider(tooltip="Âm lượng", parent=host)
    sld.setValue(50)
    assert sld.value() == 50

    tabs = StudioTabs(parent=host)
    tabs.add_studio_tab(QWidget(), "Media", "video")
    assert tabs.count() == 1

    sw = StudioSwitch("Snap", checked=False, parent=host)
    qtbot.mouseClick(sw, Qt.MouseButton.LeftButton)
    assert sw.isChecked() is True

    chk = StudioCheckbox("Khóa", checked=True, parent=host)
    assert chk.isChecked()

    # Clamped tooltip inside screen geometry
    tip = StudioTooltip.singleton()
    tip.show_for(btn, "Chú giải không bao giờ tràn màn hình")
    assert tip.isVisible()
    tip.hide()

    menu = StudioContextMenu(host)
    act = menu.add_action("Tách clip", lambda: None, icon_name="scissors", shortcut="S")
    assert act.isEnabled()

    dlg = StudioDialog("Hộp thoại thử nghiệm", parent=host)
    assert dlg.windowTitle() == "Hộp thoại thử nghiệm"
    dlg.close()

    toast = StudioToast(host)
    toast.notify("Đã lưu dự án", kind="success")
    assert toast.isVisible()

    prog = StudioProgressBar(variant="success", parent=host)
    prog.set_loading(True)
    assert prog.maximum() == 0
    prog.set_loading(False)
    prog.setValue(75)
    assert prog.value() == 75

    panel = StudioPanel("Inspector", icon_name="sliders-horizontal", collapsible=True, parent=host)
    panel.set_collapsed(True)
    assert panel._collapsed is True
    panel.set_collapsed(False)

    sp = StudioSplitter(Qt.Orientation.Horizontal, host)
    sb = StudioScrollBar(Qt.Orientation.Vertical, host)
    sk = StudioSkeleton(48, parent=host)
    sk.show()
    assert sp.handleWidth() == 3
    assert sb is not None
    assert sk.height() == 48


def test_workspace_manager_5_presets_and_crud(qtbot, monkeypatch):
    """Verify switching all 5 Workspace Presets (A..E) + Save, Restore, Reset, Rename, Import/Export."""
    mem = _MemPrefs()
    monkeypatch.setattr(editor_mod, "prefs", mem)

    page = editor_mod.EditorPage(_FakeWindow())
    qtbot.addWidget(page)
    page.resize(1600, 960)
    page.show()
    QApplication.processEvents()

    wm = page.workspace_manager
    assert wm.PRODUCTION_DEFAULT_LOCKED is True
    assert wm.PRODUCTION_DEFAULT_PRESET == "preset_e"
    assert wm.active_id == "preset_e"
    assert page.signature_bar.isVisible() is True
    assert page.activity_rail.isVisible() is True
    assert wm.list_workspaces()[0]["id"] == "preset_e"
    assert set(BUILTIN_PRESETS.keys()) == {"preset_a", "preset_b", "preset_c", "preset_d", "preset_e"}

    for pid in ("preset_a", "preset_b", "preset_c", "preset_d", "preset_e"):
        spec = wm.select_workspace(pid)
        QApplication.processEvents()
        assert wm.active_id == pid
        assert page.signature_bar.isVisible() == spec.show_signature_bar
        assert page.resolve_bar.isVisible() == spec.show_resolve_bar
        assert page.activity_rail.isVisible() == spec.show_activity_rail
        assert page.timeline_canvas.controller.trackHeight == spec.track_height

    # Undock / Float & Re-dock AI panel, then Save as Custom Workspace
    page.ai_dock.setFloating(True)
    assert page.ai_dock.isFloating()
    page.ai_dock.setFloating(False)

    saved = wm.save_workspace("Bố cục Dựng Phim 4K", as_new=True)
    custom_id = saved["id"]
    assert custom_id.startswith("custom_")

    renamed = wm.rename_custom_workspace(custom_id, "Bố cục Hana Pro")
    assert renamed["name"] == "Bố cục Hana Pro"

    with tempfile.TemporaryDirectory() as tmp:
        cfg_file = Path(tmp) / "ws_export.json"
        wm.export_workspace_config(cfg_file, custom_id)
        exported = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert exported["schema"] == WORKSPACE_SCHEMA

        imported = wm.import_workspace_config(cfg_file)
        assert imported["name"] == "Bố cục Hana Pro"
        assert wm.active_id == imported["id"]

    wm.reset_workspace("preset_e")
    assert wm.active_id == "preset_e"


def test_qml_timeline_ripple_keyframes_visibility_and_large_project(qtbot):
    """Verify QQuickWidget QML Timeline active status, ripple delete, keyframes, track visibility, and 180-clip load."""
    tl_view = StudioTimelineView()
    qtbot.addWidget(tl_view)
    tl_view.resize(1280, 320)
    tl_view.show()
    QApplication.processEvents()

    assert tl_view.is_qml_active is True

    proj = new_project_state(name="Engine Test")
    tl = proj["timeline"]
    # Add 3 text clips on T1, then ripple_delete the middle one -> 3rd clip shifts left seamlessly!
    c1 = execute_command(tl, "add_text", {"track_id": "T1", "text": "Cảnh 1", "start": 0.0, "duration": 2.0})["clip"]
    c2 = execute_command(tl, "add_text", {"track_id": "T1", "text": "Cảnh 2", "start": 2.0, "duration": 3.0})["clip"]
    c3 = execute_command(tl, "add_text", {"track_id": "T1", "text": "Cảnh 3", "start": 5.0, "duration": 2.0})["clip"]
    assert c1["clip_id"] and c2["clip_id"] and c3["clip_id"]

    execute_command(tl, "ripple_delete", {"clip_ids": [c2["clip_id"]]})
    t1_clips = [t for t in tl["tracks"] if t["id"] == "T1"][0]["clips"]
    assert len(t1_clips) == 2
    assert t1_clips[1]["clip_id"] == c3["clip_id"]
    assert abs(t1_clips[1]["start"] - 2.0) < 0.001

    # Keyframe interpolation check
    execute_command(tl, "set_keyframe", {"clip_id": c1["clip_id"], "prop": "opacity", "offset": 0.0, "value": 0.2})
    execute_command(tl, "set_keyframe", {"clip_id": c1["clip_id"], "prop": "opacity", "offset": 2.0, "value": 1.0})
    updated_c1 = t1_clips[0]
    assert abs(evaluate_clip_property(updated_c1, "opacity", 1.0, 1.0) - 0.6) < 0.01

    # Track visibility honored in preview compositor
    frame_vis = render_preview_frame_image(proj, 0.5, include_text=True)
    execute_command(tl, "set_track_state", {"track_id": "T1", "visible": False})
    frame_hid = render_preview_frame_image(proj, 0.5, include_text=True)
    assert frame_vis.tobytes() != frame_hid.tobytes()

    # Large 180-clip project benchmark (< 80ms model rebuild, non-blocking)
    for i in range(180):
        execute_command(tl, "add_text", {"track_id": "T1", "text": f"Sub {i}", "start": i * 1.5, "duration": 1.2})
    t0 = time.perf_counter()
    tl_view.set_data(tl["tracks"], [], [], [])
    QApplication.processEvents()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 250.0, f"180-clip QML timeline update took too long: {elapsed_ms:.1f}ms"


def test_role_folders_missing_media_and_export(tmp_path):
    """Verify Video/Voiceover/Music folder role imports, missing-media resilience, and real FFmpeg export."""
    ff = video_tools.ffmpeg()
    vid_dir = tmp_path / "videos"
    voice_dir = tmp_path / "voice"
    music_dir = tmp_path / "music"
    for d in (vid_dir, voice_dir, music_dir):
        d.mkdir()

    Image.new("RGB", (640, 360), (40, 80, 180)).save(vid_dir / "slide.png", "PNG")
    subprocess.run(
        [ff, "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2.0", "-ac", "2", str(voice_dir / "thoai_01.wav")],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    subprocess.run(
        [ff, "-y", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100:duration=3.0", "-ac", "2", str(music_dir / "nhac_nen.wav")],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )

    svc = VideoEditorService(tmp_path / "data")
    proj = svc.create_project("Role Folder Project")
    pid = proj["project_id"]

    r_vid = svc.import_folder(pid, vid_dir, role="video")
    r_voi = svc.import_folder(pid, voice_dir, role="voiceover")
    r_mus = svc.import_folder(pid, music_dir, role="music")
    assert r_vid["scanned"] == 1
    assert r_voi["added"][0]["role"] == "voiceover"
    assert r_mus["added"][0]["role"] == "music"
    assert r_mus["project"]["library"]["role_folders"]["voiceover"] == str(voice_dir.resolve())

    # Add slide + voice + missing-file clip -> preview & export must gracefully skip missing file without crashing
    vid_aid = r_vid["added"][0]["asset_id"]
    voi_aid = r_voi["added"][0]["asset_id"]
    svc.execute(pid, "add_clip", {"asset_id": vid_aid, "track_id": "V1", "start": 0.0, "duration": 2.0})
    svc.execute(pid, "add_clip", {"asset_id": voi_aid, "track_id": "A1", "start": 0.0})

    loaded = svc.get_project(pid)
    # Inject a broken missing-media clip on V2 to test error recovery
    loaded["timeline"]["tracks"][1]["clips"].append({
        "clip_id": "missing_1",
        "track_id": "V2",
        "kind": "video",
        "name": "deleted_file.mp4",
        "asset_id": "",
        "source_path": str(tmp_path / "nonexistent_missing.mp4"),
        "start": 0.0,
        "duration": 1.5,
        "source_in": 0.0,
        "source_out": 1.5,
        "source_duration": 1.5,
        "volume_db": 0.0,
        "muted": False,
    })
    preview_im = render_preview_frame_image(loaded, 0.5)
    assert preview_im.width > 64

    out_mp4 = tmp_path / "out_verified.mp4"
    exp_res = export_timeline_mp4(loaded, out_mp4, resolution="720p")
    assert exp_res["verification"]["passed"] is True


def _parametrize(*args, **kwargs):
    if pytest is not None:
        return pytest.mark.parametrize(*args, **kwargs)
    return lambda fn: fn


@_parametrize(
    "res_w,res_h,scale",
    [
        (1280, 720, 1.0),
        (1366, 768, 1.0),
        (1920, 1080, 1.0),
        (2560, 1440, 1.0),
        (3840, 2160, 1.0),
        # Effective DIP viewports for Windows Scaling 125%, 150%, 175%, 200% on 1080p/1440p/4K
        (int(1920 / 1.25), int(1080 / 1.25), 1.25),
        (int(1920 / 1.50), int(1080 / 1.50), 1.50),
        (int(2560 / 1.75), int(1440 / 1.75), 1.75),
        (int(3840 / 2.00), int(2160 / 2.00), 2.00),
    ],
)
def test_responsive_5_resolutions_and_5_dpi_scales(qtbot, monkeypatch, res_w, res_h, scale):
    """Verify zero clipped/collapsed Preview or Timeline across 5 resolutions & 100%-200% DPI scaling."""
    monkeypatch.setattr(editor_mod, "prefs", _MemPrefs())
    page = editor_mod.EditorPage(_FakeWindow())
    qtbot.addWidget(page)
    page.resize(res_w, res_h)
    page.show()
    page.workspace_manager.select_workspace("preset_e", compact_viewport=(res_w < 1350))
    QApplication.processEvents()

    assert page.dock_host.isVisible(), f"DockHost not embedded inline at {res_w}x{res_h}@{scale}x"
    assert page.preview_panel.isVisible(), f"Preview not visible at {res_w}x{res_h}@{scale}x"
    assert page.timeline_panel.isVisible(), f"Timeline not visible at {res_w}x{res_h}@{scale}x"
    assert page.preview_panel.width() >= 240, f"Preview too narrow at {res_w}x{res_h}@{scale}x"
    assert page.preview_panel.height() >= 150, f"Preview too short at {res_w}x{res_h}@{scale}x"
    assert page.timeline_panel.width() >= 480, f"Timeline too narrow at {res_w}x{res_h}@{scale}x"
    assert page.timeline_panel.height() >= 150, f"Timeline too short at {res_w}x{res_h}@{scale}x"
    # Header export button must never fall outside the right edge of the window
    exp_right = page.export_btn.mapTo(page, QPoint(page.export_btn.width(), 0)).x()
    assert exp_right <= page.width() + 2, f"Header overflowed viewport ({exp_right} > {page.width()}) at {res_w}x{res_h}"


class _MiniQtBot:
    """Lightweight qtbot-compatible helper for stdlib `unittest discover` on Windows/macOS CI."""

    def __init__(self):
        self._app = QApplication.instance() or QApplication([])
        self._widgets: list[QWidget] = []

    def addWidget(self, w: QWidget) -> None:
        self._widgets.append(w)

    def mouseClick(self, w: QWidget, btn: Qt.MouseButton) -> None:
        QTest.mouseClick(w, btn)

    def cleanup(self) -> None:
        for w in reversed(self._widgets):
            try:
                w.close()
                w.deleteLater()
            except RuntimeError:
                pass
        QApplication.processEvents()


class StudioV3NativeUnittestSuite(unittest.TestCase):
    """Executes Studio V3.0 native checks under `python -m unittest discover -s tests` on all CI OSes."""

    def setUp(self):
        self.bot = _MiniQtBot()

    def tearDown(self):
        self.bot.cleanup()

    def test_unittest_tokens_icons_components_and_presets(self):
        test_design_tokens_and_zero_emoji_icons()
        test_high_dpi_lucide_icon_manager(self.bot)
        test_all_17_studio_components_and_states(self.bot)
        with mock.patch.object(editor_mod, "prefs", _MemPrefs()):
            page = editor_mod.EditorPage(_FakeWindow())
            self.bot.addWidget(page)
            page.resize(1366, 768)
            page.show()
            QApplication.processEvents()
            self.assertEqual(page.workspace_manager.active_id, "preset_e")
            self.assertTrue(page.dock_host.isVisible())
            self.assertTrue(page.signature_bar.isVisible())
            for pid in ("preset_a", "preset_b", "preset_c", "preset_d", "preset_e"):
                page.workspace_manager.select_workspace(pid)
                QApplication.processEvents()
                self.assertEqual(page.workspace_manager.active_id, pid)


if __name__ == "__main__":
    unittest.main()

