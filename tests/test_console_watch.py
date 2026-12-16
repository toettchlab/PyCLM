"""The console watch and the SLM reload it triggers (pyclm_config.toml slm_fault_texts)."""

import subprocess
import sys
import textwrap
from types import SimpleNamespace

from pyclm.core.microscope import MicroscopeProcess

SCRIPT = textwrap.dedent(
    """
    import os, sys, time
    from pyclm.core.console_watch import ConsoleWatch

    watch = ConsoleWatch(["USB Write error"])
    print("before", flush=True)
    os.write(1, b"USB3 Error writing data\\nUSB Wri")   # split across two writes
    os.write(1, b"te error.t = 12\\n")
    os.write(2, b"nothing here\\n")
    time.sleep(0.3)
    first = watch.count()
    os.write(2, b"USB Write error.USB Write error.")
    time.sleep(0.3)
    print("counts", first, watch.count(), flush=True)
    """
)


def test_console_watch_counts_the_text_and_passes_output_on():
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert "before" in done.stdout
    assert "USB3 Error writing data" in done.stdout  # still reaches the console
    assert "nothing here" in done.stderr
    assert "counts 1 3" in done.stdout


class FakeWatch:
    def __init__(self):
        self.hits = []

    def count(self):
        return len(self.hits)


class FakeCore:
    def __init__(self, fail_first=0):
        self.calls = []
        self.fail = fail_first

    def reloadDevice(self, label):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("Unable to communicate with the device")
        self.calls.append(("reload", label))

    def setSLMImage(self, device, image):
        self.calls.append(("image", device, image))


def bare_microscope(core):
    m = MicroscopeProcess.__new__(MicroscopeProcess)
    m.core = core
    m.console_watch = FakeWatch()
    m._console_hits_seen = 0
    m._last_slm_image = {}
    m.slm_device = "DMD"
    m.slm_faults = 0
    m.slm_reloads_failed = 0
    m.slm_reload_attempts = 3
    m.slm_reload_retry_s = 0.0
    return m


def test_no_text_no_reload():
    m = bare_microscope(FakeCore())
    m._set_slm_image("DMD", "img1")
    assert m._check_slm_fault() is False
    assert m.core.calls == [("image", "DMD", "img1")]


def test_fault_text_reloads_the_slm_and_shows_its_image_again():
    m = bare_microscope(FakeCore(fail_first=1))
    m._set_slm_image("DMD", "img1")
    m.console_watch.hits.append((0.0, "USB Write error"))
    assert m._check_slm_fault() is True
    assert m.core.calls[1:] == [("reload", "DMD"), ("image", "DMD", "img1")]
    assert (m.slm_faults, m.slm_reloads_failed) == (1, 0)
    # the same message is not handled twice
    assert m._check_slm_fault() is False


def test_a_device_that_does_not_come_back_is_counted():
    m = bare_microscope(FakeCore(fail_first=99))
    m._set_slm_image("DMD", "img1")
    m.console_watch.hits.append((0.0, "USB Write error"))
    assert m._check_slm_fault() is True
    assert (m.slm_faults, m.slm_reloads_failed) == (1, 1)


def test_without_a_watch_nothing_is_checked():
    m = bare_microscope(FakeCore())
    m.console_watch = None
    assert m._check_slm_fault() is False
    assert SimpleNamespace  # keep the import used
