"""Regression checks for project export."""

from __future__ import annotations

import array
import json
import shutil
import subprocess
from pathlib import Path
from typing import List, Tuple

import pytest
from PySide6.QtWidgets import QApplication

from cropbox.media.project_export import build_project_export_command
from cropbox.models.media_info import MediaInfo
from cropbox.models.project import Project, Track


def run(command: List[str]) -> bytes:
    """Run a test command and return captured output."""
    return subprocess.run(command, check=True, capture_output=True, timeout=30).stdout


@pytest.fixture(scope="module")
def rendered_project(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Project, Path]:
    """Render mixed-rate sources with overlap, gaps, and distinct color/audio segments."""
    tmp_path = tmp_path_factory.mktemp("multitrack_render")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg integration test")
    media = []
    for name, color, size, fps, tone in (
        ("red", "red", "64x96", 10, 440),
        ("blue", "blue", "96x64", 24, 880),
    ):
        path = tmp_path / f"{name}.mp4"
        source = f"color={color}:s={size}:r={fps}:d=2"
        if name == "red":
            source = (
                f"color=red:s={size}:r={fps}:d=1[a];"
                f"color=lime:s={size}:r={fps}:d=1[b];[a][b]concat=n=2:v=1:a=0"
            )
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                source,
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={tone}:duration=2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(path),
            ]
        )
        width, height = map(int, size.split("x"))
        media.append(MediaInfo(path, 2, width, height, fps, "h264", "aac", "mp4", True))
    lower = Track(media[0], source_in=0.2, source_out=1.95, start=0.25)
    upper = Track(media[1], source_in=0.4, source_out=1.1, start=1, muted=True)
    project = Project([upper, lower], width=96, height=96, fps=20)
    output = tmp_path / "edit.mp4"
    run(build_project_export_command(project, output))
    return project, output


def test_export_renders_gaps_cuts_overlap_and_letterboxing(
    rendered_project: Tuple[Project, Path]
) -> None:
    """Verify export renders gaps cuts overlap and letterboxing."""
    project, output = rendered_project
    info = json.loads(
        run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(output)])
    )
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (96, 96)
    assert abs(float(info["format"]["duration"]) - 2.0) < 0.1
    raw = run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(output),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-an",
            "pipe:1",
        ]
    )

    def pixel(frame: int, x: int = 48, y: int = 48) -> Tuple[int, int, int]:
        """Read an RGB pixel from a decoded frame."""
        offset = (frame * 96 * 96 + y * 96 + x) * 3
        return raw[offset], raw[offset + 1], raw[offset + 2]

    assert max(pixel(2)) < 10  # initial gap
    assert pixel(10)[0] > 220  # lower red track
    assert pixel(25)[2] > 220  # upper blue track
    assert pixel(37)[1] > 220  # lower resumes at its advanced source time (now green)
    assert max(pixel(10, x=2)) < 10  # portrait source pillarbox
    assert max(pixel(25, y=2)) < 10  # landscape source letterbox


def test_export_audio_follows_visible_track_and_mute(
    rendered_project: Tuple[Project, Path]
) -> None:
    """Verify export audio follows visible track and mute."""
    _, output = rendered_project
    raw = run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(output),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-f",
            "f32le",
            "pipe:1",
        ]
    )
    samples = array.array("f", raw)

    def rms(start: float, end: float) -> float:
        """Measure audio energy in the requested seconds interval."""
        values = samples[int(start * 48000) : int(end * 48000)]
        return (sum(v * v for v in values) / len(values)) ** 0.5

    assert rms(0.05, 0.15) < 0.001
    assert rms(0.5, 0.8) > 0.02
    assert rms(1.2, 1.5) < 0.001  # muted upper track does not reveal lower audio
    assert rms(1.8, 1.9) > 0.02


def test_empty_project_cannot_export() -> None:
    """Verify empty project cannot export."""
    with pytest.raises(ValueError, match="enabled"):
        build_project_export_command(Project(), Path("edit.mp4"))


def test_qt_preview_seeks_to_matching_sources_and_gaps(
    rendered_project: Tuple[Project, Path]
) -> None:
    """Verify qt preview seeks to matching sources and gaps."""
    from PySide6.QtTest import QTest

    from cropbox.widgets.project_editor import ProjectEditor

    app = QApplication.instance() or QApplication([])
    project, _ = rendered_project
    editor = ProjectEditor()
    try:
        for track in reversed(project.tracks):
            editor.add_track(track)
        QTest.qWait(300)
        for position, channel in ((0.5, 0), (1.2, 2), (1.8, 1)):
            editor.seek(position)
            for _ in range(40):
                QTest.qWait(25)
                frame = editor.preview.frame
                if not frame.isNull():
                    break
            assert not frame.isNull(), f"No preview frame at {position}"
            color = frame.pixelColor(frame.width() // 2, frame.height() // 2)
            assert (color.red(), color.green(), color.blue())[channel] > 220
        editor.seek(0.1)
        assert editor.preview.frame.isNull()
    finally:
        editor.shutdown()


def test_shared_crop_transform_and_speed_apply_to_entire_edit(
    rendered_project: Tuple[Project, Path], tmp_path: Path
) -> None:
    """Verify shared crop transform and speed apply to entire edit."""
    from dataclasses import replace

    from cropbox.models.crop_rect import CropRect
    from cropbox.models.transform import TransformState

    project, _ = rendered_project
    project = replace(
        project,
        crop=CropRect(20, 0, 48, 80),
        transform=TransformState(rotation=90),
        playback_rate=2.0,
    )
    output = tmp_path / "cropped.mov"
    run(build_project_export_command(project, output, include_audio=False))
    info = json.loads(
        run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(output)])
    )
    assert len(info["streams"]) == 1
    assert (info["streams"][0]["width"], info["streams"][0]["height"]) == (80, 48)
    assert abs(float(info["format"]["duration"]) - 1.0) < 0.15
    for position, channel in ((0.3, 0), (0.65, 2), (0.9, 1)):
        raw = run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                str(position),
                "-i",
                str(output),
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "pipe:1",
            ]
        )
        offset = (24 * 80 + 40) * 3
        assert raw[offset + channel] > 220


def test_gif_and_png_exports_use_the_project_pipeline(
    rendered_project: Tuple[Project, Path], tmp_path: Path
) -> None:
    """Verify gif and png exports use the project pipeline."""
    from dataclasses import replace

    project, _ = rendered_project
    project = replace(project, tracks=[project.tracks[0]])
    gif = tmp_path / "edit.gif"
    run(build_project_export_command(project, gif, output_size=(32, 32), gif_colors=16))
    assert gif.read_bytes().startswith(b"GIF")
    sequence = tmp_path / "frame_%03d.png"
    run(build_project_export_command(project, sequence, output_size=(32, 32)))
    assert (tmp_path / "frame_001.png").exists()
    assert len(list(tmp_path.glob("frame_*.png"))) > 1


def test_still_image_uses_shared_crop_and_exports_one_png(tmp_path: Path) -> None:
    """Verify still image uses shared crop and exports one png."""
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg integration test")
    from PySide6.QtGui import QColor, QImage

    from cropbox.models.crop_rect import CropRect

    path = tmp_path / "source.png"
    image = QImage(32, 24, QImage.Format_RGB32)
    image.fill(QColor("red"))
    image.save(str(path))
    source = MediaInfo(path, 0, 32, 24, None, "png", None, "png", False, True)
    project = Project([Track(source)], width=32, height=24, crop=CropRect(4, 4, 16, 12))
    output = tmp_path / "cropped.png"
    run(build_project_export_command(project, output, still_image=True))
    result = QImage(str(output))
    assert (result.width(), result.height()) == (16, 12)
    assert result.pixelColor(8, 6).red() > 220


def test_real_thumbnail_workers_and_players_close_cleanly(
    rendered_project: Tuple[Project, Path]
) -> None:
    """Verify real thumbnail workers and players close cleanly."""
    import os
    import sys

    project, _ = rendered_project
    script = """
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from cropbox.widgets.main_window import MainWindow
app = QApplication([])
window = MainWindow(initial_media_path=Path(sys.argv[1]))
window.show()
window.editor.add_paths([Path(sys.argv[2])])
window.editor.seek(0.5)
loaded = []
def check():
    entries = window.editor.timeline.thumbnails
    if len(entries) == 2 and all(all(image is not None for image in entry[3]) for entry in entries.values()):
        loaded.append(True)
        timer.stop()
        window.close()
timer = QTimer()
timer.timeout.connect(check)
timer.start(50)
QTimer.singleShot(8000, window.close)
app.exec()
assert loaded, "Both track thumbnail strips must load before shutdown"
print("closed cleanly")
"""
    env = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(project.tracks[1].media.path),
            str(project.tracks[0].media.path),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "closed cleanly" in result.stdout


def test_export_uses_global_trim_across_tracks(
    rendered_project: Tuple[Project, Path], tmp_path: Path
) -> None:
    """Verify export uses global trim across tracks."""
    from dataclasses import replace

    project, _ = rendered_project
    project = replace(project, trim_start=0.75, trim_end=1.5)
    output = tmp_path / "trimmed.mp4"
    run(build_project_export_command(project, output))
    info = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)]))
    for stream in info["streams"]:
        assert float(stream["duration"]) == pytest.approx(0.75, abs=0.06)
    for position, channel in ((0.05, 0), (0.4, 2)):
        raw = run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                str(position),
                "-i",
                str(output),
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "pipe:1",
            ]
        )
        assert raw[(48 * 96 + 48) * 3 + channel] > 220


def test_concurrent_thumbnails_preserve_terminal_settings(
    rendered_project: Tuple[Project, Path]
) -> None:
    """Verify concurrent thumbnails preserve terminal settings."""
    import os
    import sys

    pty = pytest.importorskip("pty")
    termios = pytest.importorskip("termios")
    project, _ = rendered_project
    assert "-nostdin" in build_project_export_command(project, Path("out.mp4"))
    master, slave = pty.openpty()
    try:
        before = termios.tcgetattr(slave)
        script = """
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from cropbox.media.thumbnails import ThumbnailGenerator
from PySide6.QtGui import QGuiApplication
app = QGuiApplication([])
with ThreadPoolExecutor(max_workers=4) as pool:
    images = list(pool.map(lambda i: ThumbnailGenerator._extract_thumbnail(
        Path(sys.argv[1]), i * 50, 84, 44), range(12)))
assert all(image is not None and not image.isNull() for image in images)
images.clear()
"""
        env = dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
        )
        subprocess.run(
            [sys.executable, "-c", script, str(project.tracks[0].media.path)],
            stdin=slave,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            check=True,
            timeout=30,
        )
        assert termios.tcgetattr(slave) == before
    finally:
        os.close(slave)
        os.close(master)


@pytest.mark.parametrize("suffix, dimensions", [("png", (101, 81)), ("mp4", (100, 80))])
def test_odd_canvas_is_preserved_until_video_encoding(
    tmp_path: Path, suffix: str, dimensions: Tuple[int, int]
) -> None:
    """PNG preserves every source pixel while H.264 receives even output dimensions."""
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg integration test")
    from PySide6.QtGui import QColor, QImage

    from cropbox.media.probe import probe_media
    from cropbox.widgets.project_editor import ProjectEditor

    app = QApplication.instance() or QApplication([])
    source = tmp_path / "odd.png"
    image = QImage(101, 81, QImage.Format_RGB32)
    image.fill(QColor("red"))
    image.setPixelColor(100, 80, QColor("lime"))
    assert image.save(str(source))
    editor = ProjectEditor()
    try:
        editor.add_track(Track(probe_media(source), source_out=0.1))
        assert (editor.project.width, editor.project.height) == (101, 81)
        output = tmp_path / f"result.{suffix}"
        run(build_project_export_command(editor.project, output, still_image=suffix == "png"))
        result = probe_media(output)
        assert (result.width, result.height) == dimensions
        if suffix == "png":
            assert QImage(str(output)) == image
    finally:
        editor.shutdown()
        app.processEvents()


def test_odd_crop_and_black_gap_preserve_png_dimensions(tmp_path: Path) -> None:
    """RGB compositing keeps odd canvas and crop edges through gaps and layer cuts."""
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg integration test")
    from PySide6.QtGui import QColor, QImage

    from cropbox.media.probe import probe_media
    from cropbox.models.crop_rect import CropRect

    source = tmp_path / "source.png"
    image = QImage(101, 81, QImage.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(source))
    project = Project(
        [Track(probe_media(source), start=0.1, source_out=0.1)],
        width=101,
        height=81,
        fps=10,
        crop=CropRect(2, 4, 99, 77),
    )
    run(build_project_export_command(project, tmp_path / "frame_%02d.png"))
    gap, clip = QImage(str(tmp_path / "frame_01.png")), QImage(str(tmp_path / "frame_02.png"))
    assert (gap.width(), gap.height()) == (99, 77)
    assert (clip.width(), clip.height()) == (99, 77)
    assert gap.pixelColor(98, 76) == QColor("black")
    assert clip.pixelColor(98, 76) == QColor("red")
