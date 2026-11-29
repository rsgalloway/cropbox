# SPDX-License-Identifier: BSD-3-Clause

"""Regression checks for cli."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pytest

from cropbox import __version__
from cropbox.__main__ import (
    InitialPosition,
    _build_initial_crop,
    _build_initial_position,
    _build_initial_trim,
    _build_parser,
    _parse_time_value,
)
from cropbox.models.project import Project
from cropbox.models.session import Session


def test_parse_time_value_seconds() -> None:
    """Verify parse time value seconds."""
    assert _parse_time_value("12.5") == 12.5


def test_parse_time_value_hms() -> None:
    """Verify parse time value hms."""
    assert _parse_time_value("00:01:02.500") == 62.5


def test_build_initial_trim_from_args() -> None:
    """Verify build initial trim from args."""
    parser = _build_parser()
    args = parser.parse_args(["input.mp4", "--trim-in", "1.25", "--trim-out", "00:00:02.500"])
    trim = _build_initial_trim(args, parser)

    assert trim is not None
    assert trim.start == 1.25
    assert trim.end == 2.5


def test_build_initial_crop_from_args() -> None:
    """Verify build initial crop from args."""
    parser = _build_parser()
    args = parser.parse_args(["input.mp4", "--crop", "10", "20", "300", "200"])
    crop = _build_initial_crop(args, parser)

    assert crop is not None
    assert crop.x == 10
    assert crop.y == 20
    assert crop.width == 300
    assert crop.height == 200


def test_parser_accepts_headless_output_options() -> None:
    """Verify parser accepts headless output options."""
    parser = _build_parser()
    args = parser.parse_args(["input.mp4", "-o", "output.mp4", "--force"])

    assert str(args.out) == "output.mp4"
    assert args.force is True


def test_build_initial_position_from_time_args() -> None:
    """Verify build initial position from time args."""
    parser = _build_parser()
    args = parser.parse_args(["input.mp4", "--current-time", "00:00:02.500"])
    position = _build_initial_position(args, parser)

    assert position == InitialPosition(time_seconds=2.5)


def test_build_initial_position_from_frame_args() -> None:
    """Verify build initial position from frame args."""
    parser = _build_parser()
    args = parser.parse_args(["input.mp4", "--current-frame", "42"])
    position = _build_initial_position(args, parser)

    assert position == InitialPosition(frame=42)


def test_parser_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify parser version flag prints version."""
    parser = _build_parser()

    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["--version"])

    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == f"cropbox {__version__}"


def test_cli_opens_json_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify cli opens json session."""
    import sys
    from types import SimpleNamespace

    from cropbox.__main__ import main
    from cropbox.models.session import save_session

    path = tmp_path / "edit.JSON"
    save_session(path, Project(width=640, height=480), {"position": 0})
    calls: List[Dict[str, Session]] = []

    def launch(initial_session: Session) -> int:
        """Capture the validated session passed to GUI startup."""
        calls.append({"initial_session": initial_session})
        return 0

    monkeypatch.setitem(sys.modules, "cropbox.app", SimpleNamespace(main=launch))
    monkeypatch.setattr(sys, "argv", ["cropbox", str(path)])
    assert main() == 0
    project, workspace = calls[0]["initial_session"]
    assert (project.width, project.height) == (640, 480)
    assert workspace["position"] == 0


def test_cli_missing_session_reports_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify cli missing session reports error."""
    import sys

    from cropbox.__main__ import main

    monkeypatch.setattr(sys, "argv", ["cropbox", str(tmp_path / "missing.json")])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "could not open session" in capsys.readouterr().err


def test_cli_rejects_media_options_for_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify cli rejects media options for session."""
    import sys

    from cropbox.__main__ import main

    monkeypatch.setattr(sys, "argv", ["cropbox", "edit.json", "-o", "output.mp4"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "require a media file" in capsys.readouterr().err
