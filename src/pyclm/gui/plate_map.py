"""
Names for positions and a plate map for the minimap, from ``viewer.toml``.

Position labels are often numbers or ``experiment.00``. An agent that built
the run knows what each one is (the well, the condition) and writes it
down, together with the wells it calibrated, in ``<dir>/viewer.toml``::

    [positions]                  # position label = name to show
    "wave.00" = "D2 wave 60"
    "wave.01" = "D3 wave 60"
    "dark.00" = "E2 unlit"

    [[wells]]                    # circles on the minimap, stage µm
    name = "D2"
    x_um = 41096.0
    y_um = -4490.0
    diameter_um = 5933

    [[wells]]
    name = "D3"
    x_um = 32090.0
    y_um = -4530.0
    diameter_um = 5900
    shape = "square"             # optional: "circle" (default) or "square"
    note = "MEKi"                # optional: shown under the well name

    [view]                       # optional: how the minimap is drawn
    flip_x = true                # mirror left-right (stage x runs against the plate)
    flip_y = false               # mirror up-down (default: stage y grows downward)
    position_labels = false      # names of fields on the minimap (default: only
                                 # when no wells are given; hover shows them)

The viewer shows a name next to its label in the positions list, on the
minimap and on the image, and draws each well behind the positions. It
reads the file again when it changes, so an agent can add names while the
viewer is open. A key or well it cannot read is reported in the status
bar and skipped; nothing in the file reaches the run.

No Qt here.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ANNOTATIONS_NAME = "viewer.toml"
SHAPES = ("circle", "square")


@dataclass
class Well:
    name: str
    x_um: float
    y_um: float
    diameter_um: float
    shape: str = "circle"
    note: str = ""


@dataclass
class View:
    flip_x: bool = False
    flip_y: bool = False
    position_labels: bool | None = None  # None: only when there are no wells


@dataclass
class Annotations:
    names: dict[str, str] = field(default_factory=dict)
    wells: list[Well] = field(default_factory=list)
    view: View = field(default_factory=View)
    problems: list[str] = field(default_factory=list)

    @property
    def show_position_labels(self) -> bool:
        if self.view.position_labels is None:
            return not self.wells
        return self.view.position_labels

    def name_of(self, label: str) -> str:
        """The name given to a position label, or ''."""
        return self.names.get(str(label), "")

    def display(self, label: str) -> str:
        """``label  name`` when a name is given, else the label."""
        name = self.name_of(label)
        return f"{label}  {name}" if name else str(label)


def parse(data: dict) -> Annotations:
    out = Annotations()
    names = data.get("positions", {})
    if not isinstance(names, dict):
        out.problems.append("[positions] must be a table of label = name")
        names = {}
    for label, name in names.items():
        if isinstance(name, str | int | float):
            out.names[str(label)] = str(name)
        else:
            out.problems.append(f"position {label!r}: the name must be text")
    wells = data.get("wells", [])
    if not isinstance(wells, list):
        out.problems.append("wells must be [[wells]] tables")
        wells = []
    for k, w in enumerate(wells):
        try:
            shape = str(w.get("shape", "circle"))
            if shape not in SHAPES:
                raise ValueError(f"shape must be one of {SHAPES}")
            out.wells.append(
                Well(
                    str(w.get("name", "")),
                    float(w["x_um"]),
                    float(w["y_um"]),
                    float(w["diameter_um"]),
                    shape,
                    str(w.get("note", "")),
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            what = w.get("name", k + 1) if isinstance(w, dict) else k + 1
            out.problems.append(f"well {what}: {type(e).__name__} {e}")
    view = data.get("view", {})
    if not isinstance(view, dict):
        out.problems.append("[view] must be a table")
        view = {}
    for key, value in view.items():
        if key in ("flip_x", "flip_y", "position_labels") and isinstance(value, bool):
            setattr(out.view, key, value)
        else:
            out.problems.append(f"[view] {key} = {value!r}: not a known true/false key")
    unknown = set(data) - {"positions", "wells", "view"}
    if unknown:
        out.problems.append(f"unknown keys {sorted(unknown)}")
    return out


def read(path) -> Annotations:
    """The annotations in a ``viewer.toml``; empty if there is none."""
    path = Path(path)
    if not path.exists():
        return Annotations()
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as e:
        return Annotations(problems=[f"{path.name}: {e}"])
    return parse(data)


class Watched:
    """``<dir>/viewer.toml``, read again whenever it changes."""

    def __init__(self, directory):
        self.path = Path(directory) / ANNOTATIONS_NAME
        self._stamp = ()  # never a real stamp: the first poll reads
        self.current = Annotations()

    def poll(self) -> bool:
        """Re-read the file if it changed; True if it did."""
        try:
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        self.current = read(self.path) if stamp else Annotations()
        return True
