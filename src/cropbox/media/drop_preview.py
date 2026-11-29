"""Load tentative track metadata and thumbnails without blocking drag events."""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage, QImageReader

from cropbox.media.probe import ProbeError, probe_media
from cropbox.media.thumbnails import ThumbnailGenerator


class DropPreviewLoader(QObject):
    """Asynchronously load tentative media while ignoring cancelled generations."""

    ready = Signal(int, int, object, QImage)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        """Start a daemon worker that loads tentative media without blocking drag events."""
        super().__init__(parent)
        self._queue: queue.Queue[Optional[Tuple[int, List[Path]]]] = queue.Queue()
        self._generation = 0
        self._stopped = False
        threading.Thread(target=self._run, daemon=True, name="cropbox-drop-preview").start()

    def submit(self, paths: List[Path]) -> int:
        """Queue paths for a new generation and return its stale-result token."""
        self._generation += 1
        self._queue.put((self._generation, paths))
        return self._generation

    def cancel(self) -> None:
        """Invalidate queued or in-flight results without interrupting a media probe."""
        self._generation += 1

    def stop(self) -> None:
        """Invalidate work and wake the daemon so it can exit after its current operation."""
        self._stopped = True
        self.cancel()
        self._queue.put(None)

    def _run(self) -> None:
        """Load metadata and a first-frame image, emitting only the current generation."""
        while not self._stopped:
            request = self._queue.get()
            if request is None:
                return
            generation, paths = request
            for index, path in enumerate(paths):
                if self._stopped or generation != self._generation:
                    break
                try:
                    media = probe_media(path)
                    image = QImage()
                    if generation == self._generation and not self._stopped:
                        self.ready.emit(generation, index, media, image)
                    if media.is_still_image:
                        image = QImageReader(str(path)).read()
                    else:
                        image = ThumbnailGenerator._extract_thumbnail(path, 0, 84, 44) or QImage()
                except (ProbeError, ValueError, OSError):
                    media, image = None, QImage()
                if generation == self._generation and not self._stopped:
                    self.ready.emit(generation, index, media, image)
