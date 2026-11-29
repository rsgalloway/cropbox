"""Stacked tracks with a shared playhead and draggable clip edges."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple, TypedDict, Union

from PySide6.QtCore import QPoint, QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QScrollBar, QStyle, QToolButton, QWidget

from cropbox.models.project import Project, Track


class DropItem(TypedDict, total=False):
    """Tentative media metadata populated asynchronously during a drag."""

    path: Path
    duration: Optional[float]
    invalid: bool
    image: QImage


ThumbnailStrip = Tuple[int, float, float, List[Optional[QImage]]]
ClipDrag = Tuple[Track, str, float, float, float, float, float]
PanDrag = Tuple[float, float, float, Qt.MouseButton]


class TrackTimeline(QWidget):
    """Paint and manipulate a shared time ruler with independently scrolling tracks."""

    playRequested = Signal()
    stepRequested = Signal(int)
    mediaHovered = Signal(object)
    mediaLeft = Signal()
    mediaDropped = Signal(object, float)
    geometryChanged = Signal()
    viewChanged = Signal()
    selected = Signal(str)
    changed = Signal()
    trimChanged = Signal()
    seekRequested = Signal(float)
    LABEL_WIDTH = 170
    RULER_HEIGHT = 50
    ROW_HEIGHT = 56

    def __init__(self, project: Project, parent: Optional[QWidget] = None) -> None:
        """Create timeline interaction state, fixed playback controls, and scrollbars."""
        super().__init__(parent)
        self.project = project
        self.drop_items: List[DropItem] = []
        self.drop_start = 0.0
        self.setAcceptDrops(True)
        self.selected_id: Optional[str] = None
        self.position = 0.0
        self._global_drag: Optional[str] = None
        self._drag: Optional[ClipDrag] = None
        self._pan: Optional[PanDrag] = None
        self._pan_moved = False
        self._seeking = False
        self._view: Optional[Tuple[float, float]] = None
        self._selected_edge: Optional[str] = None
        self._show_frames = False
        self._annotations = True
        self.thumbnails: Dict[str, ThumbnailStrip] = {}
        self.setMinimumWidth(500)
        self.setMouseTracking(True)
        self.setToolTip(
            "Drag the top ruler to scrub. Drag the trim row or empty timeline to pan. Middle-drag anywhere to pan. Drag clip edges to trim."
        )
        self.play_button = QToolButton(self)
        for button, x, icon, tip, callback in (
            (
                QToolButton(self),
                4,
                QStyle.SP_MediaSkipBackward,
                "Previous frame",
                lambda: self.stepRequested.emit(-1),
            ),
            (
                self.play_button,
                29,
                QStyle.SP_MediaPlay,
                "Play / pause (Space)",
                self.playRequested.emit,
            ),
            (
                QToolButton(self),
                54,
                QStyle.SP_MediaSkipForward,
                "Next frame",
                lambda: self.stepRequested.emit(1),
            ),
        ):
            button.setGeometry(x, 1, 24, 23)
            button.setIcon(self.style().standardIcon(icon))
            button.setToolTip(tip)
            button.setAutoRaise(True)
            button.clicked.connect(callback)
        self.vertical_scrollbar = QScrollBar(Qt.Vertical, self)
        self.horizontal_scrollbar = QScrollBar(Qt.Horizontal, self)
        self.vertical_scrollbar.valueChanged.connect(lambda value: self.update())
        self.horizontal_scrollbar.valueChanged.connect(self._scroll_horizontal)
        self.viewChanged.connect(self._sync_scrollbars)
        self.refresh()

    def content_width(self) -> int:
        """Return drawable width excluding a visible vertical scrollbar, in pixels."""
        return self.width() - (
            self.vertical_scrollbar.sizeHint().width()
            if not self.vertical_scrollbar.isHidden()
            else 0
        )

    def tracks_bottom(self) -> int:
        """Return the bottom of the track viewport above the horizontal scrollbar."""
        return self.height() - (
            self.horizontal_scrollbar.sizeHint().height()
            if not self.horizontal_scrollbar.isHidden()
            else 0
        )

    def row_y(self, row: int) -> int:
        """Map a track index to widget pixels, accounting for ghosts and vertical scrolling."""
        return (
            self.RULER_HEIGHT
            + (row + len(self.drop_items)) * self.ROW_HEIGHT
            - self.vertical_scrollbar.value()
        )

    def row_at(self, y: float) -> int:
        """Map widget y to a track index, accounting for ghosts and vertical scrolling."""
        return int(
            (y - self.RULER_HEIGHT + self.vertical_scrollbar.value()) // self.ROW_HEIGHT
        ) - len(self.drop_items)

    def refresh(self) -> None:
        """Recompute scroll limits and repaint after track or geometry changes."""
        self.setMinimumHeight(150)
        self._sync_scrollbars()
        self.update()

    def _sync_scrollbars(self) -> None:
        """Synchronize pixel-based track scrolling and millisecond-based time scrolling."""
        span = self.span()
        start = self.view_start()
        extent = max(
            1.0,
            max(
                (t.start - t.source_in + self.source_duration(t) for t in self.project.tracks),
                default=0.0,
            )
            * 1.15,
        )
        horizontal = self.horizontal_scrollbar
        vertical = self.vertical_scrollbar
        horizontal.setVisible(start > 0 or span < extent - 0.001)
        bar_height = horizontal.sizeHint().height() if not horizontal.isHidden() else 0
        available = max(1, self.height() - self.RULER_HEIGHT - bar_height)
        total = max(1, len(self.project.tracks) + len(self.drop_items)) * self.ROW_HEIGHT
        vertical.setVisible(total > available)
        bar_width = vertical.sizeHint().width() if not vertical.isHidden() else 0
        vertical.setGeometry(self.width() - bar_width, self.RULER_HEIGHT, bar_width, available)
        vertical.setPageStep(available)
        vertical.setSingleStep(self.ROW_HEIGHT)
        vertical.setRange(0, max(0, total - available))
        horizontal.setGeometry(
            self.LABEL_WIDTH,
            self.height() - bar_height,
            max(1, self.width() - self.LABEL_WIDTH - bar_width),
            bar_height,
        )
        with QSignalBlocker(horizontal):
            horizontal.setRange(0, max(0, round((max(extent, start + span) - span) * 1000)))
            horizontal.setPageStep(max(1, round(span * 1000)))
            horizontal.setSingleStep(max(1, round(span * 100)))
            horizontal.setValue(round(start * 1000))

    def _scroll_horizontal(self, value: int) -> None:
        """Move the viewport start in milliseconds while preserving its duration."""
        self.set_view_range(value, value + round(self.span() * 1000))

    def span(self) -> float:
        """Return the visible time span in seconds, frozen during clip drags."""
        if self._drag:
            return self._drag[-1]
        if self._view is not None:
            return self._view[1] - self._view[0]
        if not self.project.tracks and self.drop_items:
            return max(1.0, sum(item["duration"] or 0 for item in self.drop_items) * 1.15)
        return max(
            1.0,
            max(
                (t.start - t.source_in + self.source_duration(t) for t in self.project.tracks),
                default=0.0,
            )
            * 1.15,
        )

    def time_x(self, seconds: float) -> float:
        """Map project seconds to a horizontal widget coordinate."""
        return self.LABEL_WIDTH + (seconds - self.view_start()) / self.span() * max(
            1, self.content_width() - self.LABEL_WIDTH - 12
        )

    def x_time(self, x: float) -> float:
        """Map a horizontal widget coordinate to nonnegative project seconds."""
        return max(
            0.0,
            self.view_start()
            + (x - self.LABEL_WIDTH)
            * self.span()
            / max(1, self.content_width() - self.LABEL_WIDTH - 12),
        )

    def clip_rect(self, row: int, track: Track) -> QRectF:
        """Return the visible trimmed clip bounds in widget coordinates."""
        return QRectF(
            self.time_x(track.start),
            self.row_y(row) + 6,
            self.time_x(track.end) - self.time_x(track.start),
            self.ROW_HEIGHT - 12,
        )

    @staticmethod
    def source_duration(track: Track) -> float:
        """Return full-source seconds, with a minimum five-second still-image span."""
        assert track.source_out is not None
        return max(track.source_out, 5.0) if track.media.is_still_image else track.media.duration

    def source_rect(self, row: int, track: Track) -> QRectF:
        """Return the full source strip bounds before the clip's in/out trims."""
        origin = track.start - track.source_in
        return QRectF(
            self.time_x(origin),
            self.row_y(row) + 6,
            self.time_x(origin + self.source_duration(track)) - self.time_x(origin),
            self.ROW_HEIGHT - 12,
        )

    def track_at(self, pos: Union[QPoint, QPointF]) -> Optional[Track]:
        """Hit-test a label or source strip within the scrolling track viewport."""
        if not self.RULER_HEIGHT <= pos.y() < self.tracks_bottom():
            return None
        row = self.row_at(pos.y())
        if 0 <= row < len(self.project.tracks):
            track = self.project.tracks[row]
            if pos.x() < self.LABEL_WIDTH or self.source_rect(row, track).contains(pos):
                return track
        return None

    def set_thumbnail(self, track_id: str, job: int, index: int, image: QImage) -> None:
        """Apply an image only when its track, job token, and slot are still current."""
        entry = self.thumbnails.get(track_id)
        if entry is None or entry[0] != job or not 0 <= index < len(entry[3]):
            return
        entry[3][index] = image
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Refresh scrollbar geometry and notify thumbnail consumers of viewport changes."""
        super().resizeEvent(event)
        self._sync_scrollbars()
        self.geometryChanged.emit()

    def global_trim_rect(self) -> QRectF:
        """Return the fixed-header rectangle for the global playback/export range."""
        start, end = self.project.trim_range
        return QRectF(self.time_x(start), 27, self.time_x(end) - self.time_x(start), 17)

    def global_edge_at(self, pos: Union[QPoint, QPointF]) -> Optional[str]:
        """Hit-test global trim handles using a wider grab area than the painted line."""
        if self.project.duration <= 0 or not 24 <= pos.y() < self.RULER_HEIGHT:
            return None
        rect = self.global_trim_rect()
        distances = [
            (abs(pos.x() - rect.left()), "global_in"),
            (abs(pos.x() - rect.right()), "global_out"),
        ]
        distance, edge = min(distances)
        return edge if distance <= 9 else None

    def move_global_edge(self, edge: str, seconds: float) -> None:
        """Move a global bound in seconds while preserving at least one frame."""
        start, end = self.project.trim_range
        minimum = min(self.project.duration, 1 / self.project.fps)
        if edge == "global_in":
            start = max(0.0, min(seconds, end - minimum))
        else:
            end = min(self.project.duration, max(seconds, start + minimum))
        if end > start:
            self.project.set_trim(start, end)
            self.trimChanged.emit()
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint the fixed ruler, clipped scrolling tracks, drop previews, and playhead."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#171c24"))
        painter.setPen(QColor("#aeb8c7"))
        readout = (
            str(round(self.position * self.project.fps))
            if self._show_frames
            else f"{self.position:.3f}s"
        )
        painter.drawText(QRectF(82, 0, self.LABEL_WIDTH - 84, 24), Qt.AlignVCenter, readout)
        for tick in range(11):
            seconds = self.view_start() + self.span() * tick / 10
            x = self.time_x(seconds)
            painter.setPen(QColor("#aeb8c7"))
            painter.drawText(
                QRectF(x + 3, 0, 80, 24),
                Qt.AlignVCenter,
                str(round(seconds * self.project.fps)) if self._show_frames else f"{seconds:.1f}s",
            )
            painter.setPen(QColor("#303846"))
            painter.drawLine(int(x), self.RULER_HEIGHT, int(x), self.height())
        if self.project.duration > 0:
            painter.save()
            painter.setClipRect(QRectF(self.LABEL_WIDTH - 4, 24, self.content_width(), 24))
            rect = self.global_trim_rect()
            painter.fillRect(rect, QColor("#52604a"))
            for x in (rect.left(), rect.right()):
                painter.fillRect(QRectF(x - 1.5, rect.top(), 3, rect.height()), QColor("#ffd84d"))
            painter.restore()
            painter.setPen(QColor("#aeb8c7"))

        painter.save()
        painter.setClipRect(
            QRectF(
                0,
                self.RULER_HEIGHT,
                self.content_width(),
                max(0, self.tracks_bottom() - self.RULER_HEIGHT),
            )
        )
        for row, track in enumerate(self.project.tracks):
            y = self.row_y(row)
            selected = track.id == self.selected_id
            painter.fillRect(
                QRectF(0, y, self.LABEL_WIDTH - 2, self.ROW_HEIGHT),
                QColor("#354359" if selected else "#171c24"),
            )
            painter.setPen(QColor("#8995a5"))
            painter.drawText(QRectF(3, y, 18, self.ROW_HEIGHT), Qt.AlignCenter, "⠿")
            painter.setPen(QColor("#f0f3f8"))
            name = painter.fontMetrics().elidedText(
                track.media.path.name, Qt.ElideRight, self.LABEL_WIDTH - 32
            )
            flags = "Hidden" if not track.enabled else ("Muted" if track.muted else "")
            painter.drawText(
                QRectF(
                    25,
                    y + 4 if flags else y,
                    self.LABEL_WIDTH - 30,
                    23 if flags else self.ROW_HEIGHT,
                ),
                Qt.AlignVCenter,
                name,
            )
            painter.setPen(QColor("#aeb8c7"))
            painter.drawText(QRectF(25, y + 27, self.LABEL_WIDTH - 30, 22), Qt.AlignVCenter, flags)
            source = self.source_rect(row, track)
            clip = self.clip_rect(row, track)
            painter.save()
            painter.setClipRect(
                QRectF(
                    self.LABEL_WIDTH, y, self.content_width() - self.LABEL_WIDTH, self.ROW_HEIGHT
                ),
                Qt.IntersectClip,
            )
            painter.fillRect(source, QColor("#293342"))
            entry = self.thumbnails.get(track.id)
            if entry:
                _, start, end, images = entry
                step = (end - start) / len(images)
                origin = track.start - track.source_in
                for index, image in enumerate(images):
                    if image is not None and not image.isNull():
                        left = self.time_x(origin + start + index * step)
                        right = self.time_x(origin + start + (index + 1) * step)
                        painter.drawImage(
                            QRectF(left, source.top(), right - left, source.height()), image
                        )
            shade = QColor(0, 0, 0, 175)
            painter.fillRect(
                QRectF(
                    source.left(),
                    source.top(),
                    max(0, clip.left() - source.left()),
                    source.height(),
                ),
                shade,
            )
            painter.fillRect(
                QRectF(
                    clip.right(),
                    source.top(),
                    max(0, source.right() - clip.right()),
                    source.height(),
                ),
                shade,
            )
            if not track.enabled:
                painter.fillRect(source, shade)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#485465"), 1))
            painter.drawRect(source)
            color = QColor("#ffd84d" if selected else "#b6c6d8")
            painter.setPen(QPen(color, 2))
            painter.drawRect(clip)
            for x in (clip.left(), clip.right()):
                painter.fillRect(QRectF(x - 3, clip.top(), 6, clip.height()), color)
            if selected and self._annotations:
                painter.setPen(QColor("#ffffff"))
                label = f"In {track.source_in:.2f}s   Out {track.source_out:.2f}s"
                width = min(clip.width() - 16, painter.fontMetrics().horizontalAdvance(label) + 8)
                if width > 30:
                    label_rect = QRectF(clip.left() + 8, clip.top() + 4, width, 20)
                    painter.fillRect(label_rect, QColor(0, 0, 0, 160))
                    painter.drawText(label_rect, Qt.AlignCenter, label)
            painter.restore()
        if self.drop_items:
            start = self.drop_start
            for row, item in enumerate(self.drop_items):
                y = self.RULER_HEIGHT + row * self.ROW_HEIGHT + 6 - self.vertical_scrollbar.value()
                duration = item["duration"]
                width = self.time_x(start + duration) - self.time_x(start) if duration else 120
                rect = QRectF(self.time_x(start), y, max(12, width), self.ROW_HEIGHT - 12)
                painter.save()
                painter.setClipRect(
                    QRectF(
                        self.LABEL_WIDTH, y, self.content_width() - self.LABEL_WIDTH, rect.height()
                    ),
                    Qt.IntersectClip,
                )
                painter.setOpacity(0.65)
                painter.fillRect(rect, QColor("#416b88"))
                image = item.get("image")
                if image is not None and not image.isNull():
                    for x in range(
                        int(max(rect.left(), self.LABEL_WIDTH)),
                        int(min(rect.right(), self.content_width())),
                        84,
                    ):
                        painter.drawImage(
                            QRectF(x, y, min(84, rect.right() - x), rect.height()), image
                        )
                painter.setOpacity(1)
                painter.setPen(QPen(QColor("#9bd9ff"), 2, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(rect)
                painter.restore()
                painter.setPen(QColor("#9bd9ff"))
                name = painter.fontMetrics().elidedText(
                    item["path"].name, Qt.ElideRight, self.LABEL_WIDTH - 20
                )
                painter.drawText(QRectF(10, y, self.LABEL_WIDTH - 20, 22), Qt.AlignVCenter, name)
                label = (
                    "Unsupported media"
                    if item.get("invalid")
                    else (f"{duration:.2f}s · Drop to add" if duration else "Loading…")
                )
                painter.drawText(
                    QRectF(10, y + 22, self.LABEL_WIDTH - 20, 22), Qt.AlignVCenter, label
                )
                start += duration or 0
        painter.restore()
        painter.setClipRect(
            QRectF(
                self.LABEL_WIDTH, 0, self.content_width() - self.LABEL_WIDTH, self.tracks_bottom()
            )
        )
        painter.setPen(QPen(QColor("#ffb85c"), 2))
        x = int(self.time_x(self.position))
        painter.drawLine(x, 0, x, self.height())
        if not self.project.tracks and not self.drop_items:
            painter.setClipping(False)
            painter.setPen(QColor("#b6c0cf"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Drop media here to add tracks")

    def _begin_pan(self, event: QMouseEvent) -> None:
        """Capture viewport and pointer origins for a horizontal pan gesture."""
        self._pan = (event.position().x(), self.view_start(), self.span(), event.button())
        self._pan_moved = False
        self.setCursor(Qt.ClosedHandCursor)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Start scrubbing, trimming, panning, clip movement, or track reordering."""
        if event.button() == Qt.MiddleButton:
            self._begin_pan(event)
            return
        if event.button() != Qt.LeftButton:
            return
        x, y = event.position().x(), event.position().y()
        if y < 24:
            self._seeking = True
            self.seekRequested.emit(min(self.x_time(x), self.project.duration))
            return
        edge = self.global_edge_at(event.position())
        if edge:
            self._global_drag = edge
            self._selected_edge = edge
            return
        if y < self.RULER_HEIGHT:
            self._begin_pan(event)
            return
        row = self.row_at(y)
        if not 0 <= row < len(self.project.tracks):
            self._begin_pan(event)
            return
        track = self.project.tracks[row]
        assert track.source_out is not None
        self.selected_id = track.id
        self.selected.emit(track.id)
        rect = self.clip_rect(row, track)
        if x < 24:
            self._drag = (
                track,
                "reorder",
                x,
                track.start,
                track.source_in,
                track.source_out,
                self.span(),
            )
        elif rect.adjusted(-5, 0, 5, 0).contains(event.position()) and x >= self.LABEL_WIDTH:
            mode = "move"
            if abs(x - rect.left()) <= 8:
                mode = "in"
            elif abs(x - rect.right()) <= 8:
                mode = "out"
            self._selected_edge = mode if mode in {"in", "out"} else None
            self._drag = (
                track,
                mode,
                x,
                track.start,
                track.source_in,
                track.source_out,
                self.span(),
            )
        elif x >= self.LABEL_WIDTH:
            self._begin_pan(event)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Update the active gesture or show the cursor for the hovered handle."""
        if self._pan is not None:
            x, start, span, button = self._pan
            delta = event.position().x() - x
            if abs(delta) >= 4:
                self._pan_moved = True
            if self._pan_moved:
                left = max(
                    0.0, start - delta * span / max(1, self.content_width() - self.LABEL_WIDTH - 12)
                )
                self.set_view_range(round(left * 1000), round((left + span) * 1000))
            return
        if self._global_drag:
            self.move_global_edge(self._global_drag, self.x_time(event.position().x()))
            return
        if self.global_edge_at(event.position()):
            self.setCursor(Qt.SizeHorCursor)
            if not self._drag and not self._seeking:
                return
        if self._seeking:
            self.seekRequested.emit(min(self.x_time(event.position().x()), self.project.duration))
            return
        if self._drag is None:
            track = self.track_at(event.position())
            if track:
                row = self.project.tracks.index(track)
                rect = self.clip_rect(row, track)
                if event.position().x() < 24:
                    self.setCursor(Qt.OpenHandCursor)
                elif (
                    min(
                        abs(event.position().x() - rect.left()),
                        abs(event.position().x() - rect.right()),
                    )
                    <= 8
                ):
                    self.setCursor(Qt.SizeHorCursor)
                else:
                    self.setCursor(Qt.ArrowCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return
        track, mode, x, start, source_in, source_out, span = self._drag
        delta = (
            (event.position().x() - x) * span / max(1, self.content_width() - self.LABEL_WIDTH - 12)
        )
        minimum = min(1.0 / self.project.fps, track.duration)
        if mode == "reorder":
            target = max(
                0,
                min(
                    len(self.project.tracks) - 1,
                    self.row_at(event.position().y()),
                ),
            )
            index = self.project.tracks.index(track)
            if target != index:
                self.project.tracks.pop(index)
                self.project.tracks.insert(target, track)
                self.changed.emit()
            self.setCursor(Qt.ClosedHandCursor)
        elif mode == "move":
            track.start = max(0.0, start + delta)
        elif mode == "in":
            delta = min(max(delta, -source_in, -start), source_out - source_in - minimum)
            track.source_in = source_in + delta
            track.start = start + delta
        else:
            track.source_out = min(
                (
                    max(source_out + delta, source_in + minimum)
                    if track.media.is_still_image
                    else track.media.duration
                ),
                max(source_in + minimum, source_out + delta),
            )
        self.changed.emit()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Finish a gesture, interpreting an unmoved background click as a seek."""
        if self._pan is not None:
            if not self._pan_moved and self._pan[3] == Qt.LeftButton:
                self.seekRequested.emit(
                    min(self.x_time(event.position().x()), self.project.duration)
                )
            self._pan = None
            self.setCursor(Qt.ArrowCursor)
        self._global_drag = None
        self._seeking = False
        self._drag = None
        self.update()

    def view_start(self) -> float:
        """Return the viewport's left edge in project seconds."""
        return self._view[0] if self._view is not None else 0.0

    def view_range(self) -> Tuple[int, int]:
        """Return viewport bounds in milliseconds for UI and session persistence."""
        start = self.view_start()
        return round(start * 1000), round((start + self.span()) * 1000)

    def set_view_range(self, start_ms: int, end_ms: int) -> bool:
        """Set nonnegative millisecond bounds spanning at least one frame."""
        if start_ms < 0 or end_ms - start_ms < 1000 / self.project.fps:
            return False
        self._view = (start_ms / 1000, end_ms / 1000)
        self.viewChanged.emit()
        self.update()
        return True

    def reset_view_range(self) -> None:
        """Restore automatic fitting to the full source extent."""
        self._view = None
        self.viewChanged.emit()
        self.update()

    def pan_view(self, seconds: float) -> None:
        """Shift the viewport by seconds without changing zoom or edit timing."""
        span = self.span()
        start = max(0, self.view_start() + seconds)
        self.set_view_range(round(start * 1000), round((start + span) * 1000))

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Zoom around the pointer, or pan horizontally with Shift held."""
        if event.modifiers() & Qt.ShiftModifier:
            self.pan_view((-1 if event.angleDelta().y() > 0 else 1) * self.span() * 0.1)
        else:
            anchor = self.x_time(event.position().x())
            ratio = (anchor - self.view_start()) / self.span()
            span = max(
                1 / self.project.fps, self.span() * (0.8 if event.angleDelta().y() > 0 else 1.25)
            )
            start = max(0, anchor - ratio * span)
            self.set_view_range(round(start * 1000), round((start + span) * 1000))
        event.accept()

    def set_annotations_visible(self, visible: bool) -> None:
        """Toggle clip in/out text without affecting trim geometry."""
        self._annotations = visible
        self.update()

    def set_show_frame_values(self, visible: bool) -> None:
        """Choose frame numbers or seconds for ruler and playhead readouts."""
        self._show_frames = visible
        self.update()

    def nudge_trim(self, direction: int) -> None:
        """Move the last selected source or global trim handle by one signed frame."""
        if self._selected_edge is not None and self._selected_edge in {"global_in", "global_out"}:
            start, end = self.project.trim_range
            value = start if self._selected_edge == "global_in" else end
            self.move_global_edge(self._selected_edge, value + direction / self.project.fps)
            return
        track = next((t for t in self.project.tracks if t.id == self.selected_id), None)
        if track is None or self._selected_edge is None:
            return
        assert track.source_out is not None
        delta = direction / (track.media.frame_rate or self.project.fps)
        if self._selected_edge == "in":
            delta = min(
                max(delta, -track.source_in, -track.start), track.duration - 1 / self.project.fps
            )
            track.source_in += delta
            track.start += delta
        else:
            limit = (
                track.source_out + abs(delta)
                if track.media.is_still_image
                else track.media.duration
            )
            track.source_out = min(
                limit, max(track.source_in + 1 / self.project.fps, track.source_out + delta)
            )
        self.changed.emit()
        self.update()

    def _drop_position(self, pos: Union[QPoint, QPointF]) -> float:
        """Resolve a drop to cursor time, project end over labels, or zero when empty."""
        if not self.project.tracks:
            return 0.0
        return self.project.duration if pos.x() < self.LABEL_WIDTH else self.x_time(pos.x())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Create tentative rows for local files and request their media previews."""
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if not paths:
            event.ignore()
            return
        self.drop_items = [{"path": path, "duration": None} for path in paths]
        self.drop_start = self._drop_position(event.position())
        self.refresh()
        self.mediaHovered.emit(paths)
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        """Move tentative rows horizontally without modifying the project."""
        if self.drop_items:
            self.drop_start = self._drop_position(event.position())
            self.update()
            event.acceptProposedAction()

    def clear_drop_preview(self) -> None:
        """Discard tentative rows and invalidate their background loading work."""
        self.drop_items = []
        self.mediaLeft.emit()
        self.refresh()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        """Cancel the tentative media insertion when the pointer leaves the timeline."""
        self.clear_drop_preview()
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        """Clear tentative rows and request committed tracks at the indicated project time."""
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        start = self._drop_position(event.position())
        self.clear_drop_preview()
        if paths:
            event.acceptProposedAction()
            self.mediaDropped.emit(paths, start)

    def set_playing(self, playing: bool) -> None:
        """Update the playback button icon to reflect current transport state."""
        self.play_button.setIcon(
            self.style().standardIcon(QStyle.SP_MediaPause if playing else QStyle.SP_MediaPlay)
        )
