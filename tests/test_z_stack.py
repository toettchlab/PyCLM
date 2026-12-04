"""
Z-stacks: an imaging channel with ``z_stack`` is taken as one frame per
focus offset from the position's home z; the stimulation stays one frame at
the home z. Segmentation gets the stack (or its maximum projection), pattern
methods see the projection, and both writers store the stack.
"""

import shutil
from pathlib import Path
from threading import Event
from typing import ClassVar

import numpy as np
import pytest
from helpers import FakeImageSource

from pyclm import PFSPositionMover, run_pyclm
from pyclm.core.events import AcquisitionEvent
from pyclm.core.experiments import MicroscopePosition
from pyclm.core.microscope import MicroscopeProcess
from pyclm.core.patterns.pattern import PatternMethod
from pyclm.core.queues import AllQueues
from pyclm.core.segmentation import SegmentationMethod
from pyclm.core.virtual_microscope.simulated_core import SimulatedMicroscopeCore
from pyclm.core.virtual_microscope.simulated_source import TimeSeriesImageSource
from pyclm.io.readers import open as open_experiment
from pyclm.schema import ConfigError, ExperimentConfig, validate_model

RESOURCES = Path(__file__).parent / "dry_run_resources"
TOMLS = RESOURCES / "tomls"
TIFS = RESOURCES / "tifs"

BASE = {
    "imaging": {"exposure": 10, "z_stack": {"from_um": -2, "to_um": 2, "step_um": 1}},
    "channels": {"group": "Channel", "presets": ["545", "638"]},
    "stimulation": {"exposure": 10},
    "pattern": {"method": "full_on"},
}


# ------------------------------------------------------------------ schema
def test_offsets_from_the_range_and_per_channel_override():
    data = {**BASE, "channels": {**BASE["channels"], "638": {"z_stack": False}}}
    cfg = validate_model(ExperimentConfig, data)
    assert cfg.channel_z_offsets("545") == [-2.0, -1.0, 0.0, 1.0, 2.0]
    assert cfg.channel_z_offsets("638") is None
    exp = cfg.to_experiment("e.00")
    assert exp.channels["545"].z_offsets_um == [-2.0, -1.0, 0.0, 1.0, 2.0]
    assert exp.channels["638"].z_offsets_um is None
    # the stimulation is never stacked
    assert exp.stimulation.z_offsets_um is None


def test_bad_ranges_are_refused():
    for bad in (
        {"from_um": 2, "to_um": -2, "step_um": 1},
        {"from_um": 0, "to_um": 2, "step_um": 0},
        {"from_um": 0, "to_um": 2},
    ):
        with pytest.raises(ConfigError):
            validate_model(ExperimentConfig, {**BASE, "imaging": {"z_stack": bad}})
    with pytest.raises(ConfigError):
        validate_model(
            ExperimentConfig,
            {
                **BASE,
                "stimulation": {"exposure": 10, "z_stack": BASE["imaging"]["z_stack"]},
            },
        )


def test_multichannel_segmentation_needs_the_same_slices():
    data = {
        **BASE,
        "channels": {**BASE["channels"], "638": {"z_stack": False}},
        "segmentation": {"method": "cellpose", "channels": ["545", "638"]},
    }
    with pytest.raises(ConfigError, match="z_stack"):
        validate_model(ExperimentConfig, data)


# -------------------------------------------------------------- microscope
class Sink:
    def __init__(self):
        self.items = []

    def publish(self, data):
        self.items.append(data)
        return 1

    def end_stream(self, name):
        pass


class ZCore(SimulatedMicroscopeCore):
    """Records the focus position of every snap."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.snap_z = []

    def snapImage(self):
        self.snap_z.append(self.getZPosition())
        return super().snapImage()


def test_stack_is_taken_around_the_home_z_and_returns_home():
    core = ZCore(FakeImageSource((16, 16)))
    microscope = MicroscopeProcess(
        core, AllQueues(), stop_event=Event(), settle_time_s=0
    )
    microscope.declare_slm()
    sink = Sink()
    microscope.attach(sink)
    core.setPosition(100.0)
    position = MicroscopePosition(0, 0, 100.0, label="e.00")
    event = AcquisitionEvent(
        "e.00",
        position,
        None,
        index={"t": 0, "p": "e.00", "c": "545"},
        z_offsets_um=[-1.0, 0.0, 1.5],
    )
    microscope.handle_acquisition_event(event)
    frame = sink.items[-1].data
    assert frame.shape == (3, 16, 16)
    assert core.snap_z == [99.0, 100.0, 101.5]
    assert core.getZPosition() == 100.0
    assert event.z_home_um == 100.0
    assert event.z_positions_um == [99.0, 100.0, 101.5]

    # a stimulation frame is one frame at the home z
    core.snap_z.clear()
    stim = AcquisitionEvent(
        "e.00", position, None, index={"t": 0, "p": "e.00", "c": "stim"}
    )
    microscope.handle_acquisition_event(stim)
    assert sink.items[-1].data.shape == (16, 16)
    assert core.snap_z == [100.0]


# ------------------------------------------------------------------ dry run
class RecordStack(SegmentationMethod):
    name = "record_stack"
    seen: ClassVar[list] = []

    def segment(self, data):
        RecordStack.seen.append(("2d", np.asarray(data).shape))
        return (np.asarray(data) > 0).astype(np.uint16)

    def segment_stack(self, data):
        RecordStack.seen.append(("stack", np.asarray(data).shape))
        # 3D labels: the pipeline projects them
        return (np.asarray(data) > 0).astype(np.uint16)


class SeeProjection(PatternMethod):
    name = "see_projection"
    seen: ClassVar[list] = []

    def __init__(self, channel="545", **kwargs):
        super().__init__(**kwargs)
        self.channel = channel
        self.add_requirement(channel, raw=True, seg=True)

    def generate(self, context):
        SeeProjection.seen.append(
            (
                context.raw(self.channel).shape,
                context.raw_stack(self.channel).shape,
                context.segmentation(self.channel).shape,
            )
        )
        return np.zeros(self.pattern_shape, np.float32)


def _stack_dir(tmp_path, output_format, z_projection=None):
    for name in ("bar10.toml", "bar025.toml", "pyclm_config.toml", "multipoints.xml"):
        shutil.copy(TOMLS / name, tmp_path / name)
    shutil.copy(RESOURCES / "test_schedule.toml", tmp_path / "schedule.toml")
    cfg = (tmp_path / "pyclm_config.toml").read_text()
    (tmp_path / "pyclm_config.toml").write_text(
        cfg.replace('format = "hdf5"', f'format = "{output_format}"').replace(
            "export_imagej = true", "export_imagej = false"
        )
    )
    toml = (tmp_path / "bar10.toml").read_text()
    toml = toml.replace(
        "binning = 1\n",
        "binning = 1\nz_stack = { from_um = -2, to_um = 2, step_um = 2 }\n",
        1,
    )
    toml = toml.split("# information related to pattern generation")[0]
    seg = '[segmentation]\nmethod = "record_stack"\n'
    if z_projection:
        seg += f'z_projection = "{z_projection}"\n'
    toml += seg + '\n[pattern]\nmethod = "see_projection"\nchannel = "545"\n'
    (tmp_path / "bar10.toml").write_text(toml)
    return tmp_path


def _run(path):
    RecordStack.seen.clear()
    SeeProjection.seen.clear()
    run_pyclm(
        path,
        position_mover=PFSPositionMover(),
        dry_image_source=TimeSeriesImageSource.from_tiff_stack(
            TIFS / "mdck_fast_bar.tif", loop=True
        ),
        dry=True,
        segmentation_methods={"record_stack": RecordStack},
        pattern_methods={"see_projection": SeeProjection},
    )


@pytest.mark.parametrize("output_format", ["ome-zarr", "hdf5"])
def test_dry_run_with_a_z_stack(tmp_path, output_format):
    path = _stack_dir(tmp_path, output_format)
    _run(path)

    assert RecordStack.seen
    assert all(kind == "stack" and shape[0] == 3 for kind, shape in RecordStack.seen)
    h, w = RecordStack.seen[0][1][1:]
    assert SeeProjection.seen
    assert all(s == ((h, w), (3, h, w), (h, w)) for s in SeeProjection.seen)

    suffix = ".zarr" if output_format == "ome-zarr" else ".hdf5"
    exp = open_experiment(next(path.glob(f"bar10*{suffix}")))
    group = next(g for g in exp.groups.values() if "545" in g.channels)
    i = group.acquired()[0]
    assert group.stack(i, "545").shape == (3, h, w)
    assert group.frame(i, "545").shape == (h, w)
    if output_format == "ome-zarr":
        assert group.z_offsets_um == (-2.0, 0.0, 2.0)
        # the stimulation frame (saved in bar10.toml) is not stacked
        stim = next(g for g in exp.groups.values() if g.z_offsets_um is None)
        assert stim.frame(stim.acquired()[0], stim.channels[-1]).ndim == 2


def test_z_projection_max_gives_the_method_one_image(tmp_path):
    _run(_stack_dir(tmp_path, "ome-zarr", z_projection="max"))
    assert RecordStack.seen
    assert all(kind == "2d" and len(shape) == 2 for kind, shape in RecordStack.seen)
