"""
``[acquisition] stimulation_timing = "hold"``: the stimulation light stays on
between frames and goes off only for imaging (docs/held-illumination-design.md).
"""

from threading import Event
from time import time

import pytest
from helpers import FakeImageSource
from test_acquisition_speedups import EXP, POSITION, Sink
from test_acquisition_speedups import event as _event
from test_acquisition_speedups import stim as _stim
from test_dry_run import yml_experiment_dir

from pyclm.core.datatypes import StimulationData
from pyclm.core.events import UpdateStagePositionEvent
from pyclm.core.experiments import ConfigGroup, MicroscopePosition
from pyclm.core.microscope import MicroscopeProcess
from pyclm.core.queues import AllQueues
from pyclm.core.virtual_microscope.simulated_core import SimulatedMicroscopeCore
from pyclm.schema import PyclmConfig


class LoggingCore(SimulatedMicroscopeCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = []

    def setShutterOpen(self, state, label=None):
        self.calls.append(("shutter", label, bool(state)))
        super().setShutterOpen(state, label)

    def setConfig(self, group, config):
        self.calls.append(("config", group, config))
        super().setConfig(group, config)

    def snapImage(self):
        self.calls.append(("snap",))
        super().snapImage()


HELD = ("XCite_650", "XCite_750")


def stim(**kwargs):
    """A stimulation whose presets put the dichroic at the DMD position."""
    ev = _stim(**kwargs)
    ev.config_groups = [ConfigGroup("Turret", "DMD")]
    return ev


def event(**kwargs):
    """An imaging frame whose presets move the dichroic to imaging."""
    ev = _event(**kwargs)
    ev.config_groups = [ConfigGroup("Turret", "Imaging")]
    return ev


def make(**kwargs):
    core = LoggingCore(FakeImageSource((16, 16)))
    kwargs.setdefault("hold_shutters", HELD)
    microscope = MicroscopeProcess(
        core,
        AllQueues(),
        stop_event=Event(),
        settle_time_s=0.0,
        stimulation_timing="hold",
        **kwargs,
    )
    microscope.declare_slm()
    microscope.attach(Sink())
    return microscope, core


def held(core):
    return {label for label in HELD if core.shutters.get(label)}


def test_a_stimulation_opens_the_light_and_leaves_it_open():
    microscope, core = make()
    microscope.handle_acquisition_event(stim(save=False))
    assert held(core) == set(HELD)
    assert ("snap",) not in core.calls  # no camera exposure
    out = microscope.router.items[-1]
    assert isinstance(out, StimulationData)
    assert out.data is None
    # a second stimulation (new pattern) does not blink the light
    core.calls.clear()
    microscope.handle_acquisition_event(stim(t=1, save=False))
    assert not [c for c in core.calls if c[0] == "shutter"]
    assert held(core) == set(HELD)


def test_imaging_interrupts_the_light_and_the_next_idle_moment_restores_it():
    microscope, core = make()
    microscope.handle_acquisition_event(stim(save=False))
    core.calls.clear()
    microscope.handle_acquisition_event(event(channel="545"))
    # closed before the imaging presets, then the frame
    shutters = [c for c in core.calls if c[0] == "shutter"]
    assert shutters == [("shutter", lbl, False) for lbl in HELD]
    assert core.calls.index(shutters[-1]) < core.calls.index(("snap",))
    assert held(core) == set()
    # a second imaging frame of the same visit: still dark, not relit between
    microscope.handle_acquisition_event(event(channel="545"))
    assert held(core) == set()
    # the visit is over (nothing queued): stimulation presets back, light on
    core.calls.clear()
    microscope._relight()
    assert ("config", "Turret", "DMD") in core.calls
    assert held(core) == set(HELD)
    assert microscope.hold_relights == 1
    assert microscope.hold_dark_s > 0


def test_light_stays_on_while_waiting_for_a_later_frame():
    microscope, core = make()
    microscope.handle_acquisition_event(stim(save=False))
    microscope.handle_acquisition_event(event(channel="545"))
    assert held(core) == set()
    later = event(channel="545", t=1)
    later.scheduled_time = time() + 0.8
    seen = []
    real_sleep_until = microscope._wait_until

    def spy(aq_event):
        seen.append(held(core))
        real_sleep_until(aq_event)

    microscope._wait_until = spy
    microscope.handle_acquisition_event(later)
    assert seen[0] == set(HELD)  # relit for the wait
    assert held(core) == set()  # and dark for the frame


def test_shutters_can_stay_open_through_imaging():
    """Harrison's variant: the dichroic move keeps the light off the sample."""
    microscope, core = make(hold_close_for_imaging=False)
    microscope.handle_acquisition_event(stim(save=False))
    core.calls.clear()
    microscope.handle_acquisition_event(event(channel="545"))
    assert not [c for c in core.calls if c[0] == "shutter"]
    assert ("config", "Turret", "Imaging") in core.calls
    assert held(core) == set(HELD)
    microscope._relight()  # presets back after the visit
    assert ("config", "Turret", "DMD") in core.calls


def test_default_held_shutter_is_the_current_shutter():
    microscope, core = make(hold_shutters=())
    microscope.handle_acquisition_event(stim(save=False))
    assert core.shutter_open


def test_saved_stimulation_frames_are_dropped_with_a_warning(caplog):
    microscope, _core = make()
    ev = stim(save=True)
    microscope.handle_acquisition_event(ev)
    assert ev.save_output is False
    assert "set save = false" in caplog.text


def test_a_stage_move_turns_the_light_off_until_the_next_stimulation():
    microscope, core = make()
    microscope.handle_update_position_event(
        UpdateStagePositionEvent(POSITION, EXP.experiment_name)
    )
    microscope.handle_acquisition_event(stim(save=False))
    # same position again: the light stays on
    microscope.handle_update_position_event(
        UpdateStagePositionEvent(POSITION, EXP.experiment_name)
    )
    assert held(core) == set(HELD)
    other = MicroscopePosition(500.0, 0.0, 0.0, label="exp.01")
    microscope.handle_update_position_event(
        UpdateStagePositionEvent(other, EXP.experiment_name)
    )
    assert held(core) == set()
    microscope._relight()  # nothing to relight until a stimulation
    assert held(core) == set()


def test_the_run_ending_closes_every_held_shutter():
    microscope, core = make()
    microscope.handle_acquisition_event(stim(save=False))
    microscope.stop_event.set()
    microscope.process()
    assert held(core) == set()
    assert "lit" in microscope.summary()


def test_config_accepts_hold():
    cfg = PyclmConfig.model_validate(
        {
            "config_path": "x.cfg",
            "affine_transform": [[1, 0, 0], [0, 1, 0]],
            "slm_shape_h": 10,
            "slm_shape_w": 10,
            "acquisition": {
                "stimulation_timing": "hold",
                "hold_shutters": list(HELD),
                "hold_close_for_imaging": False,
            },
        }
    )
    assert cfg.acquisition.hold_shutters == list(HELD)
    with pytest.raises(ValueError, match="stimulation_timing"):
        PyclmConfig.model_validate(
            {
                "config_path": "x.cfg",
                "affine_transform": [[1, 0, 0], [0, 1, 0]],
                "slm_shape_h": 10,
                "slm_shape_w": 10,
                "acquisition": {"stimulation_timing": "always"},
            }
        )


def test_dry_run_with_held_light(yml_experiment_dir, caplog):
    """A whole dry run: stimulations hold the light, frames are still saved."""
    import json
    import logging

    import pyclm.io as pio
    from pyclm import run_pyclm

    d = yml_experiment_dir
    config = d / "pyclm_config.toml"
    config.write_text(
        config.read_text().replace('format = "hdf5"', 'format = "ome-zarr"')
        + '\n[acquisition]\nstimulation_timing = "hold"\n'
    )
    for name in ("bar10", "bar025"):
        toml = d / f"{name}.toml"
        text = toml.read_text()
        i = text.index("[stimulation]")
        toml.write_text(text[:i] + text[i:].replace("save = true", "save = false", 1))

    with caplog.at_level(logging.INFO, logger="pyclm.core.microscope"):
        run_pyclm(d, dry=True)
    summary = [r.message for r in caplog.records if "lit)" in r.message]
    assert summary, "the run summary reports the lit fraction"
    assert json.loads((d / "status.json").read_text())["done"] is True
    for store in sorted(d.glob("*.zarr")):
        with pio.open(store) as exp:
            rows = exp.frames.to_pylist()
            assert any(r["kind"] == "stim_event" for r in rows)
            assert any(r["kind"] == "frame" and r["channel"] == "545" for r in rows)


def test_check_refuses_imaging_under_the_stimulation_preset(tmp_path):
    """The plan tells channels apart by preset: such frames merge into the stimulation."""
    from pyclm import cli
    from pyclm.check import check_directory

    target = tmp_path / "demo"
    assert cli.main(["new", str(target), "--demo"]) == 0
    toml = target / "bar.toml"
    toml.write_text(toml.read_text().replace('presets = ["545"]', 'presets = ["DMD"]'))
    report = check_directory(target)
    assert any("merge into the stimulation" in str(e) for e in report.errors)
