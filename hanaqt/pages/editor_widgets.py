"""Custom PySide6 Interactive Widgets for the rebuilt HanaMedia AI Video Editor:
- `DraggableAssetTile`: CapCut-style thumbnail card with drag-and-drop onto timeline
- `PreviewMonitorWidget`: Aspect-ratio video monitor with live interactive draggable text overlays
- `TimelineCanvasWidget`: Multi-track painted timeline with thumbnails, real waveforms, notes lane,
  playhead scrubbing, snap, trim handles, multi-select, track lock/mute, and drag-and-drop.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDrag,
    QFont,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QVBoxLayout,
    QWidget,
)

MIME_EDITOR_ITEM = "application/x-hana-editor-item"


def format_timecode(seconds: float, fps: float = 30.0) -> str:
    sec = max(0.0, float(seconds or 0.0))
    total_int = int(sec)
    frames = int(round((sec - total_int) * max(1.0, fps))) % max(1, int(round(fps)))
    h = total_int // 3600
    m = (total_int % 3600) // 60
    s = total_int % 60
    return f"{h:02d}:{m:02d}:{s:02d}:{frames:02d}"


def format_short_time(seconds: float) -> str:
    sec = max(0.0, float(seconds or 0.0))
    m = int(sec) // 60
    s = sec - m * 60
    return f"{m:02d}:{s:04.1f}"


def _qcolor(hex_str: str, fallback: str = "#FFFFFF") -> QColor:
    s = str(hex_str or "").strip()
    if s.startswith("#") and len(s) == 9:
        # #RRGGBBAA -> QColor(r, g, b, a)
        try:
            return QColor(int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16), int(s[7:9], 16))
        except ValueError:
            pass
    c = QColor(s)
    return c if c.isValid() else QColor(fallback)


# ---------------------------------------------------------------------------
# 1. CapCut-style Draggable Library Tile
# ---------------------------------------------------------------------------
class DraggableAssetTile(QFrame):
    """Thumbnail card in Resource Library — supports double-click to append and Drag-to-Timeline."""

    clicked = Signal(dict)
    doubleClicked = Signal(dict)

    def __init__(self, item_payload: dict[str, Any], *, thumb_path: str = "", badge: str = "", subtitle: str = "", parent=None):
        super().__init__(parent)
        self.payload = dict(item_payload)
        self._press_pos: QPoint | None = None
        self.setObjectName("editorAssetTile")
        self.setCursor(Qt.OpenHandCursor)
        self.setFixedSize(134, 114)
        self.setStyleSheet(
            "#editorAssetTile { background: #181C26; border: 1px solid #2A3142; border-radius: 8px; }"
            "#editorAssetTile:hover { border: 1px solid #0266EB; background: #1E2433; }"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 5)
        lay.setSpacing(4)

        thumb_lbl = QLabel()
        thumb_lbl.setFixedSize(120, 68)
        thumb_lbl.setAlignment(Qt.AlignCenter)
        thumb_lbl.setStyleSheet("background: #0D1017; border-radius: 5px; color: #94A3B8; font-size: 11px;")
        if thumb_path and Path(thumb_path).is_file():
            pm = QPixmap(thumb_path)
            if not pm.isNull():
                thumb_lbl.setPixmap(pm.scaled(120, 68, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                thumb_lbl.setText(badge or item_payload.get("kind", "Media"))
        else:
            kind_icon = {
                "video": "🎬 Video",
                "image": "🖼 Ảnh",
                "audio": "🎵 Âm thanh",
                "text": "T Văn bản",
                "effect": "✨ Hiệu ứng",
            }.get(str(item_payload.get("drag_kind") or item_payload.get("kind") or ""), "Media")
            thumb_lbl.setText(kind_icon)

        if badge:
            b = QLabel(badge, thumb_lbl)
            b.setStyleSheet(
                "background: rgba(8, 12, 22, 195); color: #F8FAFC; font-size: 10px; "
                "font-weight: 600; padding: 1px 5px; border-radius: 4px;"
            )
            b.adjustSize()
            b.move(max(4, 116 - b.width()), 4)
        lay.addWidget(thumb_lbl)

        title = str(item_payload.get("name") or item_payload.get("title") or "Tài nguyên")
        t_lbl = QLabel(title[:20] + ("…" if len(title) > 20 else ""))
        t_lbl.setToolTip(f"{title}\n{subtitle}".strip())
        t_lbl.setStyleSheet("color: #E2E8F0; font-size: 11px; font-weight: 600; background: transparent;")
        lay.addWidget(t_lbl)

        if subtitle:
            s_lbl = QLabel(subtitle[:22])
            s_lbl.setStyleSheet("color: #94A3B8; font-size: 10px; background: transparent;")
            lay.addWidget(s_lbl)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            self.clicked.emit(self.payload)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if not (event.buttons() & Qt.LeftButton) or self._press_pos is None:
            return
        if (event.position().toPoint() - self._press_pos).manhattanLength() < 8:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_EDITOR_ITEM, json.dumps(self.payload, ensure_ascii=False).encode("utf-8"))
        drag.setMimeData(mime)
        drag.setPixmap(self.grab().scaled(110, 92, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        drag.exec(Qt.CopyAction)
        self._press_pos = None

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self.doubleClicked.emit(self.payload)
        super().mouseDoubleClickEvent(event)


# ---------------------------------------------------------------------------
# 2. Interactive Preview Canvas (Aspect Ratio + Draggable Text Overlays)
# ---------------------------------------------------------------------------
class PreviewCanvasWidget(QWidget):
    """Renders current video frame (from native QVideoSink or FFmpeg) + draggable text overlays."""

    clipSelected = Signal(str)
    textMoved = Signal(str, float, float)  # clip_id, norm_x, norm_y
    playToggled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 220)
        self.setMouseTracking(True)
        self._aspect_ratio = "16:9"
        self._frame_pixmap: QPixmap | None = None
        self._text_clips: list[dict[str, Any]] = []
        self._selected_clip_id: str = ""
        self._dragging_clip_id: str = ""
        self._drag_offset = QPointF(0, 0)
        self._draft_badge = ""
        self._playing = False
        self._text_rects: dict[str, QRectF] = {}
        self._play_btn_rect = QRectF()

    def set_aspect_ratio(self, ar: str):
        self._aspect_ratio = ar if ar in ("16:9", "9:16", "1:1") else "16:9"
        self.update()

    def set_playing(self, playing: bool):
        if self._playing != bool(playing):
            self._playing = bool(playing)
            self.update()

    def set_frame_pixmap(self, pm: QPixmap | None):
        self._frame_pixmap = pm
        self.update()

    def set_frame_image(self, img):
        """Accept a QImage directly from QVideoSink for smooth 30-60fps native playback."""
        if img is not None and not img.isNull():
            self._frame_pixmap = QPixmap.fromImage(img)
            self.update()

    def set_text_overlays(self, clips: list[dict[str, Any]], selected_id: str = ""):
        self._text_clips = [dict(c) for c in clips]
        self._selected_clip_id = selected_id
        self.update()

    def set_draft_badge(self, text: str):
        self._draft_badge = text
        self.update()

    def _stage_rect(self) -> QRectF:
        w, h = float(max(10, self.width() - 16)), float(max(10, self.height() - 16))
        ratio = {"16:9": 16.0 / 9.0, "9:16": 9.0 / 16.0, "1:1": 1.0}.get(self._aspect_ratio, 16.0 / 9.0)
        if w / h > ratio:
            sh = h
            sw = sh * ratio
        else:
            sw = w
            sh = sw / ratio
        x0 = (self.width() - sw) / 2.0
        y0 = (self.height() - sh) / 2.0
        return QRectF(x0, y0, sw, sh)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#06080C"))

        stage = self._stage_rect()
        p.fillRect(stage, QColor("#0C1018"))

        if self._frame_pixmap and not self._frame_pixmap.isNull():
            scaled = self._frame_pixmap.scaled(
                int(stage.width()), int(stage.height()), Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            px = stage.x() + (stage.width() - scaled.width()) / 2.0
            py = stage.y() + (stage.height() - scaled.height()) / 2.0
            p.drawPixmap(int(px), int(py), scaled)
        else:
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(stage, Qt.AlignCenter, f"Màn hình xem trước ({self._aspect_ratio})\nKéo video, ảnh hoặc mở Thư viện để bắt đầu")

        # Subtle stage border
        p.setPen(QPen(QColor("#1F2937"), 1))
        p.drawRect(stage)

        # Draw interactive draggable text overlays
        self._text_rects.clear()
        scale_h = stage.height() / 720.0
        for clip in self._text_clips:
            txt = str(clip.get("text") or "").strip()
            if not txt:
                continue
            cid = clip["clip_id"]
            f_px = max(10, int(round(int(clip.get("font_size") or 44) * float(clip.get("scale") or 1.0) * scale_h)))
            font = QFont("Segoe UI", f_px)
            font.setBold(bool(clip.get("bold", True)))
            p.setFont(font)
            fm = p.fontMetrics()
            lines = txt.splitlines() or [txt]
            tw = max(fm.horizontalAdvance(ln) for ln in lines) + 20
            th = fm.lineSpacing() * len(lines) + 12

            cx = stage.x() + float(clip.get("x") if clip.get("x") is not None else 0.5) * stage.width()
            cy = stage.y() + float(clip.get("y") if clip.get("y") is not None else 0.8) * stage.height()
            box = QRectF(cx - tw / 2.0, cy - th / 2.0, tw, th)
            box.moveLeft(max(stage.left() + 4, min(stage.right() - box.width() - 4, box.left())))
            box.moveTop(max(stage.top() + 4, min(stage.bottom() - box.height() - 4, box.top())))
            self._text_rects[cid] = box

            bg = _qcolor(str(clip.get("bg_color") or "#00000099"), "#00000099")
            if bg.alpha() > 0:
                p.setBrush(QBrush(bg))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(box, 6, 6)

            fg = _qcolor(str(clip.get("color") or "#FFFFFF"), "#FFFFFF")
            p.setPen(fg)
            align_flag = {"left": Qt.AlignLeft, "right": Qt.AlignRight}.get(str(clip.get("align") or "center"), Qt.AlignHCenter)
            p.drawText(box.adjusted(8, 4, -8, -4), align_flag | Qt.AlignVCenter, txt)

            if cid == self._selected_clip_id or cid == self._dragging_clip_id:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor("#3B82F6"), 1.8, Qt.DashLine))
                p.drawRect(box.adjusted(-2, -2, 2, 2))
                p.setBrush(QColor("#3B82F6"))
                p.setPen(Qt.NoPen)
                for pt in (box.topLeft(), box.topRight(), box.bottomLeft(), box.bottomRight()):
                    p.drawRect(QRectF(pt.x() - 3, pt.y() - 3, 6, 6))

        # Centered translucent Play icon overlay when paused (like reference)
        self._play_btn_rect = QRectF()
        if not self._playing and self._frame_pixmap and not self._frame_pixmap.isNull():
            r = 26.0
            cx, cy = stage.center().x(), stage.center().y()
            self._play_btn_rect = QRectF(cx - r, cy - r, r * 2, r * 2)
            p.setBrush(QColor(12, 16, 24, 175))
            p.setPen(QPen(QColor(255, 255, 255, 70), 1.5))
            p.drawEllipse(self._play_btn_rect)
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.NoPen)
            from PySide6.QtGui import QPolygonF
            tri = QPolygonF([
                QPointF(cx - 7, cy - 10),
                QPointF(cx - 7, cy + 10),
                QPointF(cx + 11, cy),
            ])
            p.drawPolygon(tri)

        if self._draft_badge:
            pill = QRectF(stage.left() + 8, stage.top() + 8, 96, 22)
            p.setBrush(QColor(37, 99, 235, 220))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(pill, 5, 5)
            p.setPen(QColor("#FFFFFF"))
            bf = QFont("Segoe UI", 8)
            bf.setBold(True)
            p.setFont(bf)
            p.drawText(pill, Qt.AlignCenter, self._draft_badge)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            pos = event.position()
            for cid, rect in reversed(list(self._text_rects.items())):
                if rect.contains(pos):
                    self._dragging_clip_id = cid
                    self._selected_clip_id = cid
                    self._drag_offset = pos - rect.center()
                    self.clipSelected.emit(cid)
                    self.setCursor(Qt.ClosedHandCursor)
                    self.update()
                    return
            if not self._play_btn_rect.isNull() and self._play_btn_rect.contains(pos):
                self.playToggled.emit()
                return
            if self._stage_rect().contains(pos):
                self.playToggled.emit()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        pos = event.position()
        if self._dragging_clip_id:
            stage = self._stage_rect()
            center = pos - self._drag_offset
            nx = max(0.05, min(0.95, (center.x() - stage.left()) / max(1.0, stage.width())))
            ny = max(0.05, min(0.95, (center.y() - stage.top()) / max(1.0, stage.height())))
            for c in self._text_clips:
                if c["clip_id"] == self._dragging_clip_id:
                    c["x"] = round(nx, 4)
                    c["y"] = round(ny, 4)
                    break
            self.update()
            return
        hovering = any(r.contains(pos) for r in self._text_rects.values())
        self.setCursor(Qt.OpenHandCursor if hovering else Qt.PointingHandCursor if self._stage_rect().contains(pos) else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton and self._dragging_clip_id:
            cid = self._dragging_clip_id
            self._dragging_clip_id = ""
            self.setCursor(Qt.ArrowCursor)
            for c in self._text_clips:
                if c["clip_id"] == cid:
                    self.textMoved.emit(cid, float(c.get("x", 0.5)), float(c.get("y", 0.8)))
                    break
            self.update()
            return
        super().mouseReleaseEvent(event)


# ---------------------------------------------------------------------------
# 3. Interactive Multi-Track Painted Timeline Canvas
# ---------------------------------------------------------------------------
class TimelineCanvasWidget(QWidget):
    """Multi-track interactive timeline supporting thumbnails, waveforms, notes, snap, trim,
    multi-select, drag-to-move/change-track, track lock/mute, and external drop from library."""

    playheadChanged = Signal(float)
    selectionChanged = Signal(list)           # list[str] clip_ids
    clipMoved = Signal(str, float, str)       # clip_id, new_start, target_track_id
    clipTrimmed = Signal(str, float, float)   # clip_id, new_start, new_duration
    trackToggleLock = Signal(str, bool)       # track_id, locked
    trackToggleMute = Signal(str, bool)       # track_id, muted
    itemDropped = Signal(dict, str, float)    # payload, track_id, timecode
    noteClicked = Signal(dict)

    HEADER_W = 160
    RULER_H = 26
    NOTES_H = 26
    TRACK_H = 48
    TRIM_EDGE_PX = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self.tracks: list[dict[str, Any]] = []
        self.assets_by_id: dict[str, dict[str, Any]] = {}
        self.notes: list[dict[str, Any]] = []
        self.highlights: list[dict[str, Any]] = []
        self.playhead: float = 0.0
        self.px_per_sec: float = 72.0
        self.snap_enabled: bool = True
        self.selected_ids: list[str] = []

        self._thumb_cache: dict[str, QPixmap] = {}
        self._drag_mode: str = ""  # "scrub" | "move" | "trim_l" | "trim_r"
        self._drag_clip_id: str = ""
        self._drag_origin_track: str = ""
        self._drag_target_track: str = ""
        self._drag_orig_start: float = 0.0
        self._drag_orig_dur: float = 0.0
        self._drag_mouse_x0: float = 0.0
        self._drag_preview_start: float = 0.0
        self._drag_preview_dur: float = 0.0
        self._snap_guide_x: float | None = None

        self._lock_btns: dict[str, QRect] = {}
        self._mute_btns: dict[str, QRect] = {}
        self._note_rects: list[tuple[QRectF, dict[str, Any]]] = []

    def set_data(
        self,
        tracks: list[dict[str, Any]],
        assets: list[dict[str, Any]],
        notes: list[dict[str, Any]] | None = None,
        highlights: list[dict[str, Any]] | None = None,
    ):
        self.tracks = tracks or []
        self.assets_by_id = {a["asset_id"]: a for a in (assets or [])}
        self.notes = notes or []
        self.highlights = highlights or []
        # Drop stale selections
        valid = {c["clip_id"] for t in self.tracks for c in (t.get("clips") or [])}
        self.selected_ids = [cid for cid in self.selected_ids if cid in valid]
        self._update_canvas_size()
        self.update()

    def set_playhead(self, sec: float):
        self.playhead = max(0.0, float(sec or 0.0))
        self.update()

    def set_zoom(self, px_per_sec: float):
        self.px_per_sec = max(18.0, min(280.0, float(px_per_sec)))
        self._update_canvas_size()
        self.update()

    def fit_to_width(self, viewport_width: int):
        total = max(10.0, self._max_duration() + 2.0)
        avail = max(240.0, float(viewport_width) - self.HEADER_W - 24.0)
        self.set_zoom(avail / total)

    def _max_duration(self) -> float:
        m = 10.0
        for t in self.tracks:
            for c in t.get("clips") or []:
                m = max(m, float(c.get("start") or 0.0) + float(c.get("duration") or 0.0))
        return m

    def _update_canvas_size(self):
        w = int(self.HEADER_W + (self._max_duration() + 12.0) * self.px_per_sec)
        h = self.RULER_H + self.NOTES_H + max(4, len(self.tracks)) * self.TRACK_H + 16
        self.setMinimumSize(max(640, w), max(260, h))

    def _time_to_x(self, sec: float) -> float:
        return self.HEADER_W + float(sec) * self.px_per_sec

    def _x_to_time(self, x: float) -> float:
        return max(0.0, (float(x) - self.HEADER_W) / max(1.0, self.px_per_sec))

    def _track_y(self, idx: int) -> int:
        return self.RULER_H + self.NOTES_H + idx * self.TRACK_H

    def _track_at_y(self, y: float) -> dict[str, Any] | None:
        if y < self.RULER_H + self.NOTES_H:
            return None
        idx = int((y - self.RULER_H - self.NOTES_H) // self.TRACK_H)
        if 0 <= idx < len(self.tracks):
            return self.tracks[idx]
        return None

    def _snap_time(self, candidate: float, exclude_clip_id: str = "") -> tuple[float, float | None]:
        if not self.snap_enabled:
            return round(max(0.0, candidate), 3), None
        tol_sec = 10.0 / max(1.0, self.px_per_sec)
        anchors = [0.0, self.playhead]
        for t in self.tracks:
            for c in t.get("clips") or []:
                if c.get("clip_id") == exclude_clip_id:
                    continue
                st = float(c.get("start") or 0.0)
                anchors.append(st)
                anchors.append(st + float(c.get("duration") or 0.0))
        best = candidate
        best_dist = tol_sec
        snapped_x = None
        for a in anchors:
            d = abs(candidate - a)
            if d < best_dist:
                best_dist = d
                best = a
                snapped_x = self._time_to_x(a)
        return round(max(0.0, best), 3), snapped_x

    def _pixmap_for_asset(self, asset_id: str) -> QPixmap | None:
        if asset_id in self._thumb_cache:
            return self._thumb_cache[asset_id]
        a = self.assets_by_id.get(asset_id) or {}
        tp = str(a.get("thumbnail_path") or "")
        if tp and Path(tp).is_file():
            pm = QPixmap(tp)
            if not pm.isNull():
                self._thumb_cache[asset_id] = pm
                return pm
        return None

    def _hit_clip(self, pos: QPointF) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        """Return (track, clip, zone) where zone is 'body' | 'trim_l' | 'trim_r'."""
        tr = self._track_at_y(pos.y())
        if not tr or pos.x() < self.HEADER_W:
            return None, None, ""
        for c in reversed(tr.get("clips") or []):
            x0 = self._time_to_x(float(c.get("start") or 0.0))
            x1 = self._time_to_x(float(c.get("start") or 0.0) + float(c.get("duration") or 0.0))
            if x0 - 2 <= pos.x() <= x1 + 2:
                if abs(pos.x() - x0) <= self.TRIM_EDGE_PX and (x1 - x0) > 18:
                    return tr, c, "trim_l"
                if abs(pos.x() - x1) <= self.TRIM_EDGE_PX and (x1 - x0) > 18:
                    return tr, c, "trim_r"
                return tr, c, "body"
        return tr, None, ""

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0E1118"))

        # 1. Ruler background & ticks
        p.fillRect(0, 0, w, self.RULER_H, QColor("#0C0F14"))
        p.setPen(QColor("#1E2430"))
        p.drawLine(0, self.RULER_H - 1, w, self.RULER_H - 1)
        p.drawLine(self.HEADER_W - 1, 0, self.HEADER_W - 1, h)

        # Choose clean tick step (0.5s, 1s, 2s, 5s, 10s, 30s)
        step = 1.0
        for cand in (0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0):
            if cand * self.px_per_sec >= 62.0:
                step = cand
                break
        max_sec = self._x_to_time(w) + step
        p.setFont(QFont("Consolas", 8))
        t_cur = 0.0
        while t_cur <= max_sec:
            x = int(self._time_to_x(t_cur))
            if x >= self.HEADER_W:
                p.setPen(QColor("#334155"))
                p.drawLine(x, self.RULER_H - 8, x, self.RULER_H - 1)
                p.setPen(QColor("#6B7280"))
                lbl = f"{int(t_cur)//60:02d}:{int(t_cur)%60:02d}" if step >= 1.0 else f"{t_cur:.1f}s"
                p.drawText(x + 3, 14, lbl)
            t_cur = round(t_cur + step, 3)

        # AI Highlight markers on ruler
        for hl in self.highlights:
            hx = int(self._time_to_x(float(hl.get("timecode") or 0.0)))
            p.setBrush(QColor("#F59E0B"))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(hx, self.RULER_H - 5), 3.5, 3.5)

        # 2. Notes Lane (Ghi chú)
        ny = self.RULER_H
        p.fillRect(0, ny, w, self.NOTES_H, QColor("#0E1117"))
        p.setPen(QColor("#1A202C"))
        p.drawLine(0, ny + self.NOTES_H - 1, w, ny + self.NOTES_H - 1)
        p.setPen(QColor("#FACC15"))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(QRect(12, ny, self.HEADER_W - 18, self.NOTES_H), Qt.AlignVCenter | Qt.AlignLeft, "📝  Ghi chú")
        self._note_rects.clear()
        for n in self.notes:
            nx = self._time_to_x(float(n.get("timecode") or 0.0))
            nr = QRectF(nx - 9, ny + 4, 18, 18)
            self._note_rects.append((nr, n))
            p.setBrush(QColor("#475569") if n.get("resolved") else QColor("#FACC15"))
            p.setPen(QPen(QColor("#0B0D12"), 1))
            p.drawRoundedRect(nr, 4, 4)
            p.setPen(QColor("#0B0D12"))
            p.drawText(nr, Qt.AlignCenter, "✓" if n.get("resolved") else "!")

        # 3. Tracks & Clips (clean OC-style labels + compact lock/mute icon buttons)
        self._lock_btns.clear()
        self._mute_btns.clear()
        clean_labels = {
            "V1": ("🎞", "Hình ảnh", "#9CA3AF"),
            "V2": ("🎞", "Video 2", "#9CA3AF"),
            "A1": ("∿", "Âm thanh", "#38BDF8"),
            "A2": ("♫", "Âm nhạc", "#34D399"),
            "T1": ("▤", "Văn bản", "#60A5FA"),
            "FX1": ("✦", "Hiệu ứng", "#C084FC"),
        }
        for idx, tr in enumerate(self.tracks):
            ty = self._track_y(idx)
            tid = tr["id"]
            kind = tr.get("kind", "video")
            bg_row = QColor("#0C0F14") if idx % 2 == 0 else QColor("#0A0D12")
            if self._drag_mode == "move" and self._drag_target_track == tid:
                bg_row = QColor("#152033")
            p.fillRect(0, ty, w, self.TRACK_H, bg_row)
            p.fillRect(0, ty, self.HEADER_W - 1, self.TRACK_H, QColor("#0E1117"))
            p.setPen(QColor("#1A202C"))
            p.drawLine(0, ty + self.TRACK_H - 1, w, ty + self.TRACK_H - 1)

            icon_ch, label_txt, ic_col = clean_labels.get(
                tid,
                ({"video": "🎞", "audio": "∿", "text": "▤", "effect": "✦"}.get(kind, "•"), str(tr.get("name") or tid)[:10], "#9CA3AF"),
            )
            p.setPen(QColor(ic_col))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRect(10, ty, 20, self.TRACK_H), Qt.AlignVCenter | Qt.AlignLeft, icon_ch)
            p.setPen(QColor("#CBD5E1"))
            f_tr = QFont("Segoe UI", 9)
            f_tr.setWeight(QFont.Medium)
            p.setFont(f_tr)
            p.drawText(QRect(30, ty, 74, self.TRACK_H), Qt.AlignVCenter | Qt.AlignLeft, label_txt)

            # Compact single-row Lock & Mute icon toggles on right of header
            lock_rect = QRect(self.HEADER_W - 52, ty + (self.TRACK_H - 22) // 2, 22, 22)
            mute_rect = QRect(self.HEADER_W - 27, ty + (self.TRACK_H - 22) // 2, 22, 22)
            self._lock_btns[tid] = lock_rect
            self._mute_btns[tid] = mute_rect

            p.setFont(QFont("Segoe UI", 8))
            p.setBrush(QColor("#450A0A") if tr.get("locked") else QColor("#161B26"))
            p.setPen(QColor("#EF4444") if tr.get("locked") else QColor("#263044"))
            p.drawRoundedRect(lock_rect, 5, 5)
            p.setPen(QColor("#FCA5A5") if tr.get("locked") else QColor("#64748B"))
            p.drawText(lock_rect, Qt.AlignCenter, "🔒" if tr.get("locked") else "🔓")

            p.setBrush(QColor("#451A03") if tr.get("muted") else QColor("#161B26"))
            p.setPen(QColor("#F59E0B") if tr.get("muted") else QColor("#263044"))
            p.drawRoundedRect(mute_rect, 5, 5)
            p.setPen(QColor("#FDE68A") if tr.get("muted") else QColor("#64748B"))
            p.drawText(mute_rect, Qt.AlignCenter, "🔇" if tr.get("muted") else "🔊")

            # Clips on this track
            for c in tr.get("clips") or []:
                cid = c["clip_id"]
                st = float(c.get("start") or 0.0)
                dur = float(c.get("duration") or 0.5)
                if cid == self._drag_clip_id and self._drag_mode in ("move", "trim_l", "trim_r"):
                    st = self._drag_preview_start
                    dur = self._drag_preview_dur
                x0 = self._time_to_x(st)
                cw = max(12.0, dur * self.px_per_sec)
                crect = QRectF(x0, ty + 5, cw, self.TRACK_H - 10)
                if crect.right() < self.HEADER_W:
                    continue
                self._draw_clip(p, crect, c, tr, selected=(cid in self.selected_ids))

        # 4. Snap guide line
        if self._snap_guide_x is not None:
            p.setPen(QPen(QColor("#F59E0B"), 1, Qt.DashLine))
            p.drawLine(int(self._snap_guide_x), self.RULER_H, int(self._snap_guide_x), h)

        # 5. Playhead (Crisp red line + top marker)
        px = int(self._time_to_x(self.playhead))
        if px >= self.HEADER_W:
            p.setPen(QPen(QColor("#EF4444"), 1.8))
            p.drawLine(px, 0, px, h)
            p.setBrush(QColor("#EF4444"))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(px - 5, 2, 10, 10), 3, 3)

    def _draw_clip(self, p: QPainter, rect: QRectF, clip: dict[str, Any], track: dict[str, Any], *, selected: bool):
        kind = clip.get("kind", "video")
        palette = {
            "video": (QColor("#1B2D47"), QColor("#38BDF8")),
            "image": (QColor("#1F3340"), QColor("#22D3EE")),
            "audio": (QColor("#13332B") if track["id"] == "A2" else QColor("#122B3E"),
                      QColor("#34D399") if track["id"] == "A2" else QColor("#38BDF8")),
            "text": (QColor("#233252"), QColor("#60A5FA")),
            "effect": (QColor("#321F4B"), QColor("#C084FC")),
        }
        fill, accent = palette.get(kind, (QColor("#1E293B"), QColor("#94A3B8")))
        if clip.get("muted") or track.get("muted"):
            fill = fill.darker(150)

        p.save()
        p.setClipRect(rect.intersected(QRectF(self.HEADER_W, 0, self.width(), self.height())))
        p.setBrush(fill)
        border_col = QColor("#0266EB") if selected else accent.darker(130)
        p.setPen(QPen(border_col, 2.2 if selected else 1.0))
        p.drawRoundedRect(rect, 6, 6)

        # Video/Image filmstrip thumbnails
        if kind in ("video", "image"):
            pm = self._pixmap_for_asset(str(clip.get("asset_id") or ""))
            if pm and not pm.isNull():
                tile_h = int(rect.height() - 16)
                tile_w = max(24, int(tile_h * 16 / 9))
                scaled = pm.scaled(tile_w, max(12, tile_h), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                x = rect.left() + 2
                while x < rect.right() - 2:
                    p.drawPixmap(int(x), int(rect.top() + 15), scaled)
                    x += tile_w + 1

        # Real audio waveform bars
        if kind == "audio":
            asset = self.assets_by_id.get(str(clip.get("asset_id") or "")) or {}
            wf = asset.get("waveform") or []
            if wf:
                bar_area_y = rect.top() + 17
                bar_area_h = max(8.0, rect.height() - 21)
                mid_y = bar_area_y + bar_area_h / 2.0
                n_bars = max(4, min(len(wf) * 2, int(rect.width() / 4)))
                p.setPen(QPen(accent, 1.6))
                for i in range(n_bars):
                    val = float(wf[int(i * len(wf) / n_bars) % len(wf)])
                    bh = max(2.0, val * (bar_area_h * 0.92))
                    bx = rect.left() + 4 + (i / float(max(1, n_bars))) * max(1.0, rect.width() - 8)
                    p.drawLine(QPointF(bx, mid_y - bh / 2.0), QPointF(bx, mid_y + bh / 2.0))

        # Top header label inside clip
        p.fillRect(QRectF(rect.left() + 1, rect.top() + 1, rect.width() - 2, 15), QColor(10, 14, 24, 175))
        p.setPen(QColor("#F8FAFC"))
        p.setFont(QFont("Segoe UI", 8))
        lbl = str(clip.get("text") if kind == "text" else clip.get("name") or kind)
        if kind == "audio":
            lbl = f"{lbl} ({float(clip.get('volume_db') or 0.0):+.0f} dB)"
        p.drawText(rect.adjusted(5, 1, -5, -(rect.height() - 16)), Qt.AlignVCenter | Qt.AlignLeft, lbl[:48])

        # Trim edge grips on selected clip
        if selected and rect.width() > 20:
            p.fillRect(QRectF(rect.left(), rect.top() + 4, 4, rect.height() - 8), QColor("#FFFFFF"))
            p.fillRect(QRectF(rect.right() - 4, rect.top() + 4, 4, rect.height() - 8), QColor("#FFFFFF"))
        p.restore()

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        pos = event.position()
        pt = pos.toPoint()

        # Check track header Lock / Mute buttons
        for tid, rect in self._lock_btns.items():
            if rect.contains(pt):
                tr = next((t for t in self.tracks if t["id"] == tid), None)
                if tr:
                    self.trackToggleLock.emit(tid, not bool(tr.get("locked")))
                return
        for tid, rect in self._mute_btns.items():
            if rect.contains(pt):
                tr = next((t for t in self.tracks if t["id"] == tid), None)
                if tr:
                    self.trackToggleMute.emit(tid, not bool(tr.get("muted")))
                return

        # Check Note marker click
        for nr, note in self._note_rects:
            if nr.contains(pos):
                self.playhead = float(note.get("timecode") or 0.0)
                self.playheadChanged.emit(self.playhead)
                self.noteClicked.emit(note)
                self.update()
                return

        # Ruler click -> scrub playhead
        if pos.y() < self.RULER_H + self.NOTES_H and pos.x() >= self.HEADER_W:
            self._drag_mode = "scrub"
            self.playhead = round(self._x_to_time(pos.x()), 3)
            self.playheadChanged.emit(self.playhead)
            self.update()
            return

        # Clip hit test
        tr, clip, zone = self._hit_clip(pos)
        if clip and tr:
            cid = clip["clip_id"]
            if event.modifiers() & Qt.ControlModifier:
                if cid in self.selected_ids:
                    self.selected_ids.remove(cid)
                else:
                    self.selected_ids.append(cid)
            else:
                if cid not in self.selected_ids:
                    self.selected_ids = [cid]
            self.selectionChanged.emit(list(self.selected_ids))
            if not tr.get("locked"):
                self._drag_mode = "move" if zone == "body" else zone
                self._drag_clip_id = cid
                self._drag_origin_track = tr["id"]
                self._drag_target_track = tr["id"]
                self._drag_orig_start = float(clip.get("start") or 0.0)
                self._drag_orig_dur = float(clip.get("duration") or 0.5)
                self._drag_preview_start = self._drag_orig_start
                self._drag_preview_dur = self._drag_orig_dur
                self._drag_mouse_x0 = pos.x()
            self.update()
            return

        # Empty track click -> deselect & scrub
        if pos.x() >= self.HEADER_W:
            self.selected_ids = []
            self.selectionChanged.emit([])
            self._drag_mode = "scrub"
            self.playhead = round(self._x_to_time(pos.x()), 3)
            self.playheadChanged.emit(self.playhead)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent):
        pos = event.position()
        if self._drag_mode == "scrub":
            self.playhead = round(self._x_to_time(pos.x()), 3)
            self.playheadChanged.emit(self.playhead)
            self.update()
            return

        if self._drag_mode == "move" and self._drag_clip_id:
            dt = (pos.x() - self._drag_mouse_x0) / max(1.0, self.px_per_sec)
            cand = max(0.0, self._drag_orig_start + dt)
            snapped, guide_x = self._snap_time(cand, exclude_clip_id=self._drag_clip_id)
            self._drag_preview_start = snapped
            self._snap_guide_x = guide_x
            hover_tr = self._track_at_y(pos.y())
            if hover_tr:
                self._drag_target_track = hover_tr["id"]
            self.update()
            return

        if self._drag_mode == "trim_l" and self._drag_clip_id:
            dt = (pos.x() - self._drag_mouse_x0) / max(1.0, self.px_per_sec)
            end_fixed = self._drag_orig_start + self._drag_orig_dur
            cand = max(0.0, min(end_fixed - 0.1, self._drag_orig_start + dt))
            snapped, guide_x = self._snap_time(cand, exclude_clip_id=self._drag_clip_id)
            self._drag_preview_start = min(snapped, end_fixed - 0.1)
            self._drag_preview_dur = round(end_fixed - self._drag_preview_start, 3)
            self._snap_guide_x = guide_x
            self.update()
            return

        if self._drag_mode == "trim_r" and self._drag_clip_id:
            dt = (pos.x() - self._drag_mouse_x0) / max(1.0, self.px_per_sec)
            cand_end = max(self._drag_orig_start + 0.1, self._drag_orig_start + self._drag_orig_dur + dt)
            snapped_end, guide_x = self._snap_time(cand_end, exclude_clip_id=self._drag_clip_id)
            self._drag_preview_dur = round(max(0.1, snapped_end - self._drag_orig_start), 3)
            self._snap_guide_x = guide_x
            self.update()
            return

        # Hover cursor feedback
        _tr, _clip, zone = self._hit_clip(pos)
        if zone in ("trim_l", "trim_r"):
            self.setCursor(Qt.SizeHorCursor)
        elif zone == "body":
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton and self._drag_mode:
            mode = self._drag_mode
            cid = self._drag_clip_id
            self._drag_mode = ""
            self._drag_clip_id = ""
            self._snap_guide_x = None
            if mode == "move" and cid:
                moved = abs(self._drag_preview_start - self._drag_orig_start) > 0.01 or self._drag_target_track != self._drag_origin_track
                if moved:
                    self.clipMoved.emit(cid, self._drag_preview_start, self._drag_target_track)
            elif mode in ("trim_l", "trim_r") and cid:
                changed = abs(self._drag_preview_start - self._drag_orig_start) > 0.01 or abs(self._drag_preview_dur - self._drag_orig_dur) > 0.01
                if changed:
                    self.clipTrimmed.emit(cid, self._drag_preview_start, self._drag_preview_dur)
            self.update()
            return
        super().mouseReleaseEvent(event)

    # ---- Drag & Drop from Resource Library ----
    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_EDITOR_ITEM):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MIME_EDITOR_ITEM):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if not event.mimeData().hasFormat(MIME_EDITOR_ITEM):
            return event.ignore()
        try:
            raw = bytes(event.mimeData().data(MIME_EDITOR_ITEM)).decode("utf-8")
            payload = json.loads(raw)
        except Exception:
            return event.ignore()
        pos = event.position()
        drop_time, _ = self._snap_time(self._x_to_time(pos.x()))
        tr = self._track_at_y(pos.y())
        # Auto-select compatible track if dropped on ruler or incompatible track
        dkind = str(payload.get("drag_kind") or payload.get("kind") or "video")
        want_track_kind = "video" if dkind in ("video", "image") else dkind
        tid = ""
        if tr and tr.get("kind") == want_track_kind:
            tid = tr["id"]
        else:
            match = next((t["id"] for t in self.tracks if t.get("kind") == want_track_kind), "")
            tid = match or (tr["id"] if tr else "V1")
        self.itemDropped.emit(payload, tid, drop_time)
        event.acceptProposedAction()
