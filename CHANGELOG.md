# Changelog

## 0.3.0 - 2026-11-27

- Added layered editing on one shared timeline, with per-track source trims,
  positioning, ordering, visibility, and mute.
- Added global playback/export trims, timeline drop previews, fixed transport
  controls, and independent track/time scrolling.
- Applied shared crop and transforms across the edit, retaining existing export formats.
- Added JSON session save/restore in the UI and via `cropbox session.json`.

## 0.2.1 - 2026-07-23

- Fixed GIF media probing so animated GIFs open as timed media instead of still images.
- Restored GIF playback in the desktop UI through the existing animated preview path.
- Restored exporting GIF inputs to MP4, MOV, GIF, and PNG sequence outputs from the export dialog.
- Added a regression test covering GIF probe behavior.

## 0.2.0

- Added crop, trim, resize, rotation, flip, preview, and export workflows for desktop media editing.
- Added timeline thumbnails, exact trim entry, playback speed control, and headless export support.
