"""
Extra viewer layers from a ``viewer.py`` file, so an agent or a person can
add what a run needs to show without editing PyCLM.

``pyclm gui <dir>`` loads ``<dir>/viewer.py`` when it exists (or the file
given with ``--hooks``). The file uses two names from this module::

    from pyclm.gui.custom import layer

    @layer("bright nuclei", channel="545", kind="labels")
    def bright(ctx):
        return ctx.frame > 2000          # a mask the size of the frame

    @layer("545 minus background", channel="545", colormap="magma")
    def minus_background(ctx):
        return ctx.frame.astype(float) - np.median(ctx.frame)

    def setup(viewer):                   # optional: any napari change
        viewer.grid.enabled = True

Each ``@layer`` function is called once for every frame of ``channel`` the
viewer loads, with a :class:`FrameContext`, and returns a 2D array the size of
the frame (or ``None`` to leave that timepoint empty). The results become one
layer per cadence group, stacked over positions and time like the channels.
``kind`` is ``"image"`` or ``"labels"``; other keywords go to napari
(``colormap``, ``opacity``, ``blending``, ``contrast_limits``, ...).

A function that raises is reported once in the viewer's log and the status
bar and skipped for that frame; it never stops the viewer, and the viewer
never touches the run.

No Qt or napari here: the file can be imported and its functions tested on
their own.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

HOOKS_NAME = "viewer.py"
KINDS = ("image", "labels")


@dataclass
class FrameContext:
    """What a ``@layer`` function gets for one frame."""

    frame: np.ndarray  # the frame of the layer's channel
    channel: str
    t: int  # plan timepoint
    i: int  # the group's own timepoint index
    position: str  # the experiment (position) name
    group: Any  # pyclm.io GroupData
    experiment: Any  # pyclm.io ExperimentData

    def other(self, channel: str) -> np.ndarray | None:
        """The same timepoint of another channel of the group."""
        if channel not in self.group.channels:
            return None
        return self.group.frame(self.i, channel)

    def labels(self, name: str = "segmentation") -> np.ndarray | None:
        """The stored label image of this frame's channel (a ``[segmentation]`` table)."""
        try:
            return self.group.labels(self.i, self.channel, name)
        except Exception:
            return None

    def pattern(self) -> np.ndarray | None:
        """The stored camera-space pattern in force at this timepoint."""
        try:
            return self.experiment.camera_pattern_at(self.t)
        except Exception:
            return None


@dataclass
class LayerHook:
    name: str
    func: Callable[[FrameContext], np.ndarray | None]
    channel: str | None = None  # None: the first channel of each group
    kind: str = "image"
    kwargs: dict = field(default_factory=dict)
    failed: bool = False  # reported once
    error: str = ""

    def __call__(self, ctx: FrameContext) -> np.ndarray | None:
        try:
            out = self.func(ctx)
        except Exception as e:
            if not self.failed:
                logger.exception(f"viewer layer {self.name!r} failed")
                self.failed = True
                self.error = f"{type(e).__name__}: {e}"
            return None
        if out is None:
            return None
        out = np.asarray(out)
        if out.dtype == bool:
            out = out.astype(np.uint8)
        if out.ndim != 2:
            if not self.failed:
                logger.error(
                    f"viewer layer {self.name!r} returned shape {out.shape}, not 2D"
                )
                self.failed = True
                self.error = f"returned shape {out.shape}, not 2D"
            return None
        return out


_registry: list[LayerHook] = []


def layer(
    name: str, *, channel: str | None = None, kind: str = "image", **kwargs
) -> Callable:
    """Register a function as a viewer layer (see the module docstring)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, not {kind!r}")

    def register(func):
        _registry.append(LayerHook(name, func, channel, kind, dict(kwargs)))
        return func

    return register


@dataclass
class Hooks:
    layers: list[LayerHook] = field(default_factory=list)
    setup: Callable | None = None
    path: Path | None = None
    error: str = ""


def load(path) -> Hooks:
    """Import a ``viewer.py`` and collect its ``@layer`` functions and ``setup``."""
    path = Path(path)
    if not path.exists():
        return Hooks()
    _registry.clear()
    name = f"pyclm_viewer_hooks_{abs(hash(str(path.resolve())))}"
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    except Exception as e:
        logger.exception(f"could not load viewer hooks {path}")
        return Hooks(path=path, error=f"{type(e).__name__}: {e}")
    hooks = Hooks(list(_registry), getattr(module, "setup", None), path)
    _registry.clear()
    return hooks


def find(directory, explicit=None) -> Hooks:
    """The hooks of an experiment directory: ``explicit``, else ``<dir>/viewer.py``."""
    if explicit:
        return load(explicit)
    return load(Path(directory) / HOOKS_NAME)
