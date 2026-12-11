"""
Opening the viewer without napari: one viewer per directory (``viewer.json``),
the detached viewer process, ``pyclm run --detached --gui`` opening it next
to the run, and ``viewer.py`` layer functions loaded and guarded.
"""

import json
import os
import subprocess
import sys

import numpy as np
import pytest

from pyclm import cli, detach
from pyclm.gui import custom, instance


# ------------------------------------------------------------ one viewer
def test_record_claim_running_release(tmp_path):
    assert instance.running(tmp_path) is None
    # our own record does not count as "another viewer"
    assert instance.claim(tmp_path) is not None
    assert instance.read(tmp_path)["pid"] == os.getpid()
    assert instance.running(tmp_path) is None
    instance.release(tmp_path)
    assert not (tmp_path / instance.RECORD_NAME).exists()


def test_record_of_a_live_and_a_dead_viewer(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        (tmp_path / instance.RECORD_NAME).write_text(json.dumps({"pid": proc.pid}))
        assert instance.running(tmp_path)["pid"] == proc.pid
    finally:
        proc.kill()
        proc.wait()
    # the viewer is gone (crashed, killed): its record no longer blocks
    assert instance.running(tmp_path) is None
    # another process's record is not removed by release
    instance.release(tmp_path)
    assert (tmp_path / instance.RECORD_NAME).exists()


# ------------------------------------------------------ detached viewer
def test_launch_viewer_command_and_log(tmp_path):
    seen = []

    class FakeProc:
        pid = 777

    def popen(cmd, **kw):
        seen.append((cmd, kw))
        return FakeProc()

    pid = detach.launch_viewer(
        tmp_path, ["--position", "a.00"], popen=popen, platform="linux"
    )
    assert pid == 777
    cmd, kw = seen[0]
    assert cmd[1:5] == ["-m", "pyclm", "gui", str(tmp_path.resolve())]
    assert cmd[-2:] == ["--position", "a.00"]
    assert kw["start_new_session"] is True
    assert (tmp_path / detach.VIEWER_LOG_NAME).exists()
    # a viewer writes its own viewer.json; launching writes no run record
    assert not (tmp_path / detach.RECORD_NAME).exists()


def test_run_detached_gui_opens_the_viewer_once(monkeypatch, tmp_path, capsys):
    pytest.importorskip("napari")
    launched, viewers = [], []

    class Started:
        def text(self):
            return "started"

    monkeypatch.setattr(
        detach, "launch", lambda d, c, dry=False: launched.append(d) or Started()
    )
    monkeypatch.setattr(
        detach, "launch_viewer", lambda d, extra=(): viewers.append(d) or 99
    )
    args = ["run", str(tmp_path), "--detached", "--gui", "--dry", "--no-check"]
    assert cli.main(args) == 0
    assert len(launched) == 1
    assert len(viewers) == 1
    assert "opened the viewer" in capsys.readouterr().out

    # a viewer is open on the directory: none is added
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        (tmp_path / instance.RECORD_NAME).write_text(json.dumps({"pid": proc.pid}))
        assert cli.main(args) == 0
        assert len(viewers) == 1
        assert "already open" in capsys.readouterr().out
        # pyclm gui --detached says the same
        assert cli.main(["gui", str(tmp_path), "--detached"]) == 0
        assert len(viewers) == 1
        assert cli.main(["gui", str(tmp_path), "--detached", "--new-window"]) == 0
        assert len(viewers) == 2
    finally:
        proc.kill()
        proc.wait()


# ------------------------------------------------------------ viewer.py
HOOKS = """
import numpy as np
from pyclm.gui.custom import layer

@layer("bright", channel="545", kind="labels")
def bright(ctx):
    return ctx.frame > 5

@layer("broken", colormap="magma")
def broken(ctx):
    raise RuntimeError("on purpose")

@layer("not 2d")
def three_d(ctx):
    return np.zeros((2, 2, 2))

def setup(viewer):
    viewer.title = "custom"
"""


def _ctx(frame):
    return custom.FrameContext(frame, "545", 0, 0, "a.00", None, None)


def test_hooks_load_and_are_guarded(tmp_path):
    (tmp_path / custom.HOOKS_NAME).write_text(HOOKS)
    hooks = custom.find(tmp_path)
    assert [h.name for h in hooks.layers] == ["bright", "broken", "not 2d"]
    assert hooks.setup is not None
    bright, broken, three_d = hooks.layers
    assert (bright.channel, bright.kind) == ("545", "labels")
    assert broken.channel is None
    assert broken.kwargs == {"colormap": "magma"}

    out = bright(_ctx(np.arange(9).reshape(3, 3)))
    assert out.dtype == np.uint8
    assert out.sum() == 3

    # a failing function returns nothing and is reported once
    assert broken(_ctx(np.zeros((3, 3)))) is None
    assert broken.failed
    assert "on purpose" in broken.error
    assert three_d(_ctx(np.zeros((3, 3)))) is None
    assert "not 2D" in three_d.error


def test_hooks_missing_or_broken_file(tmp_path):
    assert custom.find(tmp_path).layers == []
    bad = tmp_path / "bad.py"
    bad.write_text("this is not python(")
    hooks = custom.find(tmp_path, bad)
    assert hooks.layers == []
    assert "SyntaxError" in hooks.error
    with pytest.raises(ValueError, match="kind must be"):
        custom.layer("x", kind="points")


# ------------------------------------------------------------ viewer.toml
def test_annotations_parse_and_watch(tmp_path):
    from pyclm.gui import plate_map as annotations

    watched = annotations.Watched(tmp_path)
    assert watched.poll()  # first look: no file, empty
    assert watched.current.names == {}
    assert not watched.poll()

    (tmp_path / annotations.ANNOTATIONS_NAME).write_text(
        '[positions]\n"3" = "D2 wave 60"\n"wave.00" = 7\n'
        '[[wells]]\nname = "D2"\nx_um = 10\ny_um = -5\ndiameter_um = 6000\n'
        'shape = "square"\nnote = "MEKi"\n'
        '[[wells]]\nname = "E2"\nx_um = 10\n'
        '[[wells]]\nname = "F2"\nx_um = 1\ny_um = 1\ndiameter_um = 1\nshape = "hex"\n'
        "[plate]\nrows = 8\n"
        "[view]\nflip_x = true\nposition_labels = true\nzoom = 2\n"
    )
    assert watched.poll()
    ann = watched.current
    assert ann.names == {"3": "D2 wave 60", "wave.00": "7"}
    assert ann.display("3") == "3  D2 wave 60"
    assert ann.display("4") == "4"
    assert [(w.name, w.shape, w.note) for w in ann.wells] == [("D2", "square", "MEKi")]
    problems = " ".join(ann.problems)
    assert "E2" in problems
    assert "F2" in problems
    assert "plate" in problems
    assert "zoom" in problems
    assert (ann.view.flip_x, ann.view.flip_y) == (True, False)
    assert ann.show_position_labels  # asked for, although there are wells
    assert not annotations.Annotations(wells=ann.wells).show_position_labels
    assert annotations.Annotations().show_position_labels

    (tmp_path / annotations.ANNOTATIONS_NAME).write_text("not toml [")
    assert watched.poll()
    assert watched.current.problems
    assert watched.current.wells == []


# ---------------------------------------------------------- auto-contrast
class _FakeLayer:
    def __init__(self):
        self.data = np.zeros((1, 1, 128, 128), np.uint16)
        self.contrast_limits = (0.0, 1.0)
        self.contrast_limits_range = (0.0, 1.0)

    def refresh(self):
        pass

    def reset_contrast_limits(self):
        pass


def test_auto_contrast_does_not_jump_with_each_frame():
    pytest.importorskip("napari")
    from pyclm.gui.gui_controller import ChannelStack

    rng = np.random.default_rng(0)
    stack = ChannelStack("imaging/545", 1, 0, _FakeLayer())

    def frame(level):
        img = rng.normal(level, level * 0.05, (128, 128)).clip(0)
        img[0, 0] = 60000  # one hot pixel
        return img.astype(np.uint16)

    # two positions of different brightness, frames arriving in turn
    stack.put(0, 0, frame(1000))
    stack.put(1, 0, frame(3000))
    stack.reset_contrast()
    first = stack.layer.contrast_limits
    assert first[1] < 10000  # the hot pixel does not set the top
    seen = {first}
    for i in range(1, 6):
        for p, level in ((0, 1000), (1, 3000)):
            stack.put(p, i, frame(level))
            stack.reset_contrast(force=False)
            seen.add(stack.layer.contrast_limits)
    assert seen == {first}  # same data, same limits: no flicker

    # the data really change (brighter by half): the limits follow
    for p, level in ((0, 1500), (1, 4500)):
        stack.put(p, 6, frame(level))
    stack.reset_contrast(force=False)
    assert stack.layer.contrast_limits[1] > first[1] * 1.3
