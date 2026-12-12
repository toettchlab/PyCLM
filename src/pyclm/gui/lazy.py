"""
A (position, t, y, x) stack that napari reads one plane at a time.

napari accepts any array-like layer data (shape, dtype, ``__getitem__``) and
asks only for the planes it shows. :class:`VirtualStack` answers those
requests from a function per position that reads one frame from that
position's OME-Zarr store (or computes a pattern overlay or a ``viewer.py``
layer from it), and keeps the most recent planes in a small cache. Memory
then stays flat however long the run, and a new frame costs nothing until
it is shown.

No Qt or napari here.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable

import numpy as np

FrameSource = Callable[[int], "np.ndarray | None"]


class VirtualStack:
    """
    Planes come from ``sources[p](i)`` (``None`` while not written: a black
    plane, not cached). Frames smaller than ``(height, width)`` are placed
    at the top left, as the viewer always has.
    """

    def __init__(
        self,
        n_t: int,
        shape: tuple[int, int],
        dtype=np.uint16,
        cache_planes: int = 64,
    ):
        self.sources: dict[int, FrameSource] = {}
        self.n_p = 1
        self.n_t = max(int(n_t), 1)
        self.hw = (max(int(shape[0]), 1), max(int(shape[1]), 1))
        self.dtype = np.dtype(dtype)
        self.cache_planes = cache_planes
        self._cache: OrderedDict[tuple[int, int], np.ndarray] = OrderedDict()
        self.reads = 0  # planes read from their source (for tests)

    # ------------------------------------------------------- array API
    @property
    def shape(self) -> tuple[int, int, int, int]:
        return (self.n_p, self.n_t, *self.hw)

    @property
    def ndim(self) -> int:
        return 4

    @property
    def size(self) -> int:
        return int(np.prod(self.shape))

    def __len__(self) -> int:
        return self.n_p

    def __array__(self, dtype=None, copy=None):
        # the whole stack: only for small stacks (tests); napari never asks
        out = self[:, :]
        return out if dtype is None else out.astype(dtype)

    def __getitem__(self, key):
        if not isinstance(key, tuple):
            key = (key,)
        if any(k is Ellipsis for k in key):
            i = key.index(Ellipsis)
            key = key[:i] + (slice(None),) * (5 - len(key)) + key[i + 1 :]
        key = key + (slice(None),) * (4 - len(key))
        kp, kt, ky, kx = key[:4]
        ps = self._indices(kp, self.n_p)
        ts = self._indices(kt, self.n_t)
        planes = np.stack(
            [np.stack([self.plane(p, t)[ky, kx] for t in ts]) for p in ps]
        )
        if not isinstance(kt, slice | list | np.ndarray):
            planes = planes[:, 0]
        if not isinstance(kp, slice | list | np.ndarray):
            planes = planes[0]
        return planes

    @staticmethod
    def _indices(k, n) -> list[int]:
        if isinstance(k, slice):
            return list(range(n))[k]
        if isinstance(k, list | np.ndarray):
            return [int(v) for v in k]
        k = int(k)
        return [k + n if k < 0 else k]

    # ---------------------------------------------------------- planes
    def plane(self, p: int, t: int) -> np.ndarray:
        """One (height, width) plane, from the cache or its source."""
        cached = self._cache.get((p, t))
        if cached is not None:
            self._cache.move_to_end((p, t))
            return cached
        source = self.sources.get(p)
        frame = None
        if source is not None and 0 <= t < self.n_t:
            try:
                frame = source(t)
            except Exception:
                frame = None
            self.reads += 1
        out = np.zeros(self.hw, self.dtype)
        if frame is None:
            return out
        frame = np.asarray(frame)
        h, w = min(frame.shape[0], self.hw[0]), min(frame.shape[1], self.hw[1])
        out[:h, :w] = frame[:h, :w]
        self._cache[(p, t)] = out
        if len(self._cache) > self.cache_planes:
            self._cache.popitem(last=False)
        return out

    def forget(self, p: int, t: int) -> None:
        self._cache.pop((p, t), None)

    def add_position(self, p: int, source: FrameSource) -> None:
        self.sources[p] = source
        self.n_p = max(self.n_p, p + 1)

    def grow(self, n_t: int | None = None, shape: tuple[int, int] | None = None):
        """A larger time axis or plane; True if anything changed."""
        changed = False
        if n_t is not None and n_t > self.n_t:
            self.n_t = int(n_t)
            changed = True
        if shape is not None and (shape[0] > self.hw[0] or shape[1] > self.hw[1]):
            self.hw = (max(self.hw[0], shape[0]), max(self.hw[1], shape[1]))
            self._cache.clear()
            changed = True
        return changed
