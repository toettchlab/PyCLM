"""
Watch what device adapters print to the console.

Some vendor adapters report a fault only by printing to the process's
console: the Mightex Polygon prints ``USB Write error`` when its USB link
stops accepting images, while every MicroManager call keeps returning
without an error and the DMD shows nothing. :class:`ConsoleWatch` replaces
the process's stdout and stderr file descriptors by pipes, copies everything
on to where it was going, and counts each time one of the texts passes.

It must be started before the devices load, so that an adapter which looks
up the console when it is loaded finds the pipes.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from time import time

logger = logging.getLogger(__name__)


class ConsoleWatch:
    """Tee stdout and stderr (file descriptors 1 and 2) and count ``texts``."""

    def __init__(self, texts: list[str] | tuple[str, ...]):
        self.texts = [t.encode() for t in texts if t]
        self.hits: list[tuple[float, str]] = []
        self._lock = threading.Lock()
        self._orig: dict[int, int] = {}
        if not self.texts:
            return
        sys.stdout.flush()
        sys.stderr.flush()
        for fd in (1, 2):
            try:
                self._orig[fd] = os.dup(fd)
                r, w = os.pipe()
                os.dup2(w, fd)
                os.close(w)
            except OSError as e:
                logger.warning(f"console watch: cannot watch file descriptor {fd} ({e})")
                continue
            threading.Thread(
                target=self._pump, args=(r, fd), daemon=True, name=f"console-watch-{fd}"
            ).start()

    def _pump(self, r: int, fd: int) -> None:
        keep = max(len(t) for t in self.texts) - 1
        tail = b""
        while True:
            try:
                data = os.read(r, 4096)
            except OSError:
                return
            if not data:
                return
            try:
                os.write(self._orig[fd], data)
            except OSError:
                pass
            buf = tail + data
            cut = 0
            for text in self.texts:
                start = 0
                while (i := buf.find(text, start)) >= 0:
                    with self._lock:
                        self.hits.append((time(), text.decode()))
                    start = i + len(text)
                    cut = max(cut, start)
            buf = buf[cut:]
            tail = buf[-keep:] if keep else b""

    def count(self) -> int:
        with self._lock:
            return len(self.hits)
