"""
The napari viewer with positions as an axis: two outputs become one layer
per channel stacked over positions, the positions list / minimap / keys
move the position slider, "follow the run" tracks status.json, and contrast
stays where the user put it.

napari needs a real OpenGL context, which the offscreen Qt platform the other
GUI tests use does not give on Windows, so the scenario runs in a subprocess
with a hidden window on the native platform and reports back as JSON. It is
skipped where no display is available.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from helpers import make_experiment, make_plan, make_schedule

pytest.importorskip("napari")

from test_storage import AFFINE, SLM, acquire, core_with

from pyclm.core.storage import OMEZarrWriter

STEPS = 4


@pytest.fixture
def two_positions(tmp_path):
    """Two experiments of the same cadence, two imaging frames each, in one directory."""
    a = make_experiment("a.00", every_t=2, stim_every_t=1)
    b = make_experiment("b.00", every_t=2, stim_every_t=1)
    plan = make_plan(make_schedule([a, b], steps=STEPS))
    writer = OMEZarrWriter()
    writer.open(plan, core_with(), tmp_path, AFFINE, SLM)
    for t in range(STEPS):
        for name, base in (("a.00", 10), ("b.00", 1000)):
            pat = np.full(SLM, 1, np.uint8)
            writer.write_frame(
                acquire(plan, name, t, "DMD", np.full((16, 16), 9, np.uint16), pat, "p")
            )
            if t % 2 == 0:
                writer.write_frame(
                    acquire(
                        plan, name, t, "545", np.full((16, 16), base + t, np.uint16)
                    )
                )
    writer.close()
    (tmp_path / "status.json").write_text(
        '{"t": 3, "timepoints": 4, "done": true, "current_experiment": "b.00", '
        '"experiments": {}}'
    )
    return tmp_path


# what the subprocess does with the viewer: every observation into one dict
SCENARIO = r"""
import json, sys
from pathlib import Path
from pyclm.gui.gui_controller import ViewerApp

d = Path(sys.argv[1])
specs = [(str(d / "a.00.zarr"), "imaging/545"), (str(d / "b.00.zarr"), "imaging/545")]
app = ViewerApp(specs, d / "status.json", d, show=False)
out = {}
stack = app.stacks.channels["imaging/545"]
out["positions"] = app.positions
out["channels"] = list(app.stacks.channels)
out["patterns"] = list(app.stacks.patterns)
out["shape"] = list(stack.data.shape)
out["pattern_shape"] = list(app.stacks.patterns["imaging/pattern"].data.shape[:2])
out["a_t0"] = int(stack.data[0, 0, 0, 0])
out["b_t1"] = int(stack.data[1, 1, 0, 0])
out["axis_labels"] = list(app.viewer.dims.axis_labels)
out["active_is_channel"] = app.viewer.layers.selection.active is stack.layer

# choosing a position: list, minimap, keys, slider all agree
steps = [app.current_position]
app.controls.list.setCurrentRow(1); steps.append(app.current_position)
app.overview.minimap.positionClicked.emit("a.00"); steps.append(app.current_position)
app.next_position(); steps.append(app.current_position)
app.next_position(); steps.append(app.current_position)   # wraps
app.previous_position(); steps.append(app.current_position)
app.viewer.dims.set_current_step(0, 0)
steps.append(app.controls.list.currentRow())
out["steps"] = steps

# follow the run: status.json says b.00
app.controls.follow.setChecked(True)
app.refresh()
out["followed"] = app.current_position
app.controls.follow.setChecked(False)

# contrast stays where the user put it
c = {}
c["auto_before"] = stack.auto_contrast
stack.layer.contrast_limits = (0, 5000)
c["auto_after_slider"] = stack.auto_contrast
app.refresh()
c["checkbox_after_refresh"] = app.controls.auto_contrast.isChecked()
c["limits_kept"] = [float(v) for v in stack.layer.contrast_limits]
app.controls.normalize.click()
c["limits_after_normalize"] = [float(v) for v in stack.layer.contrast_limits]
stack.layer.contrast_limits = (0, 5000)
app.controls.auto_contrast.setChecked(True)
c["auto_after_checkbox"] = stack.auto_contrast
c["limits_after_checkbox"] = [float(v) for v in stack.layer.contrast_limits]
out["contrast"] = c

app.close()
app.viewer.close()
print("RESULT " + json.dumps(out))
"""


def run_scenario(directory: Path, scenario: str = SCENARIO) -> dict:
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        pytest.skip("no display for the native Qt platform (headless Linux, CI)")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env["PYTHONPATH"] = os.pathsep.join(
        [str(Path(__file__).parent), env.get("PYTHONPATH", "")]
    )
    proc = subprocess.run(
        [sys.executable, "-c", scenario, str(directory)],
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
    )
    if proc.returncode != 0:
        if "GLError" in proc.stderr or "OpenGL" in proc.stderr:
            pytest.skip("no OpenGL context for napari here")
        if "no Qt platform plugin could be initialized" in proc.stderr:
            pytest.skip("no Qt platform plugin could start here (no display)")
        raise AssertionError(f"viewer scenario failed:\n{proc.stdout}\n{proc.stderr}")
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT "))
    return json.loads(line[len("RESULT ") :])


def test_viewer_positions_as_an_axis(two_positions):
    out = run_scenario(two_positions)

    # one layer per channel, stacked (position, t, y, x), plus the pattern overlay
    assert out["positions"] == ["a.00", "b.00"]
    assert out["channels"] == ["imaging/545"]
    assert out["patterns"] == ["imaging/pattern"]
    assert out["shape"] == [2, 2, 16, 16]
    assert out["pattern_shape"] == [2, 2]
    assert (out["a_t0"], out["b_t1"]) == (10, 1002)
    assert out["axis_labels"] == ["position", "t", "y", "x"]
    assert out["active_is_channel"]

    # list -> 1, minimap a.00 -> 0, next -> 1, next wraps -> 0, previous -> 1,
    # then the slider set to 0 moves the list to row 0
    assert out["steps"] == [0, 1, 0, 1, 0, 1, 0]
    assert out["followed"] == 1

    c = out["contrast"]
    assert c["auto_before"]
    assert not c["auto_after_slider"]
    assert not c["checkbox_after_refresh"]
    assert c["limits_kept"] == [0, 5000]
    assert c["limits_after_normalize"] != [0, 5000]
    assert c["auto_after_checkbox"]
    assert c["limits_after_checkbox"] != [0, 5000]


# an agent's viewer.py, a viewer that finds outputs as they appear, a snapshot
HOOKS_SCENARIO = r"""
import json, sys
from pathlib import Path
import numpy as np
from pyclm.gui import custom, instance
from pyclm.gui.gui_controller import ViewerApp

d = Path(sys.argv[1])
(d / "viewer.py").write_text(
    "from pyclm.gui.custom import layer\n"
    "@layer('high', channel='545', kind='labels')\n"
    "def high(ctx):\n"
    "    return ctx.frame > 500\n"
    "def setup(viewer):\n"
    "    viewer.title = 'custom title'\n"
)
app = ViewerApp([], d / "status.json", d, show=False,
                hooks=custom.find(d), discover=True, record=True)
out = {"before": list(app.positions), "record": instance.read(d)["pid"]}
app.refresh()   # the outputs are found on the timer tick
out["after"] = list(app.positions)
out["customs"] = list(app.stacks.customs)
high = app.stacks.customs["imaging/high"].data
out["high_b"] = int(high[1].max())       # b.00 frames are 1000+
out["high_a"] = int(high[0].max())       # a.00 frames are 10+
out["title"] = app.viewer.title
out["newest_b"] = app.newest_t(1)
out["timeline"] = [
    (r.name, sorted(t for t, on in r.lit.items() if on)) for r in app.timeline.rows
]
out["timeline_label"] = app.timeline.label()
# refresh every 10 s; every 60 s while the person is browsing
import time as _time
app._last_refresh = _time.monotonic() - 20
app._last_browse = _time.monotonic()
before = app._last_refresh
app._tick()
out["tick_while_browsing"] = app._last_refresh != before
app._last_browse = -1e9
app._tick()
out["tick_idle"] = app._last_refresh != before
out["interval_ms"] = app._timer.interval()
png = app.snapshot(d / "snap.png", position="b.00")
import imageio.v3 as iio
img = iio.imread(png)
out["snap_mean"] = float(img[..., :3].mean())
out["viewed"] = app.current_position
app.close()
# names and wells from viewer.toml, read again when it changes
(d / "viewer.toml").write_text(
    '[positions]\n"b.00" = "D3 MEKi"\n'
    '[[wells]]\nname = "D3"\nx_um = 0\ny_um = 0\ndiameter_um = 500\n'
    '[[wells]]\nname = "bad"\nx_um = 1\n'
    '[view]\nflip_x = true\n'
)
app.refresh()
out["rows"] = [app.controls.list.item(k).text() for k in range(app.controls.list.count())]
out["overlay"] = app.viewer.text_overlay.text
out["wells"] = [w.name for w in app.overview.annotations.wells]
mm = app.overview.minimap
out["flip"] = [mm.transform().m11(), mm.transform().m22()]
out["map_texts"] = sorted(
    it.text() for it in mm.scene().items() if hasattr(it, "text") and callable(it.text)
)
out["toml_problem"] = "viewer.toml" in app.viewer.status and "bad" in app.viewer.status
app.snapshot(d / "whole.png", position="b.00", whole_window=True)
out["whole_shape"] = list(iio.imread(d / "whole.png").shape[:2])
app.close()
out["record_after_close"] = (d / "viewer.json").exists()
app.viewer.close()
print("RESULT " + json.dumps(out))
"""


def test_viewer_hooks_discovery_snapshot(two_positions):
    out = run_scenario(two_positions, HOOKS_SCENARIO)
    assert out["before"] == ["a.00", "b.00"]  # the first refresh runs at open
    assert out["after"] == ["a.00", "b.00"]
    assert out["record"] > 0
    assert out["customs"] == ["imaging/high"]
    assert (out["high_a"], out["high_b"]) == (0, 1)
    assert out["title"] == "custom title"
    assert out["newest_b"] == 3  # the stimulation group images every t
    # one row per experiment, the light on wherever a non-blank pattern was stored
    assert out["timeline"] == [["a", [0, 1, 2, 3]], ["b", [0, 1, 2, 3]]]
    assert out["timeline_label"].startswith("t 4/4")
    assert not out["tick_while_browsing"]
    assert out["tick_idle"]
    assert out["interval_ms"] == 10000
    assert out["viewed"] == 1
    assert out["snap_mean"] > 0  # drawn, not a black hidden canvas
    assert not out["record_after_close"]
    assert out["rows"] == ["a.00", "b.00  D3 MEKi"]
    assert out["overlay"] == "b.00  D3 MEKi"
    assert out["wells"] == ["D3"]
    assert out["flip"][0] < 0 < out["flip"][1]  # mirrored left-right only
    # with wells, the minimap names wells, not fields (fields on hover)
    assert "D3" in out["map_texts"]
    assert "D3 MEKi" not in out["map_texts"]
    assert out["toml_problem"]
    assert out["whole_shape"][1] > 1000  # the window with its dock, not the canvas


@pytest.fixture
def half_written(tmp_path):
    """A run stopped partway: 2 of 6 timepoints written, imaging every timepoint."""
    a = make_experiment("a.00", every_t=1, stim_every_t=1)
    plan = make_plan(make_schedule([a], steps=6))
    writer = OMEZarrWriter()
    writer.open(plan, core_with(), tmp_path, AFFINE, SLM)
    for t in range(2):
        pat = np.full(SLM, 1, np.uint8)
        writer.write_frame(
            acquire(plan, "a.00", t, "DMD", np.full((16, 16), 9, np.uint16), pat, "p")
        )
        writer.write_frame(
            acquire(plan, "a.00", t, "545", np.full((16, 16), 10 + t, np.uint16))
        )
    writer.close()
    return tmp_path


PARTIAL_SCENARIO = r"""
import json, sys
from pathlib import Path
from pyclm.gui.gui_controller import ViewerApp

d = Path(sys.argv[1])
app = ViewerApp([(str(d / "a.00.zarr"), "imaging/545")], None, d, show=False)
stack = app.stacks.channels["imaging/545"]
pattern = app.stacks.patterns["imaging/pattern"]
out = {
    "shape": list(stack.data.shape),
    "pattern_shape": list(pattern.data.shape),
    "t_range": app.viewer.dims.range[1].stop,
    "pattern_at_written": int(pattern.data.plane(0, 1).max()),
    "timeline": app.timeline.label(),  # filled at open, not at the first tick
}
# a pattern source is never asked ahead of its frame; if it were, it is blank
out["pattern_ahead"] = int(pattern.data.sources[0](4) is not None)
app.close()
app.viewer.close()
print("RESULT " + json.dumps(out))
"""


def test_viewer_never_shows_time_ahead_of_the_run(half_written):
    out = run_scenario(half_written, PARTIAL_SCENARIO)
    assert out["shape"][:2] == [1, 2]  # two timepoints written, not the six planned
    assert out["pattern_shape"][:2] == [1, 2]
    assert out["t_range"] == 1.0
    assert out["pattern_at_written"] > 0
    assert out["pattern_ahead"] == 0
    assert out["timeline"].startswith("t ")
