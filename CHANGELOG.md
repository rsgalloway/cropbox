# Changelog

## 0.3.0 - 2026-11-27

- Fixed the timeline header above vertically scrolling tracks and added a
  horizontal scrollbar synchronized with timeline zoom and panning.

- Added JSON session save/open, compact playback controls, and separate top-row
  scrubbing and lower-row timeline panning.

- Prevented concurrent FFmpeg thumbnail workers from changing the launching
  terminal’s input/echo settings; all FFmpeg commands disable interactive stdin.

- Added drag panning on the shared ruler and timeline background, plus middle-button
  panning anywhere. Refined track label alignment, backgrounds, and global trim handles.

- Moved media dropping to the timeline, with tentative track previews, background
  thumbnail loading, and cursor-based placement before committing the drop.

- Added global timeline trim handles for the playback/export range, with looping
  between the handles and independent source trims on each track.

- Simplified the workspace to a preview and resizable timeline, with track
  actions in context menus and output settings in Export.
- Restored thumbnail strips with in/out handles inside each track and added
  drag grips for track ordering.

- Added one shared project timeline for single-source and layered editing, with
  media dropping, per-track trims, timeline offsets, ordering, visibility, and mute.
- Additional media extends the existing timeline without changing editors.
- Crop and transforms apply to the shared output canvas, with the existing export
  formats available for the complete edit.

## 0.2.1 - 2026-07-23

- Fixed GIF media probing so animated GIFs open as timed media instead of still images.
- Restored GIF playback in the desktop UI through the existing animated preview path.
- Restored exporting GIF inputs to MP4, MOV, GIF, and PNG sequence outputs from the export dialog.
- Added a regression test covering GIF probe behavior.

## 0.2.0

- Added crop, trim, resize, rotation, flip, preview, and export workflows for desktop media editing.
- Added timeline thumbnails, exact trim entry, playback speed control, and headless export support.
