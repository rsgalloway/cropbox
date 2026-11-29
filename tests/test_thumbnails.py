"""Regression checks for thumbnails."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

from cropbox.media.thumbnails import ThumbnailGenerator


def test_thumbnail_process_cannot_read_or_reconfigure_shell_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify thumbnail process cannot read or reconfigure shell input."""
    calls = []

    def run(command: List[str], **kwargs: Any) -> SimpleNamespace:
        """Run a test command and return captured output."""
        calls.append((command, kwargs))
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr("cropbox.media.thumbnails.subprocess.run", run)
    ThumbnailGenerator._extract_thumbnail(Path("clip.mp4"), 0, 84, 44)
    command, options = calls[0]
    assert "-nostdin" in command
    assert options["stdin"] == subprocess.DEVNULL


def test_slow_worker_can_finish_after_qobject_deletion() -> None:
    """A slow extraction may outlive stop without emitting through a deleted QObject."""
    import os
    import sys

    script = """
import threading
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QImage
from cropbox.media.thumbnails import ThumbnailGenerator, ThumbnailRequest
app = QCoreApplication([])
started, release = threading.Event(), threading.Event()
failures = []
threading.excepthook = lambda args: failures.append(str(args.exc_value))
def extract(path, position, width, height):
    started.set()
    release.wait(5)
    return QImage(2, 2, QImage.Format_RGB32)
ThumbnailGenerator._extract_thumbnail = staticmethod(extract)
worker = ThumbnailGenerator()
thread = worker._thread
try:
    worker.submit(ThumbnailRequest(1, Path("slow.mp4"), 0, 100, 84, 44, 1))
    assert started.wait(2)
    worker.stop()
    assert thread.is_alive()
    worker.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    release.set()
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert not failures, failures
finally:
    release.set()
    thread.join(timeout=2)
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src")),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
