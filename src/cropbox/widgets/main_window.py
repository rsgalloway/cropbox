"""Connect application menus, startup options, and metadata to the project editor."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import QPoint, QSignalBlocker, Qt
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from cropbox import __version__
from cropbox.__main__ import InitialPosition
from cropbox.models.crop_rect import CropRect
from cropbox.models.session import Session
from cropbox.models.transform import TransformState
from cropbox.models.trim_range import TrimRange
from cropbox.widgets.info_panel import InfoPanel
from cropbox.widgets.project_editor import ProjectEditor
from cropbox.widgets.resize_dialog import ResizeDialog


def _format_time(seconds: float) -> str:
    """Format seconds as a millisecond-precision clock string."""
    total_ms = max(int(seconds * 1000), 0)
    hours = total_ms // 3_600_000
    minutes = (total_ms % 3_600_000) // 60_000
    secs = (total_ms % 60_000) // 1000
    millis = total_ms % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def _parse_time_to_ms(value: str) -> Optional[int]:
    """Parse a nonnegative seconds or clock value into milliseconds."""
    text = value.strip()
    if not text:
        return None

    try:
        if ":" not in text:
            return max(0, int(round(float(text) * 1000.0)))

        parts = text.split(":")
        if len(parts) > 3:
            return None

        seconds = float(parts[-1])
        minutes = int(parts[-2]) if len(parts) >= 2 else 0
        hours = int(parts[-3]) if len(parts) == 3 else 0
        total_seconds = seconds + (minutes * 60) + (hours * 3600)
        return max(0, int(round(total_seconds * 1000.0)))
    except ValueError:
        return None


class TrimValueDialog(QDialog):
    """Collect an exact time as seconds or frame numbers."""

    def __init__(
        self,
        title: str,
        current_ms: int,
        fps: Optional[float],
        parent: Optional[QWidget] = None,
    ) -> None:
        """Build the window or time-entry dialog and initialize its controls."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(520, 220)

        self._fps = fps
        self._value_ms: Optional[int] = None

        self.time_edit = QLineEdit(_format_time(current_ms / 1000.0), self)
        self.frame_edit = QLineEdit(self)
        if fps and fps > 0:
            frame_value = int(round((current_ms / 1000.0) * fps))
            self.frame_edit.setText(str(frame_value))
        else:
            self.frame_edit.setPlaceholderText("Frame entry unavailable")
            self.frame_edit.setEnabled(False)

        self.error_label = QLabel("", self)
        self.error_label.setStyleSheet("color: #ff8a8a;")
        self.error_label.setWordWrap(True)

        form_layout = QFormLayout()
        form_layout.addRow("Time", self.time_edit)
        form_layout.addRow("Frame", self.frame_edit)

        hint_label = QLabel(
            "Enter a time like 00:01:23.456 or seconds like 83.456. "
            "If a frame number is provided, it takes precedence.",
            self,
        )
        hint_label.setWordWrap(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
            Qt.Horizontal,
            self,
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form_layout)
        layout.addWidget(hint_label)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)

    def value_ms(self) -> Optional[int]:
        """Return the accepted time value in milliseconds, or None if unset."""
        return self._value_ms

    def _accept(self) -> None:
        """Validate the time entry and accept the dialog when it is usable."""
        frame_text = self.frame_edit.text().strip()
        if frame_text:
            if not self._fps or self._fps <= 0:
                self.error_label.setText(
                    "Frame entry is unavailable because frame rate is unknown."
                )
                return
            try:
                frame_number = int(frame_text)
            except ValueError:
                self.error_label.setText("Frame number must be a whole number.")
                return
            self._value_ms = max(0, int(round((frame_number * 1000.0) / self._fps)))
            self.accept()
            return

        time_ms = _parse_time_to_ms(self.time_edit.text())
        if time_ms is None:
            self.error_label.setText("Enter a valid time like 00:01:23.456 or 83.456.")
            return

        self._value_ms = time_ms
        self.accept()


class MainWindow(QMainWindow):
    """Connect application menus and metadata controls to the shared project editor."""

    PLAYBACK_SPEEDS = (
        ("3x", 3.0),
        ("2x", 2.0),
        ("1x", 1.0),
        ("0.75x", 0.75),
        ("0.5x", 0.5),
        ("0.25x", 0.25),
    )

    def __init__(
        self,
        initial_media_path: Optional[Path] = None,
        initial_trim: Optional[TrimRange] = None,
        initial_crop: Optional[CropRect] = None,
        initial_position: Optional[InitialPosition] = None,
        initial_session: Optional[Session] = None,
    ) -> None:
        """Build the window or time-entry dialog and initialize its controls."""
        super().__init__()
        self.setWindowTitle("Cropbox")
        self.resize(1200, 760)
        self.setAcceptDrops(False)
        self._initial_trim = initial_trim
        self._initial_crop = initial_crop
        self._initial_position = initial_position
        self._show_frame_values = False
        self._fps: Optional[float] = None
        self._playback_rate = 1.0
        self._playback_speed_actions: Dict[float, QAction] = {}
        self.editor = ProjectEditor(self)
        self.setCentralWidget(self.editor)
        self.timeline_widget = self.editor.timeline
        self.video_widget = self.editor.preview
        self.crop_overlay = self.editor.preview.overlay
        self.info_panel = InfoPanel(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.info_panel)
        self.info_panel.hide()
        self._build_menus()
        self.editor.projectChanged.connect(self._project_changed)
        self.editor.selectionChanged.connect(self._project_changed)
        self.editor.positionChanged.connect(self._refresh_metadata)
        self.editor.statusMessage.connect(
            lambda message: self.statusBar().showMessage(message, 6000)
        )
        self.timeline_widget.viewChanged.connect(self._refresh_metadata)
        self.info_panel.valueSubmitted.connect(self._apply_info_value)
        self.editor.preview.setContextMenuPolicy(Qt.CustomContextMenu)
        self.editor.preview.customContextMenuRequested.connect(self._show_video_context_menu)
        self._project_changed()
        if initial_session is not None:
            self.editor.restore_session(*initial_session)
        elif initial_media_path is not None:
            self._load_media(initial_media_path)

    def _build_menus(self) -> None:
        """Create editing actions and connect shortcuts to the shared workspace."""
        file_menu = self.menuBar().addMenu("File")
        edit_menu = self.menuBar().addMenu("Edit")
        self.transform_menu = self.menuBar().addMenu("Transform")
        view_menu = self.menuBar().addMenu("View")
        help_menu = self.menuBar().addMenu("Help")
        playback_speed_menu = QMenu("Playback Speed", self)

        open_action = QAction("Add Media…", self)
        open_action.setShortcut(QKeySequence.Open)
        open_action.triggered.connect(self.open_media)

        save_as_action = QAction("Export", self)
        save_as_action.setShortcut(QKeySequence.SaveAs)
        save_as_action.triggered.connect(self.save_as)

        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.Quit)
        quit_action.triggered.connect(self.close)

        self.set_trim_in_action = QAction("Set Trim In", self)
        self.set_trim_in_action.triggered.connect(self.show_trim_in_dialog)

        self.set_trim_out_action = QAction("Set Trim Out", self)
        self.set_trim_out_action.triggered.connect(self.show_trim_out_dialog)

        self.reset_trim_action = QAction("Reset Trim", self)
        self.reset_trim_action.triggered.connect(self.reset_trim)

        self.reset_timeline_action = QAction("Reset Timeline", self)
        self.reset_timeline_action.triggered.connect(self.reset_timeline)

        self.create_crop_action = QAction("Create Crop", self)
        self.create_crop_action.triggered.connect(self.create_crop)

        self.reset_crop_action = QAction("Reset Crop", self)
        self.reset_crop_action.triggered.connect(self.reset_crop)

        self.resize_action = QAction("Resize...", self)
        self.resize_action.setShortcut(QKeySequence("Ctrl+Shift+D"))
        self.resize_action.triggered.connect(self.show_resize_dialog)
        self.rotate_left_action = QAction("Rotate Left 90°", self)
        self.rotate_left_action.setShortcut(QKeySequence("Ctrl+Shift+L"))
        self.rotate_left_action.triggered.connect(lambda: self.rotate(-90))
        self.rotate_right_action = QAction("Rotate Right 90°", self)
        self.rotate_right_action.setShortcut(QKeySequence("Ctrl+Shift+R"))
        self.rotate_right_action.triggered.connect(lambda: self.rotate(90))
        self.rotate_180_action = QAction("Rotate 180°", self)
        self.rotate_180_action.setShortcut(QKeySequence("Ctrl+Shift+U"))
        self.rotate_180_action.triggered.connect(lambda: self.rotate(180))
        self.flip_horizontal_action = QAction("Flip Horizontal", self)
        self.flip_horizontal_action.setShortcut(QKeySequence("Ctrl+Shift+H"))
        self.flip_horizontal_action.setCheckable(True)
        self.flip_horizontal_action.toggled.connect(self.set_flip_horizontal)
        self.flip_vertical_action = QAction("Flip Vertical", self)
        self.flip_vertical_action.setShortcut(QKeySequence("Ctrl+Shift+V"))
        self.flip_vertical_action.setCheckable(True)
        self.flip_vertical_action.toggled.connect(self.set_flip_vertical)
        self.reset_transform_action = QAction("Reset Transform", self)
        self.reset_transform_action.setShortcut(QKeySequence("Ctrl+Shift+0"))
        self.reset_transform_action.triggered.connect(self.reset_transform)

        self.loop_playback_action = QAction("Loop Playback", self)
        self.loop_playback_action.setCheckable(True)
        self.loop_playback_action.setChecked(True)
        self.loop_playback_action.toggled.connect(self._set_loop_playback)

        self.show_metadata_action = self.info_panel.toggleViewAction()
        self.show_metadata_action.setText("Info Panel")
        self.show_metadata_action.setShortcut(QKeySequence("Ctrl+I"))

        self.show_annotations_action = QAction("Show Annotations", self)
        self.show_annotations_action.setCheckable(True)
        self.show_annotations_action.setChecked(True)
        self.show_annotations_action.toggled.connect(self._set_annotations_visible)

        self.show_frame_values_action = QAction("Show Frame Values", self)
        self.show_frame_values_action.setCheckable(True)
        self.show_frame_values_action.setChecked(False)
        self.show_frame_values_action.toggled.connect(self._set_show_frame_values)

        self.playback_speed_group = QActionGroup(self)
        self.playback_speed_group.setExclusive(True)
        for label, rate in self.PLAYBACK_SPEEDS:
            action = QAction(label, self)
            action.setCheckable(True)
            if rate == self._playback_rate:
                action.setChecked(True)
            action.triggered.connect(
                lambda checked=False, selected_rate=rate: self.set_playback_rate(selected_rate)
            )
            self.playback_speed_group.addAction(action)
            playback_speed_menu.addAction(action)
            self._playback_speed_actions[rate] = action

        about_action = QAction("About Cropbox", self)
        about_action.triggered.connect(self.show_about_dialog)
        install_ffmpeg_action = QAction("Install FFmpeg", self)
        install_ffmpeg_action.triggered.connect(self.show_ffmpeg_install_dialog)

        new_action = QAction("New Project", self)
        new_action.setShortcut(QKeySequence.New)
        new_action.triggered.connect(self.new_project)
        file_menu.addAction(new_action)
        session_open = file_menu.addAction("Open Session…", self.editor.open_session_dialog)
        session_open.setShortcut(QKeySequence("Ctrl+Alt+O"))
        session_save = file_menu.addAction("Save Session…", self.editor.save_session_dialog)
        session_save.setShortcut(QKeySequence.Save)
        file_menu.addAction(open_action)
        file_menu.addAction(save_as_action)
        file_menu.addSeparator()
        file_menu.addAction(quit_action)

        edit_menu.addAction(self.set_trim_in_action)
        edit_menu.addAction(self.set_trim_out_action)
        edit_menu.addAction(self.reset_trim_action)
        edit_menu.addAction(self.reset_timeline_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.create_crop_action)
        edit_menu.addAction(self.reset_crop_action)
        edit_menu.addSeparator()
        edit_menu.addMenu(playback_speed_menu)
        edit_menu.addSeparator()
        edit_menu.addAction(self.loop_playback_action)

        self.transform_menu.addAction(self.resize_action)
        self.transform_menu.addSeparator()
        self.transform_menu.addAction(self.rotate_left_action)
        self.transform_menu.addAction(self.rotate_right_action)
        self.transform_menu.addAction(self.rotate_180_action)
        self.transform_menu.addSeparator()
        self.transform_menu.addAction(self.flip_horizontal_action)
        self.transform_menu.addAction(self.flip_vertical_action)
        self.transform_menu.addSeparator()
        self.transform_menu.addAction(self.reset_transform_action)

        view_menu.addAction(self.show_metadata_action)
        view_menu.addAction(self.show_annotations_action)
        view_menu.addAction(self.show_frame_values_action)

        help_menu.addAction(install_ffmpeg_action)
        help_menu.addSeparator()
        help_menu.addAction(about_action)

        QShortcut(QKeySequence(Qt.Key_Space), self, activated=self.toggle_play_pause)
        QShortcut(QKeySequence(Qt.Key_Left), self, activated=lambda: self.step_frame(-1))
        QShortcut(QKeySequence(Qt.Key_Right), self, activated=lambda: self.step_frame(1))
        QShortcut(
            QKeySequence(Qt.SHIFT | Qt.Key_Left),
            self,
            activated=lambda: self._nudge_trim_handle(-1),
        )
        QShortcut(
            QKeySequence(Qt.SHIFT | Qt.Key_Right),
            self,
            activated=lambda: self._nudge_trim_handle(1),
        )
        QShortcut(
            QKeySequence(Qt.CTRL | Qt.Key_Left),
            self,
            activated=lambda: self._nudge_timeline_handle(-1),
        )
        QShortcut(
            QKeySequence(Qt.CTRL | Qt.Key_Right),
            self,
            activated=lambda: self._nudge_timeline_handle(1),
        )

    def show_about_dialog(self) -> None:
        """Display the application version and project information."""
        QMessageBox.about(
            self,
            "About Cropbox",
            (
                f"<b>Cropbox</b><br>"
                f"Version {__version__}<br><br>"
                "A lightweight media crop and trim tool for quickly previewing, "
                "trimming, cropping, and exporting clips.<br><br>"
                'Repository: <a href="https://github.com/rsgalloway/cropbox">'
                "github.com/rsgalloway/cropbox</a>"
            ),
        )

    def show_ffmpeg_install_dialog(self) -> None:
        """Display platform-specific FFmpeg installation guidance."""
        QMessageBox.information(
            self,
            "Install FFmpeg",
            (
                "Cropbox requires ffmpeg and ffprobe for probing and export.\n\n"
                "Ubuntu/Debian:\n"
                "  sudo apt install ffmpeg\n\n"
                "macOS with Homebrew:\n"
                "  brew install ffmpeg\n\n"
                "Windows:\n"
                "  Install FFmpeg and make sure ffmpeg.exe and ffprobe.exe are on PATH."
            ),
        )

    def _show_video_context_menu(self, pos: QPoint) -> None:
        """Show crop, transform, and playback actions at a preview-local point."""
        menu = QMenu(self)
        menu.addAction(self.set_trim_in_action)
        menu.addAction(self.set_trim_out_action)
        menu.addAction(self.reset_trim_action)
        menu.addAction(self.reset_timeline_action)
        menu.addSeparator()
        menu.addAction(self.create_crop_action)
        menu.addAction(self.reset_crop_action)
        menu.addSeparator()
        menu.addAction(self.show_metadata_action)
        menu.addAction(self.show_annotations_action)
        menu.addSeparator()
        menu.addAction(self.loop_playback_action)
        menu.exec(self.editor.preview.mapToGlobal(pos))

    def reset_crop(self) -> None:
        """Restore the shared crop to the full output canvas."""
        if not self.editor.project.tracks:
            return
        self.editor.project.crop = CropRect(
            x=0,
            y=0,
            width=self.editor.project.width,
            height=self.editor.project.height,
        )
        self._sync_transform_preview()
        self._refresh_metadata()

    def create_crop(self) -> None:
        """Initialize a crop rectangle on the shared output canvas."""
        if not self.editor.project.tracks:
            return

        media = self.editor.project
        crop_width = max(2, int(media.width * 0.8))
        crop_height = max(2, int(media.height * 0.8))
        crop_x = max(0, (media.width - crop_width) // 2)
        crop_y = max(0, (media.height - crop_height) // 2)

        self.editor.project.crop = CropRect(
            x=crop_x,
            y=crop_y,
            width=crop_width,
            height=crop_height,
        )
        self._sync_transform_preview()
        self.crop_overlay.show()
        self._refresh_metadata()

    def show_resize_dialog(self) -> None:
        """Choose edit-stage dimensions for the shared canvas transform."""
        if not self.editor.project.tracks:
            return
        if self.editor.project.crop is None:
            self.reset_crop()
        transform = self.editor.project.transform
        current_size = (
            (transform.resize_width, transform.resize_height)
            if transform.resize_width is not None and transform.resize_height is not None
            else None
        )
        crop = self.editor.project.crop
        assert crop is not None
        dialog = ResizeDialog(
            source_size=(crop.width, crop.height),
            current_size=current_size,
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        result = dialog.result_size()
        if result is None:
            transform.resize_width = None
            transform.resize_height = None
        else:
            transform.resize_width, transform.resize_height = result
        self._transform_changed()

    def rotate(self, degrees: int) -> None:
        """Rotate the shared output canvas by signed degrees."""
        if not self.editor.project.tracks:
            return
        self.editor.project.transform.rotation = (
            self.editor.project.transform.rotation + degrees
        ) % 360
        self._transform_changed()

    def set_flip_horizontal(self, enabled: bool) -> None:
        """Set horizontal mirroring on the shared output transform."""
        if not self.editor.project.tracks:
            return
        self.editor.project.transform.flip_horizontal = enabled
        self._transform_changed()

    def set_flip_vertical(self, enabled: bool) -> None:
        """Set vertical mirroring on the shared output transform."""
        if not self.editor.project.tracks:
            return
        self.editor.project.transform.flip_vertical = enabled
        self._transform_changed()

    def reset_transform(self) -> None:
        """Restore identity rotation, mirroring, and edit-stage resize."""
        if not self.editor.project.tracks:
            return
        self.editor.project.transform = TransformState()
        self._sync_transform_actions()
        self._transform_changed()

    def _transform_changed(self) -> None:
        """Synchronize the preview and metadata after a shared transform change."""
        self._sync_transform_actions()
        self._sync_transform_preview()
        self._refresh_metadata(force=True)

    def _sync_transform_actions(self) -> None:
        """Reflect the current transform in menu check states."""
        horizontal = bool(
            self.editor.project.tracks and self.editor.project.transform.flip_horizontal
        )
        vertical = bool(self.editor.project.tracks and self.editor.project.transform.flip_vertical)
        with QSignalBlocker(self.flip_horizontal_action):
            self.flip_horizontal_action.setChecked(horizontal)
        with QSignalBlocker(self.flip_vertical_action):
            self.flip_vertical_action.setChecked(vertical)

    def _show_trim_value_dialog(self, title: str, current_ms: int) -> Optional[int]:
        """Prompt for an exact global time using project frame rate."""
        dialog = TrimValueDialog(title, current_ms, self.editor.project.fps, self)
        if dialog.exec() != QDialog.Accepted:
            return None
        return dialog.value_ms()

    def open_media(self) -> None:
        """Delegate media selection to the shared project editor."""
        self.editor.open_media()

    def new_project(self) -> None:
        """Clear the edit and restore default playback controls."""
        self.editor.clear_project()
        self.set_playback_rate(1.0)
        self._project_changed()

    def _load_media(self, path: Path) -> None:
        """Load initial media and apply optional CLI trims, crop, and playhead position."""
        previous = len(self.editor.project.tracks)
        self.editor.add_paths([Path(path)])
        if len(self.editor.project.tracks) == previous:
            return
        track = self.editor.selected_track()
        assert track is not None and track.source_out is not None
        if self._initial_trim is not None:
            trim = self._initial_trim.normalized()
            source_limit = track.source_out
            start = max(0.0, min(trim.start, source_limit))
            end = max(start, min(trim.end, source_limit))
            if end > start:
                track.source_in, track.source_out = start, end
            self._initial_trim = None
        if self._initial_crop is not None:
            crop = self._initial_crop
            if (
                crop.x >= 0
                and crop.y >= 0
                and crop.width > 0
                and crop.height > 0
                and crop.x + crop.width <= self.editor.project.width
                and crop.y + crop.height <= self.editor.project.height
            ):
                self.editor.project.crop = crop
            self._initial_crop = None
        self.editor._edited()
        if self._initial_position is not None:
            position = self._initial_position
            source_time = (
                position.frame / (track.media.frame_rate or self.editor.project.fps)
                if position.frame is not None
                else position.time_seconds or 0.0
            )
            self.editor.seek(track.start + max(0, source_time - track.source_in))
            self._initial_position = None

    def save_as(self) -> None:
        """Open the project export dialog."""
        self.editor.export()

    def toggle_play_pause(self) -> None:
        """Toggle transport playback in the shared editor."""
        self.editor.toggle_play()

    def step_frame(self, direction: int) -> None:
        """Seek by one signed project frame."""
        self.editor.pause()
        self.editor.seek(self.editor.position + direction / self.editor.project.fps)

    def _set_loop_playback(self, enabled: bool) -> None:
        """Set whether playback wraps from global trim out to trim in."""
        self.editor.loop_playback = enabled

    def set_playback_rate(self, rate: float) -> None:
        """Apply a shared playback/export speed and update speed menu actions."""
        self.editor.pause()
        self._playback_rate = rate
        self.editor.project.playback_rate = rate
        action = self._playback_speed_actions.get(rate)
        if action is not None:
            action.setChecked(True)
        self._refresh_metadata()

    def _sync_transform_preview(self) -> None:
        """Refresh canvas geometry and metadata for the current transform."""
        self.editor.preview.sync_transform()

    def _set_annotations_visible(self, visible: bool) -> None:
        """Set crop and timeline annotation visibility together."""
        self.crop_overlay.set_annotations_visible(visible)
        self.timeline_widget.set_annotations_visible(visible)

    def _set_show_frame_values(self, show_frames: bool) -> None:
        """Switch timeline readouts between frame numbers and seconds."""
        self._show_frame_values = show_frames
        self.timeline_widget.set_show_frame_values(show_frames)
        self.editor._update_position()

    def show_trim_in_dialog(self) -> None:
        """Prompt for an exact global trim-in point."""
        self._show_global_trim_dialog(True)

    def show_trim_out_dialog(self) -> None:
        """Prompt for an exact global trim-out point."""
        self._show_global_trim_dialog(False)

    def _show_global_trim_dialog(self, is_in: bool) -> None:
        """Edit a global range endpoint in seconds or project frames."""
        start, end = self.editor.project.trim_range
        value = self._show_trim_value_dialog(
            "Global Trim In" if is_in else "Global Trim Out",
            round((start if is_in else end) * 1000),
        )
        if value is not None:
            self._set_global_trim(is_in, value / 1000)

    def _set_global_trim(self, is_in: bool, seconds: float) -> bool:
        """Validate and apply one global trim endpoint in seconds."""
        start, end = self.editor.project.trim_range
        return self.editor.set_trim(seconds if is_in else start, end if is_in else seconds)

    def reset_trim(self) -> None:
        """Restore the full-project playback/export range."""
        self.editor.reset_trim()

    def reset_timeline(self) -> None:
        """Fit the timeline viewport to all source strips."""
        self.timeline_widget.reset_view_range()

    def _nudge_trim_handle(self, direction: int) -> None:
        """Nudge the last selected trim handle by a signed frame."""
        self.timeline_widget.nudge_trim(direction)

    def _nudge_timeline_handle(self, direction: int) -> None:
        """Pan the viewport by a signed project frame."""
        self.timeline_widget.pan_view(direction / self.editor.project.fps)

    def _project_changed(self) -> None:
        """Update action availability and metadata from the shared project."""
        with QSignalBlocker(self.loop_playback_action):
            self.loop_playback_action.setChecked(self.editor.loop_playback)
        enabled = bool(self.editor.project.tracks)
        track = self.editor.selected_track()
        self._fps = track.media.frame_rate if track else None
        for action in (
            self.create_crop_action,
            self.reset_crop_action,
            self.resize_action,
            self.rotate_left_action,
            self.rotate_right_action,
            self.rotate_180_action,
            self.flip_horizontal_action,
            self.flip_vertical_action,
            self.reset_transform_action,
            self.reset_timeline_action,
        ):
            action.setEnabled(enabled)
        for action in (self.set_trim_in_action, self.set_trim_out_action, self.reset_trim_action):
            action.setEnabled(track is not None)
        self._sync_transform_actions()
        self._refresh_metadata()

    def _refresh_metadata(self, force: bool = False) -> None:
        """Populate source and project fields, optionally replacing active edits."""
        project = self.editor.project
        track = self.editor.selected_track()
        self.info_panel.set_fields_enabled(bool(project.tracks))
        if track is None:
            self.info_panel.set_metadata({})
            self.info_panel.source_size_label.setText("Source: -")
            return
        media = track.media
        fps = media.frame_rate or project.fps
        view_start, view_end = self.timeline_widget.view_range()
        crop = project.crop or CropRect(0, 0, project.width, project.height)
        width, height = project.transform.output_size(crop.width, crop.height)
        self.info_panel.source_size_label.setText(
            f"Source: {media.width} x {media.height} | Canvas: {project.width} x {project.height} | Output: {width} x {height}"
        )
        self.info_panel.set_metadata(
            {
                "source_type": "Still Image" if media.is_still_image else "Timed Media",
                "source_container": media.container or "-",
                "source_video_codec": media.video_codec or "-",
                "source_audio_codec": media.audio_codec or "None",
                "source_duration": (
                    "Still image" if media.is_still_image else _format_time(media.duration)
                ),
                "source_frame_rate": f"{fps:.3f} fps" if not media.is_still_image else "-",
            }
        )
        self.info_panel.set_values(
            {
                "current_time": _format_time(self.editor.position),
                "current_frame": str(round(self.editor.position * project.fps)),
                "playback_fps": f"{project.fps * project.playback_rate:.3f}",
                "trim_in_time": _format_time(self.editor.project.trim_range[0]),
                "trim_out_time": _format_time(self.editor.project.trim_range[1]),
                "trim_in_frame": str(
                    round(self.editor.project.trim_range[0] * self.editor.project.fps)
                ),
                "trim_out_frame": str(
                    round(self.editor.project.trim_range[1] * self.editor.project.fps)
                ),
                "timeline_start_time": _format_time(view_start / 1000),
                "timeline_end_time": _format_time(view_end / 1000),
                "timeline_start_frame": str(round(view_start / 1000 * project.fps)),
                "timeline_end_frame": str(round(view_end / 1000 * project.fps)),
                "crop_x": str(crop.x),
                "crop_y": str(crop.y),
                "crop_width": str(crop.width),
                "crop_height": str(crop.height),
            },
            force=force,
        )

    def _apply_info_value(self, key: str, value: str) -> None:
        """Validate a submitted metadata value and apply its corresponding edit."""
        project = self.editor.project
        track = self.editor.selected_track()
        if track is None:
            return
        valid = False
        try:
            if key.startswith("crop_"):
                values = {k: int(v) for k, v in self.info_panel.crop_values().items()}
                crop = CropRect(
                    values["crop_x"], values["crop_y"], values["crop_width"], values["crop_height"]
                )
                valid = (
                    crop.x >= 0
                    and crop.y >= 0
                    and crop.width > 0
                    and crop.height > 0
                    and crop.x + crop.width <= project.width
                    and crop.y + crop.height <= project.height
                )
                if valid:
                    project.crop = crop
                    self._sync_transform_preview()
            elif key == "playback_fps":
                rate = float(value) / project.fps
                valid = 0.1 <= rate <= 10
                if valid:
                    self.set_playback_rate(rate)
            else:
                fps = project.fps
                seconds = int(value) / fps if key.endswith("frame") else _parse_time_to_ms(value)
                if not key.endswith("frame") and seconds is not None:
                    seconds /= 1000
                if seconds is not None and seconds >= 0:
                    if key.startswith("current_"):
                        valid = seconds <= project.duration
                        if valid:
                            self.editor.seek(seconds)
                    elif key.startswith("trim_"):
                        valid = self._set_global_trim(key.startswith("trim_in"), seconds)
                    elif key.startswith("timeline_"):
                        start, end = self.timeline_widget.view_range()
                        if key.startswith("timeline_start"):
                            start = round(seconds * 1000)
                        else:
                            end = round(seconds * 1000)
                        valid = self.timeline_widget.set_view_range(start, end)
        except (ValueError, OverflowError):
            valid = False
        if valid:
            self._refresh_metadata(force=True)
        self.info_panel.set_invalid(key, not valid)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Release preview resources and workers before closing the window."""
        self.editor.shutdown()
        super().closeEvent(event)
