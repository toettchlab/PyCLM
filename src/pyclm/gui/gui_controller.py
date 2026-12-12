"""
Live napari viewer for a running (or finished) PyCLM experiment directory.

Reads OME-Zarr (format 2) outputs through ``pyclm.io``. Since 1.3.0 the viewer
does not open HDF5 (format 1) runs; ``pyclm export`` still reads them.

Positions are an axis, not layers: every channel of a cadence group is one
layer whose data is stacked over (position, t, y, x), so the layer list has
one entry per channel however many positions are imaged, the position slider
(or the positions list in the dock, the minimap, the ``[`` / ``]`` keys)
switches between positions, and contrast limits are one setting per channel
that applies to every position. Groups of different cadence get their own
layers with the time scale set to the group's ``every_t``, so they line up
on the plan's time axis without blank frames. A cyan overlay shows the DMD
pattern in force at each frame when the affine transform is known.

Contrast is normalized automatically as frames arrive until you touch a
layer's limits; then they stay where you put them ("Auto-contrast" in the
dock turns it back on, "Normalize now" resets every channel once).
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("NAPARI_DISABLE_PLUGIN_AUTOLOAD", "1")

import argparse
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import napari
import numpy as np
from qtpy import QtCore, QtWidgets

from pyclm import io as pyclm_io
from pyclm.io.export import pattern_planes, slm_labels

from . import custom, instance, readouts
from .lazy import VirtualStack
from .widgets import RunOverview, Timeline, TimelineRow, light_window

logger = logging.getLogger(__name__)

AXIS_LABELS = ("position", "t", "y", "x")


def _load_layers_file(path: Path) -> list[tuple[str, str]]:
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    layers = []
    try:
        data = json.loads(text)
        entries = data["all_layers"] if isinstance(data, dict) else data
    except json.JSONDecodeError:
        entries = [line for line in text.splitlines() if line.strip()]
    for entry in entries:
        path_str, layer = entry.rsplit(":", 1)
        layers.append((path_str.strip().strip('"'), layer.strip()))
    return layers


def _parse_src(s: str) -> tuple[str, str]:
    if ":" not in s:
        raise argparse.ArgumentTypeError(
            'Each --src must be in the form "path:group/channel"'
        )
    path, layer = s.rsplit(":", 1)
    return path.strip().strip('"'), layer.strip()


HDF5_SUFFIXES = (".hdf5", ".h5")


def _open_output(path) -> pyclm_io.ExperimentData:
    """Open an output for the viewer, which shows OME-Zarr stores only."""
    if Path(path).suffix in HDF5_SUFFIXES:
        raise ValueError(
            f"{path}: the viewer does not open HDF5 runs (PyCLM 1.3.0); "
            "pyclm export still reads them"
        )
    return pyclm_io.open(path)


def _resolve_layer(exp: pyclm_io.ExperimentData, layer: str) -> tuple[str, str] | None:
    """Map a layer key ("imaging/545", "channel_545", "stim_aq") to (group, channel)."""
    if "/" in layer:
        group, channel = layer.split("/", 1)
        if group in exp.groups and channel in exp.groups[group].channels:
            return group, channel
        return None
    for name, g in exp.groups.items():
        if name == layer or (
            layer.startswith("channel_")
            and name == layer.replace("channel_", "imaging_", 1)
        ):
            return name, g.channels[0]
        if layer in g.channels:
            return name, layer
    return None


# ================================================================ stacks
@dataclass(eq=False)  # hashed by identity: stacks live in sets
class ChannelStack:
    """
    One napari layer holding one channel of one cadence group for every
    position: data (position, t, y, x). ``every_t`` / ``t_delay`` are the
    cadence the layer's time axis is scaled to.
    """

    key: str
    every_t: int
    t_delay: int
    layer: napari.layers.Image
    loaded: set[tuple[int, int]] = field(default_factory=set)
    auto_contrast: bool = True
    fixed: bool = False  # contrast set once (patterns, labels, given limits)
    _resetting: bool = False

    @property
    def data(self) -> VirtualStack:
        return self.layer.data

    def add_position(self, p: int, source) -> None:
        """Read position ``p``'s planes with ``source(i)``."""
        grew = p >= self.data.n_p
        self.data.add_position(p, source)
        if grew:
            self.layer.data = self.data  # napari takes the new shape

    def mark(self, p: int, i: int, shape: tuple[int, int] | None = None) -> None:
        """Frame ``i`` of position ``p`` is written: shown the next time it is on screen."""
        if self.data.grow(i + 1, shape):
            self.layer.data = self.data
        self.data.forget(p, i)
        self.loaded.add((p, i))
        self.newest = (p, i)
        if i >= self.latest.get(p, -1):
            self.latest[p] = i

    newest: tuple[int, int] | None = None
    channel: str = ""
    latest: dict[int, int] = field(default_factory=dict)  # position -> newest i
    pixel_um: float | None = None  # set once the store reports it
    _saturation: dict[tuple[int, int], object] = field(default_factory=dict)

    def saturation(self, p: int, i: int):
        """Clipped pixels in frame ``i`` of position ``p`` (``readouts.Saturation``), or None."""
        key = (p, i)
        if key not in self._saturation:
            if key not in self.loaded:
                return None  # not written: nothing to say, and nothing cached
            plane = self.data.plane(p, i)
            self._saturation[key] = (
                None if plane is None else readouts.saturation(plane)
            )
            if len(self._saturation) > 4096:  # frames are final: just bound it
                self._saturation.pop(next(iter(self._saturation)))
        return self._saturation[key]

    def index_at(self, t: float) -> int | None:
        """The frame index napari shows at plan timepoint ``t``."""
        n = self.data.n_t
        if n <= 0:
            return None
        i = int(np.floor((t - self.t_delay) / max(self.every_t, 1) + 0.5))
        return min(max(i, 0), n - 1)

    # auto-contrast moves only when the data move this far (fraction of the range)
    CONTRAST_TOLERANCE = 0.2

    def contrast_from_data(self) -> tuple[float, float] | None:
        """
        Limits from the newest frame of every position together (0.5th and
        99.8th percentiles), so they do not jump each time a frame from a
        brighter or dimmer position arrives, and one hot pixel does not set
        them. Not from the slice on screen, which can be an empty position.
        """
        if not self.latest:
            return None
        # the newest frame of up to 8 positions: a few reads, not the run
        recent = sorted(self.latest.items(), key=lambda pi: pi[1])[-8:]
        samples = [self.data.plane(p, i)[::4, ::4].ravel() for p, i in recent]
        values = np.concatenate(samples)
        lo, hi = (float(v) for v in np.percentile(values, (0.5, 99.8)))
        if hi <= lo:
            hi = lo + 1
        return lo, hi

    def reset_contrast(self, force: bool = True) -> None:
        """
        Set the limits from the data. ``force=False`` (a new frame arrived)
        leaves them unchanged unless the data moved by more than
        ``CONTRAST_TOLERANCE`` of the current range, so the image does not
        flicker as frames come in.
        """
        self._resetting = True
        try:
            limits = self.contrast_from_data()
            if limits is None:
                self.layer.reset_contrast_limits()
                return
            lo, hi = limits
            if not force:
                old_lo, old_hi = self.layer.contrast_limits
                span = max(old_hi - old_lo, 1e-9)
                if (
                    abs(lo - old_lo) <= self.CONTRAST_TOLERANCE * span
                    and abs(hi - old_hi) <= self.CONTRAST_TOLERANCE * span
                ):
                    return
            self.layer.contrast_limits_range = (
                min(lo, self.layer.contrast_limits_range[0]),
                max(hi, self.layer.contrast_limits_range[1]),
            )
            self.layer.contrast_limits = (lo, hi)
        finally:
            self._resetting = False

    def _on_contrast_changed(self, event=None) -> None:
        # the user moved the slider (our own resets are flagged): keep it
        if not self._resetting:
            self.auto_contrast = False


class Stacks:
    """The shared layers of a viewer, keyed by cadence group / channel."""

    def __init__(self, viewer: napari.Viewer):
        self.viewer = viewer
        self.channels: dict[str, ChannelStack] = {}
        self.patterns: dict[str, ChannelStack] = {}
        self.customs: dict[str, ChannelStack] = {}
        self._cadence: dict[str, tuple[int, int]] = {}

    def group_key(self, group: str, every_t: int, t_delay: int) -> str:
        """
        The layer name for a cadence group: the group's name, or, if another
        experiment uses the same name at a different cadence, name@every_t.
        """
        key = group
        seen = self._cadence.setdefault(key, (every_t, t_delay))
        if seen != (every_t, t_delay):
            key = f"{group}@{every_t}"
            if t_delay:
                key += f"+{t_delay}"
            self._cadence.setdefault(key, (every_t, t_delay))
        return key

    def _new_layer(
        self,
        name,
        every_t,
        t_delay,
        shape,
        kind="image",
        dtype=np.uint16,
        n_t=1,
        **kwargs,
    ):
        data = VirtualStack(n_t, shape, dtype)
        if kind == "image":
            kwargs.setdefault("contrast_limits", (0, 1))  # set from the data later
        add = self.viewer.add_labels if kind == "labels" else self.viewer.add_image
        return add(
            data,
            name=name,
            scale=(1, every_t, 1, 1),
            translate=(0, t_delay, 0, 0),
            **kwargs,
        )

    def channel(
        self, gkey: str, channel: str, every_t, t_delay, shape, n_t=1
    ) -> ChannelStack:
        key = f"{gkey}/{channel}"
        stack = self.channels.get(key)
        if stack is None:
            # additive: a group with no frame at the viewed position (another
            # cadence) is black there and must not hide the groups below it
            layer = self._new_layer(
                key, every_t, t_delay, shape, n_t=n_t, blending="additive"
            )
            stack = ChannelStack(key, every_t, t_delay, layer)
            stack.channel = channel
            layer.events.contrast_limits.connect(stack._on_contrast_changed)
            self.channels[key] = stack
            self._color_channels()
        return stack

    CHANNEL_COLORMAPS = ("green", "magenta", "yellow", "blue")

    def _color_channels(self) -> None:
        """Gray for one imaging channel; one color per channel name for several."""
        names: list[str] = []
        for stack in self.channels.values():
            if stack.channel not in names:
                names.append(stack.channel)
        for stack in self.channels.values():
            k = names.index(stack.channel)
            cmap = (
                "gray"
                if len(names) == 1
                else self.CHANNEL_COLORMAPS[k % len(self.CHANNEL_COLORMAPS)]
            )
            if stack.layer.colormap.name != cmap:
                stack.layer.colormap = cmap

    PLANE_COLORMAPS = ("cyan", "red", "yellow", "magenta")

    def pattern(
        self,
        gkey: str,
        every_t,
        t_delay,
        shape,
        dmd: str | None = None,
        plane: int = 0,
        n_t=1,
    ) -> ChannelStack:
        """The pattern layer of a group; with ``dmd``, one layer per DMD."""
        key = f"{gkey}/pattern" if dmd is None else f"{gkey}/pattern {dmd}"
        stack = self.patterns.get(key)
        if stack is None:
            layer = self._new_layer(
                key,
                every_t,
                t_delay,
                shape,
                n_t=n_t,
                colormap=self.PLANE_COLORMAPS[plane % len(self.PLANE_COLORMAPS)],
                opacity=0.25,
                contrast_limits=(0, 255),
                blending="additive",
            )
            stack = ChannelStack(
                key, every_t, t_delay, layer, auto_contrast=False, fixed=True
            )
            self.patterns[key] = stack
        return stack

    def custom(
        self, gkey: str, hook: custom.LayerHook, every_t, t_delay, shape, n_t=1
    ) -> ChannelStack:
        """The layer of a ``viewer.py`` ``@layer`` function for a group."""
        key = f"{gkey}/{hook.name}"
        stack = self.customs.get(key)
        if stack is None:
            labels = hook.kind == "labels"
            layer = self._new_layer(
                key,
                every_t,
                t_delay,
                shape,
                kind=hook.kind,
                n_t=n_t,
                dtype=np.int32 if labels else np.float32,
                **hook.kwargs,
            )
            auto = not labels and "contrast_limits" not in hook.kwargs
            stack = ChannelStack(
                key, every_t, t_delay, layer, auto_contrast=auto, fixed=not auto
            )
            if auto:
                layer.events.contrast_limits.connect(stack._on_contrast_changed)
            self.customs[key] = stack
        return stack

    def all(self) -> list[ChannelStack]:
        return [
            *self.channels.values(),
            *self.patterns.values(),
            *self.customs.values(),
        ]


# ============================================================ experiments
class LiveExperiment:
    """
    One experiment output feeding position ``index`` of the shared stacks.
    Nothing is read here but which frames exist: the stacks read a plane
    from the store when napari shows it.
    """

    def __init__(
        self,
        stacks: Stacks,
        path: str,
        layers: list[str],
        index: int,
        hooks: list[custom.LayerHook] = (),
    ):
        self.stacks = stacks
        self.index = index
        self.path = str(path)
        self.exp = _open_output(path)
        self.requested = [_resolve_layer(self.exp, k) for k in layers]
        self.requested = [r for r in self.requested if r is not None]
        self.gkeys: dict[str, str] = {}
        self._next: dict[tuple[str, str], int] = {}  # first index not seen yet
        self._planes: OrderedDict[tuple[str, int], list | None] = OrderedDict()
        # one pattern layer per DMD for an experiment on several DMDs
        self.dmds: list[str | None] = slm_labels(self.exp) or [None]
        # viewer.py layers: each on its channel, or the group's first requested one
        firsts: dict[str, str] = {}
        for group, channel in self.requested:
            firsts.setdefault(group, channel)
        self.hooks: dict[tuple[str, str], list[custom.LayerHook]] = {}
        for group, channel in self.requested:
            g = self.exp.groups[group]
            shape = g.shape if g.shape != (0, 0) else (1, 1)
            n_t = 1  # the time axis grows as frames arrive, never ahead of the run
            gkey = self.gkeys.setdefault(
                group, stacks.group_key(group, g.every_t, g.t_delay)
            )
            stack = stacks.channel(gkey, channel, g.every_t, g.t_delay, shape, n_t)
            stack.add_position(index, self._frame_source(g, channel))
            if self.exp.affine_transform is not None and channel == firsts[group]:
                for k, dmd in enumerate(self.dmds):
                    ps = stacks.pattern(gkey, g.every_t, g.t_delay, shape, dmd, k, n_t)
                    ps.add_position(index, self._pattern_source(g, k, stack))
            for hook in hooks:
                wanted = hook.channel if hook.channel else firsts[group]
                if wanted == channel:
                    self.hooks.setdefault((group, channel), []).append(hook)
                    cs = stacks.custom(gkey, hook, g.every_t, g.t_delay, shape, n_t)
                    cs.add_position(index, self._hook_source(g, channel, hook))
        self.refresh()

    @staticmethod
    def _n_t(g) -> int:
        arr = getattr(g, "_arr", None)
        return int(arr.shape[0]) if arr is not None else max(int(g.timepoints), 1)

    # ------------------------------------------------- plane sources
    def _frame_source(self, g, channel):
        return lambda i: g.frame(i, channel)

    def _hook_source(self, g, channel, hook):
        def source(i):
            frame = g.frame(i, channel)
            if frame is None:
                return None
            ctx = custom.FrameContext(
                frame, channel, g.global_t(i), i, self.name, g, self.exp
            )
            return hook(ctx)

        return source

    def _pattern_source(self, g, k: int, frames: ChannelStack):
        def source(i):
            # only beside a frame that exists: the pattern in force at a later
            # timepoint is the current one, which has not been shown there yet
            if (self.index, i) not in frames.loaded:
                return None
            planes = self._pattern_planes(g, i)
            if planes is None:
                return None
            if len(planes) != len(self.dmds):  # one layer: their union
                return np.max(planes, axis=0) if k == 0 else None
            return planes[k]

        return source

    def _pattern_planes(self, g, i: int):
        """The overlay planes of a frame, computed once for all DMD layers."""
        key = (g.name, i)
        if key in self._planes:
            return self._planes[key]
        shape = g.shape if g.shape != (0, 0) else (1, 1)
        planes = pattern_planes(self.exp, g, shape, g.global_t(i))
        self._planes[key] = planes
        if len(self._planes) > 16:
            self._planes.popitem(last=False)
        return planes

    @property
    def name(self) -> str:
        return self.exp.name

    def _new_frames(self, g, channel: str) -> list[int]:
        """
        Indices written since the last look. Frames are written in order, so
        the look starts where the last one stopped; everything at or before
        the store's ``current_t`` is final, so a frame never written there
        (a skipped visit) does not hold the look back.
        """
        key = (g.name, channel)
        start = self._next.get(key, 0)
        c = g.channels.index(channel)
        exists = getattr(g, "_chunk_exists", None)
        if exists is None:  # not OME-Zarr: list what exists
            found = [i for i in g.acquired() if i >= start]
            self._next[key] = max(found, default=start - 1) + 1
            return found
        n = self._n_t(g)
        found = []
        i = start
        while i < n and exists(i, c):
            found.append(i)
            i += 1
        try:
            final = (int(self.exp.current_t) - g.t_delay) // max(g.every_t, 1)
        except Exception:
            final = -1
        for j in range(i, min(final + 1, n)):
            if exists(j, c):
                found.append(j)
        self._next[key] = max(i, final + 1)
        return found

    def refresh(self) -> set[ChannelStack]:
        """Note the frames written since last time; returns the stacks that changed."""
        try:
            self.exp.refresh()
        except Exception as e:  # file being written, retry next tick
            logger.debug(f"refresh failed: {e}")
            return set()

        changed: set[ChannelStack] = set()
        firsts: dict[str, str] = {}
        for group, channel in self.requested:
            firsts.setdefault(group, channel)
        for group, channel in self.requested:
            g = self.exp.groups[group]
            gkey = self.gkeys[group]
            new = self._new_frames(g, channel)
            if not new:
                continue
            shape = g.shape if g.shape != (0, 0) else None
            stack = self.stacks.channels[f"{gkey}/{channel}"]
            related = [stack]
            related += [
                self.stacks.customs[f"{gkey}/{h.name}"]
                for h in self.hooks.get((group, channel), ())
            ]
            if self.exp.affine_transform is not None and channel == firsts[group]:
                related += [
                    s
                    for s in self.stacks.patterns.values()
                    if s.key.startswith(f"{gkey}/pattern")
                ]
            for i in new:
                for s in related:
                    s.mark(self.index, i, shape)
            changed.update(related)
        return changed

    # ----------------------------------------------------------- light
    lit: dict[int, bool]
    _blank: dict[int, bool]

    def light_until(self, upto: int) -> bool:
        """
        Fill ``self.lit`` (plan timepoint -> a non-blank pattern in force)
        up to ``upto``; True if anything was added. Each stored pattern is
        read once, however many timepoints use it.
        """
        if not hasattr(self, "lit"):
            self.lit, self._blank = {}, {}
        if self.exp.affine_transform is None:
            return False
        start = max(self.lit, default=-1) + 1
        if upto < start:
            return False
        try:
            index_at = self._pattern_indices()
        except Exception as e:
            logger.debug(f"light timeline: {e}")
            index_at = None
        added = False
        for t in range(start, upto + 1):
            if index_at is not None:
                i = index_at(t)
                if i is None:
                    on = False
                else:
                    if i not in self._blank:
                        pat = self._stored_pattern(i)
                        self._blank[i] = pat is None or not np.any(pat)
                    on = not self._blank[i]
            else:  # other layouts: ask the reader
                pat = self.exp.camera_pattern_at(t)
                if pat is None:
                    pat = self.exp.pattern_at(t)
                on = pat is not None and bool(np.any(pat))
            self.lit[t] = on
            added = True
        return added

    def _pattern_indices(self):
        """
        t -> (store, index) of the pattern in force (OME-Zarr), from one read
        of the frames table: the camera-space pattern where one was stored,
        else the DMD pattern.
        """
        table = self.exp.frames
        if table is None:
            return None
        kinds = table["kind"].to_pylist()
        ts = table["t"].to_pylist()
        columns = {
            name: table[name].to_pylist()
            for name in ("pattern_index", "dmd_index")
            if name in table.column_names
        }
        if not columns:
            return None
        rows = []
        for k, (kind, t) in enumerate(zip(kinds, ts, strict=False)):
            if kind != "stim_event":
                continue
            for name in ("pattern_index", "dmd_index"):
                i = columns.get(name, [None] * len(kinds))[k]
                if i is not None and i == i:  # not None / NaN
                    rows.append((t, name, int(i)))
                    break
        rows.sort()
        import bisect

        times = [t for t, _, _ in rows]

        def index_at(t):
            k = bisect.bisect_right(times, t) - 1
            return None if k < 0 else rows[k][1:]

        return index_at

    def _stored_pattern(self, key):
        name, i = key
        attr = "_camera_arr" if name == "pattern_index" else "_pattern_arr"
        arr = getattr(self.exp, attr, None)
        if arr is not None and i < arr.shape[0]:
            return np.asarray(arr[i])
        return None

    _clock_table = None
    _clock: dict[int, str]

    def completed_at(self, t: int) -> str | None:
        """When the first frame of plan timepoint ``t`` was taken (frames table)."""
        table = self.exp.frames
        if table is None or "completed_at" not in table.column_names:
            return None
        if table is not self._clock_table:
            self._clock_table = table
            self._clock = {}
            for row_t, kind, when in zip(
                table["t"].to_pylist(),
                table["kind"].to_pylist(),
                table["completed_at"].to_pylist(),
                strict=False,
            ):
                if when and kind != "stim_event" and row_t not in self._clock:
                    self._clock[row_t] = when
        return self._clock.get(int(t))

    def close(self):
        self.exp.close()


# =============================================================== controls
class ViewerControls(QtWidgets.QWidget):
    """
    The positions list (click to view), "follow the run", and the contrast
    controls, under the status line and minimap in the viewer's dock.
    """

    positionChosen = QtCore.Signal(int)
    normalizeRequested = QtCore.Signal()
    autoContrastChanged = QtCore.Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.list = QtWidgets.QListWidget()
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.list.currentRowChanged.connect(self._row_changed)
        self.follow = QtWidgets.QCheckBox("Follow the run")
        self.follow.setToolTip(
            "Show the position the microscope is acquiring (from status.json)"
        )
        self.auto_contrast = QtWidgets.QCheckBox("Auto-contrast")
        self.auto_contrast.setChecked(True)
        self.auto_contrast.setToolTip(
            "Normalize each channel as frames arrive; turns off when you move a "
            "contrast slider"
        )
        self.auto_contrast.toggled.connect(self.autoContrastChanged)
        self.normalize = QtWidgets.QPushButton("Normalize now")
        self.normalize.setToolTip("Reset the contrast limits of every channel once")
        self.normalize.clicked.connect(self.normalizeRequested)
        self.hint = QtWidgets.QLabel("[ / ] : previous / next position")
        self.hint.setStyleSheet("color: gray")

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(QtWidgets.QLabel("Positions"))
        layout.addWidget(self.list, stretch=1)
        layout.addWidget(self.follow)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.auto_contrast)
        row.addWidget(self.normalize)
        layout.addLayout(row)
        layout.addWidget(self.hint)
        self._labels: list[str] = []

    def set_positions(self, labels: list[str], shown: list[str] | None = None) -> None:
        """The positions, by label; ``shown`` is the text of each row (label and name)."""
        self._labels = list(labels)
        row = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems(list(shown) if shown is not None else self._labels)
        if 0 <= row < self.list.count():
            self.list.setCurrentRow(row)
        self.list.blockSignals(False)

    def select(self, index: int) -> None:
        """Reflect the viewed position without emitting positionChosen."""
        if 0 <= index < self.list.count() and self.list.currentRow() != index:
            self.list.blockSignals(True)
            self.list.setCurrentRow(index)
            self.list.blockSignals(False)

    def _row_changed(self, row: int) -> None:
        if row >= 0:
            self.positionChosen.emit(row)


class ViewerDock(QtWidgets.QWidget):
    """The status line, the minimap and the viewer controls in one dock."""

    def __init__(self, directory: Path | None, parent=None):
        super().__init__(parent)
        self.overview = RunOverview(directory)
        self.timeline = Timeline()
        self.controls = ViewerControls()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.overview, stretch=2)
        layout.addWidget(self.timeline)
        layout.addWidget(self.controls, stretch=1)


# ================================================================== app
class ViewerApp:
    """
    The viewer on an experiment directory.

    :param specs: (output path, layer key) pairs to show; empty with
        ``discover`` to show every output of ``experiment_dir`` as it appears
        (a viewer opened together with a run starts before any output exists)
    :param hooks: the ``viewer.py`` layers and ``setup`` (``custom.find``)
    :param record: write ``viewer.json`` so a second ``pyclm gui`` on the same
        directory does not open another window
    """

    def __init__(
        self,
        specs: list[tuple[str, str]],
        status_path: Path | None = None,
        experiment_dir: Path | None = None,
        show: bool = True,
        hooks: custom.Hooks | None = None,
        discover: bool = False,
        record: bool = False,
    ):
        self._following = False
        self.viewer = napari.Viewer(show=show)
        self.status_path = status_path
        if experiment_dir is None and status_path is not None:
            experiment_dir = Path(status_path).parent
        self.experiment_dir = experiment_dir
        self.hooks = hooks or custom.Hooks()
        self.discover = discover and experiment_dir is not None
        self._recorded = bool(
            record and experiment_dir and instance.claim(experiment_dir)
        )
        self.dock = ViewerDock(experiment_dir)
        self.overview = self.dock.overview
        self.timeline = self.dock.timeline
        self.controls = self.dock.controls
        self.viewer.window.add_dock_widget(
            self.dock, name="Run", area="right", tabify=False
        )

        self.overview.refresh()
        self.stacks = Stacks(self.viewer)
        self.experiments: list[LiveExperiment] = []
        self.positions: list[str] = []
        self._add_outputs(specs)
        self.viewer.dims.axis_labels = AXIS_LABELS
        self.normalize_all()

        # position selection: list, minimap, keys, slider -> all in sync
        self.controls.positionChosen.connect(self.view_position)
        self.overview.minimap.positionClicked.connect(self.view_label)
        self.controls.normalizeRequested.connect(self.normalize_all)
        self.controls.autoContrastChanged.connect(self._set_auto_contrast)
        self.viewer.dims.events.current_step.connect(self._slider_moved)
        self.timeline.timeClicked.connect(self.view_time)
        self.viewer.bind_key("]", self.next_position, overwrite=True)
        self.viewer.bind_key("[", self.previous_position, overwrite=True)
        self.controls.select(0)

        if self.hooks.setup is not None:
            try:
                self.hooks.setup(self.viewer)
            except Exception as e:
                logger.exception("viewer.py setup failed")
                self.hooks.error = f"setup: {type(e).__name__}: {e}"

        self._fov_applied = False
        # look for new frames every REFRESH_S, whether or not the person is
        # moving through positions or time
        self._last_refresh = time.monotonic()
        self._timer = QtCore.QTimer()
        self._timer.setInterval(int(self.REFRESH_S * 1000))
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.refresh()  # the status line and timeline now, not at the first tick
        try:
            self.viewer.window._qt_window.destroyed.connect(lambda *_: self.close())
        except Exception:
            pass

    # --------------------------------------------------------- outputs
    def _add_outputs(self, specs: list[tuple[str, str]]) -> bool:
        """Open the outputs of ``specs`` not shown yet; True if any was added."""
        by_path: dict[str, list[str]] = {}
        for path, layer in specs:
            by_path.setdefault(str(path), []).append(layer)
        known = {e.path for e in self.experiments}
        first_outputs = not self.experiments
        new = [p for p in self._position_order(list(by_path)) if p not in known]
        added = False
        for path in new:
            try:
                live = LiveExperiment(
                    self.stacks,
                    path,
                    by_path[path],
                    len(self.experiments),
                    self.hooks.layers,
                )
            except Exception as e:  # an output being created: next tick
                logger.debug(f"cannot open {path} yet: {e}")
                continue
            self.experiments.append(live)
            self.positions.append(live.name)
            added = True
        if added:
            self._show_names()
            if first_outputs:
                first = next(iter(self.stacks.channels.values()), None)
                if first is not None:
                    self.viewer.layers.selection.active = first.layer
            self._fov_applied = False
        return added

    def _discover_outputs(self) -> bool:
        """Every output of the directory, every group and channel (``discover``)."""
        specs = []
        for out in pyclm_io.find_experiments(self.experiment_dir, hdf5=False):
            if str(out) in {e.path for e in self.experiments}:
                continue
            try:
                with _open_output(out) as exp:
                    for gname, g in exp.groups.items():
                        specs += [(str(out), f"{gname}/{c}") for c in g.channels]
            except Exception:
                continue
        return self._add_outputs(specs) if specs else False

    # ------------------------------------------------------- positions
    def _show_names(self) -> None:
        """Position names from viewer.toml in the list and on the image."""
        ann = self.overview.annotations
        self.controls.set_positions(
            self.positions, [ann.display(p) for p in self.positions]
        )
        self.controls.select(self.current_position)
        self.timeline.set_notes(ann.notes)
        self._show_overlay()

    def viewed_t(self) -> int | None:
        try:
            return round(self.viewer.dims.point[1])
        except Exception:
            return None

    def overlay_lines(self) -> list[str]:
        """
        What is written over the image: the position and its name, the
        clock, clipped pixels in the frames on screen, and the notes of
        viewer.toml for this position and timepoint.
        """
        if not self.positions:
            return []
        p = min(self.current_position, len(self.positions) - 1)
        label = self.positions[p]
        ann = self.overview.annotations
        lines = [ann.display(label)]
        t = self.viewed_t()
        live = self.experiments[p] if p < len(self.experiments) else None
        interval = None
        if live is not None:
            interval = next(
                (g.interval_s for g in live.exp.groups.values() if g.interval_s), None
            )
        when = None
        if live is not None and t is not None:
            try:
                when = live.completed_at(t)
            except Exception as e:
                logger.debug(f"clock: {e}")
        clock = readouts.clock_text(t, interval, when)
        if clock:
            lines.append(clock)
        if t is not None:
            for stack in self.stacks.channels.values():
                i = stack.index_at(t)
                sat = None if i is None else stack.saturation(p, i)
                if sat is not None:
                    lines.append("SATURATED " + sat.text(stack.channel))
        lines += [f"note: {n.text}" for n in ann.notes_at(label, t)]
        return lines

    def saturated_positions(self) -> dict[str, list[str]]:
        """Channel -> positions whose newest frame is clipped."""
        out: dict[str, list[str]] = {}
        for stack in self.stacks.channels.values():
            for p, i in sorted(stack.latest.items()):
                if p < len(self.positions) and stack.saturation(p, i) is not None:
                    names = out.setdefault(stack.channel, [])
                    if self.positions[p] not in names:
                        names.append(self.positions[p])
        return out

    def _show_overlay(self) -> None:
        if not self.positions:
            return
        try:
            overlay = self.viewer.text_overlay
            overlay.text = "\n".join(self.overlay_lines())
            overlay.visible = True
            overlay.font_size = 12
            overlay.color = "white"
            overlay.position = "top_left"
        except Exception:
            pass

    def _position_order(self, paths: list[str]) -> list[str]:
        """Outputs in the order of the position list (minimap), the rest after."""
        names = {}
        for path in paths:
            try:
                with _open_output(path) as exp:
                    names[path] = exp.name
            except Exception:
                names[path] = Path(path).stem
        listed = [p.label for p in self.overview.minimap.positions]
        rank = {label: i for i, label in enumerate(listed)}
        return sorted(paths, key=lambda p: (rank.get(names[p], len(rank)), names[p]))

    @property
    def current_position(self) -> int:
        return int(self.viewer.dims.current_step[0])

    def view_position(self, index: int) -> None:
        """Show position ``index``: the position slider, the list and the minimap follow."""
        if not 0 <= index < len(self.positions):
            return
        if self.current_position != index:
            self.viewer.dims.set_current_step(0, index)
        self.controls.select(index)

    def position_index(self, value) -> int | None:
        """
        The index of a position given as a label (``wave.01``), its name in
        viewer.toml, the number after its dot (``01``) when only one label
        has it, or, failing all of those, an index. A label always wins over
        an index, so ``01`` is never the second position by accident.
        """
        if isinstance(value, int):
            return value if 0 <= value < len(self.positions) else None
        value = str(value)
        if value in self.positions:
            return self.positions.index(value)
        ann = self.overview.annotations
        named = [k for k, p in enumerate(self.positions) if ann.name_of(p) == value]
        if len(named) == 1:
            return named[0]
        suffix = [
            k for k, p in enumerate(self.positions) if p.rsplit(".", 1)[-1] == value
        ]
        if len(suffix) == 1:
            return suffix[0]
        if value.isdigit() and int(value) < len(self.positions):
            return int(value)
        return None

    def view_label(self, label: str) -> None:
        if label in self.positions:
            self.view_position(self.positions.index(label))

    def next_position(self, viewer=None) -> None:
        self.view_position((self.current_position + 1) % max(len(self.positions), 1))

    def previous_position(self, viewer=None) -> None:
        self.view_position((self.current_position - 1) % max(len(self.positions), 1))

    REFRESH_S = 15.0

    def _tick(self) -> None:
        self.refresh()

    def _slider_moved(self, event=None) -> None:
        self.controls.select(self.current_position)
        self._show_overlay()
        self._show_viewed_time()

    def _show_viewed_time(self) -> None:
        try:
            self.timeline.set_viewed(round(self.viewer.dims.point[1]))
        except Exception:
            pass

    # -------------------------------------------------------- contrast
    def _auto_stacks(self) -> list[ChannelStack]:
        """The layers whose contrast follows the data: channels and viewer.py images."""
        return [s for s in self.stacks.all() if not s.fixed]

    def _set_auto_contrast(self, on: bool) -> None:
        for stack in self._auto_stacks():
            stack.auto_contrast = on
        if on:
            self.normalize_all()

    def normalize_all(self) -> None:
        for stack in self._auto_stacks():
            stack.reset_contrast()

    # --------------------------------------------------------- refresh
    def refresh(self) -> int:
        self._last_refresh = time.monotonic()
        status = self.overview.refresh()
        if self.overview.annotations_changed:
            self._show_names()
        if self.discover:
            self._discover_outputs()
        self._apply_fov()
        self._apply_pixel_size()
        changed: set[ChannelStack] = set()
        for e in self.experiments:
            changed |= e.refresh()
        for stack in changed:
            stack.layer.refresh()  # re-reads the plane on screen, nothing else
            if stack.auto_contrast:
                stack.reset_contrast(force=False)
        self._update_timeline(status)
        self.show_status()
        self._show_overlay()  # the clock and clipping of a frame that just arrived
        if self.controls.auto_contrast.isChecked() and not all(
            s.auto_contrast for s in self.stacks.channels.values()
        ):
            # a slider was moved: reflect it in the checkbox without re-triggering
            self.controls.auto_contrast.blockSignals(True)
            self.controls.auto_contrast.setChecked(False)
            self.controls.auto_contrast.blockSignals(False)
        if self.controls.follow.isChecked() and status:
            current = status.get("current_experiment")
            if current in self.positions:
                self._following = True  # the run moved it, not the person
                try:
                    self.view_label(current)
                finally:
                    self._following = False
        return len(changed)

    def _update_timeline(self, status: dict | None) -> None:
        """Progress from status.json; light per experiment from the stored patterns."""
        groups = [g for e in self.experiments for g in e.exp.groups.values()]
        timepoints = (status or {}).get("timepoints") or max(
            (g.timepoints for g in groups), default=0
        )
        interval = next((g.interval_s for g in groups if g.interval_s), None)
        self.timeline.set_run(timepoints, interval)
        acquired = None
        if status:
            acquired = status.get("acquired_t", status.get("t"))
        elif groups:
            acquired = max((e.exp.current_t for e in self.experiments), default=None)
        self.timeline.set_progress(acquired)
        self._show_viewed_time()
        if acquired is None:
            return
        changed = False
        for e in self.experiments:
            try:
                changed |= e.light_until(int(acquired))
            except Exception as err:
                logger.debug(f"light timeline {e.name}: {err}")
        if not changed and self.timeline.rows:
            return
        by_stem: dict[str, dict[int, bool]] = {}
        for e in self.experiments:
            if e.exp.affine_transform is None:
                continue
            row = by_stem.setdefault(e.name.split(".")[0], {})
            for t, on in getattr(e, "lit", {}).items():
                row[t] = row.get(t, False) or on
        minimap = self.overview.minimap
        self.timeline.set_rows(
            [
                TimelineRow(
                    stem,
                    minimap.colour_of(stem),
                    lit,
                    light_window(self.experiment_dir, stem, interval)
                    if self.experiment_dir
                    else None,
                )
                for stem, lit in by_stem.items()
            ]
        )

    def _apply_fov(self):
        """Draw each position's field of view once the stores report a shape and pixel size."""
        if self._fov_applied or not self.overview.minimap.positions:
            return
        fov = {}
        for live in self.experiments:
            for g in live.exp.groups.values():
                if g.shape != (0, 0) and g.pixel_size_um:
                    fov[live.exp.name] = (
                        g.shape[0] * g.pixel_size_um,
                        g.shape[1] * g.pixel_size_um,
                    )
                    break
        if not fov:
            return
        for p in self.overview.minimap.positions:
            p.fov_um = fov.get(p.label)
        self.overview.minimap.redraw()
        self._fov_applied = True

    def _apply_pixel_size(self) -> None:
        """Layers in µm once the stores report a pixel size: napari's scale bar uses it."""
        for live in self.experiments:
            for gname, g in live.exp.groups.items():
                px = getattr(g, "pixel_size_um", None)
                gkey = live.gkeys.get(gname)
                if not px or gkey is None:
                    continue
                for stack in self.stacks.all():
                    if stack.pixel_um is None and stack.key.startswith(f"{gkey}/"):
                        stack.pixel_um = float(px)
                        layer = stack.layer
                        layer.scale = (1, stack.every_t, px, px)
                        try:
                            layer.units = ("", "", "um", "um")
                        except Exception:  # an older napari: the bar says pixels
                            pass
                        self._scale_bar()

    def _scale_bar(self) -> None:
        try:
            bar = self.viewer.scale_bar
            bar.visible = True
            bar.position = "bottom_right"
            bar.box = True
            bar.color = "white"
        except Exception:
            pass

    def show_status(self):
        """The status line (from status.json, written by the Manager) in napari's status bar."""
        try:
            text = self.overview.status.text()
            if not self.experiments:
                text += " | waiting for the run's outputs"
            problems = [f"viewer.py: {self.hooks.error}"] if self.hooks.error else []
            problems += [
                f"viewer.toml: {p}" for p in self.overview.annotations.problems
            ]
            problems += [f"{h.name}: {h.error}" for h in self.hooks.layers if h.failed]
            for channel, names in self.saturated_positions().items():
                shown = ", ".join(names[:4]) + (" ..." if len(names) > 4 else "")
                text += f" | {channel} saturated at {len(names)} position(s): {shown}"
            if problems:
                text += " | " + "; ".join(problems)
            self.viewer.status = text
        except Exception:
            pass

    # ------------------------------------------------------ navigation
    def newest_t(self, position: int | None = None) -> int | None:
        """The newest plan timepoint loaded for a position (default: the viewed one)."""
        p = self.current_position if position is None else position
        ts = [
            s.t_delay + i * s.every_t
            for s in self.stacks.channels.values()
            for (q, i) in s.loaded
            if q == p
        ]
        return max(ts) if ts else None

    def view_time(self, t: int) -> None:
        """Show plan timepoint ``t`` (the time slider is in plan timepoints)."""
        self.viewer.dims.set_point(1, t)

    def snapshot(
        self, path, position=None, t=None, size=None, whole_window=False
    ) -> Path:
        """
        Save what the viewer shows as a PNG: ``position`` (index or name,
        default the first) at plan timepoint ``t`` (default its newest frame).
        """
        self.refresh()  # what a timer tick would have loaded by now
        index = 0 if position is None else self.position_index(position)
        if index is None:
            raise ValueError(
                f"no position {position!r}; the positions are {self.positions}"
            )
        self.view_position(index)
        if t is None:
            t = self.newest_t()
        if t is not None:
            self.view_time(t)
        self.viewer.reset_view()
        # napari draws nothing into a hidden window: show it, but never on screen
        qt_window = self.viewer.window._qt_window
        qt_window.setAttribute(QtCore.Qt.WA_DontShowOnScreen, True)
        qt_window.resize(1400, 1000)
        qt_window.show()
        QtWidgets.QApplication.processEvents()
        self.viewer.reset_view()
        path = Path(path)
        if whole_window:  # with the dock: status line, minimap, positions list
            self.overview.minimap.fit()
            QtWidgets.QApplication.processEvents()
            qt_window.grab().save(str(path))
        else:
            self.viewer.screenshot(
                path=str(path), canvas_only=True, size=size, flash=False
            )
        return path

    def close(self):
        try:
            self._timer.stop()
        except RuntimeError:  # Qt already deleted it (the window closed first)
            pass
        for e in self.experiments:
            e.close()
        if self._recorded:
            instance.release(self.experiment_dir)
            self._recorded = False

    def run(self):
        napari.run()


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Live napari viewer for PyCLM outputs")
    p.add_argument("experiment", help="directory containing experiment files")
    p.add_argument(
        "--src",
        action="append",
        type=_parse_src,
        help='Repeatable: "file.zarr:imaging/545"',
    )
    p.add_argument(
        "--hooks",
        default=None,
        help=f"extra layers from this file (default: <dir>/{custom.HOOKS_NAME})",
    )
    p.add_argument(
        "--position", default=None, help="open on this position (name or index)"
    )
    p.add_argument("--t", type=int, default=None, help="open at this plan timepoint")
    p.add_argument(
        "--snapshot",
        default=None,
        metavar="PNG",
        help="save the view as an image and exit, without showing a window",
    )
    p.add_argument(
        "--whole-window",
        action="store_true",
        help="with --snapshot: the whole window (dock, minimap), not only the image",
    )
    p.add_argument(
        "--new-window",
        action="store_true",
        help="open even if a viewer is already open on this directory",
    )
    p.add_argument(
        "--every_t", default=0, type=int, help="ignored; kept for compatibility"
    )
    p.add_argument("--config", help="ignored; kept for compatibility", default=None)
    return p


def _specs_for(experiment_dir: Path, src) -> tuple[list[tuple[str, str]], bool]:
    """The layers to show and whether to keep looking for new outputs."""
    if src:
        return list(src), False
    layers_file = experiment_dir / "all_layers.txt"
    if layers_file.exists():
        return _load_layers_file(layers_file), False
    specs = []
    for out in pyclm_io.find_experiments(experiment_dir, hdf5=False):
        with _open_output(out) as exp:
            for gname, g in exp.groups.items():
                specs += [(str(out), f"{gname}/{c}") for c in g.channels]
    return specs, True


def _refuse_hdf5(experiment_dir: Path, specs) -> None:
    """
    The viewer shows OME-Zarr stores only (PyCLM 1.3.0). Refuse HDF5 outputs
    given with --src, and a directory whose only outputs are HDF5 runs,
    rather than waiting there for outputs that will never appear.
    """
    hdf5 = sorted({str(p) for p, _ in specs if Path(p).suffix in HDF5_SUFFIXES})
    if not specs:
        found = pyclm_io.find_experiments(experiment_dir)
        hdf5 = sorted(str(p) for p in found if Path(p).suffix in HDF5_SUFFIXES)
    if hdf5:
        raise SystemExit(
            "the viewer does not open HDF5 runs (PyCLM 1.3.0): "
            + ", ".join(hdf5)
            + "; pyclm export still reads them"
        )


def _position_arg(value: str | None):
    """Kept as text: the viewer resolves it (``ViewerApp.position_index``)."""
    return value


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    experiment_dir = Path(args.experiment)
    if not experiment_dir.is_dir():
        raise SystemExit(f"no such directory: {experiment_dir}")
    hooks = custom.find(experiment_dir, args.hooks)
    if hooks.error:
        print(f"warning: viewer hooks not loaded: {hooks.error}")
    specs, discover = _specs_for(experiment_dir, args.src)
    _refuse_hdf5(experiment_dir, specs)

    if args.snapshot:
        if not specs:
            raise SystemExit(f"no experiment outputs found in {experiment_dir}")
        app = ViewerApp(
            specs,
            experiment_dir / "status.json",
            experiment_dir,
            show=False,
            hooks=hooks,
        )
        try:
            out = app.snapshot(
                args.snapshot,
                _position_arg(args.position),
                args.t,
                whole_window=args.whole_window,
            )
        finally:
            app.close()
            app.viewer.close()
        print(f"saved {out}")
        return 0

    if not args.new_window:
        rec = instance.running(experiment_dir)
        if rec:
            print(
                f"a viewer is already open on {experiment_dir} "
                f"(pid {rec.get('pid')}, since {rec.get('started')}); "
                "add --new-window to open another"
            )
            return 0

    app = ViewerApp(
        specs,
        experiment_dir / "status.json",
        experiment_dir,
        hooks=hooks,
        discover=discover,
        record=True,
    )
    position = _position_arg(args.position)
    if position is not None:
        index = app.position_index(position)
        if index is None:
            print(f"no position {position!r}; the positions are {app.positions}")
        else:
            app.view_position(index)
    if args.t is not None:
        app.view_time(args.t)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
