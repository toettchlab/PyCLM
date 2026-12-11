"""
``[hooks]`` of ``pyclm_config.toml``: the rig's commands before and after a run.

``on_start`` runs before the microscope is loaded; a command that fails stops
the run. ``on_exit`` runs after the microscope is released, however the run
ended (finished, stopped, an error, Ctrl+C); a failing command is logged and
the next one still runs. Neither runs when the process is killed outright or
the computer loses power, which is why ``on_start`` is the place to put the
rig back in a safe state as well.

Each command is a full command line, run through the shell in the directory
of ``pyclm_config.toml``, with ``PYCLM_RUN_DIR``, ``PYCLM_HOOK`` and (for
``on_exit``) ``PYCLM_OUTCOME`` in its environment. Its output goes to the log.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path

logger = logging.getLogger(__name__)


class HookFailed(RuntimeError):
    """An ``on_start`` command failed: the run does not start."""


def run_hooks(
    commands,
    *,
    hook: str,
    run_dir,
    cwd,
    timeout_s: float,
    outcome: str | None = None,
    stop_on_failure: bool = False,
    run=subprocess.run,
) -> list[dict]:
    """
    Run ``commands`` in order; returns one record per command
    (``command``, ``returncode``, ``seconds``, ``error``).
    """
    env = dict(os.environ)
    env["PYCLM_RUN_DIR"] = str(Path(run_dir).resolve())
    env["PYCLM_HOOK"] = hook
    if outcome is not None:
        env["PYCLM_OUTCOME"] = outcome
    results = []
    for command in commands:
        logger.info(f"[hooks] {hook}: {command}")
        start = time.perf_counter()
        entry = {"hook": hook, "command": command, "returncode": None, "error": None}
        try:
            done = run(
                command,
                shell=True,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            entry["returncode"] = done.returncode
            for stream in (done.stdout, done.stderr):
                for line in (stream or "").splitlines():
                    logger.info(f"[hooks]   {line}")
            if done.returncode != 0:
                entry["error"] = f"exit code {done.returncode}"
        except subprocess.TimeoutExpired:
            entry["error"] = f"timed out after {timeout_s:g} s"
        except Exception as e:
            entry["error"] = repr(e)
        entry["seconds"] = round(time.perf_counter() - start, 2)
        results.append(entry)
        if entry["error"] is None:
            logger.info(f"[hooks] {hook}: done in {entry['seconds']} s")
            continue
        logger.error(f"[hooks] {hook}: {command!r} failed ({entry['error']})")
        if stop_on_failure:
            raise HookFailed(
                f"{hook} command {command!r} failed ({entry['error']}); "
                "the run does not start"
            )
    return results
