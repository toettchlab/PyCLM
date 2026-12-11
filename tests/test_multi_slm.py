"""More than one SLM (DMD): ``[slm.<label>]`` in pyclm_config.toml, ``slm = "<label>"`` in ``[stimulation]``."""

from threading import Event
from uuid import uuid4

import numpy as np
import pytest
from helpers import FakeImageSource, short_pattern_wait
from pydantic import ValidationError

from pyclm import cli
from pyclm.check import check_directory
from pyclm.core.datatypes import EventSLMPattern
from pyclm.core.events import UpdatePatternEvent
from pyclm.core.manager import SLMBuffer
from pyclm.core.microscope import MicroscopeProcess
from pyclm.core.queues import AllQueues
from pyclm.core.virtual_microscope.simulated_core import SimulatedMicroscopeCore
from pyclm.schema import PyclmConfig, Stimulation

AFFINE = [[0.5, 0.0, 100.0], [0.0, 0.5, 200.0]]
SECOND_AFFINE = [[0.25, 0.0, 10.0], [0.0, 0.25, 20.0]]
SECOND = {"affine_transform": SECOND_AFFINE, "slm_shape_h": 500, "slm_shape_w": 400}
SECOND_TOML = (
    "\n[slm.second]\n"
    f"affine_transform = {SECOND_AFFINE}\n"
    "slm_shape_h = 500\nslm_shape_w = 400\n"
)


def config(**kw):
    base = {
        "config_path": "x.cfg",
        "affine_transform": AFFINE,
        "slm_shape_h": 1140,
        "slm_shape_w": 912,
    }
    return PyclmConfig.model_validate({**base, **kw})


def test_slm_tables_are_optional_and_validated():
    assert config().slm == {}
    assert config().slm_calibrations() == {}
    assert config().parallel_device_initialization is True
    cfg = config(slm={"second": SECOND}, parallel_device_initialization=False)
    shape, affine = cfg.slm_calibrations()["second"]
    assert shape == (500, 400)
    assert np.allclose(affine, SECOND_AFFINE)
    assert cfg.slm_shape == (1140, 912)  # the default SLM is untouched
    with pytest.raises(ValidationError):
        config(slm={"second": {**SECOND, "affine_transform": [[1, 0, 0]]}})
    with pytest.raises(ValidationError):
        config(slm={"second": {"affine_transform": SECOND_AFFINE}})


def test_stimulation_names_an_slm():
    assert Stimulation(exposure=10).slm is None
    assert Stimulation(exposure=10, slm="second").slm == "second"


def test_slm_buffer_uses_the_experiments_own_shape_and_affine():
    slm = SLMBuffer(AllQueues())
    slm.initialize(
        (1140, 912),
        np.array(AFFINE, np.float32),
        ["a", "b"],
        calibrations={"b": ((500, 400), np.array(SECOND_AFFINE, np.float32))},
    )
    pattern = np.ones((60, 80), np.float32)
    default = slm.pattern_to_slm(pattern, 1, "a")
    own = slm.pattern_to_slm(pattern, 1, "b")
    assert default.shape == (1140, 912)
    assert own.shape == (500, 400)
    assert np.array_equal(default, slm.pattern_to_slm(pattern, 1))  # no name: default
    ys, xs = np.nonzero(default)
    assert (xs.min(), ys.min()) == (100, 200)
    ys, xs = np.nonzero(own)
    assert (xs.min(), ys.min()) == (10, 20)
    assert xs.max() == pytest.approx(10 + 20, abs=1)
    # the blank patterns held before the first one arrives have each SLM's shape
    assert slm.slm_patterns["a"][1].shape == (1140, 912)
    assert slm.slm_patterns["b"][1].shape == (500, 400)


def make_microscope(slm_devices, shapes):
    aq = AllQueues()
    core = SimulatedMicroscopeCore(FakeImageSource((16, 16)))
    core._slm_shapes.update(shapes)
    microscope = MicroscopeProcess(core, aq, stop_event=Event(), settle_time_s=0.0)
    microscope.slm_devices = slm_devices
    microscope.declare_slm()
    return aq, microscope, core


def test_microscope_sends_each_experiment_to_its_slm():
    aq, microscope, core = make_microscope({"b.00": "second"}, {"second": (500, 400)})
    # both SLMs are blanked when they are declared
    assert core._slm_images["SimulatedSLM"].shape == (1140, 900)
    assert core._slm_images["second"].shape == (500, 400)

    for name, shape, value in (("a.00", (1140, 900), 1), ("b.00", (500, 400), 2)):
        update = UpdatePatternEvent(name)
        aq.slm_to_microscope.put(
            EventSLMPattern(update.id, np.full(shape, value, np.uint8), str(uuid4()))
        )
        microscope.handle_update_pattern_event(update, slm_await_s=1.0)

    assert microscope._slm_for("a.00") == "SimulatedSLM"
    assert microscope._slm_for("b.00") == "second"
    assert core._slm_images["SimulatedSLM"].max() == 1
    assert core._slm_images["second"].max() == 2
    assert core._slm_images["second"].shape == (500, 400)

    microscope.blank_slm()
    assert core._slm_images["SimulatedSLM"].max() == 0
    assert core._slm_images["second"].max() == 0


def test_an_slm_table_naming_the_default_slm_is_refused():
    """MicroManager makes the SLM loaded last its default: an experiment without
    `slm` would then share the DMD of the one that names it."""
    aq = AllQueues()
    core = SimulatedMicroscopeCore(FakeImageSource((16, 16)))
    microscope = MicroscopeProcess(core, aq, stop_event=Event(), settle_time_s=0.0)
    microscope.slm_devices = {"b.00": "SimulatedSLM"}
    microscope.experiment_names = ["a.00", "b.00"]
    with pytest.raises(RuntimeError, match="default SLM device"):
        microscope.declare_slm()
    # every experiment names it: nothing shares it by accident
    microscope.experiment_names = ["b.00"]
    microscope.declare_slm()


def test_an_unknown_slm_device_is_refused():
    class NoSuchDevice(SimulatedMicroscopeCore):
        def getSLMHeight(self, device):
            if device == "missing":
                raise RuntimeError('No device with label "missing"')
            return super().getSLMHeight(device)

    microscope = MicroscopeProcess(
        NoSuchDevice(FakeImageSource((16, 16))),
        AllQueues(),
        stop_event=Event(),
        settle_time_s=0.0,
    )
    microscope.slm_devices = {"b.00": "missing"}
    with pytest.raises(RuntimeError, match="is not an SLM device"):
        microscope.declare_slm()


def demo(tmp_path, slm_table=SECOND_TOML, label="second"):
    """The ``pyclm new --demo`` directory with its bar experiment on a second SLM."""
    target = tmp_path / "demo"
    assert cli.main(["new", str(target), "--demo"]) == 0
    short_pattern_wait(target)
    lines = (target / "bar.toml").read_text().splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.strip().startswith("[stimulation]"))
    lines.insert(at + 1, f'slm = "{label}"')
    (target / "bar.toml").write_text("\n".join(lines) + "\n")
    with open(target / "pyclm_config.toml", "a") as f:
        f.write(slm_table)
    return target


def test_check_reports_slms_and_refuses_an_unknown_label(tmp_path):
    target = demo(tmp_path)
    report = check_directory(target)
    assert report.ok, report.text()
    text = report.text()
    assert "[slm.second]" in text
    assert "SLM 500 x 400" in text
    assert "used by bar" in text

    target = demo(tmp_path / "missing", slm_table="")
    report = check_directory(target)
    assert not report.ok
    assert any("has no [slm.second] table" in str(e) for e in report.errors)


def test_dry_run_records_each_experiment_with_its_own_slm(tmp_path):
    import pyclm.io as pio
    from pyclm import run_pyclm

    target = demo(tmp_path)
    (target / "schedule.toml").write_text(
        "[timing]\nsteps = 3\ninterval_seconds = 0.5\nsetup_time_seconds = 0.0\n"
        "time_between_positions = 0.05\n"
    )
    run_pyclm(target, dry=True)

    default_shape = PyclmConfig.from_file(target / "pyclm_config.toml").slm_shape
    with pio.open(target / "bar.00.zarr") as exp:
        assert exp.pattern_at(exp.current_t).shape == (500, 400)
        assert np.allclose(exp.affine_transform, SECOND_AFFINE)
        assert (exp.pattern_at(exp.current_t) > 0).any()  # the bar is on the DMD
    with pio.open(target / "cells.00.zarr") as exp:
        assert exp.pattern_at(exp.current_t).shape == tuple(default_shape)
        assert not np.allclose(exp.affine_transform, SECOND_AFFINE)


# ------------------------------------------------ one experiment, several DMDs
TWO = {
    "dmd_a": ((500, 400), np.array(SECOND_AFFINE, np.float32)),
    "dmd_b": ((500, 400), np.array([[0.25, 0.0, 30.0], [0.0, 0.25, 40.0]], np.float32)),
}


def test_stimulation_takes_a_list_of_slms():
    assert Stimulation(exposure=10, slm=["a", "b"]).slm == ["a", "b"]
    assert Stimulation(exposure=10, slm=["a"]).slm == "a"  # one is just a label
    with pytest.raises(ValidationError):
        Stimulation(exposure=10, slm=[])
    with pytest.raises(ValidationError):
        Stimulation(exposure=10, slm=["a", "a"])


def multi_buffer():
    slm = SLMBuffer(AllQueues())
    slm.initialize(
        (1140, 912),
        np.array(AFFINE, np.float32),
        ["both"],
        calibrations={"both": TWO["dmd_a"]},
        multi_slm={"both": [(k, *TWO[k]) for k in ("dmd_a", "dmd_b")]},
    )
    return slm


def test_slm_buffer_sends_each_plane_through_its_own_dmd():
    from pyclm.core.datatypes import CameraPattern

    slm = multi_buffer()
    # blank placeholders: one per DMD
    _, images, _, ids, _ = slm.slm_patterns["both"]
    assert [i.shape for i in images] == [(500, 400), (500, 400)]
    assert ids == ["0:dmd_a", "0:dmd_b"]

    inner = np.zeros((60, 80), np.float32)
    inner[:10, :10] = 1
    outer = np.zeros((60, 80), np.float32)
    outer[40:, 60:] = 0.5
    data = CameraPattern("both", np.stack([inner, outer]), binning=1, t_index=0)
    slm.handle_data(data)
    pid, (a, b), camera, ids, _ = slm.slm_patterns["both"]
    assert ids == [f"{pid}:dmd_a", f"{pid}:dmd_b"]
    assert camera.shape == (2, 60, 80)
    ys, xs = np.nonzero(a)
    assert (xs.min(), ys.min()) == (10, 20)  # dmd_a's offset
    assert a.max() == 255
    ys, xs = np.nonzero(b)
    assert (xs.min(), ys.min()) == (30 + 15, 40 + 10)  # dmd_b's offset, outer plane
    assert b.max() == 128


def test_a_2d_pattern_goes_to_every_dmd(caplog):
    from pyclm.core.datatypes import CameraPattern

    slm = multi_buffer()
    slm.handle_data(
        CameraPattern("both", np.ones((60, 80), np.float32), binning=1, t_index=0)
    )
    _, (a, b), _, _, _ = slm.slm_patterns["both"]
    assert a.any()
    assert b.any()
    assert "returned one 2D pattern" in caplog.text


def test_microscope_puts_each_image_on_its_dmd():
    aq, microscope, core = make_microscope(
        {"both.00": ("dmd_a", "dmd_b")}, {k: v[0] for k, v in TWO.items()}
    )
    update = UpdatePatternEvent("both.00")
    images = [np.full((500, 400), v, np.uint8) for v in (1, 2)]
    aq.slm_to_microscope.put(EventSLMPattern(update.id, images, str(uuid4())))
    microscope.handle_update_pattern_event(update, slm_await_s=1.0)
    assert core._slm_images["dmd_a"].max() == 1
    assert core._slm_images["dmd_b"].max() == 2
    microscope.blank_slm()
    assert core._slm_images["dmd_a"].max() == 0
    assert core._slm_images["dmd_b"].max() == 0


TWO_TOML = "".join(
    f"\n[slm.{k}]\naffine_transform = {v[1].tolist()}\n"
    f"slm_shape_h = {v[0][0]}\nslm_shape_w = {v[0][1]}\n"
    for k, v in TWO.items()
)

DONUT_METHOD = '''
import numpy as np

from pyclm.core.patterns.pattern import PatternMethod


class TwoPlaneDonut(PatternMethod):
    """A disk on the first DMD and a ring around it on the second."""

    name = "two_plane_donut"

    def __init__(self, radius_um=40.0, **kwargs):
        super().__init__(**kwargs)
        self.radius_um = radius_um

    def generate(self, context):
        xx, yy = self.get_um_meshgrid()
        cx, cy = self.center_um()
        r = np.hypot(xx - cx, yy - cy)
        disk = r < self.radius_um
        ring = (r > self.radius_um * 1.5) & (r < self.radius_um * 3)
        return np.stack([disk, ring]).astype(np.float16)
'''


def two_dmd_demo(tmp_path):
    target = demo(tmp_path, slm_table=TWO_TOML, label="second")
    text = (target / "bar.toml").read_text()
    text = text.replace('slm = "second"', 'slm = ["dmd_a", "dmd_b"]')
    i = text.index("[pattern]")
    text = text[:i] + '[pattern]\nmethod = "two_plane_donut"\nradius_um = 40\n'
    (target / "bar.toml").write_text(text)
    (target / "donut_methods.py").write_text(DONUT_METHOD)
    config = target / "pyclm_config.toml"
    config.write_text(
        config.read_text().replace(
            'methods = ["demo_methods.py"]',
            'methods = ["demo_methods.py", "donut_methods.py"]',
        )
    )
    return target


def test_check_accepts_an_experiment_on_two_dmds(tmp_path):
    target = two_dmd_demo(tmp_path)
    report = check_directory(target)
    assert report.ok, report.text()
    assert "drives 2 DMDs at once (dmd_a, dmd_b)" in report.text()


def test_dry_run_with_one_experiment_on_two_dmds(tmp_path):
    import pyclm.io as pio
    from pyclm import run_pyclm

    target = two_dmd_demo(tmp_path)
    (target / "schedule.toml").write_text(
        "[timing]\nsteps = 3\ninterval_seconds = 0.5\nsetup_time_seconds = 0.0\n"
        "time_between_positions = 0.05\n"
    )
    run_pyclm(target, dry=True)
    with pio.open(target / "bar.00.zarr") as exp:
        ids = exp.pattern_ids
        assert any(i.endswith(":dmd_a") for i in ids)
        assert any(i.endswith(":dmd_b") for i in ids)
        attrs = exp._root.attrs["pyclm"]
        assert [s["label"] for s in attrs["slms"]] == ["dmd_a", "dmd_b"]
        first = exp.pattern_at(exp.current_t)  # the first DMD's image
        assert first.shape == (500, 400)
        assert (first > 0).any()
        camera = exp.camera_pattern_at(exp.current_t)
        assert camera.shape[0] == 2  # one camera-space plane per DMD
        assert camera[0].any()
        assert camera[1].any()
        assert not (camera[0] & camera[1]).any()  # disk and ring do not overlap

        # the viewer and movie overlay shows both planes as one frame, each
        # DMD its own gray level (first 85, second 170, both 255)
        from pyclm.io.export import pattern_overlay

        group = next(iter(exp.groups.values()))
        shape = camera.shape[1:]
        overlay = pattern_overlay(exp, group, shape, exp.current_t)
        assert overlay.shape == shape
        assert (overlay > 0).sum() == (camera.max(axis=0) > 0).sum()
        assert set(np.unique(overlay[camera[0] > 0])) == {85}
        assert set(np.unique(overlay[camera[1] > 0])) == {170}

        # the viewer's per-DMD layers: one plane and one label per DMD
        from pyclm.io.export import pattern_planes, slm_labels

        assert slm_labels(exp) == ["dmd_a", "dmd_b"]
        planes = pattern_planes(exp, group, shape, exp.current_t)
        assert len(planes) == 2
        assert ((planes[0] > 0) == (camera[0] > 0)).all()
        assert ((planes[1] > 0) == (camera[1] > 0)).all()


def test_hdf5_output_refuses_two_dmds(tmp_path):
    from pyclm import run_pyclm

    target = two_dmd_demo(tmp_path)
    config = target / "pyclm_config.toml"
    config.write_text(
        config.read_text().replace('format = "ome-zarr"', 'format = "hdf5"')
    )
    report = check_directory(target)
    assert any("ome-zarr" in str(e) for e in report.errors)
    with pytest.raises(Exception, match="ome-zarr"):
        run_pyclm(target, dry=True, force=True)
