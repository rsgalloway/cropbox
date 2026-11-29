# Usage Guide

## Desktop Workflow

Cropbox uses one shared workspace for video, animated GIFs, and still images.
Open media with `File -> Add Media`, or drop files onto the bottom timeline.
The preview and timeline are separated by a draggable splitter.

Each source occupies one track. Adding media through the File menu appends it
at the project end. During a drop, a translucent track shows the filename,
duration, and thumbnail as they load. Move horizontally to choose a start time,
or drop over the track labels to append. Multiple dropped files become
consecutive tracks; the first drop into an empty project starts at zero.
Leaving the timeline cancels the preview without changing the edit.

`File -> New Project` clears the edit. Save a session before replacing work you
want to keep; undo is not implemented.

## Tracks And Layers

- Drag a clip horizontally to position it. Drag its in/out handles within the
  source thumbnail strip to choose source footage; excluded footage is dimmed.
- Right-click for exact **Timeline start**, **Source in**, and **Source out**
  values for the selected track. **Reset clip** restores its full source range.
- Right-click a track to enable, mute, reorder, or remove it. Drag the grip
  beside its filename vertically to change layer order.
- The top enabled track wins during overlaps, including its letterbox area.
  Gaps are black. Only the visible track supplies audio.
- **Mute track** affects preview and export. **Mute preview** affects monitoring only.
- Still images default to five seconds, adjustable using the source out point.
  Videos and GIFs use their source duration.

This version supports one clip per track, hard cuts, and opaque overlaps.
Per-layer crop/transforms, transitions, and audio mixing are not implemented.

## Playback, Trimming, And Navigation

The top-left controls step backward/forward by one frame and toggle playback.
Click or drag the top ruler to scrub the global playhead.

The gold handles on the lower ruler row select the **global playback/export
range**. With Loop Playback enabled, playback wraps from trim out to trim in;
otherwise it stops at trim out. `Edit -> Set Trim In/Out` and the Info panel
provide exact values. `Edit -> Reset Trim` restores the full project range.
Until an explicit global out point is set, adding media extends that range.
Global trims leave individual source trims and track positions unchanged.

Drag the lower ruler row or empty track background to pan. Middle-drag pans
anywhere, including over clips. The mouse wheel zooms; Shift+wheel pans.
`Edit -> Reset Timeline` fits all sources again.

The ruler, global handles, and playback controls stay fixed while tracks scroll
vertically below. When zoomed in, the bottom horizontal scrollbar navigates time
and stays synchronized with panning. Navigation never changes clip timing.

## Crop, Transforms, And Export

The first source sets the canvas dimensions and frame rate. Additional sources
fit that canvas while preserving aspect ratio. Crop, resize, rotation, and flip
apply to the shared canvas; selecting or adding tracks preserves those settings.

The Info panel shows selected-source metadata, the global trim range, playhead,
viewport, and shared crop. Editable fields accept exact values.

Export renders the global trim range with shared crop/transforms. Output size,
frame rate, format, and quality are configured in Export without changing the
editing timeline. MP4, MOV, GIF, and PNG sequences are supported; a standalone
still image can export as one PNG. Cuts follow the output frame grid. Playback
speed affects both preview and export. PNG sequences start numbering at `1`.

Canvas dimensions retain the source's exact size, including odd dimensions.
Original-size PNG exports preserve those dimensions and crop edges. H.264
MP4/MOV output is adjusted to even dimensions at the final encoding stage.
Preview uses Qt decoding and may briefly wait after seeks or cuts; export is
rendered separately by FFmpeg.

## Sessions

Use `File -> Save Session` (`Ctrl+S`) to write JSON, and `File -> Open Session`
(`Ctrl+Alt+O`) to restore it. Sessions include track order, source trims, offsets,
visibility/mute, global trim, canvas, crop/transforms, playback speed, playhead,
selection, timeline zoom, and panel sizes.

Media files are referenced by absolute paths, not embedded. Moving the JSON
file does not change media lookup; moving the media requires updating its path.
Older sessions with relative paths remain supported. Invalid sessions or missing
media leave the current edit intact.

Open a session directly from the CLI:

```sh
cropbox session.json
```

Session launch restores saved settings and cannot be combined with media-only
export or initial-edit CLI options. See the [CLI reference](cli-reference.md).

## Keyboard Controls

- `Space`: play/pause
- `Left` / `Right`: step one project frame
- `Shift+Left` / `Shift+Right`: nudge the last selected trim handle
- `Ctrl+Left` / `Ctrl+Right`: pan by one project frame
- `Ctrl+O`: add media
- `Ctrl+S`: save session
- `Ctrl+Alt+O`: open session
- `Ctrl+Shift+S`: export
- `Ctrl+I`: toggle the Info panel
- `Ctrl+Shift+D`: resize
- `Ctrl+Shift+L` / `Ctrl+Shift+R`: rotate left/right 90 degrees
- `Ctrl+Shift+U`: rotate 180 degrees
- `Ctrl+Shift+H` / `Ctrl+Shift+V`: toggle horizontal/vertical flip
- `Ctrl+Shift+0`: reset transforms

`View` controls annotations and frame-number readouts. `Help` contains About
and FFmpeg installation guidance.
