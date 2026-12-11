"""
Checks on the microscope that a run leans on but does not make itself.

::

    pyclm timing <dir> [--rounds 2]            # how long a visit to each position takes
    pyclm pulse <dir> [--experiment NAME]      # light pulses through the DMD, to watch by eye

``pyclm timing`` visits the experiment directory's positions in run order
with the configured position mover (``position_mover`` in
``pyclm_config.toml``), with no light and no images, ``--rounds`` times. It
writes ``<dir>/timing/visits.csv`` (one row per visit) and
``<dir>/timing/visits.json`` (median, 90th percentile, and the plan's busiest
timepoint estimated with that visit time against the interval), and prints
the same. ``pyclm check`` reads ``visits.json`` when it is there and adds the
measured visit time to its timing budget.

``pyclm pulse`` goes to one position (the experiment's, or ``--position``),
applies that experiment's stimulation presets, and opens the shutter for
``--ms`` with the DMD showing first the whole field, then bars, ``--count``
times each, ``--gap-s`` apart. Nothing is imaged. It is for rigs whose camera
cannot see the stimulation light (an emission filter blocks it): a person
watches at the eyepiece, or the frames of a fluorescent slide show it. The DMD
is blanked at the end.

Both take the microscope lock (:mod:`pyclm.lock`) and refuse while a run
holds it. With ``--dry`` they run on the virtual microscope, which only
tests the commands.
"""

from __future__ import annotations

import csv
import json
import statistics
import time
from pathlib import Path

import numpy as np

TIMING_DIR = "timing"
VISITS_JSON = "visits.json"


# ----------------------------------------------------------------- helpers
def _open(directory: Path, config_path=None, dry: bool = False):
    """(config, core, schedule, mover) for an experiment directory."""
    from .check import find_pyclm_config
    from .core.position_mover import resolve_mover
    from .directories import dry_schedule_from_directory, schedule_from_directory
    from .schema import PyclmConfig

    directory = Path(directory)
    config_path = find_pyclm_config(directory, config_path)
    if config_path is None:
        raise FileNotFoundError(f"no pyclm_config.toml for {directory}")
    config = PyclmConfig.from_file(config_path)
    if dry:
        from .core.virtual_microscope.simulated_core import SimulatedMicroscopeCore

        schedule, source = dry_schedule_from_directory(directory)
        core = SimulatedMicroscopeCore(
            source,
            pixel_size_um=getattr(source, "pixel_size_um", 0.33),
            slm_device="SimulatedSLM",
        )
    else:
        from .core.real_core import RealMicroscopeCore

        schedule = schedule_from_directory(directory)
        core = RealMicroscopeCore(
            parallel_device_initialization=config.parallel_device_initialization,
            device_working_dir=_working_dir(config, config_path),
        )
    core.loadSystemConfiguration(config.config_path)
    if config.focus_device:
        core.setFocusDevice(config.focus_device)
    mover = resolve_mover(config.position_mover)()
    return config, core, schedule, mover


def _working_dir(config, config_path):
    from .run_pyclm import _device_working_dir

    return _device_working_dir(config, Path(config_path))


def _lock(directory: Path, dry: bool):
    if dry:
        return None
    from .lock import MicroscopeLock

    return MicroscopeLock(directory).acquire()


def _visits(position) -> list:
    """The stage positions one visit to ``position`` goes through (a grid: its tiles)."""
    tiles = getattr(position, "tiles", None)
    return list(tiles) if tiles else [position]


def load_visits(directory: Path) -> dict | None:
    """``<dir>/timing/visits.json``, or None."""
    path = Path(directory) / TIMING_DIR / VISITS_JSON
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def busiest_timepoint(schedule, settle_s: float, move_s: float):
    """(t, estimated seconds, interval) of the plan's busiest timepoint, or None."""
    from .core.plan import AcquisitionPlan

    try:
        plan = AcquisitionPlan.from_schedule(schedule, {})
    except Exception:
        return None
    est = [
        plan.estimate_timepoint_s(t, settle_s, move_s) for t in range(plan.timepoints)
    ]
    if not est:
        return None
    t = int(np.argmax(est))
    return t, float(est[t]), float(plan.interval_s)


# ------------------------------------------------------------------ timing
def time_visits(
    directory: Path,
    config_path=None,
    rounds: int = 2,
    dry: bool = False,
    say=print,
) -> dict:
    """Visit every position ``rounds`` times; write and return the summary."""
    directory = Path(directory)
    lock = _lock(directory, dry)
    try:
        config, core, schedule, mover = _open(directory, config_path, dry)
        rows = []
        for r in range(1, rounds + 1):
            for name, position in schedule.positions.items():
                for k, stop in enumerate(_visits(position)):
                    start = time.perf_counter()
                    _, z = mover.move_to(stop, core)
                    took = time.perf_counter() - start
                    rows.append(
                        {
                            "round": r,
                            "experiment": name,
                            "tile": k,
                            "x_um": stop.x,
                            "y_um": stop.y,
                            "z_um": z,
                            "visit_s": round(took, 4),
                        }
                    )
            say(f"round {r}: {len(rows)} visits so far")
    finally:
        if lock is not None:
            lock.release()

    times = [row["visit_s"] for row in rows]
    # the first round's first visit includes the trip from wherever the stage was
    steady = times[1:] if len(times) > 1 else times
    median = statistics.median(steady) if steady else 0.0
    p90 = float(np.percentile(steady, 90)) if steady else 0.0
    summary = {
        "mover": config.position_mover,
        "rounds": rounds,
        "visits": len(rows),
        "median_s": round(median, 3),
        "p90_s": round(p90, 3),
        "max_s": round(max(steady), 3) if steady else 0.0,
        "dry": dry,
        "measured": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    busy = busiest_timepoint(schedule, config.settle_time_seconds, median)
    if busy is not None:
        t, est, interval = busy
        summary["busiest_t"] = t
        summary["busiest_estimate_s"] = round(est, 1)
        summary["interval_s"] = interval
        summary["busiest_fraction"] = round(est / interval, 3) if interval else None

    out = directory / TIMING_DIR
    out.mkdir(exist_ok=True)
    with open(out / "visits.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["visit_s"])
        w.writeheader()
        w.writerows(rows)
    (out / VISITS_JSON).write_text(json.dumps(summary, indent=2), encoding="utf-8")

    say(
        f"{summary['visits']} visits with {summary['mover']}: median {median:.2f} s, "
        f"90th percentile {p90:.2f} s"
    )
    if busy is not None:
        say(
            f"busiest timepoint (t={summary['busiest_t']}): about "
            f"{summary['busiest_estimate_s']:.0f} s of the {interval:g} s interval "
            f"({100 * summary['busiest_fraction']:.0f}%), using the median visit"
        )
    say(f"wrote {out / 'visits.csv'} and {out / VISITS_JSON}")
    return summary


# ------------------------------------------------------------------- pulse
def bar_image(shape: tuple[int, int], period_px: int, width_px: int) -> np.ndarray:
    """A DMD image of vertical bars: ``width_px`` lit every ``period_px``."""
    h, w = shape
    img = np.zeros((h, w), np.uint8)
    period_px = max(2, int(period_px))
    width_px = max(1, min(int(width_px), period_px - 1))
    for x0 in range(0, w, period_px):
        img[:, x0 : x0 + width_px] = 255
    return img


def light_pulses(
    directory: Path,
    experiment: str | None = None,
    position: str | None = None,
    config_path=None,
    count: int = 5,
    ms: float = 500.0,
    gap_s: float = 3.0,
    settle_s: float = 1.0,
    dry: bool = False,
    say=print,
) -> int:
    """Whole-field pulses, then bar pulses, through the DMD; returns the pulses fired."""
    directory = Path(directory)
    lock = _lock(directory, dry)
    fired = 0
    core = None
    device = None
    try:
        _, core, schedule, mover = _open(directory, config_path, dry)
        names = list(schedule.experiments)
        exp_name = experiment or next(
            (n for n in names if schedule.experiments[n].stimulation is not None), None
        )
        if exp_name not in schedule.experiments:
            raise ValueError(f"no experiment {exp_name!r}; have {', '.join(names)}")
        exp = schedule.experiments[exp_name]
        pos_name = position or exp_name
        if pos_name not in schedule.positions:
            raise ValueError(f"no position {pos_name!r}")
        stop = _visits(schedule.positions[pos_name])[0]
        say(f"moving to {pos_name} ({stop.x:.0f}, {stop.y:.0f})")
        mover.move_to(stop, core)

        stim = exp.stimulation
        for group, preset in stim.get_config_groups():
            core.setConfig(group, preset)
            say(f"  {group} = {preset}")
        for d in stim.get_device_properties():
            t = {"str": str, "float": float, "int": int, "bool": bool}[d.type]
            core.setProperty(d.device, d.property, t(d.value))
            say(f"  {d.device}-{d.property} = {d.value}")

        device = getattr(exp, "slm", None) or core.getSLMDevice()
        if not device:
            raise RuntimeError("no SLM device in the configuration")
        shape = (core.getSLMHeight(device), core.getSLMWidth(device))
        shutter = core.getShutterDevice()
        if not shutter:
            raise RuntimeError(
                "no current shutter (Core-Shutter) after the stimulation presets; "
                "the pulses are timed by the shutter"
            )
        images = [
            ("whole field", np.full(shape, 255, np.uint8)),
            ("bars", bar_image(shape, shape[1] // 8, max(1, shape[1] // 40))),
        ]
        for label, img in images:
            core.setSLMImage(device, img)
            time.sleep(settle_s)  # some DMDs take about a second to show a new image
            say(f"{count} {label} pulse(s), {ms:g} ms, {gap_s:g} s apart")
            for _ in range(count):
                core.setShutterOpen(True)
                try:
                    core.waitForDevice(shutter)
                    time.sleep(ms / 1000.0)
                finally:
                    core.setShutterOpen(False)
                    core.waitForDevice(shutter)
                fired += 1
                time.sleep(gap_s)
    finally:
        if core is not None and device:
            try:
                h, w = core.getSLMHeight(device), core.getSLMWidth(device)
                core.setSLMImage(device, np.zeros((h, w), np.uint8))
                say("DMD blank")
            except Exception as e:
                say(f"could not blank the DMD: {e}")
        if lock is not None:
            lock.release()
    return fired
