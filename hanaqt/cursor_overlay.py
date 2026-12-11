"""Phase 3 — 20 Virtual AI Cursors Transparent Click-Through Overlay (PySide6).

Features:
- Frameless, transparent, always-on-top, click-through overlay that NEVER steals focus or blocks physical mouse.
- On Windows, sets `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` (0x11) so screenshots captured
  for Desktop Vision / AI models NEVER include the overlay cursors!
- Renders up to 20 distinct colored AI agent cursors (`A01`–`A20`) with:
  - Smooth position interpolation (`display -> target`)
  - Agent ID + Name label pill
  - Live state badge (`THINKING`, `OBSERVING`, `PLANNING`, `QUEUED`, `CONTROLLING`, `VERIFYING`, `COMPLETED`, `RECOVERING`, `FAILED`, `PAUSED`)
  - Exclusive physical mouse-lock highlight halo & target reticle when `has_mouse_lock=True`
  - Optional cursor trails (`trails_enabled`)
  - Per-agent visibility controls (`set_agent_visible`)
- Strictly reflects real agent tasks/coordinates — NEVER creates fake idle animations when agents have no task.
"""
from __future__ import annotations

import ctypes
import sys
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

WDA_EXCLUDEFROMCAPTURE = 0x00000011

STATE_BADGE_COLORS: dict[str, str] = {
    "THINKING": "#6366F1",
    "OBSERVING": "#0EA5E9",
    "PLANNING": "#3B82F6",
    "QUEUED": "#64748B",
    "CONTROLLING": "#EF4444",
    "VERIFYING": "#10B981",
    "COMPLETED": "#16A34A",
    "RECOVERING": "#F59E0B",
    "FAILED": "#DC2626",
    "PAUSED": "#475569",
}


@dataclass
class VirtualCursorState:
    agent_id: str
    name: str
    color: str
    state: str = "QUEUED"
    target_x: float = 0.0
    target_y: float = 0.0
    display_x: float = 0.0
    display_y: float = 0.0
    target_label: str = ""
    has_mouse_lock: bool = False
    active: bool = False
    visible: bool = True
    initialized: bool = False
    trail: deque[tuple[float, float]] = field(default_factory=lambda: deque(maxlen=14))


class VirtualCursorOverlay(QWidget):
    """Click-through full-screen / CapCut-anchored PySide6 overlay for 20 Virtual AI Cursors."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._cursors: dict[str, VirtualCursorState] = {}
        self._trails_enabled = True
        self._show_inactive = False
        self._scale = 1.0
        self._exclude_from_capture_applied = False

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)  # ~30fps smooth interpolation
        self._anim_timer.timeout.connect(self._tick_interpolation)

    @property
    def trails_enabled(self) -> bool:
        return self._trails_enabled

    def set_scale(self, scale: float) -> None:
        self._scale = max(0.5, min(2.0, float(scale or 1.0)))
        self.update()

    def set_trails_enabled(self, enabled: bool) -> None:
        self._trails_enabled = bool(enabled)
        if not self._trails_enabled:
            for c in self._cursors.values():
                c.trail.clear()
        self.update()

    def set_show_inactive(self, enabled: bool) -> None:
        self._show_inactive = bool(enabled)
        self.update()

    def set_agent_visible(self, agent_id: str, visible: bool) -> None:
        cur = self._cursors.get(agent_id)
        if cur:
            cur.visible = bool(visible)
            self.update()

    def cursor_count(self) -> int:
        return len(self._cursors)

    def cursor_snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            aid: {
                "agent_id": c.agent_id,
                "name": c.name,
                "state": c.state,
                "x": round(c.display_x, 1),
                "y": round(c.display_y, 1),
                "target_x": round(c.target_x, 1),
                "target_y": round(c.target_y, 1),
                "has_mouse_lock": c.has_mouse_lock,
                "active": c.active,
                "visible": c.visible,
            }
            for aid, c in self._cursors.items()
        }

    def cover_primary_screen(self) -> None:
        app = QApplication.instance()
        screen = app.primaryScreen() if app else None
        if screen is not None:
            self.setGeometry(screen.geometry())
        else:
            self.setGeometry(0, 0, 1280, 720)

    def cover_rect(self, left: int, top: int, width: int, height: int) -> None:
        self.setGeometry(int(left), int(top), max(100, int(width)), max(100, int(height)))

    def apply_capture_exclusion(self) -> bool:
        """Exclude overlay window from Windows screen captures so AI screenshots never see fake cursor graphics."""
        if sys.platform != "win32":
            return False
        try:
            hwnd = int(self.winId())
            res = ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            self._exclude_from_capture_applied = bool(res)
            return self._exclude_from_capture_applied
        except Exception:
            return False

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.apply_capture_exclusion()
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if self._anim_timer.isActive():
            self._anim_timer.stop()

    def update_cursors(self, cursor_list: list[dict[str, Any]]) -> None:
        """Ingest real cursor snapshots from CursorEventBus (never invents fake idle movement)."""
        changed = False
        for item in cursor_list or []:
            aid = str(item.get("agent_id") or "")
            if not aid:
                continue
            x = float(item.get("x") or 0.0)
            y = float(item.get("y") or 0.0)
            cur = self._cursors.get(aid)
            if cur is None:
                cur = VirtualCursorState(
                    agent_id=aid,
                    name=str(item.get("name") or aid),
                    color=str(item.get("color") or "#0266EB"),
                    state=str(item.get("state") or "QUEUED"),
                    target_x=x,
                    target_y=y,
                    display_x=x,
                    display_y=y,
                    target_label=str(item.get("target_label") or ""),
                    has_mouse_lock=bool(item.get("has_mouse_lock", False)),
                    active=bool(item.get("active", False)),
                    visible=bool(item.get("visible", True)),
                    initialized=(x > 0 or y > 0),
                )
                self._cursors[aid] = cur
                changed = True
            else:
                cur.name = str(item.get("name") or cur.name)
                cur.color = str(item.get("color") or cur.color)
                cur.state = str(item.get("state") or cur.state)
                cur.target_label = str(item.get("target_label") or "")
                cur.has_mouse_lock = bool(item.get("has_mouse_lock", False))
                cur.active = bool(item.get("active", False))
                if x > 0 or y > 0:
                    if not cur.initialized:
                        cur.display_x, cur.display_y = x, y
                        cur.initialized = True
                    cur.target_x, cur.target_y = x, y
                changed = True
        if changed:
            self.update()

    def _tick_interpolation(self) -> None:
        """Smoothly interpolate ONLY cursors moving toward a real updated target."""
        moved = False
        alpha = 0.28
        for cur in self._cursors.values():
            if not cur.visible or not cur.initialized:
                continue
            dx = cur.target_x - cur.display_x
            dy = cur.target_y - cur.display_y
            if abs(dx) > 0.5 or abs(dy) > 0.5:
                cur.display_x += dx * alpha
                cur.display_y += dy * alpha
                if self._trails_enabled:
                    cur.trail.append((cur.display_x, cur.display_y))
                moved = True
            elif abs(dx) > 0.0 or abs(dy) > 0.0:
                cur.display_x = cur.target_x
                cur.display_y = cur.target_y
                moved = True
        if moved:
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font_name = QFont("Segoe UI", 8, QFont.Weight.Bold)
        font_state = QFont("Segoe UI", 7, QFont.Weight.Medium)

        for cur in self._cursors.values():
            if not cur.visible or not cur.initialized:
                continue
            if not cur.active and not self._show_inactive:
                continue

            base_color = QColor(cur.color)
            if not base_color.isValid():
                base_color = QColor("#0266EB")

            # Optional fading trail
            if self._trails_enabled and len(cur.trail) >= 2:
                pts = list(cur.trail)
                for idx in range(1, len(pts)):
                    alpha_val = int(140 * (idx / len(pts)))
                    tc = QColor(base_color)
                    tc.setAlpha(alpha_val)
                    painter.setPen(QPen(tc, 2.0))
                    painter.drawLine(QPointF(pts[idx - 1][0], pts[idx - 1][1]), QPointF(pts[idx][0], pts[idx][1]))

            x, y = cur.display_x, cur.display_y
            s = self._scale

            # Exclusive Mouse Lock halo + target reticle
            if cur.has_mouse_lock:
                halo = QColor("#EF4444")
                halo.setAlpha(180)
                painter.setPen(QPen(halo, 2.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(x, y), 18.0 * s, 18.0 * s)
                painter.drawLine(QPointF(x - 24 * s, y), QPointF(x - 10 * s, y))
                painter.drawLine(QPointF(x + 10 * s, y), QPointF(x + 24 * s, y))
                painter.drawLine(QPointF(x, y - 24 * s), QPointF(x, y - 10 * s))
                painter.drawLine(QPointF(x, y + 10 * s), QPointF(x, y + 24 * s))

            # Vector cursor arrow
            arrow = QPolygonF([
                QPointF(x, y),
                QPointF(x, y + 18 * s),
                QPointF(x + 5 * s, y + 13 * s),
                QPointF(x + 10 * s, y + 21 * s),
                QPointF(x + 13 * s, y + 19 * s),
                QPointF(x + 8 * s, y + 12 * s),
                QPointF(x + 14 * s, y + 12 * s),
            ])
            painter.setPen(QPen(QColor("#FFFFFF"), 1.4))
            painter.setBrush(base_color)
            painter.drawPolygon(arrow)

            # Label pill: "A09 Cutting Editor • CONTROLLING"
            label_text = f"{cur.agent_id} {cur.name}"
            state_text = cur.state
            pill_x = x + 16
            pill_y = y + 10
            pill_w = max(130, len(label_text) * 6 + len(state_text) * 5 + 34)
            pill_h = 22
            pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)
            bg = QColor("#0F172A")
            bg.setAlpha(215)
            path = QPainterPath()
            path.addRoundedRect(pill_rect, 6, 6)
            painter.fillPath(path, bg)
            painter.setPen(QPen(base_color, 1.2))
            painter.drawPath(path)

            painter.setFont(font_name)
            painter.setPen(QColor("#F8FAFC"))
            painter.drawText(QRectF(pill_x + 6, pill_y + 2, pill_w - 64, 18), Qt.AlignmentFlag.AlignVCenter, label_text)

            st_color = QColor(STATE_BADGE_COLORS.get(cur.state, "#64748B"))
            painter.setFont(font_state)
            painter.setPen(st_color)
            painter.drawText(QRectF(pill_x + 6, pill_y + 2, pill_w - 12, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, state_text)

        painter.end()
