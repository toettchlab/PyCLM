"""
Unit tests for MicroscopeProcess against the simulated core: frame delivery
to the router, configurable settle time, the per-message error guard, and
the SLM handshake.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import perf_counter
from uuid import uuid4

import numpy as np
import pytest
from helpers import FakeImageSource, make_experiment

from pyclm.core.datatypes import AcquisitionData, EventSLMPattern
from pyclm.core.events import (
    AcquisitionEvent,
    UpdatePatternEvent,
    UpdateStagePositionEvent,
)
from pyclm.core.experiments import ConfigGroup, DeviceProperty, MicroscopePosition
from pyclm.core.messages import (
    AcquisitionEventMessage,
    CloseMessage,
    UpdatePositionEventMessage,
    UpdateZPositionMessage,
)
from pyclm.core.microscope import MicroscopeProcess
from pyclm.core.position_mover import PositionMover
from pyclm.core.queues import AllQueues
from pyclm.core.virtual_microscope.simulated_core import SimulatedMicroscopeCore

EXP = make_experiment("exp.00")


class Sink:
    """Stands in for the Router: records what the microscope publishes."""

    def __init__(self):
        self.items = []
        self.ended = []

    def publish(self, data):
        self.items.append(data)
        return 1

    def end_stream(self, name):
        self.ended.append(name)


def make_microscope(**kwargs):
    aq = AllQueues()
    core = SimulatedMicroscopeCore(FakeImageSource((16, 16)))
    microscope = MicroscopeProcess(
        core, aq, stop_event=Event(), settle_time_s=0.0, **kwargs
    )
    microscope.declare_slm()
    microscope.attach(Sink())
    return aq, microscope, core


def make_event(t_index=0, devices=None):
    return AcquisitionEvent(
        EXP.experiment_name,
        MicroscopePosition(0.0, 0.0, 0.0, label="exp.00"),
        EXP.channels["545"].channel_id,
        index={"t": t_index, "p": "exp.00", "c": "545"},
        exposure_time_ms=5,
        devices=devices,
    )


def test_acquisition_event_delivers_frame():
    _aq, microscope, _ = make_microscope()
    event = make_event()

    microscope.handle_acquisition_event(event)

    [data] = microscope.router.items
    assert isinstance(data, AcquisitionData)
    assert data.data.shape == (16, 16)
    assert data.event is event
    assert event.completed_time is not None


@pytest.mark.parametrize(("settle", "minimum"), [(0.0, 0.0), (0.2, 0.2)])
def test_settle_time_is_configurable(settle, minimum):
    _aq, microscope, _ = make_microscope()
    microscope.settle_time_s = settle

    start = perf_counter()
    microscope.handle_acquisition_event(make_event())
    elapsed = perf_counter() - start

    assert elapsed >= minimum
    assert elapsed < minimum + 0.15


def test_handler_error_is_counted_and_process_continues():
    aq, microscope, _ = make_microscope()
    bad = make_event(devices=[DeviceProperty("Cam", "Gain", "1", "no_such_type")])
    good = make_event(t_index=1)

    aq.manager_to_microscope.put(AcquisitionEventMessage(bad))
    aq.manager_to_microscope.put(AcquisitionEventMessage(good))
    aq.manager_to_microscope.put(CloseMessage())

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(microscope.process)
        assert future.result(timeout=5) == 0

    assert microscope.error_count == 1
    assert microscope.consecutive_errors == 0

    delivered = microscope.router.items
    assert [type(d) for d in delivered] == [AcquisitionData]
    assert delivered[0].event is good
    assert microscope.router.ended == ["microscope"]


def test_consecutive_errors_abort_the_run():
    aq, microscope, _ = make_microscope(max_consecutive_errors=2)
    for _ in range(2):
        aq.manager_to_microscope.put(
            AcquisitionEventMessage(
                make_event(devices=[DeviceProperty("Cam", "Gain", "1", "bad")])
            )
        )

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(microscope.process)
        exc = future.exception(timeout=5)

    assert isinstance(exc, KeyError)
    assert microscope.error_count == 2


def test_slm_handshake_skips_stale_replies():
    aq, microscope, core = make_microscope()
    update = UpdatePatternEvent("exp.00")
    stale = EventSLMPattern(uuid4(), np.zeros((8, 8), np.uint8), "stale")
    good = EventSLMPattern(update.id, np.ones((8, 8), np.uint8), "good")
    aq.slm_to_microscope.put(stale)
    aq.slm_to_microscope.put(good)

    microscope.handle_update_pattern_event(update, slm_await_s=1.0)

    assert microscope.current_pattern_id == "good"
    assert core._slm_image is not None
    assert core._slm_image.min() == 1
    assert aq.slm_to_microscope.empty()


def test_slm_reply_that_arrives_early_is_kept_for_its_event():
    """The SLM buffer may answer out of order: a reply for a later event is
    kept until that event is handled, not thrown away."""
    aq, microscope, _core = make_microscope()
    first, second = UpdatePatternEvent("exp.00"), UpdatePatternEvent("exp.00")
    aq.slm_to_microscope.put(EventSLMPattern(second.id, np.ones((8, 8), np.uint8), "b"))
    aq.slm_to_microscope.put(EventSLMPattern(first.id, np.ones((8, 8), np.uint8), "a"))

    microscope.handle_update_pattern_event(first, slm_await_s=1.0)
    assert microscope.current_pattern_id == "a"
    microscope.handle_update_pattern_event(second, slm_await_s=0.05)
    assert microscope.current_pattern_id == "b"


def test_slm_handshake_timeout_keeps_own_pattern(caplog):
    aq, microscope, _ = make_microscope()
    first = UpdatePatternEvent("exp.00")
    aq.slm_to_microscope.put(
        EventSLMPattern(first.id, np.ones((8, 8), np.uint8), "own")
    )
    microscope.handle_update_pattern_event(first, slm_await_s=1.0)
    update = UpdatePatternEvent("exp.00")

    with caplog.at_level(logging.WARNING):
        start = perf_counter()
        microscope.handle_update_pattern_event(update, slm_await_s=0.05)
        elapsed = perf_counter() - start

    assert microscope.current_pattern_id == "own"
    assert 0.04 <= elapsed < 1.0
    assert "keeping its current pattern" in caplog.text


def test_late_pattern_never_shows_another_experiments_light(caplog):
    """A late pattern for one experiment must not leave the previous
    experiment's pattern on the DMD (Hughes lab report, 2026-12-08)."""
    aq, microscope, core = make_microscope()
    lit = UpdatePatternEvent("bar.00")
    aq.slm_to_microscope.put(EventSLMPattern(lit.id, np.ones((8, 8), np.uint8), "bar"))
    microscope.handle_update_pattern_event(lit, slm_await_s=1.0)
    assert core._slm_image.max() == 1

    late = UpdatePatternEvent("cells.00")
    with caplog.at_level(logging.WARNING):
        microscope.handle_update_pattern_event(late, slm_await_s=0.05)

    assert core._slm_image.max() == 0
    assert microscope.current_pattern_id == 0
    assert microscope.late_blanks == 1
    assert "belongs to bar.00" in caplog.text
    assert "late pattern(s) replaced" in microscope.summary()


def test_late_first_pattern_is_blank():
    _aq, microscope, core = make_microscope()
    microscope.handle_update_pattern_event(
        UpdatePatternEvent("exp.00"), slm_await_s=0.05
    )
    assert core._slm_image is not None
    assert core._slm_image.max() == 0


def test_position_update_reports_z_correction():
    class OffsetMover(PositionMover):
        def move_to(self, position, core):
            core.setXYPosition(position.x, position.y)
            core.setPosition(position.z + 3.0)
            return True, core.getZPosition()

    aq = AllQueues()
    core = SimulatedMicroscopeCore(FakeImageSource((16, 16)))
    microscope = MicroscopeProcess(
        core, aq, position_mover=OffsetMover(), stop_event=Event()
    )
    position = MicroscopePosition(1.0, 2.0, 10.0, label="exp.00")

    microscope.handle_message(
        UpdatePositionEventMessage(UpdateStagePositionEvent(position, "exp.00"))
    )

    msg = aq.microscope_to_manager.get_nowait()
    assert isinstance(msg, UpdateZPositionMessage)
    assert msg.new_z_position == 13.0
    assert msg.experiment_name == "exp.00"


def test_binning_tolerates_a_core_that_reports_no_allowed_values(caplog):
    """A mismatched pymmcore pair answers None; the microscope warns once and carries on."""
    _aq, microscope, core = make_microscope()
    core.getAllowedPropertyValues = lambda device, prop: None
    with caplog.at_level(logging.WARNING):
        microscope.set_binning(2)
        microscope.set_binning(2)
    assert caplog.text.count("reported no allowed binnings") == 1


def test_real_core_refuses_a_mismatched_pymmcore_pair():
    from pyclm.core.real_core import RealMicroscopeCore

    class Inner:
        def loadSystemConfiguration(self, path):
            pass

        def getAvailableConfigGroups(self):
            return None

    core = RealMicroscopeCore.__new__(RealMicroscopeCore)
    core._core = Inner()
    with pytest.raises(RuntimeError, match="do not belong together"):
        core.loadSystemConfiguration("x.cfg")


def test_real_core_implements_every_interface_method():
    """Every method of the interface is defined on the real core itself (a
    module-level helper once split the class in two and the stubs, which
    return None, took over on the microscope)."""
    from pyclm.core.core_interface import MicroscopeCoreInterface
    from pyclm.core.real_core import RealMicroscopeCore

    missing = [
        name
        for name, value in vars(MicroscopeCoreInterface).items()
        if callable(value)
        and not name.startswith("_")
        and name not in vars(RealMicroscopeCore)
    ]
    assert missing == []


def test_pfs_timeout_names_the_status_seen():
    """A focus-lock timeout says which PFS status strings were polled and where z ended."""
    from pyclm.core.position_mover import PFSPositionMover

    core = SimulatedMicroscopeCore(FakeImageSource((16, 16)))
    core.setProperty("PFS", "PFS Status", "0000000000000000")  # never locks
    real_set = core.setProperty

    def set_property(device, prop, value):
        if (device, prop) == ("PFS", "FocusMaintenance"):
            return None  # the simulated core would report a lock; keep it searching
        return real_set(device, prop, value)

    core.setProperty = set_property
    mover = PFSPositionMover()
    mover.PFS_TIMEOUT_S = 0.05
    position = MicroscopePosition(1.0, 2.0, 3.0, extras={"PFSOffset": 7.0})
    with pytest.raises(TimeoutError) as info:
        mover.move_to(position, core)
    text = str(info.value)
    assert "status seen: '0000000000000000' x" in text
    assert "offset 7.0" in text
    assert "z now 3.00" in text


def test_pfs_that_switched_itself_off_is_restarted():
    """A PFS that ignores a repeated "On" locks once focus maintenance goes off and on."""
    from pyclm.core.position_mover import PFSPositionMover

    core = SimulatedMicroscopeCore(FakeImageSource((16, 16)))
    real_set = core.setProperty
    real_set("PFS", "PFS Status", "0000001100001001")  # off at the controller
    calls = []

    def set_property(device, prop, value):
        if (device, prop) != ("PFS", "FocusMaintenance"):
            return real_set(device, prop, value)
        calls.append(value)
        if value == "On" and calls[-2:] == ["Off", "On"]:
            real_set("PFS", "PFS Status", PFSPositionMover.PFS_LOCKED_VALUE)
        return None

    core.setProperty = set_property
    mover = PFSPositionMover()
    mover.PFS_RETRY_S = 0.05
    mover.PFS_TIMEOUT_S = 5.0
    mover.move_to(MicroscopePosition(1.0, 2.0, 3.0), core)
    assert calls == ["On", "Off", "On"]


def test_dmd_is_blanked_at_start_and_end():
    """Session 3: the DMD can still show an old image at the first stimulation."""
    _aq, microscope, core = make_microscope()
    assert core._slm_image is not None
    assert not core._slm_image.any()
    core._slm_image = np.ones_like(core._slm_image)
    microscope.handle_message(CloseMessage())
    assert not core._slm_image.any()


class CountingCore(SimulatedMicroscopeCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.set_configs = []

    def setConfig(self, group, config):
        self.set_configs.append((group, config))
        super().setConfig(group, config)


@pytest.mark.parametrize("reapply", [False, True])
def test_config_groups_already_set_are_not_set_again(reapply):
    """Session 3: re-setting unchanged groups cost ~0.2 s a frame (setConfig +
    waitForSystem). A device property may belong to a preset, so it resets the memory."""
    aq = AllQueues()
    core = CountingCore(FakeImageSource((16, 16)))
    microscope = MicroscopeProcess(
        core, aq, stop_event=Event(), settle_time_s=0.0, reapply_config_groups=reapply
    )
    groups = [ConfigGroup("Channel", "545"), ConfigGroup("LightPath", "Fluor")]
    microscope.handle_config_update(groups)
    microscope.handle_config_update(
        [ConfigGroup("Channel", "638"), ConfigGroup("LightPath", "Fluor")]
    )
    expected = [("Channel", "545"), ("LightPath", "Fluor"), ("Channel", "638")]
    if reapply:
        expected.insert(3, ("LightPath", "Fluor"))
    assert core.set_configs == expected

    microscope.handle_device_update([DeviceProperty("Sola", "Power", "30", "str")])
    core.set_configs.clear()
    microscope.handle_config_update([ConfigGroup("LightPath", "Fluor")])
    assert core.set_configs == [("LightPath", "Fluor")]


class _MoveCountingCore(SimulatedMicroscopeCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.z_moves = []
        self.offsets = []
        self.maintenance = []

    def setPosition(self, z):
        self.z_moves.append(z)
        super().setPosition(z)

    def setAutoFocusOffset(self, offset):
        self.offsets.append(offset)
        super().setAutoFocusOffset(offset)

    def setProperty(self, device, prop, value):
        if (device, prop) == ("PFS", "FocusMaintenance"):
            self.maintenance.append(value)
        super().setProperty(device, prop, value)


def test_pfs_keep_lock_moves_only_xy_when_locked_at_the_offset():
    """Session 11: with the PFS locked at the same offset, a visit is an xy move and a lock wait."""
    from pyclm.core.position_mover import PFSKeepLockMover

    core = _MoveCountingCore(FakeImageSource((16, 16)))
    mover = PFSKeepLockMover()
    first = MicroscopePosition(1.0, 2.0, 3.0, extras={"PFSOffset": 10025.0})
    mover.move_to(first, core)  # PFS off at the start: full move
    assert core.z_moves
    assert core.offsets == [10025.0]
    assert core.maintenance == ["On"]
    core.z_moves.clear(), core.offsets.clear(), core.maintenance.clear()
    mover.move_to(
        MicroscopePosition(5.0, 6.0, 3.0, extras={"PFSOffset": 10025.0}), core
    )
    assert core.getXYPosition() == (5.0, 6.0)
    assert core.z_moves == []
    assert core.offsets == []
    assert core.maintenance == []


def test_pfs_keep_lock_full_move_at_another_offset_or_lost_lock():
    from pyclm.core.position_mover import PFSKeepLockMover

    core = _MoveCountingCore(FakeImageSource((16, 16)))
    mover = PFSKeepLockMover()
    mover.KEEP_LOCK_S = 0.05
    mover.move_to(
        MicroscopePosition(1.0, 2.0, 3.0, extras={"PFSOffset": 10025.0}), core
    )
    core.z_moves.clear(), core.offsets.clear()
    mover.move_to(MicroscopePosition(1.0, 2.0, 3.0, extras={"PFSOffset": 9725.0}), core)
    assert core.offsets == [9725.0]
    assert core.z_moves

    core.z_moves.clear()
    real_xy = core.setXYPosition

    def xy_drops_lock(x, y):  # the lock does not come back after the xy move
        real_xy(x, y)
        SimulatedMicroscopeCore.setProperty(
            core, "PFS", "PFS Status", "0000000000000000"
        )

    core.setXYPosition = xy_drops_lock
    mover.move_to(MicroscopePosition(7.0, 8.0, 3.0, extras={"PFSOffset": 9725.0}), core)
    assert core.z_moves  # fell back to the full visit
