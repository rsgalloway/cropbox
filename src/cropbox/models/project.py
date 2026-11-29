"""A minimal edit: one source clip per track, ordered topmost first."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from uuid import uuid4

from cropbox.models.crop_rect import CropRect
from cropbox.models.media_info import MediaInfo
from cropbox.models.transform import TransformState


@dataclass
class Track:
    """A source clip with in/out seconds, project offset, and visibility/audio flags."""

    media: MediaInfo
    source_in: float = 0.0
    source_out: Optional[float] = None
    start: float = 0.0
    enabled: bool = True
    muted: bool = False
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        """Resolve the default source out point and validate the clip."""
        if self.source_out is None:
            self.source_out = 5.0 if self.media.is_still_image else self.media.duration
        self.validate()

    def validate(self) -> None:
        """Reject empty source ranges, out-of-bounds video trims, and negative starts."""
        if not self.media.is_still_image and self.media.duration <= 0:
            raise ValueError("Tracks currently require a video with a positive duration.")
        if self.source_out is None:
            raise ValueError("Source out must be resolved before validating a track.")
        if not 0 <= self.source_in < self.source_out or (
            not self.media.is_still_image and self.source_out > self.media.duration
        ):
            raise ValueError("Source in/out must define a nonempty range within the video.")
        if self.start < 0:
            raise ValueError("Timeline start cannot be negative.")

    @property
    def duration(self) -> float:
        """Return the trimmed source length in seconds."""
        assert self.source_out is not None
        return self.source_out - self.source_in

    @property
    def end(self) -> float:
        """Return the clip's exclusive end on the project timeline, in seconds."""
        return self.start + self.duration

    def source_time(self, project_time: float) -> float:
        """Map project seconds to the corresponding source timestamp."""
        return self.source_in + project_time - self.start


@dataclass(frozen=True)
class Segment:
    """A half-open span of project seconds and its topmost visible track."""

    start: float
    end: float
    track: Optional[Track]


@dataclass
class Project:
    """An ordered layer stack with shared canvas, transform, and playback bounds."""

    tracks: List[Track] = field(default_factory=list)
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    crop: Optional[CropRect] = None
    transform: TransformState = field(default_factory=TransformState)
    playback_rate: float = 1.0

    trim_start: float = 0.0
    trim_end: Optional[float] = None

    @property
    def trim_range(self) -> Tuple[float, float]:
        """Return the effective global range, clamped to the current project extent."""
        duration = self.duration
        end = duration if self.trim_end is None else min(duration, max(0.0, self.trim_end))
        minimum = min(duration, 1 / self.fps)
        end = max(minimum, end)
        return min(max(0.0, self.trim_start), max(0.0, end - minimum)), end

    def set_trim(self, start: float, end: float) -> None:
        """Set global bounds in seconds; an end at the project extent follows future growth."""
        if not 0 <= start < end <= self.duration:
            raise ValueError("Trim must define a nonempty range within the project.")
        self.trim_start = start
        self.trim_end = None if end == self.duration else end

    @property
    def duration(self) -> float:
        """Return the latest enabled clip end in project seconds."""
        return max((track.end for track in self.tracks if track.enabled), default=0.0)

    def visible_track(self, position: float) -> Optional[Track]:
        """Return the topmost enabled clip at the given project time."""
        return next((t for t in self.tracks if t.enabled and t.start <= position < t.end), None)

    def segments(self) -> List[Segment]:
        """Partition the edit using the same visibility rule as the preview."""
        points = sorted({0.0} | {p for t in self.tracks if t.enabled for p in (t.start, t.end)})
        result: List[Segment] = []
        for start, end in zip(points, points[1:]):
            track = self.visible_track((start + end) / 2)
            if result and result[-1].track is track:
                result[-1] = Segment(result[-1].start, end, track)
            else:
                result.append(Segment(start, end, track))
        return result
