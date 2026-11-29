"""Regression checks for project."""

from __future__ import annotations

from pathlib import Path
from typing import TypedDict

import pytest

from cropbox.models.media_info import MediaInfo
from cropbox.models.project import Project, Track


class SourceRange(TypedDict, total=False):
    """Optional numeric clip fields used to exercise range validation."""

    source_in: float
    source_out: float
    start: float


def media(name: str = "clip.mp4", duration: float = 10.0, audio: bool = True) -> MediaInfo:
    """Build synthetic video metadata without probing a real file."""
    return MediaInfo(Path(name), duration, 320, 240, 30, "h264", "aac", "mp4", audio)


def test_source_trim_and_timeline_offset_are_independent() -> None:
    """Verify source trim and timeline offset are independent."""
    track = Track(media(), source_in=3, source_out=7, start=12)
    assert track.duration == 4
    assert track.end == 16
    assert track.source_time(13) == 4


def test_top_track_wins_and_lower_track_resumes_after_overlap() -> None:
    """Verify top track wins and lower track resumes after overlap."""
    lower = Track(media("lower.mp4"), source_out=6)
    upper = Track(media("upper.mp4"), source_in=2, source_out=4, start=2)
    project = Project([upper, lower])
    assert [(s.start, s.end, s.track) for s in project.segments()] == [
        (0, 2, lower),
        (2, 4, upper),
        (4, 6, lower),
    ]
    assert project.visible_track(2) is upper
    assert project.visible_track(4) is lower
    assert project.visible_track(6) is None
    upper.enabled = False
    assert [(s.start, s.end, s.track) for s in project.segments()] == [(0, 6, lower)]


def test_black_gaps_and_disabled_tracks_do_not_extend_duration() -> None:
    """Verify black gaps and disabled tracks do not extend duration."""
    clip = Track(media(), source_out=2, start=3)
    hidden = Track(media(), start=100, enabled=False)
    project = Project([hidden, clip])
    assert project.duration == 5
    assert [(s.start, s.end, s.track) for s in project.segments()] == [(0, 3, None), (3, 5, clip)]
    assert Project().segments() == []


@pytest.mark.parametrize(
    "values",
    [
        {"source_in": -1},
        {"source_in": 5, "source_out": 5},
        {"source_out": 11},
        {"start": -1},
    ],
)
def test_invalid_track_ranges_are_rejected(values: SourceRange) -> None:
    """Verify invalid track ranges are rejected."""
    with pytest.raises(ValueError):
        Track(media(), **values)


def test_global_trim_is_independent_and_full_range_follows_added_tracks() -> None:
    """Verify global trim is independent and full range follows added tracks."""
    clip = Track(media())
    project = Project([clip])
    assert project.trim_range == (0, 10)
    project.tracks.append(Track(media(), start=10))
    assert project.trim_range == (0, 20)
    project.set_trim(3, 8)
    assert project.trim_range == (3, 8)
    assert (clip.start, clip.source_in, clip.source_out) == (0, 0, 10)
    project.tracks.clear()
    assert project.trim_range == (0, 0)


def test_global_trim_clamps_when_edit_becomes_shorter() -> None:
    """Verify global trim clamps when edit becomes shorter."""
    clip = Track(media())
    project = Project([clip])
    project.set_trim(6, 9)
    clip.source_out = 4
    start, end = project.trim_range
    assert 0 <= start < end == 4
    for values in ((-1, 3), (2, 2), (0, 5)):
        with pytest.raises(ValueError):
            project.set_trim(*values)
