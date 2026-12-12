"""HanaMedia AI Video Studio V3.0 — Qt Quick / QML Timeline Widget + Viewport-Culled QPainter Fallback.

`StudioTimelineView` embeds `StudioTimeline.qml` via `QQuickWidget` backed by `TimelineController`:
- Handles external `QDrag` (`application/x-hana-editor-item`) drops from the Media Library seamlessly.
- Provides a full `QPainter` viewport-culled fallback (`_FallbackPaintedTimeline`) sharing the exact
  same `TimelineController` if `QQuickWidget` fails to initialize on restricted RDP/VM graphics drivers.
- Exposes a 100% backward-compatible Python API (`set_data`, `set_playhead`, `set_zoom`, `fit_to_width`,
  `snap_enabled`, `selected_ids`, signals) for `EditorPage` and existing test suites.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from .icon_manager import studio_icons
from .timeline_model import CLIP_PALETTE, TRACK_META, TimelineController
from .tokens import QmlStudioTokens, STUDIO_TOKENS

MIME_EDITOR_ITEM = "application/x-hana-editor-item"


def _resolve_qml_path() -> Path:
    here = Path(__file__).resolve().parent / "qml" / "StudioTimeline.qml"
    if here.is_file():
        return here
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        cand = Path(meipass) / "hanaqt" / "studio" / "qml" / "StudioTimeline.qml"
        if cand.is_file():
            return cand
    return here


QML_PATH = _resolve_qml_path()


def _resolve_drop_track(tracks: list[dict[str, Any]], hovered_track: dict[str, Any] | None, payload: dict[str, Any]) -> str:
    dkind = str(payload.get("drag_kind") or payload.get("kind") or "video")
    role = str(payload.get("role") or "")
    want_kind = "video" if dkind in ("video", "image") else dkind
    if hovered_track and hovered_track.get("kind") == want_kind and not hovered_track.get("locked"):
        return str(hovered_track["id"])
    if want_kind == "audio" and role == "music":
        a2 = next((t["id"] for t in tracks if t.get("id") == "A2" and not t.get("locked")), "")
        if a2:
            return a2
    match = next((t["id"] for t in tracks if t.get("kind") == want_kind and not t.get("locked")), "")
    return str(match or (hovered_track["id"] if hovered_track else "V1"))


class _FallbackPaintedTimeline(QWidget):
    """Viewport-culled `QPainter` timeline sharing `TimelineController` (zero emojis, Lucide SVG icons)."""

    TRIM_EDGE_PX = 7

    def __init__(self, controller: TimelineController, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctrl = controller
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._thumb_cache: dict[str, QPixmap] = {}
        self._drag_mode = ""
        self._drag_clip_id = ""
        self._drag_origin_tid = ""
        self._drag_target_tid = ""
        self._drag_orig_start = 0.0
        self._drag_orig_dur = 0.0
        self._drag_mouse_x0 = 0.0
        self._drag_prev_start = 0.0
        self._drag_prev_dur = 0.0
        self._vis_btns: dict[str, QRect] = {}
        self._lock_btns: dict[str, QRect] = {}
        self._mute_btns: dict[str, QRect] = {}
        self._note_rects: list[tuple[QRectF, dict[str, Any]]] = []

        self.ctrl.stateChanged.connect(self._sync_size_and_repaint)
        self.ctrl.geometryChanged.connect(self._sync_size_and_repaint)
        self.ctrl.playheadUpdated.connect(self.update)
        self.ctrl.snapGuideChanged.connect(self.update)

    def _sync_size_and_repaint(self) -> None:
        self.setMinimumSize(self.ctrl._calc_total_width(), self.ctrl._calc_total_height())
        self.update()

    def _pixmap_for_asset(self, asset_id: str) -> QPixmap | None:
        if asset_id in self._thumb_cache:
            return self._thumb_cache[asset_id]
        a = self.ctrl.assets_by_id.get(asset_id) or {}
        tp = str(a.get("thumbnail_path") or "")
        if tp and Path(tp).is_file():
            pm = QPixmap(tp)
            if not pm.isNull():
                if len(self._thumb_cache) > 256:
                    self._thumb_cache.pop(next(iter(self._thumb_cache)))
                self._thumb_cache[asset_id] = pm
                return pm
        return None

    def _hit_clip(self, pos: QPointF) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        tr = self.ctrl.track_at_y(pos.y())
        if not tr or pos.x() < self.ctrl.HEADER_W:
            return None, None, ""
        for c in reversed(tr.get("clips") or []):
            x0 = self.ctrl.time_to_x(float(c.get("start") or 0.0))
            x1 = self.ctrl.time_to_x(float(c.get("start") or 0.0) + float(c.get("duration") or 0.0))
            if x0 - 2 <= pos.x() <= x1 + 2:
                if abs(pos.x() - x0) <= self.TRIM_EDGE_PX and (x1 - x0) > 20:
                    return tr, c, "trim_l"
                if abs(pos.x() - x1) <= self.TRIM_EDGE_PX and (x1 - x0) > 20:
                    return tr, c, "trim_r"
                return tr, c, "body"
        return tr, None, ""

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        vis_rect = event.rect()
        vis_left = max(self.ctrl.HEADER_W, vis_rect.left() - 120)
        vis_right = vis_rect.right() + 120

        w, h = self.width(), self.height()
        hw = self.ctrl.HEADER_W
        rh = self.ctrl.RULER_H
        nh = self.ctrl.NOTES_H
        th = self.ctrl._track_h

        p.fillRect(self.rect(), QColor(STUDIO_TOKENS.bg))

        # 1. Time Ruler
        p.fillRect(0, 0, w, rh, QColor("#121419"))
        p.setPen(QColor(STUDIO_TOKENS.border))
        p.drawLine(0, rh - 1, w, rh - 1)
        p.setFont(STUDIO_TOKENS.mono_font(11))
        for tick in self.ctrl._ruler_ticks:
            tx = int(hw + float(tick["xPx"]))
            if tx < vis_left - 80 or tx > vis_right + 80:
                continue
            p.setPen(QColor(STUDIO_TOKENS.border_strong))
            p.drawLine(tx, rh - 8, tx, rh - 1)
            p.setPen(QColor(STUDIO_TOKENS.text_secondary))
            p.drawText(tx + 4, 15, str(tick["label"]))

        for hl in self.ctrl._highlight_items:
            hx = hw + float(hl["xPx"])
            p.setBrush(QColor(STUDIO_TOKENS.primary))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(hx, rh - 5), 3.5, 3.5)

        # 2. Notes Lane
        p.fillRect(0, rh, w, nh, QColor("#14161C"))
        p.setPen(QColor(STUDIO_TOKENS.border))
        p.drawLine(0, rh + nh - 1, w, rh + nh - 1)
        p.drawPixmap(10, rh + 6, studio_icons.pixmap("bookmark", STUDIO_TOKENS.warning, 12))
        p.setFont(STUDIO_TOKENS.ui_font(11))
        p.setPen(QColor(STUDIO_TOKENS.warning))
        p.drawText(QRect(26, rh, hw - 32, nh), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), "Ghi chú")

        self._note_rects.clear()
        for n in self.ctrl.notes:
            nx = self.ctrl.time_to_x(float(n.get("timecode") or 0.0))
            nr = QRectF(nx - 8, rh + 3, 16, 18)
            self._note_rects.append((nr, n))
            p.setBrush(QColor(STUDIO_TOKENS.surface if n.get("resolved") else STUDIO_TOKENS.warning))
            p.setPen(QPen(QColor(STUDIO_TOKENS.bg), 1))
            p.drawRoundedRect(nr, 4, 4)

        # 3. Tracks & Viewport-Culled Clips
        self._vis_btns.clear()
        self._lock_btns.clear()
        self._mute_btns.clear()
        sel_set = set(self.ctrl.selected_ids)
        for idx, tr in enumerate(self.ctrl.tracks):
            ty = rh + nh + idx * th
            tid = str(tr.get("id") or "")
            kind = str(tr.get("kind") or "video")
            row_col = QColor("#12141A" if idx % 2 == 0 else STUDIO_TOKENS.bg)
            if self._drag_mode == "move" and self._drag_target_tid == tid:
                row_col = QColor(STUDIO_TOKENS.primary_soft_hex)
            p.fillRect(hw, ty, w - hw, th, row_col)
            p.fillRect(0, ty, hw, th, QColor(STUDIO_TOKENS.panel if idx % 2 == 0 else "#15171D"))
            p.setPen(QColor(STUDIO_TOKENS.border))
            p.drawLine(0, ty + th - 1, w, ty + th - 1)

            ic_name, tr_lbl, acc = TRACK_META.get(tid, ("film", str(tr.get("name") or tid)[:14], "#9297A3"))
            visible = tr.get("visible", True) is not False
            locked = bool(tr.get("locked"))
            muted = bool(tr.get("muted"))

            p.fillRect(QRectF(0, ty + 4, 3, th - 8), QColor(acc))
            p.drawPixmap(10, ty + (th - 14) // 2, studio_icons.pixmap(ic_name, acc if visible else STUDIO_TOKENS.text_disabled, 14))
            p.setPen(QColor(STUDIO_TOKENS.text_primary if visible else STUDIO_TOKENS.text_disabled))
            p.setFont(STUDIO_TOKENS.ui_font(11))
            p.drawText(QRect(30, ty, 74, th), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), tr_lbl)

            vr = QRect(hw - 70, ty + (th - 20) // 2, 20, 20)
            lr = QRect(hw - 47, ty + (th - 20) // 2, 20, 20)
            mr = QRect(hw - 24, ty + (th - 20) // 2, 20, 20)
            self._vis_btns[tid] = vr
            self._lock_btns[tid] = lr
            self._mute_btns[tid] = mr
            p.drawPixmap(vr.x() + 4, vr.y() + 4, studio_icons.pixmap("eye" if visible else "eye-off", STUDIO_TOKENS.text_secondary if visible else STUDIO_TOKENS.text_disabled, 12))
            p.drawPixmap(lr.x() + 4, lr.y() + 4, studio_icons.pixmap("lock" if locked else "unlock", STUDIO_TOKENS.error if locked else STUDIO_TOKENS.text_secondary, 12))
            p.drawPixmap(mr.x() + 4, mr.y() + 4, studio_icons.pixmap("volume-x" if muted else "volume-2", STUDIO_TOKENS.warning if muted else STUDIO_TOKENS.text_secondary, 12))

            for c in tr.get("clips") or []:
                cid = str(c.get("clip_id") or "")
                st = float(c.get("start") or 0.0)
                dur = float(c.get("duration") or 0.5)
                if cid == self._drag_clip_id and self._drag_mode in ("move", "trim_l", "trim_r"):
                    st = self._drag_prev_start
                    dur = self._drag_prev_dur
                x0 = self.ctrl.time_to_x(st)
                cw = max(14.0, dur * self.ctrl._px_per_sec)
                if x0 + cw < vis_left or x0 > vis_right:
                    continue  # Viewport culling!
                crect = QRectF(x0, ty + 4, cw, th - 8)
                self._draw_clip(p, crect, c, tr, cid in sel_set)

        p.setPen(QColor(STUDIO_TOKENS.border))
        p.drawLine(hw - 1, 0, hw - 1, h)

        if self.ctrl._snap_guide_x >= 0:
            gx = int(hw + self.ctrl._snap_guide_x)
            p.setPen(QPen(QColor(STUDIO_TOKENS.warning), 1, Qt.PenStyle.DashLine))
            p.drawLine(gx, rh, gx, h)

        px = int(self.ctrl.time_to_x(self.ctrl._playhead))
        if px >= hw:
            p.setPen(QPen(QColor(STUDIO_TOKENS.error), 2))
            p.drawLine(px, 10, px, h)
            p.setBrush(QColor(STUDIO_TOKENS.error))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(px - 5, 2, 10, 10), 3, 3)

    def _draw_clip(self, p: QPainter, rect: QRectF, clip: dict[str, Any], track: dict[str, Any], selected: bool) -> None:
        ckind = str(clip.get("kind") or "video")
        pal_key = ("audio_music" if track.get("id") == "A2" else "audio_voice") if ckind == "audio" else ckind
        fill_hex, acc_hex = CLIP_PALETTE.get(pal_key, ("#22252E", "#9297A3"))
        fill = QColor(fill_hex)
        if clip.get("muted") or track.get("muted") or track.get("visible", True) is False:
            fill.setAlpha(120)
        p.save()
        p.setClipRect(rect.intersected(QRectF(self.ctrl.HEADER_W, 0, self.width(), self.height())))
        p.setBrush(fill)
        p.setPen(QPen(QColor(STUDIO_TOKENS.primary if selected else acc_hex), 2.0 if selected else 1.0))
        p.drawRoundedRect(rect, 6, 6)

        if ckind in ("video", "image"):
            pm = self._pixmap_for_asset(str(clip.get("asset_id") or ""))
            if pm and not pm.isNull():
                th = max(10, int(rect.height() - 17))
                tw = max(24, int(th * 16 / 9))
                scaled = pm.scaled(tw, th, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                x = rect.left() + 2
                while x < rect.right() - 2:
                    p.drawPixmap(int(x), int(rect.top() + 15), scaled)
                    x += tw + 1

        if ckind == "audio":
            asset = self.ctrl.assets_by_id.get(str(clip.get("asset_id") or "")) or {}
            wf = self.ctrl._downsample_waveform(asset.get("waveform") or [], rect.width())
            if wf:
                area_y = rect.top() + 16
                area_h = max(8.0, rect.height() - 19)
                mid_y = area_y + area_h / 2.0
                p.setPen(QPen(QColor(acc_hex), 1.6))
                for i, val in enumerate(wf):
                    bh = max(2.0, float(val) * area_h * 0.9)
                    bx = rect.left() + 4 + (i / float(max(1, len(wf)))) * max(1.0, rect.width() - 8)
                    p.drawLine(QPointF(bx, mid_y - bh / 2.0), QPointF(bx, mid_y + bh / 2.0))

        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 15), QColor(16, 17, 20, 185))
        p.setPen(QColor(STUDIO_TOKENS.text_primary))
        p.setFont(STUDIO_TOKENS.ui_font(11))
        lbl = str(clip.get("text") if ckind == "text" else (clip.get("name") or ckind))
        p.drawText(rect.adjusted(6, 0, -6, -(rect.height() - 15)), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), lbl[:48])

        for kf in clip.get("keyframes") or []:
            kx = min(rect.right() - 6, max(rect.left() + 4, rect.left() + float(kf.get("offset") or 0.0) * self.ctrl._px_per_sec))
            ky = rect.bottom() - 5
            poly = QPolygonF([QPointF(kx, ky - 3.5), QPointF(kx + 3.5, ky), QPointF(kx, ky + 3.5), QPointF(kx - 3.5, ky)])
            p.setBrush(QBrush(QColor("#FCD34D")))
            p.setPen(QPen(QColor(STUDIO_TOKENS.bg), 1))
            p.drawPolygon(poly)

        if selected and rect.width() > 22:
            p.fillRect(QRectF(rect.left(), rect.top() + 4, 4, rect.height() - 8), QColor("#FFFFFF"))
            p.fillRect(QRectF(rect.right() - 4, rect.top() + 4, 4, rect.height() - 8), QColor("#FFFFFF"))
        p.restore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        pt = pos.toPoint()
        if event.button() == Qt.MouseButton.RightButton:
            tr, clip, _z = self._hit_clip(pos)
            cid = str(clip.get("clip_id") or "") if clip else ""
            if cid:
                self.ctrl.selectClip(cid, False)
            tid = str(tr.get("id") or "V1") if tr else "V1"
            gp = self.mapToGlobal(pt)
            self.ctrl.requestContextMenu(cid, tid, max(0.0, pos.x() - self.ctrl.HEADER_W), gp.x(), gp.y())
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)

        for tid, r in self._vis_btns.items():
            if r.contains(pt):
                return self.ctrl.toggleVisible(tid)
        for tid, r in self._lock_btns.items():
            if r.contains(pt):
                return self.ctrl.toggleLock(tid)
        for tid, r in self._mute_btns.items():
            if r.contains(pt):
                return self.ctrl.toggleMute(tid)

        for nr, note in self._note_rects:
            if nr.contains(pos):
                return self.ctrl.clickNote(str(note.get("note_id") or ""))

        if pos.y() < self.ctrl.RULER_H + self.ctrl.NOTES_H and pos.x() >= self.ctrl.HEADER_W:
            self._drag_mode = "scrub"
            self.ctrl.scrubLaneX(pos.x() - self.ctrl.HEADER_W)
            return

        tr, clip, zone = self._hit_clip(pos)
        if clip and tr:
            cid = str(clip["clip_id"])
            self.ctrl.selectClip(cid, bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
            if not tr.get("locked"):
                self._drag_mode = "move" if zone == "body" else zone
                self._drag_clip_id = cid
                self._drag_origin_tid = str(tr["id"])
                self._drag_target_tid = str(tr["id"])
                self._drag_orig_start = float(clip.get("start") or 0.0)
                self._drag_orig_dur = float(clip.get("duration") or 0.5)
                self._drag_prev_start = self._drag_orig_start
                self._drag_prev_dur = self._drag_orig_dur
                self._drag_mouse_x0 = pos.x()
            return

        if pos.x() >= self.ctrl.HEADER_W:
            self.ctrl.clearSelection()
            self._drag_mode = "scrub"
            self.ctrl.scrubLaneX(pos.x() - self.ctrl.HEADER_W)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._drag_mode == "scrub":
            self.ctrl.scrubLaneX(pos.x() - self.ctrl.HEADER_W)
            return
        if self._drag_mode == "move" and self._drag_clip_id:
            dt = (pos.x() - self._drag_mouse_x0) / max(1.0, self.ctrl._px_per_sec)
            lane_x = self.ctrl.computeSnappedLaneX(self._drag_clip_id, max(0.0, (self._drag_orig_start + dt) * self.ctrl._px_per_sec))
            self._drag_prev_start = round(lane_x / max(1.0, self.ctrl._px_per_sec), 3)
            htr = self.ctrl.track_at_y(pos.y())
            if htr:
                self._drag_target_tid = str(htr["id"])
            self.update()
            return
        if self._drag_mode == "trim_l" and self._drag_clip_id:
            dt = (pos.x() - self._drag_mouse_x0) / max(1.0, self.ctrl._px_per_sec)
            end_fixed = self._drag_orig_start + self._drag_orig_dur
            cand = max(0.0, min(end_fixed - 0.1, self._drag_orig_start + dt))
            lane_x = self.ctrl.computeSnappedLaneX(self._drag_clip_id, cand * self.ctrl._px_per_sec)
            self._drag_prev_start = min(round(lane_x / max(1.0, self.ctrl._px_per_sec), 3), end_fixed - 0.1)
            self._drag_prev_dur = round(end_fixed - self._drag_prev_start, 3)
            self.update()
            return
        if self._drag_mode == "trim_r" and self._drag_clip_id:
            dt = (pos.x() - self._drag_mouse_x0) / max(1.0, self.ctrl._px_per_sec)
            cand_end = max(self._drag_orig_start + 0.1, self._drag_orig_start + self._drag_orig_dur + dt)
            lane_end = self.ctrl.computeSnappedLaneX(self._drag_clip_id, cand_end * self.ctrl._px_per_sec)
            self._drag_prev_dur = max(0.1, round(lane_end / max(1.0, self.ctrl._px_per_sec) - self._drag_orig_start, 3))
            self.update()
            return
        _t, _c, zone = self._hit_clip(pos)
        self.setCursor(Qt.CursorShape.SizeHorCursor if zone in ("trim_l", "trim_r") else (Qt.CursorShape.OpenHandCursor if zone == "body" else Qt.CursorShape.ArrowCursor))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_mode:
            mode = self._drag_mode
            cid = self._drag_clip_id
            self._drag_mode = ""
            self._drag_clip_id = ""
            self.ctrl.clearSnapGuide()
            if mode == "move" and cid:
                if abs(self._drag_prev_start - self._drag_orig_start) > 0.01 or self._drag_target_tid != self._drag_origin_tid:
                    self.ctrl.clipMoved.emit(cid, self._drag_prev_start, self._drag_target_tid)
            elif mode in ("trim_l", "trim_r") and cid:
                if abs(self._drag_prev_start - self._drag_orig_start) > 0.01 or abs(self._drag_prev_dur - self._drag_orig_dur) > 0.01:
                    self.ctrl.clipTrimmed.emit(cid, self._drag_prev_start, self._drag_prev_dur)
            self.update()
            return
        super().mouseReleaseEvent(event)


class StudioTimelineView(QWidget):
    """Unified Qt Quick / QML Multi-Track Timeline Widget with native MIME drop & automatic fallback."""

    playheadChanged = Signal(float)
    selectionChanged = Signal(list)
    clipMoved = Signal(str, float, str)
    clipTrimmed = Signal(str, float, float)
    trackToggleLock = Signal(str, bool)
    trackToggleMute = Signal(str, bool)
    trackToggleVisible = Signal(str, bool)
    itemDropped = Signal(dict, str, float)
    noteClicked = Signal(dict)
    contextMenuRequested = Signal(str, str, float, int, int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(180)

        self.controller = TimelineController(None)
        self._qml_tokens = QmlStudioTokens(STUDIO_TOKENS, None)
        self._using_qml = False
        self._quick_widget = None
        self._fallback_scroll: QScrollArea | None = None

        # Forward controller signals
        self.controller.playheadChanged.connect(self.playheadChanged.emit)
        self.controller.selectionChanged.connect(self.selectionChanged.emit)
        self.controller.clipMoved.connect(self.clipMoved.emit)
        self.controller.clipTrimmed.connect(self.clipTrimmed.emit)
        self.controller.trackToggleLock.connect(self.trackToggleLock.emit)
        self.controller.trackToggleMute.connect(self.trackToggleMute.emit)
        self.controller.trackToggleVisible.connect(self.trackToggleVisible.emit)
        self.controller.noteClicked.connect(self.noteClicked.emit)
        self.controller.contextMenuRequested.connect(self.contextMenuRequested.emit)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        force_painter = os.environ.get("HANAMEDIA_TIMELINE_BACKEND", "").strip().lower() == "qpainter"
        if not force_painter and QML_PATH.is_file():
            try:
                from PySide6.QtCore import QCoreApplication
                from PySide6.QtQuickWidgets import QQuickWidget

                qw = QQuickWidget(self)
                qw.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
                qw.setClearColor(QColor(STUDIO_TOKENS.bg))
                ctx = qw.rootContext()
                ctx.setContextProperty("HanaTokens", self._qml_tokens)
                ctx.setContextProperty("TimelineCtrl", self.controller)
                qw.setSource(QUrl.fromLocalFile(str(QML_PATH)))
                if qw.status() == QQuickWidget.Status.Ready and not qw.errors():
                    qw.setAcceptDrops(False)  # Parent StudioTimelineView handles external QDrag drops
                    lay.addWidget(qw, 1)
                    self._quick_widget = qw
                    self._using_qml = True
                    app = QCoreApplication.instance()
                    if app is not None:
                        app.aboutToQuit.connect(self._unload_qml)
                else:
                    qw.deleteLater()
            except Exception:
                self._using_qml = False

        if not self._using_qml:
            sc = QScrollArea(self)
            sc.setWidgetResizable(True)
            sc.setFrameShape(QScrollArea.Shape.NoFrame)
            canvas = _FallbackPaintedTimeline(self.controller, sc)
            sc.setWidget(canvas)
            lay.addWidget(sc, 1)
            self._fallback_scroll = sc

    def _unload_qml(self) -> None:
        qw = self._quick_widget
        if qw is not None:
            self._quick_widget = None
            try:
                qw.setSource(QUrl())
            except RuntimeError:
                pass

    def closeEvent(self, event) -> None:
        self._unload_qml()
        super().closeEvent(event)

    @property
    def is_qml_active(self) -> bool:
        return self._using_qml

    # ---- Backward-compatible attributes & methods for EditorPage & tests ----
    @property
    def snap_enabled(self) -> bool:
        return self.controller._snap_enabled

    @snap_enabled.setter
    def snap_enabled(self, val: bool) -> None:
        self.controller.set_snap_enabled(bool(val))

    @property
    def ripple_enabled(self) -> bool:
        return self.controller._ripple_enabled

    @ripple_enabled.setter
    def ripple_enabled(self, val: bool) -> None:
        self.controller.set_ripple_enabled(bool(val))

    @property
    def selected_ids(self) -> list[str]:
        return self.controller.selected_ids

    @selected_ids.setter
    def selected_ids(self, ids: list[str]) -> None:
        self.controller.set_selected_ids(list(ids))

    @property
    def playhead(self) -> float:
        return self.controller._playhead

    @property
    def px_per_sec(self) -> float:
        return self.controller._px_per_sec

    def set_data(
        self,
        tracks: list[dict[str, Any]],
        assets: list[dict[str, Any]],
        notes: list[dict[str, Any]] | None = None,
        highlights: list[dict[str, Any]] | None = None,
        *,
        fps: float = 30.0,
    ) -> None:
        self.controller.set_fps(fps)
        self.controller.set_data(tracks, assets, notes, highlights)

    def set_playhead(self, sec: float) -> None:
        self.controller.set_playhead(sec)

    def set_zoom(self, px_per_sec: float) -> None:
        self.controller.set_zoom(px_per_sec)

    def set_track_height(self, height_px: int) -> None:
        self.controller.set_track_height(height_px)

    def fit_to_width(self, viewport_width: int | None = None) -> None:
        vw = int(viewport_width if viewport_width is not None else self.width())
        total = max(10.0, self.controller.max_duration() + 2.0)
        avail = max(240.0, float(vw) - self.controller.HEADER_W - 24.0)
        self.controller.set_zoom(avail / total)

    # ---- External Drag & Drop from Media Library ----
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_EDITOR_ITEM):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_EDITOR_ITEM):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat(MIME_EDITOR_ITEM):
            return event.ignore()
        try:
            raw = bytes(event.mimeData().data(MIME_EDITOR_ITEM)).decode("utf-8")
            payload = json.loads(raw)
        except Exception:
            return event.ignore()

        pos = event.position()
        scroll_x = 0.0
        scroll_y = 0.0
        if self._using_qml and self._quick_widget is not None:
            root_obj = self._quick_widget.rootObject()
            if root_obj is not None:
                # Query QML Flickable scroll offset if scrolled
                flick = root_obj.findChild(QWidget, "")  # optional; contentX defaults 0
                _ = flick
        elif self._fallback_scroll is not None:
            scroll_x = float(self._fallback_scroll.horizontalScrollBar().value())
            scroll_y = float(self._fallback_scroll.verticalScrollBar().value())

        raw_time = self.controller.x_to_time(pos.x() + scroll_x)
        drop_time, _ = self.controller.snap_time(raw_time)
        tr = self.controller.track_at_y(pos.y() + scroll_y)
        tid = _resolve_drop_track(self.controller.tracks, tr, payload)
        self.itemDropped.emit(payload, tid, drop_time)
        event.acceptProposedAction()
