"""
``pyclm lag``: keep a run that keeps falling behind on time by stopping
experiments one at a time, in an order a person approved.

::

    pyclm lag <dir> --order pos.05 pos.12 pos.03            # report only
    pyclm lag <dir> --order pos.05 pos.12 pos.03 --act      # write the stops

Unlike ``pyclm watch``, which never changes a run, this one does, so it is
opt-in twice: nothing is stopped without ``--act``, and only the experiments
named in ``--order`` can be stopped, first named first. Which experiments may
go, and whether any may (unlit controls, say), is the lab's and the
researcher's decision; write it down with the design.

Every ``--poll-s`` it reads ``status.json``; the lag is the largest
``lateness_s`` among the experiments still running. Lags are grouped into
rounds of ``--round-s`` (default: the schedule's interval). It acts when the
last round's lag is over ``--threshold-s`` and the lag grew over each of the
last ``--rounds`` rounds: it writes a ``stop_experiment`` command
(:mod:`pyclm.commands`), waits until the run has applied it (the file moved
to ``commands/done/``), then waits ``--cooldown`` rounds before it may act
again. The run applies a command at the next timepoint it sends out, so on a
run that is behind the stop takes effect after the current lag.

Each decision (and, without ``--act``, each stop it would have made) is
appended to ``watch/lag.jsonl``. It exits when the run reports done.

The thresholds are starting points: a lag that is large but steady is left
alone; only a growing lag is acted on.
"""

from __future__ import annotations

import datetime
import json
import time
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from .commands import write_command
from .watch import plan_interval_s, read_status


@dataclass
class LagSettings:
    order: list[str]
    act: bool = False
    threshold_s: float = 120.0
    rounds: int = 3
    round_s: float | None = None  # None: the schedule's interval
    poll_s: float = 30.0
    cooldown: int = 2


def lag_s(status: dict, stopped: set[str]) -> float:
    """Largest lateness among the experiments still running (0 before any is known)."""
    lates = [
        info.get("lateness_s")
        for name, info in (status.get("experiments") or {}).items()
        if name not in stopped
    ]
    return max([x for x in lates if x is not None], default=0.0)


def growing_over(rounds: list[float], n: int, threshold_s: float) -> bool:
    """The last round is over the threshold and each of the last n rounds was later than the one before."""
    if len(rounds) < n + 1 or rounds[-1] <= threshold_s:
        return False
    tail = rounds[-(n + 1) :]
    return all(b > a for a, b in pairwise(tail))


def _log(directory: Path, entry: dict) -> None:
    out = Path(directory) / "watch"
    out.mkdir(exist_ok=True)
    with open(out / "lag.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def follow(
    directory: Path,
    settings: LagSettings,
    clock=time.time,
    sleep=time.sleep,
    say=print,
) -> list[str]:
    """Run until the run reports done; returns the experiments stopped (or that would have been, without ``act``)."""
    directory = Path(directory)
    s = settings
    round_s = s.round_s or plan_interval_s(directory) or 300.0
    rounds: list[float] = []
    current, round_end = 0.0, clock() + round_s
    wait_rounds = 0
    stopped: list[str] = []
    queue = list(s.order)
    pending: tuple[str, Path, dict] | None = None  # written, not yet applied
    while True:
        if pending and not pending[1].exists():  # the run moved it to commands/done/
            name, _, entry = pending
            stopped.append(name)
            entry["applied"] = datetime.datetime.now().isoformat(timespec="seconds")
            _log(directory, entry)
            say(f"lag: the stop of {name} was applied")
            pending = None
        status, _ = read_status(directory)
        if status is not None:
            if status.get("done"):
                if pending:
                    say(
                        f"lag: the run ended before the stop of {pending[0]} was applied"
                    )
                return stopped
            # without --act nothing is stopped, so every experiment still counts
            current = max(current, lag_s(status, set(stopped) if s.act else set()))
        if clock() < round_end:
            sleep(s.poll_s)
            continue
        rounds.append(current)
        current, round_end = 0.0, clock() + round_s
        if wait_rounds:
            wait_rounds -= 1
            continue
        if pending or not growing_over(rounds, s.rounds, s.threshold_s):
            continue
        recent = ", ".join(f"{x:.0f}" for x in rounds[-(s.rounds + 1) :])
        if not queue:
            say(f"lag: {recent} s and growing, but nothing is left in --order")
            wait_rounds = s.cooldown
            continue
        name = queue.pop(0)
        entry = {
            "time": datetime.datetime.now().isoformat(timespec="seconds"),
            "experiment": name,
            "lag_rounds_s": rounds[-(s.rounds + 1) :],
            "acted": s.act,
        }
        if s.act:
            path = write_command(
                directory, {"command": "stop_experiment", "experiment": name}
            )
            entry["command"] = path.name
            pending = (name, path, entry)
            say(f"lag: {recent} s and growing; sent the stop for {name}")
        else:
            stopped.append(name)
            _log(directory, entry)
            say(f"lag: {recent} s and growing; would stop {name} (no --act)")
        wait_rounds = s.cooldown


def run_lag(directory: Path, settings: LagSettings) -> int:
    directory = Path(directory)
    if not directory.is_dir():
        print(f"error: {directory} is not a directory")
        return 2
    status, _ = read_status(directory)
    known = set((status or {}).get("experiments") or {})
    unknown = [n for n in settings.order if known and n not in known]
    if unknown:
        print(f"error: not experiments of this run: {' '.join(unknown)}")
        return 2
    print(
        f"lag: watching {directory}; may stop, in order: {' '.join(settings.order)}"
        + ("" if settings.act else " (report only, no --act)"),
        flush=True,
    )
    stopped = follow(directory, settings, say=lambda m: print(m, flush=True))
    print(f"lag: run done; stopped: {' '.join(stopped) or 'none'}")
    return 0
