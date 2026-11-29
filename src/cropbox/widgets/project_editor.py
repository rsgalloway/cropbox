"""One project workspace for a single source or a layered timeline."""

from __future__ import annotations

from dataclasses import replace
from math import ceil
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QElapsedTimer, QPoint, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QImageReader,
    QMovie,
    QPainter,
    QPaintEvent,
    QResizeEvent,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QMenu,
    QMessageBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from cropbox.media.drop_preview import DropPreviewLoader
from cropbox.media.exporter import Exporter
from cropbox.media.probe import ProbeError, probe_media
from cropbox.media.project_export import build_project_export_command
from cropbox.media.thumbnails import ThumbnailGenerator, ThumbnailRequest
from cropbox.models.crop_rect import CropRect
from cropbox.models.media_info import MediaInfo
from cropbox.models.project import Project, Track
from cropbox.models.session import WorkspaceState, load_session, save_session
from cropbox.models.transform import TransformState
from cropbox.widgets.crop_overlay import CropOverlay
from cropbox.widgets.export_dialog import ExportDialog
from cropbox.widgets.player_widget import PlayerWidget
from cropbox.widgets.track_timeline import TrackTimeline


class CompositionPreview(PlayerWidget):
    """Composite the visible source into the shared canvas and crop overlay."""

    cropChanged = Signal()

    def __init__(self, project: Project, parent: Optional[QWidget] = None) -> None:
        """Create the shared preview and timeline state with their Qt signal connections."""
        super().__init__(parent)
        self.project = project
        self.frame = QImage()
        self.setMinimumHeight(180)
        self.overlay = CropOverlay(self)
        self.overlay.cropChanged.connect(self._crop_changed)
        self.overlay.cropEditFinished.connect(self.sync_transform)
        self.overlay.hide()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the crop overlay aligned with the resized preview."""
        self.overlay.setGeometry(self.rect())
        super().resizeEvent(event)

    def _crop_changed(self, x: int, y: int, width: int, height: int) -> None:
        """Map the displayed crop back into untransformed canvas coordinates."""
        self.project.crop = self.project.transform.unmap_rect(
            CropRect(x, y, width, height), self.project.width, self.project.height
        )
        self.cropChanged.emit()

    def sync_transform(self) -> None:
        """Apply the shared canvas transform and synchronize crop handles."""
        project = self.project
        crop = project.crop or CropRect(0, 0, project.width, project.height)
        transform = project.transform
        width, height = transform.preview_canvas_size(project.width, project.height, crop)
        self.set_transform(
            transform.normalized_rotation(),
            transform.flip_horizontal,
            transform.flip_vertical,
            width / height,
        )
        self.overlay.set_source_size(*transform.rotated_size(project.width, project.height))
        self.overlay.set_display_aspect_ratio(width / height)
        self.overlay.set_crop_rect(transform.map_rect(crop, project.width, project.height))
        self.overlay.setVisible(bool(project.tracks))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Fit the active source into the shared canvas before painting its transform."""
        # Render the full shared canvas through the same transform painter used
        # for single-source editing. The crop overlay always uses canvas pixels.
        self._frame = QImage(self.project.width, self.project.height, QImage.Format_RGB32)
        self._frame.fill(Qt.black)
        if not self.frame.isNull():
            painter = QPainter(self._frame)
            size = self.frame.size().toSizeF()
            size.scale(self._frame.size(), Qt.KeepAspectRatio)
            target = QRectF(0, 0, size.width(), size.height())
            target.moveCenter(QRectF(self._frame.rect()).center())
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(target, self.frame)
            painter.end()
        super().paintEvent(event)
        if not self.project.tracks:
            painter = QPainter(self)
            painter.setPen(QColor("#edf4ff"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Drop media onto the timeline below")


class ProjectEditor(QWidget):
    """Own project editing, transport, rendering, and media resource lifetimes."""

    projectChanged = Signal()
    selectionChanged = Signal()
    positionChanged = Signal()
    statusMessage = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        """Create the shared preview and timeline state with their Qt signal connections."""
        super().__init__(parent)
        self.project = Project()
        self.position = 0.0
        self._playing = False
        self._active_id: Optional[str] = None
        self._players: Dict[str, Tuple[QMediaPlayer, QAudioOutput, QVideoSink]] = {}
        self._images: Dict[str, QImage] = {}
        self._movies: Dict[str, QMovie] = {}
        self.loop_playback = True
        self.show_frame_values = False
        self._ready_ids: Set[str] = set()
        self._closed = False
        self.preview_muted = True
        self._exporting = False
        self._thumbnail_generators: Dict[str, ThumbnailGenerator] = {}
        self._thumbnail_signatures: Dict[str, Tuple[int, int, int]] = {}
        self._thumbnail_job = 0
        self._thumbnail_timer = QTimer(self)
        self._thumbnail_timer.setSingleShot(True)
        self._thumbnail_timer.setInterval(250)
        self._thumbnail_timer.timeout.connect(self._refresh_thumbnails)
        self._clock = QElapsedTimer()
        self._clock_origin = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._exporter = Exporter()
        self._exporter.finished.connect(self._export_finished)
        self._exporter.failed.connect(self._export_failed)
        self.setAcceptDrops(False)

        self.preview = CompositionPreview(self.project, self)
        self.preview.cropChanged.connect(self.projectChanged)
        self.timeline = TrackTimeline(self.project, self)
        self._drop_loader = DropPreviewLoader(self)
        self._drop_generation = 0
        self._drop_loader.ready.connect(self._drop_preview_ready, Qt.QueuedConnection)
        self.timeline.mediaHovered.connect(self._load_drop_preview)
        self.timeline.mediaLeft.connect(self._drop_loader.cancel)
        self.timeline.mediaDropped.connect(self._drop_media)
        self.timeline.playRequested.connect(self.toggle_play)
        self.timeline.stepRequested.connect(
            lambda direction: self.seek(self.position + direction / self.project.fps)
        )
        self.timeline.selected.connect(self._select)
        self.timeline.changed.connect(self._edited)
        self.timeline.seekRequested.connect(self.seek)
        self.timeline.mediaHovered.connect(
            lambda paths: self.timeline.vertical_scrollbar.setValue(0)
        )

        self.timeline.setContextMenuPolicy(Qt.CustomContextMenu)
        self.timeline.customContextMenuRequested.connect(self._show_timeline_menu)
        self.timeline.trimChanged.connect(self._trim_changed)
        self.timeline.viewChanged.connect(self._thumbnail_timer.start)
        self.timeline.geometryChanged.connect(self._thumbnail_timer.start)
        self.splitter = QSplitter(Qt.Vertical, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.preview)
        self.splitter.addWidget(self.timeline)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([520, 170])
        self.splitter.setHandleWidth(6)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 0, 6, 6)
        layout.addWidget(self.splitter)
        self._select(None)
        self._update_position()

    def selected_track(self) -> Optional[Track]:
        """Return the selected clip, or None when no matching track exists."""
        return next((t for t in self.project.tracks if t.id == self.timeline.selected_id), None)

    def clear_project(self) -> None:
        """Release all media and reset the shared edit and timeline view."""
        self.pause()
        while self.project.tracks:
            self._select(self.project.tracks[0].id)
            self._remove()
        self.project.trim_start, self.project.trim_end = 0.0, None
        self.project.crop = None
        self.project.transform = TransformState()
        self.project.playback_rate = 1.0
        self.timeline.reset_view_range()
        self._edited()

    def save_session_file(self, path: Path) -> None:
        """Persist the project and current workspace without embedding media."""
        save_session(
            path,
            self.project,
            {
                "position": self.position,
                "view": self.timeline.view_range() if self.timeline._view is not None else None,
                "selected_id": self.timeline.selected_id,
                "loop_playback": self.loop_playback,
                "preview_muted": self.preview_muted,
                "splitter": self.splitter.sizes(),
            },
        )

    def open_session_file(self, path: Path) -> None:
        """Validate all saved media and settings before replacing the current edit."""
        self.restore_session(*load_session(path))

    def restore_session(self, project: Project, workspace: WorkspaceState) -> None:
        """Restore a validated session while preserving the shared Project object."""
        self.clear_project()
        # Keep the shared model object referenced by the preview and timeline.
        for track in reversed(project.tracks):
            self.add_track(track)
        for key, value in vars(project).items():
            if key != "tracks":
                setattr(self.project, key, value)
        self.loop_playback = bool(workspace.get("loop_playback", True))
        self.preview_muted = bool(workspace.get("preview_muted", True))
        self._edited()
        view = workspace.get("view")
        if view is not None:
            self.timeline.set_view_range(*view)
        self._select(workspace.get("selected_id"))
        self.splitter.setSizes(workspace.get("splitter", [520, 170]))
        self.seek(workspace["position"])

    def save_session_dialog(self) -> None:
        """Choose a JSON destination and report serialization or filesystem errors."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Session", "session.json", "Cropbox Session (*.json)"
        )
        if path:
            try:
                self.save_session_file(Path(path))
            except (OSError, ValueError, TypeError) as exc:
                QMessageBox.warning(self, "Could not save session", str(exc))

    def open_session_dialog(self) -> None:
        """Choose a JSON session and report load failures without discarding the edit."""
        path, _ = QFileDialog.getOpenFileName(self, "Open Session", "", "Cropbox Session (*.json)")
        if path:
            try:
                self.open_session_file(Path(path))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, ProbeError) as exc:
                QMessageBox.warning(self, "Could not open session", str(exc))

    def open_media(self) -> None:
        """Choose media files to append to the shared timeline."""
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Add media",
            "",
            "Media (*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.gif *.png *.jpg *.jpeg *.webp *.bmp);;All Files (*)",
        )
        self.add_paths([Path(p) for p in paths])

    def add_paths(self, paths: List[Path], start: Optional[float] = None) -> None:
        """Probe files and add consecutive clips at start, or at the project end."""
        self.pause()
        errors = []
        for path in paths:
            try:
                media = probe_media(path.resolve())
                clip = Track(media=media, start=self.project.duration if start is None else start)
                self.add_track(clip)
                if start is not None:
                    start = clip.end
            except (ProbeError, ValueError, OSError) as exc:
                errors.append(f"{path.name}: {exc}")
        if errors:
            QMessageBox.warning(self, "Some files could not be added", "\n\n".join(errors))

    def add_track(self, track: Track) -> None:
        """Insert a topmost clip and initialize its video, image, or GIF preview resources."""
        self.pause()
        first = not self.project.tracks
        track.validate()
        self.project.tracks.insert(0, track)
        if first:
            self.project.width = max(2, track.media.width // 2 * 2)
            self.project.height = max(2, track.media.height // 2 * 2)
            self.project.fps = track.media.frame_rate or 30
        player = QMediaPlayer(self)
        audio = QAudioOutput(self)
        audio.setMuted(True)
        sink = QVideoSink(self)
        player.setAudioOutput(audio)
        player.setVideoSink(sink)
        sink.videoFrameChanged.connect(
            lambda frame, tid=track.id: self._frame(tid, frame), Qt.QueuedConnection
        )
        player.mediaStatusChanged.connect(
            lambda status, tid=track.id: self._media_status(tid, status),
            Qt.QueuedConnection,
        )
        player.errorOccurred.connect(
            lambda error, message: self.statusMessage.emit(f"Preview error: {message}")
        )
        self._players[track.id] = (player, audio, sink)
        if track.media.is_still_image:
            self._images[track.id] = QImageReader(str(track.media.path)).read()
        elif track.media.path.suffix.lower() == ".gif":
            movie = QMovie(str(track.media.path), parent=self)
            movie.setCacheMode(QMovie.CacheAll)
            movie.jumpToFrame(0)
            self._movies[track.id] = movie
        else:
            player.setSource(QUrl.fromLocalFile(str(track.media.path)))
            player.pause()
        self.timeline.reset_view_range()
        self._select(track.id)
        self._edited()

    def _select(self, track_id: Optional[str]) -> None:
        """Update the selected track ID and notify metadata views."""
        self.timeline.selected_id = track_id
        self.timeline.update()
        self.selectionChanged.emit()

    def set_track_times(self, start: float, source_in: float, source_out: float) -> bool:
        """Apply timing in seconds, rolling back invalid source trims and offsets."""
        track = self.selected_track()
        if track is None:
            return False
        old = track.start, track.source_in, track.source_out
        track.start, track.source_in, track.source_out = start, source_in, source_out
        try:
            track.validate()
        except ValueError as exc:
            track.start, track.source_in, track.source_out = old
            self.statusMessage.emit(str(exc))
            return False
        self._edited()
        return True

    def _set_track_flag(self, name: str, value: bool) -> None:
        """Change an enabled or muted flag on the selected track."""
        track = self.selected_track()
        if track:
            setattr(track, name, value)
            self._edited()

    def _edit_time(self, field: str) -> None:
        """Edit one selected-track time value in seconds through a numeric dialog."""
        track = self.selected_track()
        if track is None:
            return
        labels = {"start": "Timeline start", "source_in": "Source in", "source_out": "Source out"}
        value, accepted = QInputDialog.getDouble(
            self, labels[field], "Seconds", getattr(track, field), 0, 864000, 3
        )
        if accepted:
            start, source_in, source_out = track.start, track.source_in, track.source_out
            if field == "start":
                start = value
            elif field == "source_in":
                start += value - source_in
                source_in = value
            else:
                source_out = value
            assert source_out is not None
            self.set_track_times(start, source_in, source_out)

    def reset_clip(self) -> None:
        """Restore the selected track's full source range while retaining its source origin."""
        track = self.selected_track()
        if track:
            self.set_track_times(
                max(0, track.start - track.source_in),
                0,
                5.0 if track.media.is_still_image else track.media.duration,
            )

    def toggle_preview_mute(self) -> None:
        """Toggle monitoring audio without changing exported track mute settings."""
        self.preview_muted = not self.preview_muted
        self._sync_audio()

    def timeline_menu(self, pos: QPoint) -> QMenu:
        """Build context actions for the track or background under the given position."""
        track = self.timeline.track_at(pos)
        if track is not None:
            self._select(track.id)
        menu = QMenu(self)
        if track is not None:
            enabled = menu.addAction("Enabled")
            enabled.setCheckable(True)
            enabled.setChecked(track.enabled)
            enabled.toggled.connect(lambda value: self._set_track_flag("enabled", value))
            mute = menu.addAction("Mute track")
            mute.setCheckable(True)
            mute.setChecked(track.muted)
            mute.toggled.connect(lambda value: self._set_track_flag("muted", value))
            menu.addSeparator()
            menu.addAction("Move up", lambda: self._reorder(-1)).setEnabled(
                self.project.tracks.index(track) > 0
            )
            menu.addAction("Move down", lambda: self._reorder(1)).setEnabled(
                self.project.tracks.index(track) < len(self.project.tracks) - 1
            )
            menu.addAction("Remove track", self._remove)
            menu.addSeparator()
        else:
            menu.addAction("Add media…", self.open_media)
            menu.addAction("Pause" if self._playing else "Play", self.toggle_play).setEnabled(
                bool(self.project.tracks)
            )
            mute = menu.addAction("Mute preview")
            mute.setCheckable(True)
            mute.setChecked(self.preview_muted)
            mute.triggered.connect(self.toggle_preview_mute)
            menu.addSeparator()
        for label, field in (
            ("Timeline start…", "start"),
            ("Source in…", "source_in"),
            ("Source out…", "source_out"),
        ):
            menu.addAction(label, lambda checked=False, key=field: self._edit_time(key)).setEnabled(
                self.selected_track() is not None
            )
        menu.addAction("Reset clip", self.reset_clip).setEnabled(self.selected_track() is not None)
        menu.addSeparator()
        menu.addAction("Reset global trim", self.reset_trim)
        menu.addAction("Fit timeline", self.timeline.reset_view_range)
        return menu

    def _show_timeline_menu(self, pos: QPoint) -> None:
        """Show timeline actions at a widget-local point."""
        menu = self.timeline_menu(pos)
        menu.exec(self.timeline.mapToGlobal(pos))
        menu.deleteLater()

    def _reorder(self, direction: int) -> None:
        """Move the selected track by one signed position in the compositing stack."""
        track = self.selected_track()
        if track:
            index = self.project.tracks.index(track)
            target = index + direction
            if 0 <= target < len(self.project.tracks):
                self.project.tracks[index], self.project.tracks[target] = (
                    self.project.tracks[target],
                    track,
                )
                self._edited()

    def _remove(self) -> None:
        """Remove the selected track and defer decoder destruction to the Qt event loop."""
        track = self.selected_track()
        if track is None:
            return
        self.pause()
        player, audio, sink = self._players.pop(track.id)
        sink.videoFrameChanged.disconnect()
        player.mediaStatusChanged.disconnect()
        player.errorOccurred.disconnect()
        player.deleteLater()
        audio.deleteLater()
        sink.deleteLater()
        self._ready_ids.discard(track.id)
        self._images.pop(track.id, None)
        movie = self._movies.pop(track.id, None)
        if movie is not None:
            movie.stop()
            movie.deleteLater()
        generator = self._thumbnail_generators.pop(track.id, None)
        if generator is not None:
            generator.stop()
            generator.deleteLater()
        self._thumbnail_signatures.pop(track.id, None)
        self.timeline.thumbnails.pop(track.id, None)
        self.project.tracks.remove(track)
        self._active_id = None
        self._select(self.project.tracks[0].id if self.project.tracks else None)
        self._edited()

    def _edited(self) -> None:
        """Pause playback and refresh timeline, preview, and metadata after an edit."""
        self.pause()
        self.timeline.refresh()
        self._thumbnail_timer.start()
        self._select(self.timeline.selected_id)
        self.seek(min(self.position, self.project.duration))
        self.preview.sync_transform()
        self.projectChanged.emit()

    def set_trim(self, start: float, end: float) -> bool:
        """Validate global bounds in seconds and refresh the clamped playhead."""
        try:
            self.project.set_trim(start, end)
        except ValueError as exc:
            self.statusMessage.emit(str(exc))
            return False
        self._trim_changed()
        return True

    def reset_trim(self) -> None:
        """Restore global playback and export bounds to the full project extent."""
        self.project.trim_start, self.project.trim_end = 0.0, None
        self._trim_changed()

    def _trim_changed(self) -> None:
        """Clamp the playhead and notify views after changing the global range."""
        self.seek(self.position)
        self.timeline.update()
        self.projectChanged.emit()

    def seek(self, position: float) -> None:
        """Clamp a project timestamp to the global trim and synchronize preview playback."""
        start, end = self.project.trim_range
        self.position = max(start, min(position, end))
        self._clock_origin = self.position
        self._clock.start()
        self._sync_preview(force=True)
        self._update_position()

    def toggle_play(self) -> None:
        """Toggle playback, restarting at trim in when the playhead is outside the range."""
        if self._playing:
            self.pause()
        elif self.project.duration > 0:
            start, end = self.project.trim_range
            if not start <= self.position < end:
                self.seek(start)
            self._playing = True
            self.timeline.set_playing(True)
            self._clock_origin = self.position
            self._clock.start()
            self._sync_preview(force=True)
            self._timer.start()

    def pause(self) -> None:
        """Stop the playback timer and silence all preview players."""
        self._playing = False
        self.timeline.set_playing(False)
        self._timer.stop()
        for player, audio, sink in self._players.values():
            player.pause()
            audio.setMuted(True)

    def _tick(self) -> None:
        """Advance project time at the selected speed, looping or stopping at trim out."""
        start, end = self.project.trim_range
        self.position = min(
            end,
            self._clock_origin + self._clock.elapsed() / 1000.0 * self.project.playback_rate,
        )
        if self.position >= end:
            if self.loop_playback and end > start:
                self.seek(start)
                return
            self.pause()
        self._sync_preview()
        self._update_position()

    def _sync_preview(self, force: bool = False) -> None:
        """Select the visible source and align its decoder with the project playhead."""
        track = self.project.visible_track(self.position)
        track_id = track.id if track else None
        switched = track_id != self._active_id
        if switched or force:
            for tid, (player, audio, sink) in self._players.items():
                if tid != track_id:
                    player.pause()
                    audio.setMuted(True)
            self.preview.frame = QImage()
            self.preview.update()
        self._active_id = track_id
        if track:
            player, audio, sink = self._players[track.id]
            if track.id in self._images:
                self.preview.frame = self._images[track.id]
                self.preview.update()
                self._sync_audio()
                return
            if track.id in self._movies:
                movie = self._movies[track.id]
                movie.jumpToFrame(
                    max(0, int(track.source_time(self.position) * (track.media.frame_rate or 25)))
                )
                self.preview.frame = movie.currentImage()
                self.preview.update()
                self._sync_audio()
                return
            player.setPlaybackRate(self.project.playback_rate)
            target = round(track.source_time(self.position) * 1000)
            if switched or force or abs(player.position() - target) > 200:
                player.setPosition(target)
            if self._playing:
                player.play()
            else:
                player.pause()
            if switched or force:
                self._frame(track.id, sink.videoFrame())
        self._sync_audio()

    def _sync_audio(self) -> None:
        """Enable monitoring only for the visible, playing, unmuted track."""
        for track in self.project.tracks:
            self._players[track.id][1].setMuted(
                not self._playing
                or track.id != self._active_id
                or track.muted
                or self.preview_muted
            )

    def _media_status(self, track_id: str, status: QMediaPlayer.MediaStatus) -> None:
        """Seek a newly loaded player through a queued callback to avoid decoder re-entry."""
        if (
            status != QMediaPlayer.LoadedMedia
            or track_id in self._ready_ids
            or track_id not in self._players
        ):
            return
        self._ready_ids.add(track_id)
        if track_id == self._active_id:
            # This connection is queued: seeking inside a synchronous Qt media
            # status callback can re-enter the decoder while it holds a lock.
            track = self.project.visible_track(self.position)
            if track:
                self._players[track_id][0].setPosition(
                    round(track.source_time(self.position) * 1000)
                )

    def _frame(self, track_id: str, frame: QVideoFrame) -> None:
        """Accept only current-source frames near the requested source timestamp."""
        if self._closed or track_id != self._active_id or not frame.isValid():
            return
        track = self.project.visible_track(self.position)
        if track is None:
            return
        if frame.startTime() >= 0:
            tolerance = max(0.1, 2.0 / (track.media.frame_rate or self.project.fps))
            if abs(frame.startTime() / 1_000_000 - track.source_time(self.position)) > tolerance:
                return
        image = frame.toImage()
        if not image.isNull():
            self.preview.frame = image.copy()
            self.preview.update()

    def _update_position(self) -> None:
        """Publish the current project time to the timeline and metadata panel."""
        self.timeline.position = self.position
        self.timeline.update()
        self.positionChanged.emit()

    def export(self) -> None:
        """Collect export settings and launch rendering of the global trim range."""
        if self._exporting:
            return
        if self.project.duration <= 0:
            QMessageBox.information(self, "No tracks", "Add an enabled video track first.")
            return
        source = self.project.tracks[-1].media
        crop = self.project.crop or CropRect(0, 0, self.project.width, self.project.height)
        still = (
            len(self.project.tracks) == 1
            and source.is_still_image
            and self.project.tracks[0].start == 0
        )
        dialog = ExportDialog(
            source_path=source.path,
            source_size=self.project.transform.output_size(crop.width, crop.height),
            has_audio=any(
                t.enabled and t.media.has_audio and not t.muted for t in self.project.tracks
            ),
            source_is_still_image=still,
            parent=self,
            frame_rate=self.project.fps,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        options = dialog.options()
        if options is None:
            return
        output = options.output_path
        if any(output.resolve() == t.media.path.resolve() for t in self.project.tracks):
            QMessageBox.warning(
                self, "Choose another path", "The export cannot overwrite a source video."
            )
            return
        try:
            command = build_project_export_command(
                replace(self.project, fps=options.frame_rate or self.project.fps),
                output,
                output_size=options.output_size,
                include_audio=options.include_audio,
                crf=options.crf,
                gif_colors=options.gif_colors,
                still_image=options.source_is_still_image,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Export", str(exc))
            return
        self.pause()
        self._exporting = True
        self.statusMessage.emit("Exporting…")
        self._exporter.start(command, output)

    def _export_finished(self, path: Path) -> None:
        """Clear export state and report the completed output path."""
        self._exporting = False
        self.statusMessage.emit(f"Exported {path}")

    def _export_failed(self, message: str) -> None:
        """Clear export state and display the renderer's error message."""
        self._exporting = False
        self.statusMessage.emit("Export failed")
        QMessageBox.warning(self, "Export failed", message)

    def _load_drop_preview(self, paths: List[Path]) -> None:
        """Request asynchronous metadata and thumbnails for tentative tracks."""
        self._drop_generation = self._drop_loader.submit(paths)

    def _drop_preview_ready(
        self, generation: int, index: int, media: Optional[MediaInfo], image: QImage
    ) -> None:
        """Apply a current-generation drag preview result, ignoring stale responses."""
        if (
            self._closed
            or generation != self._drop_generation
            or index >= len(self.timeline.drop_items)
        ):
            return
        item = self.timeline.drop_items[index]
        item["duration"] = (5.0 if media.is_still_image else media.duration) if media else None
        item["invalid"] = media is None
        item["image"] = image
        self.timeline.update()

    def _drop_media(self, paths: List[Path], start: float) -> None:
        """Commit dropped files at project seconds in the displayed preview order."""
        existing = list(self.project.tracks)
        self.add_paths(paths, start=start)
        added_count = len(self.project.tracks) - len(existing)
        self.project.tracks[:added_count] = reversed(self.project.tracks[:added_count])
        self.timeline.refresh()

    def shutdown(self) -> None:
        """Stop workers and timers and defer Qt decoder cleanup without blocking on a seek."""
        if self._closed:
            return
        self._closed = True
        self._drop_loader.stop()
        self._thumbnail_timer.stop()
        for generator in self._thumbnail_generators.values():
            generator.stop()
        self.pause()
        for movie in self._movies.values():
            movie.stop()
        self.preview.frame = QImage()
        self.preview.clear()
        for player, audio, sink in self._players.values():
            sink.videoFrameChanged.disconnect()
            player.mediaStatusChanged.disconnect()
            player.errorOccurred.disconnect()
            # Qt must destroy decoder threads from its event loop. Clearing
            # their source synchronously here can stall the window close.
            player.deleteLater()
        self._players.clear()
        self._exporter.finished.disconnect(self._export_finished)
        self._exporter.failed.disconnect(self._export_failed)
        self._exporter.cancel()

    def _refresh_thumbnails(self) -> None:
        """Request visible source strips, reusing unchanged jobs and rejecting stale results."""
        if self._closed:
            return
        for row, track in enumerate(self.project.tracks):
            if not track.media.path.exists():
                continue
            rect = self.timeline.source_rect(row, track)
            left = max(self.timeline.LABEL_WIDTH, rect.left())
            right = min(self.timeline.content_width(), rect.right())
            if right <= left:
                continue
            origin = track.start - track.source_in
            start = max(0, round((self.timeline.x_time(left) - origin) * 1000))
            end = round((self.timeline.x_time(right) - origin) * 1000)
            count = min(40, max(1, ceil((right - left) / 84)))
            signature = (start, end, count)
            if self._thumbnail_signatures.get(track.id) == signature:
                continue
            self._thumbnail_signatures[track.id] = signature
            self._thumbnail_job += 1
            job = self._thumbnail_job
            self.timeline.thumbnails[track.id] = (job, start / 1000, end / 1000, [None] * count)
            if track.media.is_still_image:
                self.timeline.thumbnails[track.id] = (
                    job,
                    start / 1000,
                    end / 1000,
                    [self._images[track.id]] * count,
                )
                self.timeline.update()
                continue
            if track.id not in self._thumbnail_generators:
                generator = ThumbnailGenerator(self)
                generator.thumbnailReady.connect(
                    lambda job, index, position, image, tid=track.id: self.timeline.set_thumbnail(
                        tid, job, index, image
                    ),
                    Qt.QueuedConnection,
                )
                self._thumbnail_generators[track.id] = generator
            self._thumbnail_generators[track.id].submit(
                ThumbnailRequest(
                    job, track.media.path, start, end, 84, self.timeline.ROW_HEIGHT - 12, count
                )
            )
