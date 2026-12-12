"""Shared test setup."""

import os
import time

import pytest

# The viewer tests start Qt. Without a display (CI runners, SSH sessions) the
# default platform plugin aborts, so render offscreen unless told otherwise.
# Set before any test module imports Qt; subprocesses inherit it.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def finished_demo(tmp_path_factory):
    """
    One finished dry run of the demo (on the short test schedule), shared by
    the tests that only read a run's outputs. Its files are aged an hour, as if
    the run had ended then (``pyclm pack`` waits for files to settle).
    """
    from helpers import create_fast_demo

    from pyclm.run_pyclm import run_pyclm

    demo = tmp_path_factory.mktemp("runs") / "demo"
    create_fast_demo(demo)
    run_pyclm(demo, dry=True)
    old = time.time() - 3600
    for p in demo.rglob("*"):
        if p.is_file():
            os.utime(p, (old, old))
    return demo
