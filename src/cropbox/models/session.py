"""Versioned JSON sessions; media stays in external files."""

from __future__ import annotations

import json
import math
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional, Tuple, TypedDict

from cropbox.media.probe import probe_media
from cropbox.models.crop_rect import CropRect
from cropbox.models.project import Project, Track
from cropbox.models.transform import TransformState


class WorkspaceState(TypedDict, total=False):
    """Optional workspace preferences; view bounds are milliseconds and position is seconds."""

    position: float
    view: Optional[Tuple[int, int]]
    selected_id: Optional[str]
    loop_playback: bool
    preview_muted: bool
    splitter: List[int]


Session = Tuple[Project, WorkspaceState]


def save_session(path: Path, project: Project, workspace: WorkspaceState) -> None:
    """Atomically write a versioned JSON session with absolute external media paths."""
    path = Path(path).resolve()
    data = asdict(project)
    for saved, track in zip(data["tracks"], project.tracks):
        saved.pop("media")
        saved["path"] = str(track.media.path.resolve())
    payload = json.dumps(
        {"version": 1, "project": data, "workspace": workspace}, indent=2, allow_nan=False
    )
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload + "\n")
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def load_session(path: Path) -> Session:
    """Probe referenced media and validate a session before returning its edit and UI state."""
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["version"] != 1:
        raise ValueError("Unsupported session version")
    values = dict(data["project"])
    tracks = []
    for item in values.pop("tracks"):
        item = dict(item)
        media = probe_media((path.parent / item.pop("path")).resolve())
        tracks.append(Track(media=media, **item))
    crop = values.pop("crop")
    transform = TransformState(**values.pop("transform"))
    project = Project(
        tracks=tracks, crop=CropRect(**crop) if crop else None, transform=transform, **values
    )

    # Reject malformed numeric values before replacing the active edit.
    def finite(value: object) -> None:
        """Reject non-finite numbers anywhere in the decoded JSON tree."""
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Session contains a non-finite number")
        if isinstance(value, dict):
            for child in value.values():
                finite(child)
        if isinstance(value, list):
            for child in value:
                finite(child)

    finite(data)
    integer_values = [project.width, project.height, transform.rotation]
    if project.crop:
        integer_values.extend(vars(project.crop).values())
    integer_values.extend(
        v for v in (transform.resize_width, transform.resize_height) if v is not None
    )
    if any(type(value) is not int for value in integer_values):
        raise ValueError("Dimensions and rotation must be integers")
    if project.width <= 0 or project.height <= 0 or project.fps <= 0 or project.playback_rate <= 0:
        raise ValueError("Invalid project dimensions or playback settings")
    if project.trim_start < 0 or (
        project.trim_end is not None and project.trim_end <= project.trim_start
    ):
        raise ValueError("Invalid global trim range")
    if len({t.id for t in tracks}) != len(tracks):
        raise ValueError("Duplicate track IDs")
    if project.crop and not (
        0 <= project.crop.x < project.width
        and 0 <= project.crop.y < project.height
        and 0 < project.crop.width <= project.width - project.crop.x
        and 0 < project.crop.height <= project.height - project.crop.y
    ):
        raise ValueError("Crop is outside the canvas")
    if transform.rotation % 90 or any(
        v is not None and v <= 0 for v in (transform.resize_width, transform.resize_height)
    ):
        raise ValueError("Invalid transform")
    workspace = data.get("workspace", {})
    position = float(workspace.get("position", 0))
    if not math.isfinite(position):
        raise ValueError("Invalid playhead position")
    view = workspace.get("view")
    if view is not None and (
        len(view) != 2 or not 0 <= view[0] < view[1] or view[1] - view[0] < 1000 / project.fps
    ):
        raise ValueError("Invalid timeline view")
    workspace["position"] = position
    sizes = workspace.get("splitter", [520, 170])
    if len(sizes) != 2 or any(not isinstance(v, int) or v < 0 for v in sizes):
        raise ValueError("Invalid panel sizes")
    return project, workspace
