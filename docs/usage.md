# Usage Guide

## Desktop Workflow

Cropbox uses one workspace, preview, and global timeline for both a single file
and a layered edit. There is no editor-mode switch.

1. Open media with `File -> Add Media` or drop it onto the center panel.
2. Adjust the selected track's source in/out points on the timeline.
3. Adjust the shared crop rectangle and optional output transforms.
4. Drop additional files to add tracks at the end of the same timeline.
5. Export the finished edit with `File -> Export`.

Drag the divider between preview and timeline to resize them. Playback uses
`Space` or the timeline background context menu; current time appears in the ruler.

`File -> New Project` clears the current project. Project edits currently live
in memory; project save/load and undo are not implemented yet.

## Timeline And Tracks

Each file occupies one track. New files append at the end of the edit, extending
the shared ruler. Drag a clip horizontally to move it earlier or create an
overlap. The playhead and preview use global project time.

- Each track shows its source thumbnail strip. Drag the highlighted in/out
  handles inside that strip to select the clip; excluded footage is dimmed.
  Moving the in handle preserves the source strip and the out point.
- Right-click the timeline background for exact **Timeline start**, **Source in**,
  and **Source out** entries for the selected track. **Reset clip** restores the
  full source range.
- Right-click a track to enable, mute, move, or remove it. Drag the grip beside
  its filename vertically to reorder tracks. **Move up / Move down** also changes layer order. The top enabled track wins during
  overlaps, including its letterbox area. Gaps are black.
- **Mute track** silences that track in both preview and export. Only the visible
  track supplies audio. **Mute preview** affects listening only.
- Click or drag the ruler to seek. Scroll to zoom; Shift+scroll pans the shared
  viewport. Reset Timeline fits all tracks again.
- Still images default to five seconds on the timeline, adjustable through the
  track's out point. Videos and GIFs use their source duration.

## Crop, Transforms, And Export

The first source sets the canvas size and frame rate. Additional sources fit
that canvas while preserving their aspect ratio. Output dimensions and frame
rate are configured in the Export dialog, without changing the editing timeline.

Crop, resize, rotate, and flip apply to the shared output canvas. Adding or
selecting another track preserves those settings. Per-layer crop and transforms
are not part of this initial implementation.

The Info panel shows the selected source's metadata and trim points, the global
playhead and viewport, and the shared output crop. Its values are editable.

Export uses the complete enabled timeline and the shared crop/transforms. The
existing MP4, MOV, GIF, and PNG sequence options are available; a standalone
still image can be exported as one PNG. Cuts are rounded to the output frame
grid. Source files cannot be overwritten by an export.

This initial implementation supports hard cuts and opaque overlaps, with one
clip per track. Transitions and audio mixing are not implemented. Preview uses
Qt decoding and may briefly wait after a seek or cut, especially with large
sources; export is rendered separately.

## Controls

- `Space`: play or pause
- `Ctrl+I`: toggle the Info panel
- `Left` and `Right`: step one frame
- `Shift+Left` and `Shift+Right`: nudge the selected trim handle by one frame
- `Ctrl+Left` and `Ctrl+Right`: pan the global timeline viewport by one output frame
- `Ctrl+Shift+D`: open Resize
- `Ctrl+Shift+L` and `Ctrl+Shift+R`: rotate left or right 90 degrees
- `Ctrl+Shift+U`: rotate 180 degrees
- `Ctrl+Shift+H` and `Ctrl+Shift+V`: toggle horizontal or vertical flip
- `Ctrl+Shift+0`: reset transforms

## Menus

- `File`: start a new project, add media, export, or quit
- `Edit`: set trim, reset trim, reset timeline, create crop, reset crop, change playback speed, and toggle loop playback
- `Transform`: resize, rotate, flip, or reset transforms
- `View`: toggle the Info panel and annotations
- `Help`: open FFmpeg install guidance and About

## Notes And Behavior

- Playback speed affects both preview and export for timed media.
- Still images use an adjustable duration on the shared timeline.
- Headless export defaults to the full media duration when `--trim-out` is omitted.
- PNG sequence export starts frame numbering at `1`.
- Crop rectangles must stay within the shared canvas dimensions.
- `View -> Show Frame Values` switches time displays to frame-based displays.

### Global trim range

Drag the gold handles in the band beneath the shared time ruler to set the
playback and export range. Playback loops from the global trim out point back
to the global trim in point when Loop Playback is enabled. With looping off,
playback stops at the out point. Edit → Set Trim In/Out and the Info panel
provide exact values; Edit → Reset Trim restores the full project range.
Shift+Left/Right nudges the last selected handle by one frame.

The handles within each track still trim that track’s source footage. Global
trimming leaves those source points and track positions unchanged. Until an
explicit global out point is set, adding media extends the playback/export range.

### Dropping media

Drop files into the bottom timeline area. A translucent track preview shows
the filename, duration, and thumbnail while media details load in the background.
Move horizontally to choose the start time, or drop over the track labels to
append at the project end. Multiple files become consecutive new tracks in
the displayed order. Leaving the timeline cancels the preview without editing
the project. The first drop into an empty project starts at zero.

Drag the top ruler to scrub the current time. Drag the lower trim-handle row
or empty timeline background to pan horizontally. Middle-button dragging pans from anywhere, including over clips.
The mouse wheel zooms and Shift+wheel pans. Panning leaves clip positions and
the global trim range unchanged.

### Sessions

Use File → Save Session (Ctrl+S) to write a JSON session, and File → Open Session
(Ctrl+Alt+O) to restore it. Sessions include track order, source trims, offsets,
visibility/mute, global trim, canvas, crop/transforms, playback speed, current
time, selection, timeline zoom, and panel sizes. Media is referenced by absolute paths, not embedded. Moving the session file
does not change where it looks for media. Existing sessions with relative paths
remain supported. Invalid sessions or missing media leave the current edit intact.

The timeline’s upper-left controls step backward/forward by one frame and
toggle playback; Space continues to play/pause.

Open a saved session directly from the command line:

```sh
cropbox session.json
```

This restores the saved edit and workspace. Media-only export and initial-edit
options cannot be combined with a session path.

The shared ruler, global trim handles, and playback controls stay fixed while
tracks scroll vertically below them. When zoomed in, use the bottom horizontal
scrollbar to pan through time; it stays synchronized with drag and wheel panning.
