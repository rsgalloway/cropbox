# Getting Started

## Install

Install Cropbox from PyPI:

```bash
pip install cropbox
```

Install from a local checkout:

```bash
pip install .
```

Cropbox requires `ffmpeg` and `ffprobe` to inspect media and perform exports.

Typical install on Ubuntu or Debian:

```bash
sudo apt install ffmpeg
```

## Launch The App

Start the desktop UI:

```bash
cropbox
```

Open a file immediately:

```bash
cropbox input.mp4
```

Open a file with an initial trim and crop:

```bash
cropbox input.mp4 --trim-in 12.5 --trim-out 00:00:20.000 --crop 100 50 1280 720
```

Start at a specific time or frame:

```bash
cropbox input.mp4 --current-time 00:00:12.500
cropbox input.mp4 --current-frame 300
```

## Build And Save An Edit

Drop additional media onto the timeline to create tracks. Use the source handles
inside each track to choose footage and the gold handles in the fixed header to
set the global playback/export range. Crop and transforms apply to the shared canvas.

Save with `File -> Save Session` (`Ctrl+S`). Reopen with `File -> Open Session`
or from the command line:

```bash
cropbox session.json
```

Session files reference external media by absolute path. See the
[usage guide](usage.md) for layer ordering, navigation, and export controls.

## Run A Headless Export

Export a single media source directly without opening the UI:

```bash
cropbox input.mp4 --out output.mp4
```

Overwrite an existing output file:

```bash
cropbox input.mp4 --out output.mp4 --force
```

Export a trimmed and cropped region:

```bash
cropbox input.mp4 --out output.mp4 --trim-in 12.5 --trim-out 20 --crop 100 50 1280 720
```
