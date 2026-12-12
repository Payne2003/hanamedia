"""HanaMedia AI Video Studio V3.0 — Shared Timeline Controller & QAbstractListModel.

Inspired by Kdenlive (`timeline2`) & Shotcut QML model-view separation (100% original clean-room implementation):
- Bridges Python project state (`runner/editor/schema.py`) into Qt Quick / QML (`StudioTimeline.qml`)
  AND fallback `QPainter` canvas without duplicating business logic.
- Performs frame-accurate rounding (`1 / fps`), magnetic snapping, LOD waveform downsampling,
  and emits unified command intents (`move_clip`, `trim_clip`, `set_track_state`, etc.).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    Property,
    QAbstractListModel,
    QModelIndex,
    QObject,
    Qt,
    QUrl,
    Signal,
    Slot,
)

from .icon_manager import studio_icons
from .tokens import STUDIO_TOKENS


TRACK_META: dict[str, tuple[str, str, str]] = {
    "V1": ("film", "Video 1", "#38BDF8"),
    "V2": ("layers", "B-Roll / V2", "#22D3EE"),
    "A1": ("mic", "Thoại (A1)", "#34D399"),
    "A2": ("music", "Nhạc (A2)", "#10B981"),
    "T1": ("subtitles", "Phụ đề / Chữ", "#7C5CFC"),
    "FX1": ("sparkles", "Hiệu ứng / FX", "#F59E0B"),
}

CLIP_PALETTE: dict[str, tuple[str, str]] = {
    "video": ("#1B283E", "#38BDF8"),
    "image": ("#1B313C", "#22D3EE"),
    "audio_voice": ("#14332C", "#34D399"),
    "audio_music": ("#152E28", "#10B981"),
    "text": ("#271F45", "#9278FF"),
    "effect": ("#332514", "#F59E0B"),
}


class TimelineTrackModel(QAbstractListModel):
    """`QAbstractListModel` exposing multi-track data + precomputed clip geometry to QML."""

    TrackIdRole = Qt.ItemDataRole.UserRole + 1
    TrackNameRole = Qt.ItemDataRole.UserRole + 2
    TrackKindRole = Qt.ItemDataRole.UserRole + 3
    TrackIconUriRole = Qt.ItemDataRole.UserRole + 4
    TrackAccentRole = Qt.ItemDataRole.UserRole + 5
    LockedRole = Qt.ItemDataRole.UserRole + 6
    MutedRole = Qt.ItemDataRole.UserRole + 7
    VisibleRole = Qt.ItemDataRole.UserRole + 8
    LockIconUriRole = Qt.ItemDataRole.UserRole + 9
    MuteIconUriRole = Qt.ItemDataRole.UserRole + 10
    EyeIconUriRole = Qt.ItemDataRole.UserRole + 11
    ClipsRole = Qt.ItemDataRole.UserRole + 12

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def roleNames(self) -> dict[int, bytes]:
        return {
            self.TrackIdRole: b"trackId",
            self.TrackNameRole: b"trackName",
            self.TrackKindRole: b"trackKind",
            self.TrackIconUriRole: b"trackIconUri",
            self.TrackAccentRole: b"trackAccent",
            self.LockedRole: b"isLocked",
            self.MutedRole: b"isMuted",
            self.VisibleRole: b"isVisible",
            self.LockIconUriRole: b"lockIconUri",
            self.MuteIconUriRole: b"muteIconUri",
            self.EyeIconUriRole: b"eyeIconUri",
            self.ClipsRole: b"clipsList",
        }

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        mapping = {
            self.TrackIdRole: "trackId",
            self.TrackNameRole: "trackName",
            self.TrackKindRole: "trackKind",
            self.TrackIconUriRole: "trackIconUri",
            self.TrackAccentRole: "trackAccent",
            self.LockedRole: "isLocked",
            self.MutedRole: "isMuted",
            self.VisibleRole: "isVisible",
            self.LockIconUriRole: "lockIconUri",
            self.MuteIconUriRole: "muteIconUri",
            self.EyeIconUriRole: "eyeIconUri",
            self.ClipsRole: "clipsList",
        }
        key = mapping.get(role)
        return row.get(key) if key else None

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()


class TimelineController(QObject):
    """Unified controller synchronizing Python timeline state with QML & QPainter views."""

    # Signals consumed by QML property bindings
    stateChanged = Signal()
    playheadUpdated = Signal()
    geometryChanged = Signal()
    snapGuideChanged = Signal()

    # Intent signals consumed by `EditorPage` (dispatching unified `runner/editor/commands.py`)
    playheadChanged = Signal(float)
    selectionChanged = Signal(list)
    clipMoved = Signal(str, float, str)
    clipTrimmed = Signal(str, float, float)
    trackToggleLock = Signal(str, bool)
    trackToggleMute = Signal(str, bool)
    trackToggleVisible = Signal(str, bool)
    noteClicked = Signal(dict)
    contextMenuRequested = Signal(str, str, float, int, int)  # clip_id, track_id, time_sec, gx, gy

    HEADER_W = 176
    RULER_H = 26
    NOTES_H = 24

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.track_model = TimelineTrackModel(self)
        self.tracks: list[dict[str, Any]] = []
        self.assets_by_id: dict[str, dict[str, Any]] = {}
        self.notes: list[dict[str, Any]] = []
        self.highlights: list[dict[str, Any]] = []

        self._playhead: float = 0.0
        self._fps: float = 30.0
        self._px_per_sec: float = 76.0
        self._track_h: int = 46
        self._snap_enabled: bool = True
        self._ripple_enabled: bool = False
        self._snap_guide_x: float = -1.0
        self._vp_x: float = 0.0
        self._vp_w: float = 1920.0
        self.selected_ids: list[str] = []

        self._ruler_ticks: list[dict[str, Any]] = []
        self._notes_items: list[dict[str, Any]] = []
        self._highlight_items: list[dict[str, Any]] = []

    # ---- Qt Properties exposed to QML ----
    headerWidth = Property(int, lambda self: self.HEADER_W, constant=True)
    rulerHeight = Property(int, lambda self: self.RULER_H, constant=True)
    notesHeight = Property(int, lambda self: self.NOTES_H, constant=True)
    trackModel = Property(QObject, lambda self: self.track_model, constant=True)

    playhead = Property(float, lambda self: self._playhead, notify=playheadUpdated)
    playheadX = Property(float, lambda self: self.time_to_x(self._playhead), notify=playheadUpdated)
    pxPerSec = Property(float, lambda self: self._px_per_sec, notify=geometryChanged)
    trackHeight = Property(int, lambda self: self._track_h, notify=geometryChanged)
    totalWidth = Property(int, lambda self: self._calc_total_width(), notify=geometryChanged)
    totalHeight = Property(int, lambda self: self._calc_total_height(), notify=geometryChanged)
    snapGuideX = Property(float, lambda self: self._snap_guide_x, notify=snapGuideChanged)

    rulerTicks = Property("QVariantList", lambda self: self._ruler_ticks, notify=geometryChanged)
    notesList = Property("QVariantList", lambda self: self._notes_items, notify=stateChanged)
    highlightsList = Property("QVariantList", lambda self: self._highlight_items, notify=stateChanged)
    noteIconUri = Property(
        str,
        lambda self: studio_icons.svg_data_uri("bookmark", STUDIO_TOKENS.warning),
        constant=True,
    )

    # ---- Geometry & Time Helpers ----
    def max_duration(self) -> float:
        m = 10.0
        for t in self.tracks:
            for c in t.get("clips") or []:
                m = max(m, float(c.get("start") or 0.0) + float(c.get("duration") or 0.0))
        return m

    def _calc_total_width(self) -> int:
        return max(720, int(self.HEADER_W + (self.max_duration() + 12.0) * self._px_per_sec))

    def _calc_total_height(self) -> int:
        return self.RULER_H + self.NOTES_H + max(4, len(self.tracks)) * self._track_h + 12

    def time_to_x(self, sec: float) -> float:
        return float(self.HEADER_W) + max(0.0, float(sec)) * self._px_per_sec

    def x_to_time(self, x_px: float) -> float:
        raw = max(0.0, (float(x_px) - self.HEADER_W) / max(1.0, self._px_per_sec))
        # Frame-accurate rounding when zoomed in (>= 90 px/s)
        if self._px_per_sec >= 90.0 and self._fps > 0:
            frames = round(raw * self._fps)
            return round(frames / self._fps, 4)
        return round(raw, 3)

    def track_at_y(self, y_px: float) -> dict[str, Any] | None:
        top = self.RULER_H + self.NOTES_H
        if y_px < top:
            return None
        idx = int((y_px - top) // max(1, self._track_h))
        if 0 <= idx < len(self.tracks):
            return self.tracks[idx]
        return None

    def snap_time(self, candidate: float, exclude_clip_id: str = "") -> tuple[float, float]:
        if not self._snap_enabled:
            return max(0.0, round(candidate, 3)), -1.0
        tol_sec = 10.0 / max(1.0, self._px_per_sec)
        anchors = [0.0, self._playhead]
        for t in self.tracks:
            for c in t.get("clips") or []:
                if c.get("clip_id") == exclude_clip_id:
                    continue
                st = float(c.get("start") or 0.0)
                anchors.append(st)
                anchors.append(st + float(c.get("duration") or 0.0))
        best = candidate
        best_dist = tol_sec
        guide_x = -1.0
        for a in anchors:
            d = abs(candidate - a)
            if d < best_dist:
                best_dist = d
                best = a
                guide_x = self.time_to_x(a)
        return max(0.0, round(best, 3)), guide_x

    # ---- Python Setters ----
    def set_fps(self, fps: float) -> None:
        self._fps = max(15.0, min(60.0, float(fps or 30.0)))

    def set_snap_enabled(self, enabled: bool) -> None:
        self._snap_enabled = bool(enabled)

    def set_ripple_enabled(self, enabled: bool) -> None:
        self._ripple_enabled = bool(enabled)

    def set_track_height(self, height_px: int) -> None:
        clamped = max(34, min(68, int(height_px)))
        if clamped != self._track_h:
            self._track_h = clamped
            self._rebuild_models()
            self.geometryChanged.emit()

    def set_playhead(self, sec: float) -> None:
        val = max(0.0, float(sec or 0.0))
        if abs(val - self._playhead) > 1e-4:
            self._playhead = val
            self.playheadUpdated.emit()

    def set_zoom(self, px_per_sec: float) -> None:
        clamped = max(18.0, min(280.0, float(px_per_sec)))
        if abs(clamped - self._px_per_sec) > 0.05:
            self._px_per_sec = clamped
            self._rebuild_models()
            self.geometryChanged.emit()
            self.playheadUpdated.emit()

    def set_selected_ids(self, ids: list[str]) -> None:
        self.selected_ids = list(ids)
        self._rebuild_models()

    def set_data(
        self,
        tracks: list[dict[str, Any]],
        assets: list[dict[str, Any]],
        notes: list[dict[str, Any]] | None = None,
        highlights: list[dict[str, Any]] | None = None,
    ) -> None:
        self.tracks = tracks or []
        self.assets_by_id = {a["asset_id"]: a for a in (assets or []) if a.get("asset_id")}
        self.notes = notes or []
        self.highlights = highlights or []
        valid = {c["clip_id"] for t in self.tracks for c in (t.get("clips") or []) if c.get("clip_id")}
        self.selected_ids = [cid for cid in self.selected_ids if cid in valid]
        self._rebuild_models()
        self.geometryChanged.emit()
        self.stateChanged.emit()
        self.playheadUpdated.emit()

    def _downsample_waveform(self, wf: list[float], width_px: float) -> list[float]:
        if not wf:
            return []
        target_bars = max(6, min(96, int(width_px / 4.0)))
        n = len(wf)
        return [round(float(wf[int(i * n / target_bars) % n]), 3) for i in range(target_bars)]

    @Slot(float, float)
    def updateViewport(self, scroll_x: float, view_w: float) -> None:
        sx = max(0.0, float(scroll_x or 0.0))
        vw = max(320.0, float(view_w or 1920.0))
        if abs(sx - self._vp_x) > 180.0 or abs(vw - self._vp_w) > 120.0:
            self._vp_x = sx
            self._vp_w = vw
            self._rebuild_models()
            self.geometryChanged.emit()

    def _rebuild_models(self) -> None:
        vp_min = max(0.0, self._vp_x - 450.0)
        vp_max = self._vp_x + max(1200.0, self._vp_w) + 450.0

        # 1. Ruler ticks (virtualized to active viewport window)
        step = 1.0
        for cand in (0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0):
            if cand * self._px_per_sec >= 64.0:
                step = cand
                break
        min_sec = max(0.0, int(vp_min / max(1.0, self._px_per_sec) / step) * step)
        max_sec = min(self.x_to_time(self._calc_total_width()) + step, (vp_max / max(1.0, self._px_per_sec)) + step)
        ticks: list[dict[str, Any]] = []
        t_cur = round(min_sec, 3)
        while t_cur <= max_sec:
            lbl = f"{int(t_cur)//60:02d}:{int(t_cur)%60:02d}" if step >= 1.0 else f"{t_cur:.1f}s"
            ticks.append({"xPx": round(float(t_cur) * self._px_per_sec, 1), "label": lbl})
            t_cur = round(t_cur + step, 3)
        self._ruler_ticks = ticks

        # 2. Notes & AI Highlights (relative to track lane x = 0 at HEADER_W)
        self._notes_items = [
            {
                "noteId": str(n.get("note_id") or ""),
                "timecode": float(n.get("timecode") or 0.0),
                "xPx": round(float(n.get("timecode") or 0.0) * self._px_per_sec, 1),
                "text": str(n.get("text") or ""),
                "resolved": bool(n.get("resolved")),
            }
            for n in self.notes
        ]
        self._highlight_items = [
            {
                "timecode": float(h.get("timecode") or 0.0),
                "xPx": round(float(h.get("timecode") or 0.0) * self._px_per_sec, 1),
                "label": str(h.get("label") or ""),
            }
            for h in self.highlights
        ]

        # 3. Track rows + virtualized clip items
        sel_set = set(self.selected_ids)
        rows: list[dict[str, Any]] = []
        for tr in self.tracks:
            tid = str(tr.get("id") or "")
            kind = str(tr.get("kind") or "video")
            default_icon = {"video": "film", "audio": "audio-waveform", "text": "subtitles", "effect": "sparkles"}.get(kind, "film")
            ic_name, default_lbl, accent = TRACK_META.get(tid, (default_icon, str(tr.get("name") or tid)[:14], "#9297A3"))
            locked = bool(tr.get("locked"))
            muted = bool(tr.get("muted"))
            visible = tr.get("visible", True) is not False

            clips_out: list[dict[str, Any]] = []
            for c in tr.get("clips") or []:
                cid = str(c.get("clip_id") or "")
                ckind = str(c.get("kind") or kind)
                st = float(c.get("start") or 0.0)
                dur = max(0.05, float(c.get("duration") or 0.5))
                w_px = max(14.0, round(dur * self._px_per_sec, 1))
                x_px = round(st * self._px_per_sec, 1)
                if cid not in sel_set and (x_px + w_px < vp_min or x_px > vp_max):
                    continue

                pal_key = ("audio_music" if tid == "A2" else "audio_voice") if ckind == "audio" else ckind
                fill_col, acc_col = CLIP_PALETTE.get(pal_key, ("#22252E", "#9297A3"))
                asset = self.assets_by_id.get(str(c.get("asset_id") or "")) or {}
                thumb_path = str(asset.get("thumbnail_path") or "")
                thumb_uri = QUrl.fromLocalFile(thumb_path).toString() if (thumb_path and Path(thumb_path).is_file()) else ""
                wf = self._downsample_waveform(asset.get("waveform") or [], w_px) if ckind == "audio" else []

                lbl = str(c.get("text") if ckind == "text" else (c.get("name") or ckind))
                if ckind == "audio":
                    lbl = f"{lbl} ({float(c.get('volume_db') or 0.0):+.0f} dB)"

                kf_offsets = sorted({
                    round(min(w_px - 6.0, max(4.0, float(k.get("offset") or 0.0) * self._px_per_sec)), 1)
                    for k in (c.get("keyframes") or [])
                    if isinstance(k, dict)
                })
                clips_out.append({
                    "clipId": cid,
                    "trackId": tid,
                    "kind": ckind,
                    "label": lbl[:52],
                    "startSec": st,
                    "durationSec": dur,
                    "xPx": x_px,
                    "widthPx": w_px,
                    "fillColor": fill_col,
                    "accentColor": acc_col,
                    "thumbUri": thumb_uri,
                    "waveform": wf,
                    "isSelected": cid in sel_set,
                    "isMuted": bool(c.get("muted")) or muted or not visible,
                    "isLocked": locked,
                    "keyframes": kf_offsets,
                })

            rows.append({
                "trackId": tid,
                "trackName": default_lbl,
                "trackKind": kind,
                "trackIconUri": studio_icons.svg_data_uri(ic_name, accent),
                "trackAccent": accent,
                "isLocked": locked,
                "isMuted": muted,
                "isVisible": visible,
                "lockIconUri": studio_icons.svg_data_uri(
                    "lock" if locked else "unlock",
                    STUDIO_TOKENS.error if locked else STUDIO_TOKENS.text_secondary,
                ),
                "muteIconUri": studio_icons.svg_data_uri(
                    "volume-x" if muted else "volume-2",
                    STUDIO_TOKENS.warning if muted else STUDIO_TOKENS.text_secondary,
                ),
                "eyeIconUri": studio_icons.svg_data_uri(
                    "eye" if visible else "eye-off",
                    STUDIO_TOKENS.text_secondary if visible else STUDIO_TOKENS.text_disabled,
                ),
                "clipsList": clips_out,
            })

        self.track_model.set_rows(rows)

    # ---- QML Invokable Slots ----
    @Slot(float)
    def scrubLaneX(self, lane_x_px: float) -> None:
        sec = self.x_to_time(self.HEADER_W + max(0.0, float(lane_x_px)))
        self.set_playhead(sec)
        self.playheadChanged.emit(self._playhead)

    @Slot(str, bool)
    def selectClip(self, clip_id: str, toggle_multi: bool = False) -> None:
        cid = str(clip_id or "")
        if not cid:
            return
        if toggle_multi:
            if cid in self.selected_ids:
                self.selected_ids.remove(cid)
            else:
                self.selected_ids.append(cid)
        else:
            if cid not in self.selected_ids:
                self.selected_ids = [cid]
        self._rebuild_models()
        self.selectionChanged.emit(list(self.selected_ids))

    @Slot()
    def clearSelection(self) -> None:
        if self.selected_ids:
            self.selected_ids = []
            self._rebuild_models()
            self.selectionChanged.emit([])

    @Slot(str)
    def toggleLock(self, track_id: str) -> None:
        tr = next((t for t in self.tracks if t.get("id") == track_id), None)
        if tr is not None:
            self.trackToggleLock.emit(track_id, not bool(tr.get("locked")))

    @Slot(str)
    def toggleMute(self, track_id: str) -> None:
        tr = next((t for t in self.tracks if t.get("id") == track_id), None)
        if tr is not None:
            self.trackToggleMute.emit(track_id, not bool(tr.get("muted")))

    @Slot(str)
    def toggleVisible(self, track_id: str) -> None:
        tr = next((t for t in self.tracks if t.get("id") == track_id), None)
        if tr is not None:
            cur = tr.get("visible", True) is not False
            self.trackToggleVisible.emit(track_id, not cur)

    @Slot(str)
    def clickNote(self, note_id: str) -> None:
        note = next((n for n in self.notes if str(n.get("note_id")) == note_id), None)
        if note is not None:
            tc = float(note.get("timecode") or 0.0)
            self.set_playhead(tc)
            self.playheadChanged.emit(tc)
            self.noteClicked.emit(note)

    @Slot(str, float, result=float)
    def computeSnappedLaneX(self, clip_id: str, candidate_lane_x: float) -> float:
        cand_sec = max(0.0, float(candidate_lane_x) / max(1.0, self._px_per_sec))
        snapped_sec, guide_x = self.snap_time(cand_sec, exclude_clip_id=clip_id)
        new_guide = (guide_x - self.HEADER_W) if guide_x >= self.HEADER_W else -1.0
        if abs(new_guide - self._snap_guide_x) > 0.5:
            self._snap_guide_x = new_guide
            self.snapGuideChanged.emit()
        return round(snapped_sec * self._px_per_sec, 1)

    @Slot()
    def clearSnapGuide(self) -> None:
        if self._snap_guide_x >= 0.0:
            self._snap_guide_x = -1.0
            self.snapGuideChanged.emit()

    @Slot(str, float, float)
    def commitMoveFromQml(self, clip_id: str, new_lane_x: float, track_index_float: float) -> None:
        self.clearSnapGuide()
        new_sec, _ = self.snap_time(max(0.0, float(new_lane_x) / max(1.0, self._px_per_sec)), exclude_clip_id=clip_id)
        idx = max(0, min(len(self.tracks) - 1, int(round(track_index_float)))) if self.tracks else 0
        target_tid = self.tracks[idx]["id"] if self.tracks else "V1"
        self.clipMoved.emit(clip_id, new_sec, target_tid)

    @Slot(str, float, float)
    def commitTrimFromQml(self, clip_id: str, new_lane_x: float, new_width_px: float) -> None:
        self.clearSnapGuide()
        new_start, _ = self.snap_time(max(0.0, float(new_lane_x) / max(1.0, self._px_per_sec)), exclude_clip_id=clip_id)
        new_dur = max(0.05, round(float(new_width_px) / max(1.0, self._px_per_sec), 3))
        self.clipTrimmed.emit(clip_id, new_start, new_dur)

    @Slot(str, str, float, int, int)
    def requestContextMenu(self, clip_id: str, track_id: str, lane_x_px: float, global_x: int, global_y: int) -> None:
        sec = max(0.0, round(float(lane_x_px) / max(1.0, self._px_per_sec), 3))
        self.contextMenuRequested.emit(clip_id, track_id, sec, int(global_x), int(global_y))
