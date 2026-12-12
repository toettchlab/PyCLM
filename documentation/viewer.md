# The live viewer

*With the plugin, Claude opens the viewer with every run
(`pyclm run --detached --gui`), names positions and marks events in
`viewer.toml`, and checks what you will see with `--snapshot`.*

`pyclm gui <dir>` opens a napari window on a running or finished directory.
It only reads files. Positions are a slider (and a list and minimap in the
dock), time is in plan timepoints, the DMD pattern in force is a colored
overlay (one layer per DMD for an experiment on several), and contrast
follows the newest frame until you move a slider. Opened before the run has
written anything, it waits and adds each output as it appears. It reads
a frame from the OME-Zarr store only when it is shown, so memory stays flat
however long the run; scrubbing through time reads from disk.

## Options

| Option | What it does |
| --- | --- |
| `--detached` | open the window in its own process and return |
| `--position P`, `--t T` | open on this position and plan timepoint; `P` is a label (`wave.01`), a name from `viewer.toml`, the number after a label's dot (`01`) when only one label has it, or else an index from 0 |
| `--snapshot out.png` | save what the window would show and exit, without showing it |
| `--whole-window` | with `--snapshot`: the whole window (dock, minimap), not only the image |
| `--hooks file.py` | extra layers from this file instead of `<dir>/viewer.py` |
| `--new-window` | open even if a viewer is already open on the directory |

One viewer per directory: the open viewer writes `viewer.json`, and a
second `pyclm gui` on the same directory says so instead of opening another
window. A record left by a viewer that crashed is ignored.

## Extra layers: `viewer.py`

 A `viewer.py` in the experiment directory adds
layers computed from each frame, without changing PyCLM:

```python
import numpy as np
from pyclm.gui.custom import layer

@layer("bright nuclei", channel="545", kind="labels")
def bright(ctx):
    return ctx.frame > 2000

@layer("638 / 545", channel="638", colormap="magma")
def ratio(ctx):
    return ctx.frame / np.maximum(ctx.other("545"), 1)

def setup(viewer):          # optional: any change to the napari viewer
    viewer.grid.enabled = True
```

Each function gets the frame of `channel` (`ctx.frame`, `ctx.t`,
`ctx.position`, `ctx.other(channel)`, `ctx.labels(name)`, `ctx.pattern()`)
and returns a 2D array the size of the frame, or `None`. `kind` is `image`
or `labels`; other keywords go to napari. A function that raises is named
in the status bar and skipped; the viewer keeps running.

## Position names, a plate map and notes: `viewer.toml`

 Position labels are
often numbers. A `viewer.toml` in the experiment directory names them and
draws the wells on the minimap:

```toml
[positions]            # position label = name
"wave.00" = "D2 wave 60"
"dark.00" = "E2 unlit"

[[wells]]              # stage µm, as in the position list
name = "D2"
x_um = 41096
y_um = -4490
diameter_um = 5933
note = "MEKi"          # optional, shown under the name
shape = "circle"       # optional: "circle" (default) or "square"

[view]                 # optional
flip_x = true          # mirror left-right: on a stage whose x falls as the
                       # column number rises, column 1 is drawn on the left
flip_y = false         # mirror up-down (default: stage y grows downward)
position_labels = false  # field names on the minimap; default: only without wells

[[notes]]              # what an agent wants the person to see
text = "focus lost, refocused"
position = "wave.01"   # optional: one position (default: every position)
t = 40                 # optional: plan timepoint (default: every timepoint)
until_t = 44           # optional: last timepoint of a range
```

The name appears next to the label in the positions list and at the top
left of the image. On the minimap, wells carry their names; field names show
on hover (and as text when no wells are given, or with `position_labels`). The viewer reads the file again
when it changes; a key it cannot read is named in the status bar.
`--snapshot out.png --whole-window` saves the window with its dock, to
check the minimap without showing a window.

A note is an amber tick on the timeline at its `t` (hover for the text), an
amber dot on its position on the minimap, and a line on the image while
its position and timepoint are on screen.

## On the image and the timeline

 The top left shows the position and its name, the plan
timepoint, the time since the start of the run and the clock time the
frame was taken, any notes, and `SATURATED` with the pixel count when a
frame on screen is clipped. A frame counts as clipped when a pixel sits at
a camera's full scale (4095, 65535 and so on) or when many pixels share
the frame's maximum well above the rest of it, which catches a ceiling
below full scale such as an EM-gain camera's. The status bar lists the
positions whose newest frame is clipped. A scale bar in µm sits at the
bottom right once the store reports the pixel size.

The Run dock also holds a timeline: progress through the run, a light-on
row per experiment from the stored patterns, the `start_min` / `stop_min`
window ahead of the run, and the timepoint on screen; click it to go
there. The viewer looks for new frames every 15 s.
