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
