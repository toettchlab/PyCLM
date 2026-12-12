"""
``pyclm run --detached``: start a run in a process of its own, outside the
terminal or agent that asked for it.

A run started from a terminal belongs to that terminal's process tree. Closing
the window, ending the process tree in the Task Manager, or restarting the
agent that typed the command then stops the run partway. ``launch`` starts
``python -m pyclm run <dir> --no-check ...`` as a new process that does not
share the caller's console or process group, returns at once, and leaves a
record of what it started:

``<dir>/detached.json``
    the process id, the command, when it started and where its output goes
``<dir>/detached.log``
    the run's console output (warnings, errors, a traceback if it crashes);
    the run's own ``log.log`` is unchanged

On Windows the child gets ``DETACHED_PROCESS`` and ``CREATE_NEW_PROCESS_GROUP``,
and ``CREATE_BREAKAWAY_FROM_JOB`` where the caller's job object allows it (a
job that kills its processes when it closes would otherwise take the run with
it). Elsewhere the child starts a new session. The launching process exits
right away, so the run is not a child of anything the caller owns.

Nothing here talks to the microscope: the run in the new process does that,
exactly as ``pyclm run`` would.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

RECORD_NAME = "detached.json"
LOG_NAME = "detached.log"
VIEWER_LOG_NAME = "viewer.log"

# Windows process creation flags (subprocess exposes them on Windows only)
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000


@dataclass
class DetachedRun:
    """What :func:`launch` started."""

    pid: int
    command: list[str]
    log: Path
    record: Path
    broke_away_from_job: bool | None  # Windows only; None elsewhere

    def text(self) -> str:
        lines = [
            f"started the run in its own process (pid {self.pid})",
            f"  console output: {self.log}",
            f"  record:         {self.record}",
        ]
        if self.broke_away_from_job is False:
            lines.append(
                "  note: this terminal's job object did not allow the run to leave it; "
                "closing the job's owner may still stop the run"
            )
        lines.append(f"follow it with: pyclm watch {self.record.parent}")
        return "\n".join(lines)


def run_command(
    directory: Path, config: str | None = None, dry: bool = False
) -> list[str]:
    """The command the detached process runs: ``pyclm run`` with the check already done."""
    cmd = [sys.executable, "-m", "pyclm", "run", str(directory), "--no-check"]
    if config:
        cmd += ["--config", str(config)]
    if dry:
        cmd.append("--dry")
    return cmd


def _popen_kwargs_windows(breakaway: bool) -> dict:
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    if breakaway:
        flags |= CREATE_BREAKAWAY_FROM_JOB
    return {"creationflags": flags, "close_fds": True}


def _spawn(
    cmd: list[str], directory: Path, log_path: Path, popen, platform: str
) -> tuple[subprocess.Popen, bool | None]:
    """Start ``cmd`` outside the caller's console and process tree, output to ``log_path``."""
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    env["PYCLM_DETACHED"] = "1"
    with open(log_path, "ab") as log:
        common = {
            "stdin": subprocess.DEVNULL,
            "stdout": log,
            "stderr": subprocess.STDOUT,
            "cwd": str(directory),
            "env": env,
        }
        broke_away: bool | None = None
        if platform == "win32":
            try:
                proc = popen(cmd, **common, **_popen_kwargs_windows(True))
                broke_away = True
            except OSError:
                # the caller's job object forbids breakaway: start inside it
                proc = popen(cmd, **common, **_popen_kwargs_windows(False))
                broke_away = False
        else:
            proc = popen(cmd, **common, start_new_session=True, close_fds=True)
    return proc, broke_away


def launch(
    directory: Path,
    config: str | None = None,
    dry: bool = False,
    *,
    popen=subprocess.Popen,
    platform: str | None = None,
) -> DetachedRun:
    """
    Start ``pyclm run`` on ``directory`` in a detached process and return at once.

    :param directory: the experiment directory
    :param config: the ``pyclm_config.toml`` to pass on, if any
    :param dry: run on the virtual microscope
    :param popen: ``subprocess.Popen`` (replaced in tests)
    :param platform: ``sys.platform`` (replaced in tests)
    """
    directory = Path(directory).resolve()
    platform = sys.platform if platform is None else platform
    cmd = run_command(directory, config, dry)
    log_path = directory / LOG_NAME
    record_path = directory / RECORD_NAME

    proc, broke_away = _spawn(cmd, directory, log_path, popen, platform)

    record = {
        "pid": proc.pid,
        "command": cmd,
        "started": datetime.datetime.now().isoformat(timespec="seconds"),
        "log": str(log_path),
        "platform": platform,
        "broke_away_from_job": broke_away,
    }
    tmp = record_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=1))
    tmp.replace(record_path)
    return DetachedRun(proc.pid, cmd, log_path, record_path, broke_away)


def viewer_command(directory: Path, extra: list[str] = ()) -> list[str]:
    """The command of a detached viewer: ``pyclm gui`` on the directory."""
    return [sys.executable, "-m", "pyclm", "gui", str(directory), *extra]


def launch_viewer(
    directory: Path,
    extra: list[str] = (),
    *,
    popen=subprocess.Popen,
    platform: str | None = None,
) -> int:
    """
    Open the live viewer on ``directory`` in a process of its own, so closing
    the terminal or agent that asked for it does not close the window. The
    viewer writes ``viewer.json`` itself (one viewer per directory) and its
    console output goes to ``<dir>/viewer.log``. Returns the process id.
    """
    directory = Path(directory).resolve()
    platform = sys.platform if platform is None else platform
    cmd = viewer_command(directory, list(extra))
    proc, _ = _spawn(cmd, directory, directory / VIEWER_LOG_NAME, popen, platform)
    return proc.pid


def read_record(directory: Path) -> dict | None:
    """The ``detached.json`` of a directory, or None."""
    path = Path(directory) / RECORD_NAME
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def process_alive(pid: int, platform: str | None = None) -> bool | None:
    """Whether a process id is still running; None if this cannot be told."""
    platform = sys.platform if platform is None else platform
    if pid is None or pid <= 0:
        return None
    if platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return None
                return code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


@dataclass
class StartCheck:
    """What :func:`wait_for_start` saw: ``state`` is ``"running"``,
    ``"finished"``, ``"exited"`` (the run stopped without finishing) or
    ``"starting"`` (still loading when the wait ran out)."""

    state: str
    waited_s: float
    log_tail: str = ""

    def text(self) -> str:
        if self.state == "running":
            return f"the run is going (first status after {self.waited_s:.0f} s)"
        if self.state == "finished":
            return f"the run already finished ({self.waited_s:.0f} s)"
        if self.state == "starting":
            return (
                f"still starting after {self.waited_s:.0f} s (loading the hardware); "
                "pyclm watch will report if it fails"
            )
        lines = [
            f"the run STOPPED during start-up ({self.waited_s:.0f} s); "
            "the end of detached.log:"
        ]
        lines += ["  " + line for line in self.log_tail.splitlines()]
        return "\n".join(lines)


def _status(directory: Path, since: float) -> dict | None:
    """status.json written since ``since`` (a time.time()), else None."""
    path = Path(directory) / "status.json"
    try:
        if path.stat().st_mtime < since:
            return None
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _tail(path: Path, lines: int = 15) -> str:
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return ""
    return "\n".join(text.rstrip().splitlines()[-lines:])


def wait_for_start(
    started: DetachedRun,
    timeout_s: float = 60.0,
    poll_s: float = 0.5,
    *,
    alive=process_alive,
    clock=None,
    sleep=None,
) -> StartCheck:
    """
    Wait until the detached run writes its first status (it is past loading
    the hardware), finishes, or its process ends without either. A crash at
    start-up, such as a device that does not answer, is then reported to
    whoever started the run instead of being found later.
    """
    import time

    clock = clock or time.time
    sleep = sleep or time.sleep
    directory = started.record.parent
    t0 = clock()
    # status.json from an earlier run in this directory does not count
    since = t0 - 1.0
    while True:
        waited = clock() - t0
        status = _status(directory, since)
        if status is not None:
            state = "finished" if status.get("done") else "running"
            return StartCheck(state, waited)
        if alive(started.pid) is False:
            # one more look: the run may have finished between the two checks
            status = _status(directory, since)
            if status is not None and status.get("done"):
                return StartCheck("finished", waited)
            return StartCheck("exited", waited, _tail(started.log))
        if waited >= timeout_s:
            return StartCheck("starting", waited)
        sleep(poll_s)
