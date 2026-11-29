"""Regression checks for project editor."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator, List

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from cropbox.models.media_info import MediaInfo
from cropbox.models.project import Project, Track
from cropbox.widgets.export_dialog import ExportOptions

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest

from cropbox.widgets.main_window import MainWindow
from cropbox.widgets.project_editor import ProjectEditor
from cropbox.widgets.track_timeline import TrackTimeline


@pytest.fixture(scope="module")
def application() -> Iterator[QApplication]:
    """Provide a shared Qt application for offscreen widget tests."""
    yield QApplication.instance() or QApplication([])


def track(name: str = "clip.mp4", **kwargs: Any) -> Track:
    """Build a ten-second source clip with optional timing overrides."""
    media = MediaInfo(Path(name), 10, 320, 240, 30, "h264", "aac", "mp4", True)
    return Track(media, **kwargs)


def test_track_controls_preserve_independent_edits(application: QApplication) -> None:
    """Verify track controls preserve independent edits."""
    editor = ProjectEditor()
    first, second = track("first.mp4"), track("second.mp4")
    try:
        editor.add_track(first)
        editor.add_track(second)
        assert editor.set_track_times(3, 2, 6)
        assert (second.start, second.source_in, second.source_out) == (3, 2, 6)
        assert (first.start, first.source_in, first.source_out) == (0, 0, 10)
        editor._reorder(1)
        assert editor.project.tracks == [first, second]
        editor._set_track_flag("enabled", False)
        assert not second.enabled
        editor._remove()
        assert editor.project.tracks == [first]
        assert second.id not in editor._players
    finally:
        editor.shutdown()


def test_invalid_trim_does_not_corrupt_track(application: QApplication) -> None:
    """Verify invalid trim does not corrupt track."""
    editor = ProjectEditor()
    clip = track()
    try:
        editor.add_track(clip)
        messages: List[str] = []
        editor.statusMessage.connect(messages.append)
        assert not editor.set_track_times(0, 8, 4)
        assert (clip.source_in, clip.source_out) == (0, 10)
        assert "nonempty" in messages[-1]
    finally:
        editor.shutdown()


def test_timeline_drag_move_trim_and_seek(application: QApplication) -> None:
    """Verify timeline drag move trim and seek."""
    clip = track(source_in=2, source_out=8, start=2)
    timeline = TrackTimeline(Project([clip]))
    timeline.resize(1000, 150)
    positions: List[float] = []
    timeline.seekRequested.connect(positions.append)
    timeline.show()
    y = timeline.RULER_HEIGHT + timeline.ROW_HEIGHT // 2
    start_x = int(timeline.time_x(4))
    target_x = int(timeline.time_x(5))
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(start_x, y))
    QTest.mouseMove(timeline, QPoint(target_x, y))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(target_x, y))
    assert clip.start == pytest.approx(3, abs=0.03)
    assert clip.source_in == 2
    right_x = int(timeline.time_x(clip.end))
    target_x = int(timeline.time_x(clip.end - 1))
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(right_x, y))
    QTest.mouseMove(timeline, QPoint(target_x, y))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(target_x, y))
    assert clip.source_out == pytest.approx(7, abs=0.03)
    QTest.mouseClick(timeline, Qt.LeftButton, pos=QPoint(int(timeline.time_x(2)), 10))
    assert positions[-1] == pytest.approx(2, abs=0.03)
    timeline.close()


def test_one_workspace_preserves_crop_and_timeline_when_adding_tracks(
    application: QApplication,
) -> None:
    """Verify one workspace preserves crop and timeline when adding tracks."""
    window = MainWindow()
    try:
        editor = window.editor
        timeline = window.timeline_widget
        assert window.centralWidget() is editor
        assert not hasattr(window, "multitrack_action")
        first = track()
        editor.add_track(first)
        window.create_crop()
        window.rotate(90)
        crop = editor.project.crop
        editor.seek(2)
        window.step_frame(1)
        assert editor.position == pytest.approx(2 + 1 / 30)
        second = track("second.mp4", start=first.end)
        editor.add_track(second)
        assert window.centralWidget() is editor
        assert window.timeline_widget is timeline
        assert editor.project.duration == 20
        assert editor.project.crop is crop
        assert editor.project.transform.rotation == 90
        assert window.create_crop_action.isEnabled()
        assert window.transform_menu.isEnabled()
        editor._remove()
        assert editor.project.tracks == [first]
        assert window.timeline_widget is timeline
        window.new_project()
        assert not editor.project.tracks
        assert editor.project.crop is None
        assert editor.project.transform.is_identity()
    finally:
        window.close()


def test_dropping_videos_extends_same_timeline(
    application: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify dropping videos extends same timeline."""
    from PySide6.QtCore import QMimeData, QPointF, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    import cropbox.widgets.project_editor as module

    monkeypatch.setattr(module, "probe_media", lambda path: track(str(path)).media)
    window = MainWindow()
    try:
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile("/tmp/first.mp4")])
        enter = QDragEnterEvent(QPoint(200, 200), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        window.editor.timeline.dragEnterEvent(enter)
        assert enter.isAccepted()
        drop = QDropEvent(QPointF(200, 200), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        window.editor.timeline.dropEvent(drop)
        assert drop.isAccepted()
        editor = window.editor
        timeline = editor.timeline
        editor.seek(3)
        mime.setUrls([QUrl.fromLocalFile("/tmp/second.mp4")])
        drop = QDropEvent(QPointF(50, 100), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        editor.timeline.dropEvent(drop)
        assert len(editor.project.tracks) == 2
        assert editor.project.tracks[0].media.path.name == "second.mp4"
        assert editor.project.tracks[0].start == 10
        assert editor.project.duration == 20
        assert editor.timeline is timeline
        assert editor.project.tracks[1].start == 0
    finally:
        window.close()


def test_startup_trim_crop_and_position_use_the_shared_project(
    application: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify startup trim crop and position use the shared project."""
    import cropbox.widgets.project_editor as module
    from cropbox.__main__ import InitialPosition
    from cropbox.models.crop_rect import CropRect
    from cropbox.models.trim_range import TrimRange

    monkeypatch.setattr(module, "probe_media", lambda path: track(str(path)).media)
    crop = CropRect(10, 20, 100, 100)
    window = MainWindow(
        initial_media_path=Path("clip.mp4"),
        initial_trim=TrimRange(2, 6),
        initial_crop=crop,
        initial_position=InitialPosition(time_seconds=3),
    )
    try:
        editor = window.editor
        assert editor.project.crop == crop
        assert editor.project.duration == 4
        assert editor.position == 1
        assert editor.project.tracks[0].source_in == 2
        assert window.timeline_widget is editor.timeline
    finally:
        window.close()


def test_global_timeline_zoom_does_not_change_source_trims(application: QApplication) -> None:
    """Verify global timeline zoom does not change source trims."""
    first = track(source_in=2, source_out=8)
    second = track("second.mp4", start=6)
    timeline = TrackTimeline(Project([second, first]))
    assert timeline.set_view_range(2000, 12000)
    assert timeline.view_range() == (2000, 12000)
    assert (first.source_in, first.source_out) == (2, 8)
    assert second.start == 6
    timeline.reset_view_range()
    assert timeline.view_range()[0] == 0
    assert timeline.view_range()[1] >= 16000


def test_image_and_gif_share_the_same_workspace(application: QApplication, tmp_path: Path) -> None:
    """Verify image and gif share the same workspace."""
    from PySide6.QtGui import QColor, QImage

    image = QImage(32, 24, QImage.Format_RGB32)
    image.fill(QColor("red"))
    path = tmp_path / "still.png"
    image.save(str(path))
    # A valid single-frame GIF; GIF media follows the same track/playhead path.
    gif = tmp_path / "animated.gif"
    gif.write_bytes(
        bytes.fromhex(
            "47494638396101000100800000000000ffffff21f904010a0000002c00000000010001000002024401003b"
        )
    )
    window = MainWindow()
    try:
        editor = window.editor
        editor.add_paths([path])
        timeline = editor.timeline
        assert editor.project.tracks[0].media.is_still_image
        assert not editor.preview.frame.isNull()
        window.create_crop()
        crop = editor.project.crop
        # Construct GIF media explicitly so this UI check doesn't require ffprobe.
        media = MediaInfo(gif, 1, 1, 1, 10, "gif", None, "gif", False)
        editor.add_track(Track(media, start=5))
        editor.seek(5.1)
        assert not editor.preview.frame.isNull()
        assert editor.timeline is timeline
        assert editor.project.crop is crop
        assert editor.project.duration == 6
    finally:
        window.close()


def test_workspace_has_only_preview_and_resizable_timeline(application: QApplication) -> None:
    """Verify workspace has only preview and resizable timeline."""
    from PySide6.QtWidgets import QCheckBox, QDoubleSpinBox, QPushButton

    editor = ProjectEditor()
    try:
        assert editor.splitter.orientation() == Qt.Vertical
        assert editor.splitter.count() == 2
        assert editor.splitter.widget(0) is editor.preview
        assert not editor.findChildren(QPushButton)
        assert not editor.findChildren(QDoubleSpinBox)
        assert not editor.findChildren(QCheckBox)
    finally:
        editor.shutdown()


def test_trim_handles_move_inside_full_source_strip(application: QApplication) -> None:
    """Verify trim handles move inside full source strip."""
    clip = track()
    timeline = TrackTimeline(Project([clip]))
    timeline.resize(1000, 150)
    timeline.show()
    y = timeline.RULER_HEIGHT + timeline.ROW_HEIGHT // 2
    source = timeline.source_rect(0, clip)
    x = int(timeline.time_x(0))
    target = int(timeline.time_x(2))
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(x, y))
    QTest.mouseMove(timeline, QPoint(target, y))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(target, y))
    assert clip.source_in == pytest.approx(2, abs=0.03)
    assert clip.start == pytest.approx(2, abs=0.03)
    assert clip.end == 10
    assert timeline.source_rect(0, clip) == source
    assert timeline.clip_rect(0, clip).left() > source.left()
    x = int(timeline.time_x(10))
    target = int(timeline.time_x(7))
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(x, y))
    QTest.mouseMove(timeline, QPoint(target, y))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(target, y))
    assert clip.source_out == pytest.approx(7, abs=0.03)
    assert timeline.source_rect(0, clip) == source
    assert timeline.clip_rect(0, clip).right() < source.right()
    timeline.close()


def test_track_context_actions_and_background_timing_controls(application: QApplication) -> None:
    """Verify track context actions and background timing controls."""
    editor = ProjectEditor()
    try:
        clip = track()
        editor.add_track(clip)
        menu = editor.timeline_menu(QPoint(40, editor.timeline.RULER_HEIGHT + 15))
        actions = {action.text(): action for action in menu.actions()}
        assert {"Mute track", "Enabled", "Move up", "Move down", "Remove track"} <= actions.keys()
        actions["Mute track"].trigger()
        assert clip.muted
        actions["Enabled"].trigger()
        assert not clip.enabled
        menu.deleteLater()
        background = editor.timeline_menu(QPoint(400, 500))
        actions = {action.text(): action for action in background.actions()}
        assert {
            "Timeline start…",
            "Source in…",
            "Source out…",
            "Reset clip",
            "Add media…",
        } <= actions.keys()
        assert "Remove track" not in actions
        background.deleteLater()
    finally:
        editor.shutdown()


def test_track_grip_reorders_without_changing_timing(application: QApplication) -> None:
    """Verify track grip reorders without changing timing."""
    first, second = track("one.mp4"), track("two.mp4", start=10)
    timeline = TrackTimeline(Project([first, second]))
    timeline.resize(1000, 180)
    timeline.show()
    y = timeline.RULER_HEIGHT + timeline.ROW_HEIGHT // 2
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(12, y))
    QTest.mouseMove(timeline, QPoint(12, y + timeline.ROW_HEIGHT))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(12, y + timeline.ROW_HEIGHT))
    assert timeline.project.tracks == [second, first]
    assert first.start == 0 and second.start == 10
    timeline.close()


def test_thumbnail_results_ignore_stale_jobs(application: QApplication) -> None:
    """Verify thumbnail results ignore stale jobs."""
    from PySide6.QtGui import QImage

    clip = track()
    timeline = TrackTimeline(Project([clip]))
    image = QImage(84, 44, QImage.Format_RGB32)
    timeline.thumbnails[clip.id] = (2, 0, 10, [None])
    timeline.set_thumbnail(clip.id, 1, 0, image)
    assert timeline.thumbnails[clip.id][3][0] is None
    timeline.set_thumbnail(clip.id, 2, 0, image)
    assert timeline.thumbnails[clip.id][3][0] is image


def test_export_dialog_controls_output_fps_without_changing_timeline(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify export dialog controls output fps without changing timeline."""
    from PySide6.QtWidgets import QDialog

    import cropbox.widgets.project_editor as module
    from cropbox.widgets.export_dialog import ExportDialog, ExportOptions

    editor = ProjectEditor()
    try:
        editor.add_track(track())
        dialog = ExportDialog(Path("clip.mp4"), (320, 240), True, False, frame_rate=30)
        assert dialog.frame_rate_spin.value() == 30
        dialog.frame_rate_spin.setValue(24)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("MP4"))
        dialog.path_edit.setText(str(tmp_path / "result.mp4"))
        dialog._accept()
        accepted_options = dialog.options()
        assert accepted_options is not None
        assert accepted_options.frame_rate == 24
        options = ExportOptions(tmp_path / "out.mp4", (160, 120), 23, 128, True, None, False, 24)

        class Dialog:
            """Supply deterministic export options without opening a modal dialog."""

            def __init__(self, **kwargs: Any) -> None:
                """Capture export settings passed to the test dialog."""
                assert kwargs["frame_rate"] == 30

            def exec(self) -> int:
                """Accept the fake export dialog."""
                return QDialog.Accepted

            def options(self) -> ExportOptions:
                """Return predetermined export choices."""
                return options

        monkeypatch.setattr(module, "ExportDialog", Dialog)
        commands = []
        monkeypatch.setattr(
            editor._exporter, "start", lambda command, path: commands.append(command)
        )
        editor.export()
        filters = commands[0][commands[0].index("-filter_complex") + 1]
        assert "fps=24" in filters
        assert "scale=160:120" in filters
        assert editor.project.fps == 30
        assert (editor.project.width, editor.project.height) == (320, 240)
    finally:
        editor.shutdown()


def test_global_handles_do_not_change_track_source_trims(application: QApplication) -> None:
    """Verify global handles do not change track source trims."""
    clip = track(source_in=1, source_out=9, start=2)
    timeline = TrackTimeline(Project([clip]))
    timeline.resize(1000, 180)
    timeline.show()
    changes = []
    timeline.trimChanged.connect(lambda: changes.append(timeline.project.trim_range))
    for edge, target in (("left", 3), ("right", 7)):
        rect = timeline.global_trim_rect()
        x = rect.left() if edge == "left" else rect.right()
        QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(round(x), 35))
        QTest.mouseMove(timeline, QPoint(round(timeline.time_x(target)), 35))
        QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(round(timeline.time_x(target)), 35))
    assert timeline.project.trim_range == pytest.approx((3, 7), abs=0.02)
    assert len(changes) >= 2
    assert (clip.start, clip.source_in, clip.source_out) == (2, 1, 9)
    before = timeline.project.trim_range[1]
    timeline.nudge_trim(-1)
    assert timeline.project.trim_range[1] == pytest.approx(before - 1 / 30)
    timeline.close()


def test_playback_loops_and_stops_at_global_trim(application: QApplication) -> None:
    """Verify playback loops and stops at global trim."""
    editor = ProjectEditor()
    try:
        editor.add_track(track())
        assert editor.set_trim(2, 6)
        assert editor.position == 2
        editor.seek(9)
        assert editor.position == 6
        editor.toggle_play()
        assert editor.position == 2
        assert editor._playing
        editor._clock_origin = 7  # deterministically advance beyond the trim end
        editor._tick()
        assert editor.position == 2
        assert editor._playing
        editor.loop_playback = False
        editor._clock_origin = 7
        editor._tick()
        assert editor.position == 6
        assert not editor._playing
        editor.reset_trim()
        assert editor.project.trim_range == (0, 10)
        editor.clear_project()
        assert editor.project.trim_start == 0
        assert editor.project.trim_end is None
    finally:
        editor.shutdown()


def test_timeline_drop_preview_loads_and_cancels_without_editing(
    application: QApplication, tmp_path: Path
) -> None:
    """Verify timeline drop preview loads and cancels without editing."""
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QImage

    path = tmp_path / "still.png"
    image = QImage(80, 60, QImage.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(path))
    editor = ProjectEditor()
    editor.resize(900, 600)
    editor.show()
    try:
        assert not editor.acceptDrops()
        assert not editor.preview.acceptDrops()
        assert editor.timeline.acceptDrops()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        enter = QDragEnterEvent(QPoint(250, 80), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(editor.timeline, enter)
        assert enter.isAccepted()
        assert editor.project.tracks == []
        assert editor.timeline.drop_items[0]["path"] == path
        for _ in range(100):
            QTest.qWait(10)
            if not editor.timeline.drop_items[0].get("image", QImage()).isNull():
                break
        item = editor.timeline.drop_items[0]
        assert item["duration"] == 5
        assert item["image"].pixelColor(0, 0).red() == 255
        assert editor.timeline.drop_start == 0
        assert not editor.timeline.grab().isNull()
        generation = editor._drop_generation
        QApplication.sendEvent(editor.timeline, QDragLeaveEvent())
        assert editor.timeline.drop_items == []
        editor._drop_preview_ready(generation, 0, None, image)
        assert editor.timeline.drop_items == []
        assert editor.project.tracks == []
    finally:
        editor.shutdown()
        editor.close()


def test_drop_preview_position_and_multiple_files_match_commit(
    application: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify drop preview position and multiple files match commit."""
    from PySide6.QtCore import QMimeData, QPointF, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

    import cropbox.widgets.project_editor as module

    monkeypatch.setattr(module, "probe_media", lambda path: track(str(path)).media)
    editor = ProjectEditor()
    try:
        editor.add_track(track("existing.mp4"))
        timeline = editor.timeline
        timeline.resize(1000, 300)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile("/tmp/one.mp4"), QUrl.fromLocalFile("/tmp/two.mp4")])
        enter = QDragEnterEvent(QPoint(300, 70), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        timeline.dragEnterEvent(enter)
        pos = QPoint(round(timeline.time_x(4)), 70)
        move = QDragMoveEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        timeline.dragMoveEvent(move)
        expected = timeline.drop_start
        assert expected == pytest.approx(4, abs=0.02)
        assert len(editor.project.tracks) == 1
        drop = QDropEvent(QPointF(pos), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        timeline.dropEvent(drop)
        assert drop.isAccepted()
        assert timeline.drop_items == []
        first, second, existing = editor.project.tracks
        assert first.media.path.name == "one.mp4"
        assert second.media.path.name == "two.mp4"
        assert first.start == expected
        assert second.start == expected + 10
        assert existing.start == 0
    finally:
        editor.shutdown()


@pytest.mark.parametrize(
    "button, y", [(Qt.LeftButton, 35), (Qt.LeftButton, 140), (Qt.MiddleButton, 78)]
)
def test_drag_pan_preserves_clips_and_trim(
    application: QApplication, button: Qt.MouseButton, y: int
) -> None:
    """Verify drag pan preserves clips and trim."""
    clip = track()
    project = Project([clip])
    project.set_trim(1, 9)
    timeline = TrackTimeline(project)
    timeline.resize(1000, 180)
    timeline.set_view_range(2000, 7000)
    timeline.show()
    seeks: List[float] = []
    timeline.seekRequested.connect(seeks.append)
    QTest.mousePress(timeline, button, pos=QPoint(600, y))
    QTest.mouseMove(timeline, QPoint(400, y))
    QTest.mouseRelease(timeline, button, pos=QPoint(400, y))
    start, end = timeline.view_range()
    assert start > 2000
    assert end - start == 5000
    assert not seeks
    assert (clip.start, clip.source_in, clip.source_out) == (0, 0, 10)
    assert project.trim_range == (1, 9)
    # Dragging beyond zero clamps the view without changing its zoom.
    QTest.mousePress(timeline, button, pos=QPoint(200, y))
    QTest.mouseMove(timeline, QPoint(990, y))
    QTest.mouseRelease(timeline, button, pos=QPoint(990, y))
    assert timeline.view_range() == (0, 5000)
    timeline.close()


def test_top_ruler_scrubs_without_panning(application: QApplication) -> None:
    """Verify top ruler scrubs without panning."""
    timeline = TrackTimeline(Project([track()]))
    timeline.resize(1000, 180)
    timeline.set_view_range(2000, 7000)
    timeline.show()
    positions: List[float] = []
    timeline.seekRequested.connect(positions.append)
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(round(timeline.time_x(3)), 10))
    QTest.mouseMove(timeline, QPoint(round(timeline.time_x(6)), 10))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(round(timeline.time_x(6)), 10))
    assert positions[0] == pytest.approx(3, abs=0.02)
    assert positions[-1] == pytest.approx(6, abs=0.02)
    assert timeline.view_range() == (2000, 7000)
    timeline.close()


def test_session_round_trip_and_missing_media_preserves_edit(
    application: QApplication, tmp_path: Path
) -> None:
    """Verify session round trip and missing media preserves edit."""
    import json

    from PySide6.QtGui import QColor, QImage

    from cropbox.media.probe import ProbeError, probe_media
    from cropbox.models.crop_rect import CropRect
    from cropbox.models.transform import TransformState

    image_path = tmp_path / "source.png"
    image = QImage(100, 80, QImage.Format_RGB32)
    image.fill(QColor("blue"))
    assert image.save(str(image_path))
    editor = ProjectEditor()
    try:
        media = probe_media(image_path)
        lower = Track(media, source_in=1, source_out=5, start=0)
        upper = Track(media, source_in=0, source_out=3, start=2, muted=True)
        editor.add_track(lower)
        editor.add_track(upper)
        editor.project.crop = CropRect(2, 4, 60, 50)
        editor.project.transform = TransformState(rotation=90, flip_horizontal=True)
        editor.project.playback_rate = 2
        editor.set_trim(1, 4)
        editor.seek(2.5)
        editor.timeline.set_view_range(1000, 6000)
        editor.loop_playback = False
        path = tmp_path / "edit.json"
        editor.save_session_file(path)
        data = json.loads(path.read_text())
        assert data["project"]["tracks"][0]["path"] == str(image_path.resolve())
        editor.clear_project()
        editor.open_session_file(path)
        assert [t.id for t in editor.project.tracks] == [upper.id, lower.id]
        assert editor.project.tracks[0].muted
        assert editor.project.tracks[1].source_in == 1
        assert editor.project.crop == CropRect(2, 4, 60, 50)
        assert editor.project.transform.rotation == 90
        assert editor.project.transform.flip_horizontal
        assert editor.project.playback_rate == 2
        assert editor.project.trim_range == (1, 4)
        assert editor.position == 2.5
        assert editor.timeline.view_range() == (1000, 6000)
        assert editor.timeline.selected_id == upper.id
        assert not editor.loop_playback
        data["project"]["tracks"][0]["path"] = "missing.mp4"
        path.write_text(json.dumps(data))
        with pytest.raises((ProbeError, OSError)):
            editor.open_session_file(path)
        assert [t.id for t in editor.project.tracks] == [upper.id, lower.id]
        assert editor.position == 2.5
    finally:
        editor.shutdown()


def test_timeline_play_button_controls_playback(application: QApplication) -> None:
    """Verify timeline play button controls playback."""
    editor = ProjectEditor()
    try:
        editor.add_track(track())
        QTest.mouseClick(editor.timeline.play_button, Qt.LeftButton)
        assert editor._playing
        QTest.mouseClick(editor.timeline.play_button, Qt.LeftButton)
        assert not editor._playing
    finally:
        editor.shutdown()


def test_window_restores_session_on_launch(application: QApplication) -> None:
    """Verify window restores session on launch."""
    project = Project(width=640, height=480, playback_rate=2)
    window = MainWindow(initial_session=(project, {"position": 0, "loop_playback": False}))
    try:
        assert window.editor.project.width == 640
        assert window.editor.project.height == 480
        assert window.editor.project.playback_rate == 2
        assert not window.editor.loop_playback
        assert not window.loop_playback_action.isChecked()
    finally:
        window.close()


def test_track_scroll_keeps_ruler_fixed_and_hit_testing_aligned(application: QApplication) -> None:
    """Verify track scroll keeps ruler fixed and hit testing aligned."""
    clips = [track(f"clip-{i}.mp4") for i in range(8)]
    timeline = TrackTimeline(Project(clips))
    timeline.resize(900, 220)
    timeline.show()
    application.processEvents()
    before = timeline.grab().toImage().copy(0, 0, 880, timeline.RULER_HEIGHT)
    handle = timeline.global_trim_rect()
    button_position = timeline.play_button.pos()
    timeline.vertical_scrollbar.setValue(3 * timeline.ROW_HEIGHT)
    after = timeline.grab().toImage().copy(0, 0, 880, timeline.RULER_HEIGHT)
    assert before == after
    assert timeline.global_trim_rect() == handle
    assert timeline.play_button.pos() == button_position
    point = QPoint(60, timeline.RULER_HEIGHT + 25)
    assert timeline.track_at(point) is clips[3]
    assert timeline.track_at(QPoint(300, 10)) is None
    QTest.mouseClick(timeline, Qt.LeftButton, pos=point)
    assert timeline.selected_id == clips[3].id
    positions: List[float] = []
    timeline.seekRequested.connect(positions.append)
    QTest.mouseClick(timeline, Qt.LeftButton, pos=QPoint(round(timeline.time_x(4)), 10))
    assert positions[-1] == pytest.approx(4, abs=0.02)
    timeline.close()


def test_horizontal_scrollbar_tracks_zoom_and_pan_without_editing(
    application: QApplication,
) -> None:
    """Verify horizontal scrollbar tracks zoom and pan without editing."""
    clip = track()
    timeline = TrackTimeline(Project([clip]))
    timeline.resize(900, 220)
    timeline.show()
    assert timeline.horizontal_scrollbar.isHidden()
    timeline.set_view_range(2000, 6000)
    scrollbar = timeline.horizontal_scrollbar
    assert not scrollbar.isHidden()
    assert scrollbar.value() == 2000
    assert scrollbar.pageStep() == 4000
    scrollbar.setValue(5000)
    assert timeline.view_range() == (5000, 9000)
    timeline.pan_view(-1)
    assert scrollbar.value() == 4000
    assert (clip.start, clip.source_in, clip.source_out) == (0, 0, 10)
    timeline.reset_view_range()
    assert scrollbar.isHidden()
    timeline.close()
