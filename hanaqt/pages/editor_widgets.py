"""HanaMedia AI Video Studio V3.0 — Editor Interactive Widget Exports.

Re-exports the Studio V3.0 Design-System-native components (`StudioAssetTile`,
`StudioPreviewCanvas`, `StudioTimelineView`) under their canonical widget names
so all callers and test suites remain 100% compatible.
"""
from __future__ import annotations

from ..studio.preview_and_tiles import StudioAssetTile as DraggableAssetTile
from ..studio.preview_and_tiles import StudioPreviewCanvas as PreviewCanvasWidget
from ..studio.timeline_widget import MIME_EDITOR_ITEM
from ..studio.timeline_widget import StudioTimelineView as TimelineCanvasWidget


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


__all__ = [
    "DraggableAssetTile",
    "MIME_EDITOR_ITEM",
    "PreviewCanvasWidget",
    "TimelineCanvasWidget",
    "format_short_time",
    "format_timecode",
]
