import logging
from queue import Empty
from threading import Event
from time import perf_counter, sleep, time
from typing import ClassVar

import numpy as np

from .base_process import BaseProcess
from .core_interface import MicroscopeCoreInterface
from .datatypes import (
    AcquisitionData,
    EventSLMPattern,
    SkippedAcquisition,
    StimulationData,
)
from .events import AcquisitionEvent, UpdatePatternEvent, UpdateStagePositionEvent
from .experiments import ConfigGroup, DeviceProperty
from .grid import stitch
from .messages import (
    EventDoneMessage,
    Message,
    UpdatePatternEventMessage,
    UpdateZPositionMessage,
)
from .position_mover import BasicPositionMover, PositionMover
from .queues import AllQueues

logger = logging.getLogger(__name__)

SETTLE_MODES = ("every_frame", "after_move")
CAPTURE_MODES = ("snap", "sequence")
STIMULATION_TIMINGS = ("camera", "shutter", "hold")


def _owner_key(device):
    """A hashable key for the SLM device(s) an experiment's pattern goes to."""
    return tuple(device) if isinstance(device, list) else device


def pattern_is_blank(pattern) -> bool:
    """True when nothing in the DMD image (or any tile of a list of them) is lit."""
    if pattern is None:
        return True
    if isinstance(pattern, list | tuple):
        return all(pattern_is_blank(p) for p in pattern)
    return not np.any(np.asarray(pattern))


class MicroscopeProcess(BaseProcess):
    """
    Executes acquisition, stage and SLM events against a MicroscopeCoreInterface.

    Every frame it takes is published to the Router (it is the producer of
    ``raw``); nothing about who consumes a frame is decided here.

    An error while handling one message is logged and counted, and the process
    moves on to the next message, so a single failed event does not end the
    experiment. After ``max_consecutive_errors`` failures in a row the error is
    re-raised, which makes the Controller abort the run.
    """

    produces: ClassVar[dict[str, tuple[str, ...]]] = {"raw": (), "skipped": ()}
    always_active: ClassVar[bool] = True

    def __init__(
        self,
        core: MicroscopeCoreInterface,
        aq: AllQueues,
        position_mover: PositionMover | None = None,
        stop_event: Event | None = None,
        settle_time_s: float = 1.0,
        reapply_config_groups: bool = False,
        slm_await_s: float = 5.0,
        settle: str = "every_frame",
        camera_capture: str = "snap",
        stimulation_timing: str = "camera",
        reapply_camera_settings: bool = False,
        hold_shutters: list[str] | tuple[str, ...] = (),
        hold_close_for_imaging: bool = True,
        max_consecutive_errors: int = 10,
    ):
        super().__init__(stop_event, name="microscope")
        self.core = core
        self.position_mover = (
            position_mover if position_mover is not None else BasicPositionMover()
        )

        self.inbox = aq.manager_to_microscope  # receives messages/events from manager
        self.manager = aq.microscope_to_manager  # send messages to manager
        self.slm_queue = aq.slm_to_microscope  # receives SLM updates
        # asks the SLM buffer for an experiment's pattern (see SLMBuffer)
        self.slm_requests = aq.microscope_to_slm_buffer
        # experiments whose method renders again at each stimulation (set by
        # the Controller): their requests go through the pattern process
        self.pattern_requests = aq.microscope_to_pattern
        self.render_at_stimulation: set[str] = set()

        # set by Router.resolve(); frames are published through it
        self.router = None
        self._stream_ended = False

        # seconds to wait after waitForSystem() before snapping
        self.settle_time_s = settle_time_s
        # the preset each config group was last set to; a group already there
        # is not set again (reapply_config_groups turns this off)
        self.reapply_config_groups = reapply_config_groups
        self._config_state: dict[str, str] = {}
        self.config_sets_skipped = 0
        # [acquisition] in pyclm_config.toml (docs/acquisition-speedups-design.md)
        if settle not in SETTLE_MODES:
            raise ValueError(f"settle must be one of {SETTLE_MODES}, not {settle!r}")
        if camera_capture not in CAPTURE_MODES:
            raise ValueError(
                f"camera_capture must be one of {CAPTURE_MODES}, not {camera_capture!r}"
            )
        if stimulation_timing not in STIMULATION_TIMINGS:
            raise ValueError(
                f"stimulation_timing must be one of {STIMULATION_TIMINGS}, "
                f"not {stimulation_timing!r}"
            )
        # "after_move": sleep settle_time_s only when the stage moved since the
        # last frame (waitForSystem runs before every frame either way)
        self.settle = settle
        self._moved = True
        # "sequence": a one-frame sequence acquisition instead of snapImage
        self.camera_capture = camera_capture
        self.sequence_timeout_s = 5.0
        # "shutter": a stimulation whose frame nobody keeps or reads is the
        # shutter held open for the exposure, without the camera
        self.stimulation_timing = stimulation_timing
        self._raw_demanded: set | None = None
        self.shutter_exposures = 0
        self._warned_no_shutter = False
        # "hold": the stimulation light stays on between frames and goes off
        # only for imaging (docs/held-illumination-design.md)
        self.hold_shutters = tuple(hold_shutters or ())
        self.hold_close_for_imaging = bool(hold_close_for_imaging)
        # the config groups / device properties of the last stimulation: the
        # "lit" state restored after an imaging visit
        self._lit_config: list | None = None
        self._lit_devices: list | None = None
        self._held_open: list[str] = []  # shutters this process holds open
        self._dark = False  # the light was interrupted for imaging
        self._dark_since: float | None = None
        self._last_target_xy: tuple[float, float] | None = None
        self.hold_relights = 0
        self.hold_dark_s = 0.0
        self.hold_started: float | None = None
        self.relight_min_wait_s = 0.5
        self._warned_hold_save = False
        # exposure and binning are set only when the camera has other values
        self.reapply_camera_settings = reapply_camera_settings
        self.camera_sets_skipped = 0
        # seconds to wait for the SLM buffer to answer an update_pattern_event
        self.slm_await_s = slm_await_s
        self.max_consecutive_errors = max_consecutive_errors
        self.consecutive_errors = 0

        # how long inbox.get() blocks before the stop event is re-checked
        self.poll_interval = 0.05

        self.slm_initialized = False
        self.slm_device = None
        # {experiment: MicroManager SLM label} for the experiments that name
        # their own SLM; set by the Controller before declare_slm()
        self.slm_devices: dict[str, str] = {}
        self._slm_sizes: dict[str, tuple[int, int]] = {}
        # every experiment of the run (set with slm_devices); None: not known
        self.experiment_names: list[str] | None = None
        self.slm_h = None
        self.slm_w = None

        self.start = 0

        self.current_pattern = None
        self.current_pattern_id = None
        # {SLM device: experiment whose pattern it shows}: a late pattern
        # never leaves another experiment's light on the DMD
        self._pattern_owner: dict = {}
        self.late_blanks = 0
        self.current_camera_pattern = None
        self.current_dmd_ids = None
        self.current_pattern_t = None
        # (t, experiment) whose stimulation-only visit a blank pattern canceled
        self._blank_skips: set[tuple[int, str]] = set()
        # SLM replies that arrived before the event they answer was handled
        self._slm_replies: dict = {}
        self.max_early_replies = 256
        self.skipped_moves = 0
        self.skipped_acquisitions = 0

        # a ConsoleWatch for an adapter that reports a dead SLM link only on
        # the console (pyclm_config.toml slm_fault_reload); set by run_pyclm
        self.console_watch = None
        self._console_hits_seen = 0
        self._last_slm_image: dict = {}
        self.slm_faults = 0
        self.slm_reloads_failed = 0
        self.slm_reload_attempts = 6
        self.slm_reload_retry_s = 10.0

        self.warned_binning = False

    # ------------------------------------------------------------ routing
    def subscriptions(self, plan) -> list:
        return []

    def attach(self, router, data_inbox=None):
        """Called by the Router; the microscope consumes nothing, so the inbox is unused."""
        self.router = router

    def _emit(self, data):
        if self.router is None:
            raise RuntimeError("microscope process is not attached to a router")
        self.router.publish(data)

    def end_stream(self):
        """Tell the router no more frames are coming (idempotent)."""
        if self._stream_ended or self.router is None:
            return
        self._stream_ended = True
        self.router.end_stream(self.name)

    def declare_slm(self):
        core = self.core
        dev = core.getSLMDevice()

        if dev == "":
            logger.warning("SLM Device not initialized, using dummy slm")

            self.slm_device = "dummy"
            self.slm_h = 1140
            self.slm_w = 900

        else:
            self.slm_device = dev
            self.slm_h = core.getSLMHeight(dev)
            self.slm_w = core.getSLMWidth(dev)

        # experiments that name their own SLM ([stimulation] slm = "<label>"):
        # the device must exist; its size is what blanking needs
        self._slm_sizes = {}
        pairs = [
            (name, label)
            for name, labels in self.slm_devices.items()
            for label in ([labels] if isinstance(labels, str) else labels)
        ]
        for name, label in pairs:
            if label in self._slm_sizes or self.slm_device == "dummy":
                continue
            if label == self.slm_device and len(set(self.slm_devices)) < len(
                self.experiment_names or self.slm_devices
            ):
                # MicroManager makes the SLM loaded last its default: the
                # experiments without `slm` would share this one's DMD
                raise RuntimeError(
                    f"[slm.{label}] names MicroManager's default SLM device, which "
                    "the experiments without `slm` in [stimulation] also use; set "
                    "the default explicitly in the .cfg (Property,Core,SLM,<label> "
                    "after the devices) so that it is the other DMD"
                )
            try:
                self._slm_sizes[label] = (
                    core.getSLMHeight(label),
                    core.getSLMWidth(label),
                )
            except Exception as e:
                raise RuntimeError(
                    f"experiment {name}: [stimulation] slm = {label!r} is not an SLM "
                    f"device of the MicroManager configuration ({e})"
                ) from e
            logger.info(
                f"SLM {label!r} ({self._slm_sizes[label]}) for experiment(s) "
                + ", ".join(n for n, d in pairs if d == label)
            )

        self.current_pattern = np.zeros((self.slm_h, self.slm_w))

        self.slm_initialized = True
        # the DMD may still hold the image of whatever ran before
        self.blank_slm()

    def _slm_for(self, experiment_name) -> str | tuple[str, ...]:
        """
        The SLM device an experiment's pattern goes to (the core's by default);
        a tuple of devices for an experiment that drives several DMDs.
        """
        if self.slm_device == "dummy":
            return "dummy"
        return self.slm_devices.get(experiment_name) or self.slm_device

    def blank_slm(self):
        """Put an all-dark image on every DMD in use (at the start and end of a run)."""
        if not self.slm_initialized or self.slm_device in (None, "dummy"):
            return
        sizes = {self.slm_device: (self.slm_h, self.slm_w), **self._slm_sizes}
        for device, (h, w) in sizes.items():
            try:
                self.core.setSLMImage(device, np.zeros((h, w), dtype=np.uint8))
                logger.info(
                    "SLM blanked" if len(sizes) == 1 else f"SLM {device!r} blanked"
                )
            except Exception as e:
                logger.warning(f"could not blank the SLM {device!r}: {e!r}")

    def process(self, event_await_s=0, slm_await_s=None):
        logger.debug(f"started MicroscopeProcess on {self.core}")
        self.start = time()

        try:
            return self._process_loop(event_await_s, slm_await_s)
        finally:
            # whatever ends the run (close, stop, an error), no light stays on
            self.release_hold()

    def _process_loop(self, event_await_s=0, slm_await_s=None):
        event_await_start = time()

        while True:
            if self.stop_event and self.stop_event.is_set():
                logger.info("force stopping microscope process")
                break

            try:
                msg = self.inbox.get(timeout=self.poll_interval)
            except Empty:
                # nothing to do now: an imaging visit is over, light back on
                self._relight()
                if (event_await_s != 0) and (
                    time() - event_await_start > event_await_s
                ):
                    raise TimeoutError(
                        f"No events in queue for {time() - event_await_start: .3f}s"
                    ) from None
                continue

            try:
                should_stop = self.handle_message(msg, slm_await_s)
            except Exception as exc:
                self.error_count += 1
                self.consecutive_errors += 1
                logger.error(
                    f"Error handling {msg} in microscope process "
                    f"({self.consecutive_errors} consecutive, {self.error_count} total)",
                    exc_info=True,
                )
                if getattr(msg, "message", None) == "acquisition_event":
                    self.manager.put(EventDoneMessage(msg.event, error=repr(exc)))
                if self.consecutive_errors >= self.max_consecutive_errors:
                    logger.critical(
                        f"{self.consecutive_errors} consecutive microscope errors; "
                        "aborting run"
                    )
                    raise
            else:
                self.consecutive_errors = 0
                if should_stop:
                    return 0

            event_await_start = time()

    def handle_message(self, msg: Message, slm_await_s: float | None = None) -> bool:
        """Dispatch one message from the manager. Returns True when the process should exit."""
        match msg.message:
            case "update_pattern_event":
                self.handle_update_pattern_event(msg.event, slm_await_s)

            case "acquisition_event":
                self.handle_acquisition_event(msg.event)

            case "update_position_event":
                self.handle_update_position_event(msg.event)

            case "close":
                # no more events from the manager: end the raw stream
                self.release_hold()
                logger.info(self.summary())
                self.blank_slm()
                self.end_stream()
                return True

            case _:
                raise NotImplementedError(f"Unknown message type: {msg.message}")

        return False

    def summary(self) -> str:
        """What the speed-ups saved, for the log at the end of a run."""
        return (
            f"microscope: settle {self.settle}, camera {self.camera_capture}, "
            f"stimulation timed by the {self.stimulation_timing}; "
            f"{self.config_sets_skipped} config group set(s) and "
            f"{self.camera_sets_skipped} exposure/binning set(s) skipped, "
            f"{self.shutter_exposures} stimulation(s) by shutter, "
            f"{self.skipped_acquisitions} blank stimulation(s) skipped"
            + self._hold_summary()
            + (
                f"; {self.late_blanks} late pattern(s) replaced by a blank one"
                if self.late_blanks
                else ""
            )
        )

    # ----------------------------------------------------- held illumination
    def _holding(self) -> bool:
        return self.stimulation_timing == "hold"

    def _hold_labels(self) -> list[str]:
        """The shutters held open: ``hold_shutters``, else the current shutter."""
        if self.hold_shutters:
            return list(self.hold_shutters)
        shutter = self.core.getShutterDevice()
        return [shutter] if shutter else []

    def _set_shutters(self, labels, state: bool):
        for label in labels:
            self.core.setShutterOpen(state, label)
        for label in labels:
            self.core.waitForDevice(label)

    def hold_on(self, aq_event: AcquisitionEvent):
        """
        A stimulation with ``stimulation_timing = "hold"``: the stimulation's
        presets are already set and its pattern is on the DMD(s); open the
        light and leave it open. Nothing is exposed on the camera.
        """
        self._lit_config = list(aq_event.config_groups or [])
        self._lit_devices = list(aq_event.devices or [])
        labels = self._hold_labels()
        if not labels:
            if not self._warned_no_shutter:
                logger.warning(
                    'stimulation_timing = "hold" but there is no shutter to hold '
                    "open (no hold_shutters and no Core-Shutter)"
                )
                self._warned_no_shutter = True
            return
        if self.hold_started is None:
            self.hold_started = perf_counter()
        if set(labels) != set(self._held_open) or self._dark:
            self._set_shutters(labels, True)
            logger.info(f"{self.t(): .3f}| holding open {', '.join(labels)}")
        self._held_open = labels
        self._end_dark()

    def _end_dark(self):
        if self._dark_since is not None:
            self.hold_dark_s += perf_counter() - self._dark_since
            self._dark_since = None
        self._dark = False

    def _go_dark(self, close: bool):
        """Interrupt the held light for imaging (or a stage move)."""
        if not self._held_open:
            return
        if not self._dark:
            self._dark = True
            self._dark_since = perf_counter()
        if close:
            self._set_shutters(self._held_open, False)

    def _relight(self):
        """After an imaging visit: the stimulation presets back, the light on."""
        if not (self._holding() and self._dark and self._lit_config is not None):
            return
        self.handle_config_update(self._lit_config)
        self.handle_device_update(self._lit_devices)
        self.core.waitForSystem()
        self._set_shutters(self._held_open, True)
        self.hold_relights += 1
        self._end_dark()
        logger.info(f"{self.t(): .3f}| held light back on")

    def release_hold(self):
        """Close every shutter this process holds open (end of run, stop, error)."""
        if not self._held_open:
            return
        labels, self._held_open = self._held_open, []
        for label in labels:
            try:
                self.core.setShutterOpen(False, label)
                logger.info(f"released held shutter {label!r}")
            except Exception as e:
                logger.error(f"could not close held shutter {label!r}: {e!r}")
        self._lit_config = None
        if self._dark_since is not None:
            self.hold_dark_s += perf_counter() - self._dark_since
            self._dark_since = None
        self._dark = False

    def _hold_summary(self) -> str:
        if not self._holding() or self.hold_started is None:
            return ""
        total = max(perf_counter() - self.hold_started, 1e-9)
        return (
            f"; held light interrupted for {self.hold_dark_s:.1f} s of "
            f"{total:.1f} s ({100 * (1 - self.hold_dark_s / total):.1f}% lit), "
            f"{self.hold_relights} relight(s)"
        )

    def handle_config_update(self, config_groups: list[ConfigGroup]):
        if config_groups is None:
            return 0

        logger.info("setting config groups:")

        for group, config in config_groups:
            if (
                not self.reapply_config_groups
                and self._config_state.get(group) == config
            ):
                self.config_sets_skipped += 1
                continue
            self.core.setConfig(group, config)
            self._config_state[group] = config

            logger.info(f"{group} = {config}")

        return 0

    def forget_config_state(self):
        """Something other than a config group changed the hardware: set every group again."""
        self._config_state.clear()

    def handle_device_update(self, devices: list[DeviceProperty]):
        if not devices:
            return 0

        # a property may belong to a config group's preset
        self.forget_config_state()
        logger.info("setting device properties:")

        for label, name, value, t in devices:
            t_func = {
                "str": str,
                "float": float,
                "int": int,
                "bool": bool,
            }[t]

            logger.info(f"{label}-{name}: {t} = {value}")

            self.core.setProperty(label, name, t_func(value))

        return 1

    def set_exposure(self, exposure_ms: float):
        exposure_ms = float(exposure_ms)
        if not self.reapply_camera_settings and self._camera_has(
            lambda: abs(float(self.core.getExposure()) - exposure_ms) < 1e-6
        ):
            return
        self.core.setExposure(exposure_ms)

    def _camera_has(self, check) -> bool:
        """Whether the camera already reports the wanted value (read, not remembered)."""
        try:
            already = bool(check())
        except Exception:
            return False
        if already:
            self.camera_sets_skipped += 1
        return already

    def set_binning(self, binning: int):
        core = self.core
        camera = self.core.getCameraDevice()

        try:
            allowed = core.getAllowedPropertyValues(camera, "Binning")
        except Exception:
            return None
        if allowed is None:
            # seen with a pymmcore-plus / pymmcore pair that do not belong
            # together (the real core refuses to load in that state; this is
            # a last line of defense for other cores)
            if not self.warned_binning:
                logger.warning(
                    f"camera {camera!r} reported no allowed binnings (None); "
                    "binning left as it is"
                )
                self.warned_binning = True
            return None

        binning_str = f"{binning}x{binning}"

        if binning_str in allowed:
            if not self.reapply_camera_settings and self._camera_has(
                lambda: core.getProperty(camera, "Binning") == binning_str
            ):
                return None
            core.setProperty(camera, "Binning", binning_str)

        else:
            if self.warned_binning:
                return None

            logger.warning(
                f"attempted set binning {binning_str}, allowed binnings {allowed}"
            )
            self.warned_binning = True

    @staticmethod
    def _skip_key(event) -> tuple[int, str] | None:
        index = getattr(event, "index", None) or {}
        if "t" not in index:
            return None
        return (int(index["t"]), event.experiment_name)

    def _skipping(self, event) -> bool:
        """Whether this event belongs to a visit a blank pattern canceled."""
        if not getattr(event, "skippable_if_blank", False):
            return False
        key = self._skip_key(event)
        return key is not None and key in self._blank_skips

    def handle_update_position_event(self, up_event: UpdateStagePositionEvent):
        if self._skipping(up_event):
            self.skipped_moves += 1
            logger.info(
                f"experiment {up_event.experiment_name}: blank pattern, "
                "stimulation only; stage move skipped"
            )
            return
        position = up_event.position
        # a grid is visited tile by tile inside each acquisition; the position
        # event brings the stage to its first tile
        tiles = getattr(position, "tiles", None)
        target = tiles[0] if tiles else position
        xy = (float(getattr(target, "x", 0.0)), float(getattr(target, "y", 0.0)))
        if self._holding() and self._held_open and xy != self._last_target_xy:
            # the light would sweep across the sample: off until the next
            # stimulation at the new position
            self.release_hold()
        self._last_target_xy = xy
        z_moved, z_new_position = self.position_mover.move_to(target, self.core)
        self._moved = True

        if z_moved:
            old_z = position.z

            if np.abs(old_z - z_new_position) > 5:
                logger.warning(f"Major Z position change: {old_z}, {z_new_position}")

            if abs(z_new_position - old_z) > 1.0:
                self.manager.put(
                    UpdateZPositionMessage(z_new_position, up_event.experiment_name)
                )

    def _await_slm_pattern(self, event_id, timeout_s: float) -> EventSLMPattern | None:
        """
        Wait for the SLM buffer's reply to ``event_id``.

        A reply to another event is kept for that event; replies left over
        from an earlier timeout are dropped once more than
        ``max_early_replies`` are kept. Returns None if no matching reply arrives within ``timeout_s``.
        """
        early = self._slm_replies.pop(event_id, None)
        if early is not None:
            return early

        deadline = time() + timeout_s

        while True:
            remaining = deadline - time()
            if remaining <= 0:
                return None

            try:
                pattern_data = self.slm_queue.get(True, remaining)
            except Empty:
                return None

            if not isinstance(pattern_data, EventSLMPattern):
                logger.warning(
                    f"discarding unexpected item on slm queue: {type(pattern_data)}"
                )
                continue

            if pattern_data.event_id != event_id:
                # the buffer may answer out of order (it holds an experiment's
                # handshakes until its first pattern arrives): keep the reply
                # for its own event; replies to events that timed out are
                # dropped once the store is full
                self._slm_replies[pattern_data.event_id] = pattern_data
                while len(self._slm_replies) > self.max_early_replies:
                    stale = next(iter(self._slm_replies))
                    logger.warning(f"discarding stale SLM pattern for event {stale}")
                    del self._slm_replies[stale]
                continue

            return pattern_data

    def _late_pattern(self, up_event: UpdatePatternEvent, slm_await_s: float):
        """
        No pattern arrived in time for ``up_event``. The pattern on the DMD is
        kept only if it was made for the same experiment; another
        experiment's pattern is replaced by a blank one, so its light never
        falls on these cells. Returns None to keep the current pattern, or a
        blank reply to apply.
        """
        name = up_event.experiment_name
        device = self._slm_for(name)
        owner = self._pattern_owner.get(_owner_key(device))
        if owner == name:
            logger.warning(
                f"experiment {name}: SLM buffer did not answer within "
                f"{slm_await_s}s; keeping its current pattern "
                f"(id {self.current_pattern_id})"
            )
            return None
        self.late_blanks += 1
        logger.warning(
            f"experiment {name}: SLM buffer did not answer within {slm_await_s}s; "
            + (
                f"the pattern on the DMD belongs to {owner}, "
                if owner is not None
                else "no pattern of this experiment is on the DMD, "
            )
            + "showing a blank pattern"
        )
        sizes = {self.slm_device: (self.slm_h, self.slm_w), **self._slm_sizes}
        h, w = sizes.get(device, (self.slm_h, self.slm_w))
        return EventSLMPattern(up_event.id, np.zeros((h, w), dtype=np.uint8), 0)

    def handle_update_pattern_event(
        self, up_event: UpdatePatternEvent, slm_await_s: float | None = None
    ):
        if slm_await_s is None:
            slm_await_s = self.slm_await_s

        event_id = up_event.id
        logger.debug(f"handling update pattern event {event_id}")

        if not self.slm_initialized:
            raise RuntimeError(
                "slm not declared to microscope process, run declare_slm first"
            )

        # ask now, not when the Manager scheduled the timepoint: a microscope
        # running behind its schedule then still gets the newest pattern
        request = UpdatePatternEventMessage(up_event)
        if up_event.experiment_name in self.render_at_stimulation:
            self.pattern_requests.put(request)
        else:
            self.slm_requests.put(request)
        pattern_data = self._await_slm_pattern(event_id, slm_await_s)

        if pattern_data is None:
            pattern_data = self._late_pattern(up_event, slm_await_s)
            if pattern_data is None:
                return 0

        pattern = pattern_data.pattern

        if getattr(up_event, "skippable_if_blank", False):
            key = self._skip_key(up_event)
            if key is not None:
                if pattern_is_blank(pattern):
                    self._blank_skips.add(key)
                else:
                    self._blank_skips.discard(key)
                # keep the set small: earlier timepoints are over
                self._blank_skips = {k for k in self._blank_skips if k[0] >= key[0] - 1}

        # a grid experiment's pattern is one DMD image per tile; the first goes
        # up now, the others as the tiles are visited
        first = pattern[0] if isinstance(pattern, list | tuple) else pattern
        device = self._slm_for(up_event.experiment_name)
        if device == "dummy":
            logger.info(f"experiment {up_event.experiment_name}: dummy slm set image")
        elif isinstance(device, tuple):
            # an experiment on several DMDs: one image per DMD, in label order
            for dev, image in zip(device, pattern, strict=True):
                self._set_slm_image(dev, image)
            logger.info(
                f"experiment {up_event.experiment_name}: set slm images on "
                + ", ".join(repr(d) for d in device)
            )
        else:
            self._set_slm_image(device, first)
            logger.info(
                f"experiment {up_event.experiment_name}: set slm image"
                + ("" if device == self.slm_device else f" on {device!r}")
            )

        self.current_pattern = pattern
        self.current_pattern_id = pattern_data.pattern_unique_id
        self._pattern_owner[_owner_key(device)] = up_event.experiment_name
        self.current_camera_pattern = pattern_data.camera_pattern
        self.current_dmd_ids = pattern_data.dmd_ids
        self.current_pattern_t = getattr(pattern_data, "pattern_t", None)

        return 0

    def handle_acquisition_event(self, aq_event: AcquisitionEvent):
        if self._skipping(aq_event):
            self.skipped_acquisitions += 1
            aq_event.completed_time = time()
            logger.info(
                f"experiment {aq_event.experiment_name} t={aq_event.t_index}: "
                "stimulation skipped (blank pattern)"
            )
            # the writer learns of it on the data stream, in order with the frames
            self._emit(SkippedAcquisition(aq_event))
            self.manager.put(EventDoneMessage(aq_event, skipped=True))
            return
        event_id = aq_event.id
        logger.debug(f"{self.t(): .3f}| handling acquisition event {event_id}")

        if self._holding():
            # the light stays on while the microscope waits: wait first, then
            # change the light path for this frame
            self._relight_unless_due(aq_event)
            self._wait_until(aq_event)
            if not aq_event.needs_slm:
                self._go_dark(close=self.hold_close_for_imaging)

        self.handle_config_update(aq_event.config_groups)
        self.handle_device_update(aq_event.devices)
        self.set_exposure(aq_event.exposure_time_ms)

        self.set_binning(aq_event.binning)

        self._wait_until(aq_event)

        tiles = getattr(aq_event.position, "tiles", None)
        geometry = getattr(aq_event.position, "geometry", None)
        if self._holding() and aq_event.needs_slm:
            self.hold_on(aq_event)
            image = None
            if aq_event.save_output:
                # nothing is exposed: there is no frame to save
                aq_event.save_output = False
                if not self._warned_hold_save:
                    logger.warning(
                        'stimulation_timing = "hold": stimulation frames are not '
                        "taken; set save = false in [stimulation]"
                    )
                    self._warned_hold_save = True
        elif tiles and geometry is not None:
            image = self._acquire_grid(aq_event, tiles, geometry)
        else:
            self._settle()
            logger.info(
                f"{self.t(): .3f}| acquiring image: {aq_event.exposure_time_ms}ms"
            )
            image = self.capture(aq_event)
        aq_event.completed_time = time()
        logger.info(f"{self.t(): .3f}| image acquired")

        aq_event.pixel_width_um = self.core.getPixelSizeUm()

        if aq_event.needs_slm:
            data_out = StimulationData(
                aq_event,
                image,
                self.current_pattern,
                self.current_pattern_id,
                camera_pattern=self.current_camera_pattern,
                dmd_ids=self.current_dmd_ids,
                pattern_t=self.current_pattern_t,
            )
        else:
            data_out = AcquisitionData(aq_event, image)

        self._emit(data_out)
        # acknowledge to the Manager: lateness and errors are tracked there
        self.manager.put(EventDoneMessage(aq_event))

    def _wait_until(self, aq_event: AcquisitionEvent):
        """Sleep until shortly before the event's scheduled time."""
        t_delta = aq_event.scheduled_time - time() - 0.1
        if t_delta > 0:
            logger.info(
                f"{self.t(): .3f}| waiting {t_delta: .3f}s until next acquisition"
            )
            sleep(t_delta)

    def _relight_unless_due(self, aq_event: AcquisitionEvent):
        """Relight while waiting for a later frame, unless it is due now."""
        if aq_event.needs_slm:
            return  # the stimulation itself turns the light on
        if aq_event.scheduled_time - time() > self.relight_min_wait_s:
            self._relight()

    def _settle(self):
        logger.debug("wait for system")
        wait_time = time()
        self.core.waitForSystem()
        logger.debug(f"took {time() - wait_time: .3f}s")
        if self.settle_time_s > 0 and (self.settle == "every_frame" or self._moved):
            sleep(self.settle_time_s)
        self._moved = False

    def _acquire_grid(self, aq_event: AcquisitionEvent, tiles, geometry):
        """
        Visit every tile of a grid position for one channel: move, settle,
        snap (with the tile's own DMD image up for a stimulation frame), then
        stitch the tiles into the one frame the pipeline consumes.
        """
        patterns = self.current_pattern if aq_event.needs_slm else None
        per_tile = isinstance(patterns, list | tuple)
        frames = []
        for k, tile in enumerate(tiles):
            if per_tile and self.slm_device != "dummy":
                self.core.setSLMImage(
                    self._slm_for(aq_event.experiment_name), patterns[k]
                )
            self.position_mover.move_to(tile, self.core)
            self._moved = True
            self._settle()
            logger.info(
                f"{self.t(): .3f}| tile {k + 1}/{len(tiles)} of "
                f"{aq_event.experiment_name}: {aq_event.exposure_time_ms}ms"
            )
            frames.append(self.capture(aq_event))
        if any(f is None for f in frames):
            return None  # light only: no frame to stitch
        return stitch(frames, geometry, aq_event.binning)

    def capture(self, aq_event: AcquisitionEvent):
        """
        One exposure for ``aq_event``: a camera frame, or None when the
        stimulation is timed by the shutter (``stimulation_timing = "shutter"``)
        and nothing keeps or reads its frame.
        """
        if aq_event.needs_slm:
            # the adapter's message comes with the image write, which was
            # before the stage move: checked here, light has not gone out yet
            self._check_slm_fault()
        if self._light_only(aq_event):
            if self.expose_with_shutter(aq_event.exposure_time_ms):
                return None
        return self.snap()

    def _set_slm_image(self, device: str, image) -> None:
        self.core.setSLMImage(device, image)
        self._last_slm_image[device] = image

    def _check_slm_fault(self) -> bool:
        """
        Reload the SLM devices when the console watch saw the adapter's fault
        text since the last check, and show their last images again. True
        when a fault was handled (whether or not the reload worked).
        """
        watch = self.console_watch
        if watch is None:
            return False
        hits = watch.count()
        if hits <= self._console_hits_seen:
            return False
        self._console_hits_seen = hits
        self.slm_faults += 1
        _, text = watch.hits[-1]
        devices = [d for d in self._last_slm_image if d != "dummy"] or [
            d for d in [self.slm_device] if d and d != "dummy"
        ]
        logger.error(
            f"SLM fault: the device adapter printed {text!r} (fault {self.slm_faults} of "
            f"this run); reloading {', '.join(devices) or 'no SLM device'}. Stimulations "
            "since the adapter's previous image write may have had no light."
        )
        reload = getattr(self.core, "reloadDevice", None)
        if reload is None:
            logger.error("SLM fault: this microscope core cannot reload a device")
            self.slm_reloads_failed += 1
            return True
        for device in devices:
            for attempt in range(1, self.slm_reload_attempts + 1):
                start = time()
                try:
                    reload(device)
                    image = self._last_slm_image.get(device)
                    if image is not None:
                        self.core.setSLMImage(device, image)
                    logger.error(
                        f"SLM fault: {device} reloaded on attempt {attempt} in "
                        f"{time() - start:.1f}s; its image is shown again"
                    )
                    break
                except Exception as e:
                    logger.error(
                        f"SLM fault: reloading {device} failed on attempt {attempt} "
                        f"of {self.slm_reload_attempts} ({e})"
                    )
                    sleep(self.slm_reload_retry_s)
            else:
                self.slm_reloads_failed += 1
                logger.error(
                    f"SLM fault: {device} did not come back; the run goes on WITHOUT "
                    "stimulation light until the devices are loaded again"
                )
        # the reload's own writes may print the text again: not a new fault
        sleep(0.2)
        self._console_hits_seen = watch.count()
        return True

    def _light_only(self, aq_event: AcquisitionEvent) -> bool:
        if self.stimulation_timing != "shutter" or not aq_event.needs_slm:
            return False
        if aq_event.save_output:
            return False
        if self._raw_demanded is None:
            demanded = getattr(self.router, "demanded", None)
            self._raw_demanded = demanded("raw") if demanded is not None else set()
        key = (aq_event.experiment_name, (aq_event.index or {}).get("c"))
        return key not in self._raw_demanded

    def expose_with_shutter(self, exposure_ms: float) -> bool:
        """Open the current shutter for ``exposure_ms``; False if there is none."""
        core = self.core
        shutter = core.getShutterDevice()
        if not shutter:
            if not self._warned_no_shutter:
                logger.warning(
                    'stimulation_timing = "shutter" but the core has no current '
                    "shutter device (Core-Shutter); stimulations use the camera"
                )
                self._warned_no_shutter = True
            return False
        core.setShutterOpen(True)
        try:
            core.waitForDevice(shutter)
            sleep(float(exposure_ms) / 1000.0)
        finally:
            core.setShutterOpen(False)
            core.waitForDevice(shutter)
        self.shutter_exposures += 1
        return True

    def snap(self):
        if self.camera_capture == "sequence":
            return self.snap_sequence()

        core = self.core

        core.snapImage()
        image = core.getImage()

        return image

    def snap_sequence(self):
        """One frame by a one-image sequence acquisition (``camera_capture = "sequence"``)."""
        core = self.core
        if core.getRemainingImageCount() > 0:
            core.clearCircularBuffer()
        core.startSequenceAcquisition(1, 0, False)
        deadline = time() + float(core.getExposure()) / 1000.0 + self.sequence_timeout_s
        try:
            while core.getRemainingImageCount() == 0:
                if time() > deadline:
                    raise TimeoutError(
                        "sequence acquisition gave no image within "
                        f"{self.sequence_timeout_s}s of the exposure"
                    )
                sleep(0.001)
            image = core.popNextImage()
            while core.isSequenceRunning() and time() < deadline:
                sleep(0.001)
        finally:
            if core.isSequenceRunning():
                core.stopSequenceAcquisition()
        return image

    def t(self):
        return time() - self.start
