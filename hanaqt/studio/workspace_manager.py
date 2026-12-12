"""HanaMedia AI Video Studio V3.0 — Docking Host & 5-Preset Workspace Manager.

Implements:
- `StudioDockWidget`: Custom-chromed `QDockWidget` with Lucide SVG icon, collapse, float/undock,
  and close controls + active focus border.
- `StudioDockHost`: Embedded `QMainWindow` supporting nested docks, tabbed docks, floating windows,
  animated dock transitions, and responsive small-viewport compaction (`1280×720` / High-DPI).
- `WorkspaceManager`: Manages the 5 built-in presets (`preset_a`..`preset_e`) + custom user workspaces
  with Select, Save, Restore, Reset, Rename, and JSON Import/Export (`hanamedia.workspace.v3`).
"""
from __future__ import annotations

import base64
import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QByteArray, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDockWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QSizePolicy,
    QTabWidget,
    QWidget,
)

from .components import StudioIconButton
from .icon_manager import studio_icons
from .tokens import STUDIO_TOKENS

WORKSPACE_SCHEMA = "hanamedia.workspace.v3"
PREFS_WORKSPACES_KEY = "studio_v3_workspaces"
PREFS_ACTIVE_WS_KEY = "studio_v3_active_workspace"


@dataclass(frozen=True)
class PresetSpec:
    preset_id: str
    code: str
    name: str
    inspiration: str
    description: str
    track_height: int
    safe_area: bool
    show_signature_bar: bool
    show_resolve_bar: bool
    show_activity_rail: bool
    timeline_toolbar_dense: bool


BUILTIN_PRESETS: dict[str, PresetSpec] = {
    "preset_a": PresetSpec(
        preset_id="preset_a",
        code="A",
        name="Preset A — Modern Creator",
        inspiration="CapCut Professional",
        description="Thư viện trực quan rộng bên trái, Preview lớn trung tâm, Inspector gọn bên phải, Timeline thoáng dễ thao tác.",
        track_height=52,
        safe_area=False,
        show_signature_bar=False,
        show_resolve_bar=False,
        show_activity_rail=True,
        timeline_toolbar_dense=False,
    ),
    "preset_b": PresetSpec(
        preset_id="preset_b",
        code="B",
        name="Preset B — Professional Editor",
        inspiration="Adobe Premiere Pro",
        description="Project Bin đa tab góc trên trái, Preview chuẩn frame trung tâm, Inspector + Notes xếp tầng bên phải, Timeline mật độ cao.",
        track_height=38,
        safe_area=False,
        show_signature_bar=False,
        show_resolve_bar=False,
        show_activity_rail=False,
        timeline_toolbar_dense=True,
    ),
    "preset_c": PresetSpec(
        preset_id="preset_c",
        code="C",
        name="Preset C — Cinematic Studio",
        inspiration="DaVinci Resolve Studio",
        description="Ưu tiên màn hình Cinema Preview tối đa với khung Safe Area, Inspector hậu kỳ màu/âm thanh và thanh chế độ dựng phía dưới.",
        track_height=44,
        safe_area=True,
        show_signature_bar=False,
        show_resolve_bar=True,
        show_activity_rail=False,
        timeline_toolbar_dense=True,
    ),
    "preset_d": PresetSpec(
        preset_id="preset_d",
        code="D",
        name="Preset D — AI Agent Studio",
        inspiration="Conversational AI Editor",
        description="AI Agent Panel toàn chiều cao bên trái (Chat, Kế hoạch, Tác vụ, Duyệt nháp), Preview trung tâm, Inspector phải, Timeline đồng bộ.",
        track_height=46,
        safe_area=False,
        show_signature_bar=False,
        show_resolve_bar=False,
        show_activity_rail=True,
        timeline_toolbar_dense=False,
    ),
    "preset_e": PresetSpec(
        preset_id="preset_e",
        code="E",
        name="Preset E — HanaMedia Signature",
        inspiration="CapCut + Premiere + Cursor AI",
        description="Bản sắc HanaMedia: Media trực quan bên trái, Cinema Preview trung tâm, Cursor-style AI Copilot bên phải và QML Timeline chuyên sâu.",
        track_height=40,
        safe_area=True,
        show_signature_bar=True,
        show_resolve_bar=False,
        show_activity_rail=True,
        timeline_toolbar_dense=False,
    ),
}


class StudioDockWidget(QDockWidget):
    """Dockable Studio panel with custom sleek title bar (Collapse, Float/Undock, Close)."""

    visibilityToggled = Signal(str, bool)

    def __init__(
        self,
        dock_key: str,
        title: str,
        content: QWidget,
        *,
        icon_name: str = "layers",
        closable: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(title.replace("&", "&&"), parent)
        self.dock_key = dock_key
        self._content = content
        self._collapsed = False
        self._saved_max_h = 16777215
        self.setObjectName(f"studioDock_{dock_key}")

        feats = QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        if closable:
            feats |= QDockWidget.DockWidgetFeature.DockWidgetClosable
        self.setFeatures(feats)
        self.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)

        # Custom 28px Studio dock header
        tb = QFrame(self)
        tb.setObjectName("studioDockTitleBar")
        tb.setFixedHeight(28)
        hl = QHBoxLayout(tb)
        hl.setContentsMargins(8, 0, 6, 0)
        hl.setSpacing(6)

        ic = QLabel()
        ic.setPixmap(studio_icons.pixmap(icon_name, STUDIO_TOKENS.primary, 13))
        hl.addWidget(ic)

        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet(
            f"color: {STUDIO_TOKENS.text_primary}; font-size: {STUDIO_TOKENS.fs_sm}px; font-weight: 600;"
        )
        hl.addWidget(self.title_lbl)
        hl.addStretch(1)

        self.collapse_btn = StudioIconButton(
            "chevron-up",
            tooltip=f"Thu gọn / Mở rộng {title}",
            size=20,
            icon_size=12,
            slot=self.toggle_collapsed,
        )
        hl.addWidget(self.collapse_btn)

        self.float_btn = StudioIconButton(
            "external-link",
            tooltip=f"Tách nổi / Ghắn lại bảng {title}",
            size=20,
            icon_size=11,
            slot=lambda: self.setFloating(not self.isFloating()),
        )
        hl.addWidget(self.float_btn)

        if closable:
            self.close_btn = StudioIconButton(
                "x",
                tooltip=f"Ẩn bảng {title}",
                size=20,
                icon_size=12,
                slot=self.close,
            )
            hl.addWidget(self.close_btn)

        self.setTitleBarWidget(tb)
        self.setWidget(content)
        self.visibilityChanged.connect(lambda vis: self.visibilityToggled.emit(self.dock_key, bool(vis)))
        self.topLevelChanged.connect(self._on_floating_changed)

    def setVisible(self, visible: bool) -> None:
        super().setVisible(visible)
        if not self._collapsed and self._content is not None:
            self._content.setVisible(bool(visible))

    def _on_floating_changed(self, floating: bool) -> None:
        tb = self.titleBarWidget()
        if tb is not None:
            tb.setProperty("activeDock", bool(floating))
            tb.style().unpolish(tb)
            tb.style().polish(tb)

    def toggle_collapsed(self) -> None:
        self._collapsed = not self._collapsed
        if self._collapsed:
            self._saved_max_h = self.maximumHeight()
            self._content.hide()
            self.setMaximumHeight(30)
            self.collapse_btn.set_icon_name("chevron-down")
        else:
            self.setMaximumHeight(self._saved_max_h if self._saved_max_h > 40 else 16777215)
            self._content.show()
            self.collapse_btn.set_icon_name("chevron-up")

    def ensure_expanded(self) -> None:
        if self._collapsed:
            self.toggle_collapsed()


class StudioDockHost(QMainWindow):
    """Embedded `QMainWindow` providing native multi-panel docking inside `EditorPage`."""

    def __init__(self, preview_widget: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        # Qt's QMainWindow constructor treats flags==0 (Qt.Widget) as default top-level Qt.Window;
        # explicitly clearing window flags after super().__init__ embeds it inline as a child widget.
        self.setWindowFlags(Qt.WindowType.Widget)
        self.setObjectName("studioDockHost")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setDockOptions(
            QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.GroupedDragging
        )
        self.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        preview_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCentralWidget(preview_widget)
        self.docks: dict[str, StudioDockWidget] = {}

    def register_dock(
        self,
        key: str,
        title: str,
        widget: QWidget,
        *,
        icon_name: str,
        closable: bool = True,
    ) -> StudioDockWidget:
        dock = StudioDockWidget(key, title, widget, icon_name=icon_name, closable=closable, parent=self)
        self.docks[key] = dock
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        return dock


class WorkspaceManager:
    """Manages 5 Built-in Workspace Presets + Custom Saved Workspaces (`Select/Save/Restore/Reset/Rename/Import/Export`)."""

    # Locked to Preset E — HanaMedia Signature per explicit user selection
    PRODUCTION_DEFAULT_LOCKED: bool = True
    PRODUCTION_DEFAULT_PRESET: str = "preset_e"
    DEV_INITIAL_PRESET: str = "preset_e"

    def __init__(
        self,
        dock_host: StudioDockHost,
        *,
        prefs_store: Any,
        on_preset_applied: Callable[[PresetSpec, dict[str, Any]], None] | None = None,
    ):
        self.host = dock_host
        self.prefs = prefs_store
        self.on_preset_applied = on_preset_applied
        self.active_id: str = self.PRODUCTION_DEFAULT_PRESET
        self._custom_workspaces: dict[str, dict[str, Any]] = {}
        self._load_saved_workspaces()

    def _load_saved_workspaces(self) -> None:
        raw = self.prefs.get_json(PREFS_WORKSPACES_KEY, {}) if hasattr(self.prefs, "get_json") else {}
        if isinstance(raw, dict):
            self._custom_workspaces = {
                str(k): dict(v)
                for k, v in raw.items()
                if isinstance(v, dict) and str(k).startswith("custom_")
            }
        saved_active = ""
        if hasattr(self.prefs, "get"):
            saved_active = str(self.prefs.get(PREFS_ACTIVE_WS_KEY, "") or "")
        elif hasattr(self.prefs, "get_json"):
            saved_active = str(self.prefs.get_json(PREFS_ACTIVE_WS_KEY, "") or "")
        if saved_active in BUILTIN_PRESETS or saved_active in self._custom_workspaces:
            self.active_id = saved_active

    def _persist(self) -> None:
        if hasattr(self.prefs, "set_json"):
            self.prefs.set_json(PREFS_WORKSPACES_KEY, self._custom_workspaces)
        if hasattr(self.prefs, "set"):
            self.prefs.set(PREFS_ACTIVE_WS_KEY, self.active_id)
        elif hasattr(self.prefs, "set_json"):
            self.prefs.set_json(PREFS_ACTIVE_WS_KEY, self.active_id)

    def list_workspaces(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        ordered_ids = ("preset_e", "preset_a", "preset_b", "preset_c", "preset_d")
        for pid in ordered_ids:
            spec = BUILTIN_PRESETS[pid]
            out.append({
                "id": pid,
                "name": spec.name,
                "builtin": True,
                "default": pid == self.PRODUCTION_DEFAULT_PRESET,
                "inspiration": spec.inspiration,
                "description": spec.description,
            })
        for cid, data in sorted(self._custom_workspaces.items(), key=lambda kv: float(kv[1].get("updated_at") or 0.0)):
            out.append({
                "id": cid,
                "name": str(data.get("name") or cid),
                "builtin": False,
                "default": False,
                "base_preset": str(data.get("base_preset") or "preset_e"),
                "description": "Bố cục tùy chỉnh của người dùng",
            })
        return out

    def current_spec(self) -> PresetSpec:
        if self.active_id in BUILTIN_PRESETS:
            return BUILTIN_PRESETS[self.active_id]
        custom = self._custom_workspaces.get(self.active_id) or {}
        base_id = str(custom.get("base_preset") or "preset_e")
        return BUILTIN_PRESETS.get(base_id, BUILTIN_PRESETS["preset_e"])

    def select_workspace(self, workspace_id: str, *, compact_viewport: bool = False) -> PresetSpec:
        if workspace_id in BUILTIN_PRESETS:
            self.active_id = workspace_id
            spec = BUILTIN_PRESETS[workspace_id]
            self._apply_builtin_geometry(spec, compact_viewport=compact_viewport)
            self._persist()
            if self.on_preset_applied:
                self.on_preset_applied(spec, {"id": workspace_id, "builtin": True})
            return spec

        if workspace_id in self._custom_workspaces:
            self.active_id = workspace_id
            data = self._custom_workspaces[workspace_id]
            base_spec = BUILTIN_PRESETS.get(str(data.get("base_preset") or "preset_e"), BUILTIN_PRESETS["preset_e"])
            self._apply_builtin_geometry(base_spec, compact_viewport=compact_viewport)
            b64_state = str(data.get("qt_state_b64") or "")
            if b64_state:
                try:
                    self.host.restoreState(QByteArray(base64.b64decode(b64_state.encode("ascii"))))
                except Exception:
                    pass
            self._persist()
            if self.on_preset_applied:
                self.on_preset_applied(base_spec, data)
            return base_spec

        raise KeyError(f"Không tìm thấy workspace: '{workspace_id}'.")

    def restore_workspace(self, workspace_id: str | None = None) -> PresetSpec:
        target = workspace_id or self.active_id
        return self.select_workspace(target)

    def reset_workspace(self, workspace_id: str | None = None) -> PresetSpec:
        target = workspace_id or self.active_id
        if target in self._custom_workspaces:
            base_id = str(self._custom_workspaces[target].get("base_preset") or "preset_e")
            spec = BUILTIN_PRESETS.get(base_id, BUILTIN_PRESETS["preset_e"])
            self._apply_builtin_geometry(spec)
            self._custom_workspaces[target]["qt_state_b64"] = base64.b64encode(bytes(self.host.saveState())).decode("ascii")
            self._persist()
            if self.on_preset_applied:
                self.on_preset_applied(spec, self._custom_workspaces[target])
            return spec
        spec = BUILTIN_PRESETS.get(target, BUILTIN_PRESETS[self.DEV_INITIAL_PRESET])
        self.active_id = spec.preset_id
        self._apply_builtin_geometry(spec)
        self._persist()
        if self.on_preset_applied:
            self.on_preset_applied(spec, {"id": spec.preset_id, "builtin": True})
        return spec

    def save_workspace(self, name: str | None = None, *, as_new: bool = False) -> dict[str, Any]:
        qt_b64 = base64.b64encode(bytes(self.host.saveState())).decode("ascii")
        base_id = self.active_id if self.active_id in BUILTIN_PRESETS else str(
            (self._custom_workspaces.get(self.active_id) or {}).get("base_preset") or "preset_e"
        )
        if not as_new and self.active_id in self._custom_workspaces:
            ws_id = self.active_id
            clean_name = str(name or self._custom_workspaces[ws_id].get("name") or "Workspace tùy chỉnh").strip()[:60]
        else:
            ws_id = f"custom_{uuid.uuid4().hex[:8]}"
            clean_name = str(name or f"Bố cục của tôi ({len(self._custom_workspaces) + 1})").strip()[:60]

        entry = {
            "schema": WORKSPACE_SCHEMA,
            "id": ws_id,
            "name": clean_name,
            "base_preset": base_id,
            "qt_state_b64": qt_b64,
            "docks_visible": {k: not d.isHidden() for k, d in self.host.docks.items()},
            "updated_at": time.time(),
        }
        self._custom_workspaces[ws_id] = entry
        self.active_id = ws_id
        self._persist()
        return dict(entry)

    def rename_custom_workspace(self, workspace_id: str, new_name: str) -> dict[str, Any]:
        if workspace_id not in self._custom_workspaces:
            raise KeyError("Chỉ có thể đổi tên workspace tùy chỉnh do người dùng lưu.")
        clean = str(new_name or "").strip()[:60]
        if not clean:
            raise ValueError("Tên workspace không được để trống.")
        self._custom_workspaces[workspace_id]["name"] = clean
        self._custom_workspaces[workspace_id]["updated_at"] = time.time()
        self._persist()
        return dict(self._custom_workspaces[workspace_id])

    def delete_custom_workspace(self, workspace_id: str) -> None:
        if workspace_id in self._custom_workspaces:
            del self._custom_workspaces[workspace_id]
            if self.active_id == workspace_id:
                self.active_id = self.DEV_INITIAL_PRESET
                self.select_workspace(self.active_id)
            else:
                self._persist()

    def export_workspace_config(self, file_path: str | Path, workspace_id: str | None = None) -> Path:
        wid = workspace_id or self.active_id
        spec = self.current_spec()
        payload = {
            "schema": WORKSPACE_SCHEMA,
            "id": wid,
            "name": self._custom_workspaces[wid]["name"] if wid in self._custom_workspaces else spec.name,
            "base_preset": wid if wid in BUILTIN_PRESETS else self._custom_workspaces[wid].get("base_preset", "preset_e"),
            "track_height": spec.track_height,
            "safe_area": spec.safe_area,
            "qt_state_b64": base64.b64encode(bytes(self.host.saveState())).decode("ascii"),
            "docks_visible": {k: not d.isHidden() for k, d in self.host.docks.items()},
            "exported_at": time.time(),
        }
        out = Path(file_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return out

    def import_workspace_config(self, file_path: str | Path) -> dict[str, Any]:
        src = Path(file_path).expanduser().resolve()
        raw = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("schema") != WORKSPACE_SCHEMA:
            raise ValueError(f"Tệp cấu hình workspace không hợp lệ (cần schema '{WORKSPACE_SCHEMA}').")
        base_id = str(raw.get("base_preset") or "preset_e")
        if base_id not in BUILTIN_PRESETS:
            base_id = "preset_e"
        ws_id = f"custom_{uuid.uuid4().hex[:8]}"
        entry = {
            "schema": WORKSPACE_SCHEMA,
            "id": ws_id,
            "name": str(raw.get("name") or src.stem)[:60],
            "base_preset": base_id,
            "qt_state_b64": str(raw.get("qt_state_b64") or ""),
            "docks_visible": raw.get("docks_visible") if isinstance(raw.get("docks_visible"), dict) else {},
            "updated_at": time.time(),
        }
        self._custom_workspaces[ws_id] = entry
        self.select_workspace(ws_id)
        return dict(entry)

    # ------------------------------------------------------------------ 5 Preset Layout Builders
    def _apply_builtin_geometry(self, spec: PresetSpec, *, compact_viewport: bool = False) -> None:
        d = self.host.docks
        required = ("ai", "media", "inspector", "notes", "timeline")
        if not all(k in d for k in required):
            return

        # Reset floating/collapsed states cleanly
        for dock in d.values():
            dock.setFloating(False)
            dock.ensure_expanded()
            self.host.removeDockWidget(dock)

        w = max(960, self.host.width())
        h = max(600, self.host.height())
        small = compact_viewport or w < 1300

        pid = spec.preset_id

        if pid == "preset_a":
            # Preset A — Modern Creator (CapCut-inspired):
            # Bottom owns both corners (full-width easy Timeline); Left = Media (tabbed w/ AI); Right = Inspector (tabbed w/ Notes)
            self.host.setCorner(Qt.Corner.TopLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
            self.host.setCorner(Qt.Corner.TopRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.BottomDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.BottomDockWidgetArea)

            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["media"])
            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["ai"])
            self.host.tabifyDockWidget(d["media"], d["ai"])
            d["media"].raise_()

            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["inspector"])
            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["notes"])
            self.host.tabifyDockWidget(d["inspector"], d["notes"])
            d["inspector"].raise_()

            self.host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, d["timeline"])
            for dock in d.values():
                dock.show()

            self._deferred_resize(
                [(d["media"], 280 if small else 350, Qt.Orientation.Horizontal),
                 (d["inspector"], 230 if small else 270, Qt.Orientation.Horizontal),
                 (d["timeline"], max(210, int(h * 0.37)), Qt.Orientation.Vertical)],
                raise_docks=[d["media"], d["inspector"]],
            )

        elif pid == "preset_b":
            # Preset B — Professional Editor (Premiere Pro-inspired):
            # Left Project Bin (Media | AI); Right vertically stacked Inspector + Notes; Full-width dense NLE Timeline
            self.host.setCorner(Qt.Corner.TopLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
            self.host.setCorner(Qt.Corner.TopRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.BottomDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.BottomDockWidgetArea)

            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["media"])
            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["ai"])
            self.host.tabifyDockWidget(d["media"], d["ai"])
            d["media"].raise_()

            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["inspector"])
            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["notes"])
            if small:
                self.host.tabifyDockWidget(d["inspector"], d["notes"])
                d["inspector"].raise_()
            else:
                self.host.splitDockWidget(d["inspector"], d["notes"], Qt.Orientation.Vertical)

            self.host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, d["timeline"])
            for dock in d.values():
                dock.show()

            self._deferred_resize(
                [(d["media"], 265 if small else 325, Qt.Orientation.Horizontal),
                 (d["inspector"], 235 if small else 300, Qt.Orientation.Horizontal),
                 (d["timeline"], max(230, int(h * 0.42)), Qt.Orientation.Vertical)],
                raise_docks=[d["media"]],
            )

        elif pid == "preset_c":
            # Preset C — Cinematic Studio (DaVinci Resolve-inspired):
            # Hero Center Cinema Preview; Compact Media Pool left; Color/Audio Inspector right; Wide Timeline + Resolve mode bar
            self.host.setCorner(Qt.Corner.TopLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
            self.host.setCorner(Qt.Corner.TopRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.BottomDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.BottomDockWidgetArea)

            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["media"])
            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["inspector"])
            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["ai"])
            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["notes"])
            self.host.tabifyDockWidget(d["inspector"], d["notes"])
            self.host.tabifyDockWidget(d["notes"], d["ai"])
            d["inspector"].raise_()

            self.host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, d["timeline"])
            for dock in d.values():
                dock.show()
            if small:
                d["media"].hide()  # Prioritize Hero Cinema Preview on 1280x720

            self._deferred_resize(
                [(d["media"], 240, Qt.Orientation.Horizontal),
                 (d["inspector"], 245 if small else 290, Qt.Orientation.Horizontal),
                 (d["timeline"], max(195, int(h * 0.33)), Qt.Orientation.Vertical)],
                raise_docks=[d["inspector"]],
            )

        elif pid == "preset_d":
            # Preset D — AI Agent Studio (Conversational AI-first):
            # Full-height Left AI Agent Dock; Center-Left Media + Center Preview + Right Inspector; Bottom Timeline
            self.host.setCorner(Qt.Corner.TopLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
            self.host.setCorner(Qt.Corner.TopRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.BottomDockWidgetArea)

            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["ai"])
            if small:
                self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["media"])
                self.host.tabifyDockWidget(d["ai"], d["media"])
                d["ai"].raise_()
            else:
                self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["media"])
                self.host.splitDockWidget(d["ai"], d["media"], Qt.Orientation.Horizontal)

            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["inspector"])
            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["notes"])
            self.host.tabifyDockWidget(d["inspector"], d["notes"])
            d["inspector"].raise_()

            self.host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, d["timeline"])
            for dock in d.values():
                dock.show()

            ops: list[tuple[QDockWidget, int, Qt.Orientation]] = [
                (d["ai"], 310 if small else 350, Qt.Orientation.Horizontal),
                (d["inspector"], 220 if small else 245, Qt.Orientation.Horizontal),
                (d["timeline"], max(210, int(h * 0.37)), Qt.Orientation.Vertical),
            ]
            if not small:
                ops.append((d["media"], 250, Qt.Orientation.Horizontal))
            self._deferred_resize(ops, raise_docks=[d["ai"], d["inspector"]])

        else:
            # Preset E — HanaMedia Signature (CapCut Media Left + Cinema Preview Center + Full-height Cursor AI Copilot Right + Premiere QML Timeline Bottom)
            self.host.setCorner(Qt.Corner.TopLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.BottomDockWidgetArea)
            self.host.setCorner(Qt.Corner.TopRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
            self.host.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)

            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["media"])
            self.host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d["notes"])
            self.host.tabifyDockWidget(d["media"], d["notes"])
            d["media"].raise_()

            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["ai"])
            self.host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d["inspector"])
            if small:
                self.host.tabifyDockWidget(d["ai"], d["inspector"])
                d["ai"].raise_()
            else:
                self.host.splitDockWidget(d["ai"], d["inspector"], Qt.Orientation.Vertical)

            self.host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, d["timeline"])
            for dock in d.values():
                dock.show()

            ops_e: list[tuple[QDockWidget, int, Qt.Orientation]] = [
                (d["media"], 250 if small else 290, Qt.Orientation.Horizontal),
                (d["ai"], 295 if small else 355, Qt.Orientation.Horizontal),
                (d["timeline"], max(210, int(h * 0.36)), Qt.Orientation.Vertical),
            ]
            if not small:
                ops_e.extend([
                    (d["ai"], max(300, int(h * 0.54)), Qt.Orientation.Vertical),
                    (d["inspector"], max(250, int(h * 0.46)), Qt.Orientation.Vertical),
                ])
            self._deferred_resize(
                ops_e,
                raise_docks=[d["media"], d["ai"]],
            )

    def _deferred_resize(
        self,
        specs: list[tuple[QDockWidget, int, Qt.Orientation]],
        *,
        raise_docks: list[QDockWidget] | None = None,
    ) -> None:
        def _apply() -> None:
            for dock, sz, orient in specs:
                if not dock.isHidden():
                    self.host.resizeDocks([dock], [sz], orient)
            for rd in raise_docks or []:
                rd.raise_()

        _apply()
        QTimer.singleShot(0, _apply)
