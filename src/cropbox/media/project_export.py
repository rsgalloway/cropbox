"""Render hard cuts and opaque layers as a normalized sequence of visible spans."""

from __future__ import annotations

from math import ceil
from pathlib import Path
from typing import List, Optional, Tuple

from cropbox.media.commands import _build_atempo_filters, _build_video_filters
from cropbox.models.project import Project, Segment


def build_project_export_command(
    project: Project,
    output: Path,
    output_size: Optional[Tuple[int, int]] = None,
    include_audio: bool = True,
    crf: int = 23,
    gif_colors: int = 256,
    still_image: bool = False,
) -> List[str]:
    """Build a noninteractive render of visible layers within the global trim range."""
    if project.width <= 0 or project.height <= 0 or project.fps <= 0:
        raise ValueError("Output size and frame rate must be positive.")
    # Quantize absolute cut positions, not individual lengths: rounding each
    # segment separately would accumulate drift across a sequence of cuts.
    trim_start, trim_end = project.trim_range
    segments = []
    for segment in project.segments():
        start = (
            trim_start
            + ceil((max(segment.start, trim_start) - trim_start) * project.fps - 1e-8) / project.fps
        )
        end = (
            trim_start
            + ceil((min(segment.end, trim_end) - trim_start) * project.fps - 1e-8) / project.fps
        )
        if end > start:
            segments.append(Segment(start, end, segment.track))
    if not segments:
        raise ValueError("Add an enabled video track before exporting.")
    suffix = output.suffix.lower()
    if suffix not in {".mp4", ".mov", ".gif", ".png"}:
        raise ValueError("Choose MP4, MOV, GIF, or PNG output.")
    if project.playback_rate <= 0:
        raise ValueError("Playback rate must be positive.")
    width = project.width
    height = project.height
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-y", "-filter_complex_threads", "1"]
    filters = []
    input_index = 0
    for index, segment in enumerate(segments):
        duration = segment.end - segment.start
        track = segment.track
        if track is None:
            filters.append(
                f"color=c=black:s={width}x{height}:r={project.fps}:d={duration:.9f},"
                f"format=rgb24,setsar=1,settb=AVTB,setpts=PTS-STARTPTS[v{index}]"
            )
        else:
            track.validate()
            if track.media.is_still_image:
                command.extend(["-loop", "1", "-t", f"{duration:.9f}", "-i", str(track.media.path)])
            else:
                if track.media.path.suffix.lower() == ".gif":
                    command.extend(["-ignore_loop", "1"])
                command.extend(
                    [
                        "-ss",
                        f"{track.source_time(segment.start):.9f}",
                        "-t",
                        f"{duration:.9f}",
                        "-i",
                        str(track.media.path),
                    ]
                )
            filters.append(
                f"[{input_index}:v:0]setpts=PTS-STARTPTS,format=rgb24,"
                f"scale=w='max(1,trunc(iw*min({width}/iw,{height}/ih)))':"
                f"h='max(1,trunc(ih*min({width}/iw,{height}/ih)))',"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                f"setsar=1,fps={project.fps},tpad=stop_mode=clone:stop_duration={duration:.9f},"
                f"trim=duration={duration:.9f},settb=AVTB,setpts=PTS-STARTPTS[v{index}]"
            )
        if track is not None and track.media.has_audio and not track.muted:
            filters.append(
                f"[{input_index}:a:0]asetpts=PTS-STARTPTS,aresample=48000,"
                "aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"apad,atrim=duration={duration:.9f}[a{index}]"
            )
        else:
            filters.append(
                f"anullsrc=r=48000:cl=stereo,atrim=duration={duration:.9f},"
                f"asetpts=PTS-STARTPTS[a{index}]"
            )
        if track is not None:
            input_index += 1
    streams = "".join(f"[v{i}][a{i}]" for i in range(len(segments)))
    filters.append(f"{streams}concat=n={len(segments)}:v=1:a=1[composed][audio]")
    edits = _build_video_filters(project.crop, project.transform, output_size)
    if project.playback_rate != 1.0:
        edits.append(f"setpts=PTS/{project.playback_rate:.9f}")
        edits.append(f"fps={project.fps}")
    if suffix in {".mp4", ".mov"}:
        edits.append("scale=w='max(2,trunc(iw/2)*2)':h='max(2,trunc(ih/2)*2)'")
    filters.append("[composed]" + (",".join(edits) if edits else "null") + "[edited]")
    if suffix == ".gif":
        filters.append(
            f"[edited]split[v0palette][v1palette];[v0palette]palettegen=max_colors={gif_colors}[palette];[v1palette][palette]paletteuse[vout]"
        )
    else:
        filters.append("[edited]null[vout]")
    with_audio = include_audio and suffix in {".mp4", ".mov"}
    if with_audio:
        audio_filters = (
            _build_atempo_filters(project.playback_rate)
            if project.playback_rate != 1
            else ["anull"]
        )
        filters.append("[audio]" + ",".join(audio_filters) + "[aout]")
    else:
        filters.append("[audio]anullsink")
    command.extend(["-filter_complex", ";".join(filters), "-map", "[vout]"])
    if with_audio:
        command.extend(["-map", "[aout]", "-c:a", "aac"])
    else:
        command.append("-an")
    if suffix in {".mp4", ".mov"}:
        command.extend(
            ["-c:v", "libx264", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        )
    elif suffix == ".gif":
        command.extend(["-loop", "0"])
    elif still_image:
        command.extend(["-frames:v", "1"])
    else:
        command.extend(["-start_number", "1"])
    command.extend(["-t", f"{(trim_end - trim_start) / project.playback_rate:.9f}", str(output)])
    return command
