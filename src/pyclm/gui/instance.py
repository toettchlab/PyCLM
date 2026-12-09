"""
One viewer per experiment directory.

A viewer that opens writes ``<dir>/viewer.json`` (its process id and when it
started) and removes it when it closes. ``pyclm gui`` reads the record first:
if the process it names is still running, it says so and opens nothing, so an
agent that asks for the viewer twice does not stack windows on the person's
screen. A record left by a viewer that crashed names a process that is gone
and is replaced.

No Qt here: the command line and ``pyclm run --detached --gui`` use it before
any GUI library is imported.
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

RECORD_NAME = "viewer.json"


def record_path(directory) -> Path:
    return Path(directory) / RECORD_NAME


def read(directory) -> dict | None:
    """The viewer record of a directory, or None."""
    try:
        return json.loads(record_path(directory).read_text())
    except (OSError, ValueError):
        return None


def running(directory) -> dict | None:
    """The record of a viewer that is open on ``directory`` now, else None."""
    from ..detach import process_alive

    rec = read(directory)
    if not rec:
        return None
    pid = rec.get("pid")
    if pid == os.getpid():
        return None
    alive = process_alive(pid)
    # None: cannot tell; treat as open, the person can pass --new-window
    return rec if alive is not False else None


def claim(directory) -> Path | None:
    """Write this process's record; None if the directory cannot be written."""
    path = record_path(directory)
    rec = {
        "pid": os.getpid(),
        "started": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    try:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rec, indent=1))
        tmp.replace(path)
    except OSError:
        return None
    return path


def release(directory) -> None:
    """Remove the record if it is this process's own."""
    rec = read(directory)
    if rec and rec.get("pid") == os.getpid():
        try:
            record_path(directory).unlink()
        except OSError:
            pass
