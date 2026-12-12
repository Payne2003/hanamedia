"""HanaMedia AI Video Studio V3.0 — Studio Asset Tiles & Interactive Video Preview Monitor.

- `StudioAssetTile`: High-DPI cached thumbnail card with Lucide SVG type badges (zero emojis),
  hover highlight, and native `QDrag` onto Timeline.
- `StudioPreviewCanvas`: Reuses the proven zero-popup `QMediaPlayer` + `QVideoSink` pipeline,
  adding Fit / Zoom (`fit`, `50%`, `100%`, `150%`), SMPTE 90%/80% Safe Area guides, keyframe-aware
  interactive draggable text overlays, and Lucide vector play overlay.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from runner.editor.schema import evaluate_clip_property

from .components import attach_studio_tooltip
from .icon_manager import studio_icons
from .timeline_widget import MIME_EDITOR_ITEM
from .tokens import STUDIO_TOKENS


@lru_cache(maxsize=256)
def _cached_tile_thumb(path_str: str, w: int, h: int) -> QPixmap:
    pm = QPixmap(path_str)
    if pm.isNull():
        return QPixmap()
    return pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _qcolor(hex_str: str, fallback: str = "#FFFFFF") -> QColor:
    s = str(hex_str or "").strip()
    if s.startswith("#") and len(s) == 9:
        try:
            return QColor(int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16), int(s[7:9], 16))
        except ValueError:
            pass
    c = QColor(s)
    return c if c.isValid() else QColor(fallback)


class StudioAssetTile(QFrame):
    """Media / Audio / Text / Effect tile with Lucide SVG iconography & Drag-to-Timeline."""

    clicked = Signal(dict)
    doubleClicked = Signal(dict)

    KIND_ICON: dict[str, tuple[str, str]] = {
        "video": ("video", "#38BDF8"),
        "image": ("image", "#22D3EE"),
        "audio": ("audio-waveform", "#34D399"),
        "voiceover": ("mic", "#34D399"),
        "music": ("music", "#10B981"),
        "text": ("type", STUDIO_TOKENS.primary_hover),
        "effect": ("sparkles", STUDIO_TOKENS.warning),
    }

    def __init__(
        self,
        item_payload: dict[str, Any],
        *,
        thumb_path: str = "",
        badge: str = "",
        subtitle: str = "",
        compact: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.payload = dict(item_payload)
        self._press_pos: QPoint | None = None
        self.setObjectName("studioAssetTile")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        w = 124 if compact else 136
        h = 100 if compact else 112
        self.setFixedSize(w, h)
        self.setStyleSheet(
            f"QFrame#studioAssetTile {{ background: {STUDIO_TOKENS.surface}; border: 1px solid {STUDIO_TOKENS.border}; border-radius: {STUDIO_TOKENS.r_md}px; }}"
            f"QFrame#studioAssetTile:hover {{ background: {STUDIO_TOKENS.surface_hover}; border: 1px solid {STUDIO_TOKENS.primary}; }}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 5)
        lay.setSpacing(4)

        tw, th = w - 12, (54 if compact else 64)
        thumb_lbl = QLabel()
        thumb_lbl.setFixedSize(tw, th)
        thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb_lbl.setStyleSheet(f"background: {STUDIO_TOKENS.bg}; border-radius: {STUDIO_TOKENS.r_xs}px;")

        role = str(item_payload.get("role") or "")
        dkind = role if role in ("voiceover", "music") else str(item_payload.get("drag_kind") or item_payload.get("kind") or "video")
        ic_name, ic_col = self.KIND_ICON.get(dkind, ("film", STUDIO_TOKENS.text_secondary))

        has_thumb = False
        if thumb_path and Path(thumb_path).is_file():
            pm = _cached_tile_thumb(thumb_path, tw, th)
            if not pm.isNull():
                thumb_lbl.setPixmap(pm)
                has_thumb = True
        if not has_thumb:
            thumb_lbl.setPixmap(studio_icons.pixmap(ic_name, ic_col, 22))

        if badge:
            b = QLabel(badge, thumb_lbl)
            b.setStyleSheet(
                f"background: rgba(16, 17, 20, 210); color: {STUDIO_TOKENS.text_primary}; "
                f"font-size: 10px; font-weight: 600; padding: 1px 5px; border-radius: 4px;"
            )
            b.adjustSize()
            b.move(max(4, tw - b.width() - 4), 4)
        lay.addWidget(thumb_lbl)

        title = str(item_payload.get("name") or item_payload.get("title") or "Tài nguyên")
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(4)
        mini_ic = QLabel()
        mini_ic.setPixmap(studio_icons.pixmap(ic_name, ic_col, 11))
        meta_row.addWidget(mini_ic)
        t_lbl = QLabel(title[:18] + ("…" if len(title) > 18 else ""))
        t_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.text_primary}; font-size: {STUDIO_TOKENS.fs_xs}px; font-weight: 600;")
        meta_row.addWidget(t_lbl, 1)
        lay.addLayout(meta_row)

        if subtitle:
            s_lbl = QLabel(subtitle[:22])
            s_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.text_secondary}; font-size: 10px;")
            lay.addWidget(s_lbl)

        attach_studio_tooltip(self, f"{title}\n{subtitle}".strip() + "\n(Kéo xuống timeline hoặc nhấp đúp để chèn)")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            self.clicked.emit(self.payload)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not (event.buttons() & Qt.MouseButton.LeftButton) or self._press_pos is None:
            return
        if (event.position().toPoint() - self._press_pos).manhattanLength() < 8:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_EDITOR_ITEM, json.dumps(self.payload, ensure_ascii=False).encode("utf-8"))
        drag.setMimeData(mime)
        drag.setPixmap(self.grab().scaled(108, 88, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        drag.exec(Qt.DropAction.CopyAction)
        self._press_pos = None

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.payload)
        super().mouseDoubleClickEvent(event)


class StudioPreviewCanvas(QWidget):
    """Aspect-ratio Video Monitor with Fit/Zoom, Safe Area guides, and Keyframe-aware Draggable Text."""

    clipSelected = Signal(str)
    textMoved = Signal(str, float, float)
    playToggled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(280, 180)
        self.setMouseTracking(True)
        self._aspect_ratio = "16:9"
        self._zoom_mode = "fit"  # "fit" | "50%" | "100%" | "150%"
        self._show_safe_area = False
        self._playhead = 0.0
        self._frame_pixmap: QPixmap | None = None
        self._text_clips: list[dict[str, Any]] = []
        self._selected_clip_id = ""
        self._dragging_clip_id = ""
        self._drag_offset = QPointF(0, 0)
        self._draft_badge = ""
        self._playing = False
        self._text_rects: dict[str, QRectF] = {}
        self._play_btn_rect = QRectF()

    def set_aspect_ratio(self, ar: str) -> None:
        self._aspect_ratio = ar if ar in ("16:9", "9:16", "1:1") else "16:9"
        self.update()

    def set_zoom_mode(self, mode: str) -> None:
        self._zoom_mode = mode if mode in ("fit", "50%", "100%", "150%") else "fit"
        self.update()

    def set_safe_area_visible(self, visible: bool) -> None:
        self._show_safe_area = bool(visible)
        self.update()

    def set_playhead_time(self, sec: float) -> None:
        self._playhead = max(0.0, float(sec or 0.0))

    def set_playing(self, playing: bool) -> None:
        if self._playing != bool(playing):
            self._playing = bool(playing)
            self.update()

    def set_frame_pixmap(self, pm: QPixmap | None) -> None:
        self._frame_pixmap = pm
        self.update()

    def set_frame_image(self, img) -> None:
        if img is not None and not img.isNull():
            self._frame_pixmap = QPixmap.fromImage(img)
            self.update()

    def set_text_overlays(self, clips: list[dict[str, Any]], selected_id: str = "", playhead: float | None = None) -> None:
        if playhead is not None:
            self._playhead = max(0.0, float(playhead))
        self._text_clips = [dict(c) for c in clips]
        self._selected_clip_id = selected_id
        self.update()

    def set_draft_badge(self, text: str) -> None:
        self._draft_badge = text
        self.update()

    def _stage_rect(self) -> QRectF:
        pad = 12.0
        w = float(max(20, self.width() - pad * 2))
        h = float(max(20, self.height() - pad * 2))
        ratio = {"16:9": 16.0 / 9.0, "9:16": 9.0 / 16.0, "1:1": 1.0}.get(self._aspect_ratio, 16.0 / 9.0)
        if w / h > ratio:
            fit_h = h
            fit_w = fit_h * ratio
        else:
            fit_w = w
            fit_h = fit_w / ratio

        mult = {"fit": 1.0, "50%": 0.5, "100%": 1.0, "150%": 1.35}.get(self._zoom_mode, 1.0)
        sw = min(float(self.width() - 4), fit_w * mult)
        sh = min(float(self.height() - 4), fit_h * mult)
        if sw / max(1.0, sh) > ratio:
            sw = sh * ratio
        else:
            sh = sw / ratio
        return QRectF((self.width() - sw) / 2.0, (self.height() - sh) / 2.0, sw, sh)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#0B0C0F"))

        stage = self._stage_rect()
        p.fillRect(stage, QColor(STUDIO_TOKENS.bg))

        if self._frame_pixmap and not self._frame_pixmap.isNull():
            scaled = self._frame_pixmap.scaled(
                int(stage.width()),
                int(stage.height()),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            px = stage.x() + (stage.width() - scaled.width()) / 2.0
            py = stage.y() + (stage.height() - scaled.height()) / 2.0
            p.drawPixmap(int(px), int(py), scaled)
        else:
            ic_pm = studio_icons.pixmap("film", STUDIO_TOKENS.text_disabled, 28)
            p.drawPixmap(int(stage.center().x() - 14), int(stage.center().y() - 34), ic_pm)
            p.setPen(QColor(STUDIO_TOKENS.text_secondary))
            p.setFont(STUDIO_TOKENS.ui_font(12))
            p.drawText(
                stage.adjusted(16, 18, -16, -8),
                int(Qt.AlignmentFlag.AlignCenter),
                f"Khung xem trước ({self._aspect_ratio})\nKéo video, ảnh hoặc dùng AI Agent để dựng timeline",
            )

        p.setPen(QPen(QColor(STUDIO_TOKENS.border), 1.0))
        p.drawRect(stage)

        # Broadcast SMPTE Safe Area Guides (90% Action Safe & 80% Title Safe)
        if self._show_safe_area:
            act_w, act_h = stage.width() * 0.90, stage.height() * 0.90
            tit_w, tit_h = stage.width() * 0.80, stage.height() * 0.80
            act_rect = QRectF(stage.center().x() - act_w / 2, stage.center().y() - act_h / 2, act_w, act_h)
            tit_rect = QRectF(stage.center().x() - tit_w / 2, stage.center().y() - tit_h / 2, tit_w, tit_h)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(124, 92, 252, 120), 1.0, Qt.PenStyle.DashLine))
            p.drawRect(act_rect)
            p.setPen(QPen(QColor(243, 244, 246, 100), 1.0, Qt.PenStyle.DotLine))
            p.drawRect(tit_rect)
            cx, cy = stage.center().x(), stage.center().y()
            p.drawLine(QPointF(cx - 8, cy), QPointF(cx + 8, cy))
            p.drawLine(QPointF(cx, cy - 8), QPointF(cx, cy + 8))

        # Draggable Text Overlays (evaluating keyframes when not actively dragging)
        self._text_rects.clear()
        scale_h = stage.height() / 720.0
        for clip in self._text_clips:
            txt = str(clip.get("text") or "").strip()
            if not txt:
                continue
            cid = str(clip["clip_id"])
            rel_t = max(0.0, self._playhead - float(clip.get("start") or 0.0))
            is_drag = cid == self._dragging_clip_id
            c_scale = float(clip.get("scale") or 1.0) if is_drag else evaluate_clip_property(clip, "scale", rel_t, 1.0)
            c_opac = float(clip.get("opacity") if clip.get("opacity") is not None else 1.0) if is_drag else evaluate_clip_property(clip, "opacity", rel_t, 1.0)
            nx = float(clip.get("x") if clip.get("x") is not None else 0.5) if is_drag else evaluate_clip_property(clip, "x", rel_t, 0.5)
            ny = float(clip.get("y") if clip.get("y") is not None else 0.8) if is_drag else evaluate_clip_property(clip, "y", rel_t, 0.8)

            f_px = max(10, int(round(int(clip.get("font_size") or 44) * c_scale * scale_h)))
            font = STUDIO_TOKENS.ui_font(min(24, max(11, f_px)))
            font.setPixelSize(f_px)
            font.setBold(bool(clip.get("bold", True)))
            p.setFont(font)
            fm = p.fontMetrics()
            lines = txt.splitlines() or [txt]
            tw = max(fm.horizontalAdvance(ln) for ln in lines) + 20
            th = fm.lineSpacing() * len(lines) + 12

            cx = stage.x() + nx * stage.width()
            cy = stage.y() + ny * stage.height()
            box = QRectF(cx - tw / 2.0, cy - th / 2.0, tw, th)
            box.moveLeft(max(stage.left() + 4, min(stage.right() - box.width() - 4, box.left())))
            box.moveTop(max(stage.top() + 4, min(stage.bottom() - box.height() - 4, box.top())))
            self._text_rects[cid] = box

            p.save()
            p.setOpacity(max(0.05, min(1.0, c_opac)))
            bg = _qcolor(str(clip.get("bg_color") or "#00000099"), "#00000099")
            if bg.alpha() > 0:
                p.setBrush(QBrush(bg))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(box, 6, 6)

            fg = _qcolor(str(clip.get("color") or "#FFFFFF"), "#FFFFFF")
            p.setPen(fg)
            align_flag = {"left": Qt.AlignmentFlag.AlignLeft, "right": Qt.AlignmentFlag.AlignRight}.get(
                str(clip.get("align") or "center"), Qt.AlignmentFlag.AlignHCenter
            )
            p.drawText(box.adjusted(8, 4, -8, -4), int(align_flag | Qt.AlignmentFlag.AlignVCenter), txt)
            p.restore()

            if cid == self._selected_clip_id or is_drag:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(STUDIO_TOKENS.primary), 1.8, Qt.PenStyle.DashLine))
                p.drawRect(box.adjusted(-2, -2, 2, 2))
                p.setBrush(QColor(STUDIO_TOKENS.primary))
                p.setPen(Qt.PenStyle.NoPen)
                for pt in (box.topLeft(), box.topRight(), box.bottomLeft(), box.bottomRight()):
                    p.drawRect(QRectF(pt.x() - 3, pt.y() - 3, 6, 6))

        # Centered translucent Play icon overlay when paused
        self._play_btn_rect = QRectF()
        if not self._playing and self._frame_pixmap and not self._frame_pixmap.isNull():
            r = 24.0
            cx, cy = stage.center().x(), stage.center().y()
            self._play_btn_rect = QRectF(cx - r, cy - r, r * 2, r * 2)
            p.setBrush(QColor(16, 17, 20, 185))
            p.setPen(QPen(QColor(124, 92, 252, 160), 1.5))
            p.drawEllipse(self._play_btn_rect)
            play_pm = studio_icons.pixmap("play", "#FFFFFF", 18)
            p.drawPixmap(int(cx - 8), int(cy - 9), play_pm)

        if self._draft_badge:
            pill = QRectF(stage.left() + 8, stage.top() + 8, 114, 22)
            p.setBrush(QColor(124, 92, 252, 230))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(pill, 6, 6)
            p.setPen(QColor("#FFFFFF"))
            p.setFont(STUDIO_TOKENS.ui_font(11))
            p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), self._draft_badge)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            for cid, rect in reversed(list(self._text_rects.items())):
                if rect.contains(pos):
                    self._dragging_clip_id = cid
                    self._selected_clip_id = cid
                    self._drag_offset = pos - rect.center()
                    self.clipSelected.emit(cid)
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                    self.update()
                    return
            if not self._play_btn_rect.isNull() and self._play_btn_rect.contains(pos):
                self.playToggled.emit()
                return
            if self._stage_rect().contains(pos):
                self.playToggled.emit()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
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
        self.setCursor(
            Qt.CursorShape.OpenHandCursor
            if hovering
            else Qt.CursorShape.PointingHandCursor
            if self._stage_rect().contains(pos)
            else Qt.CursorShape.ArrowCursor
        )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging_clip_id:
            cid = self._dragging_clip_id
            self._dragging_clip_id = ""
            self.setCursor(Qt.CursorShape.ArrowCursor)
            for c in self._text_clips:
                if c["clip_id"] == cid:
                    self.textMoved.emit(cid, float(c.get("x", 0.5)), float(c.get("y", 0.8)))
                    break
            self.update()
            return
        super().mouseReleaseEvent(event)
