"""Devices load with the MicroManager folder as the working folder (Mightex SDK lookup)."""

import os
from pathlib import Path

from pyclm.core import real_core
from pyclm.run_pyclm import _device_working_dir
from pyclm.schema import PyclmConfig


class FakeCore:
    def __init__(self, search):
        self.search = search
        self.cwd_at_load = None
        self.loaded = None

    def getDeviceAdapterSearchPaths(self):
        return self.search

    def loadSystemConfiguration(self, path):
        self.cwd_at_load = Path.cwd()
        self.loaded = path

    def getAvailableConfigGroups(self):
        return ("Channel",)


def make_core(device_working_dir, search):
    core = real_core.RealMicroscopeCore.__new__(real_core.RealMicroscopeCore)
    core._core = FakeCore(search)
    core.device_working_dir = device_working_dir
    return core


def test_devices_load_from_the_micromanager_folder(tmp_path, monkeypatch):
    mm = tmp_path / "Micro-Manager"
    mm.mkdir()
    (mm / "mmgr_dal_MightexPolygon.dll").write_text("")
    other = tmp_path / "pymmcore"
    other.mkdir()
    run = tmp_path / "run"
    run.mkdir()
    (run / "scope.cfg").write_text("")
    monkeypatch.chdir(run)
    monkeypatch.setattr(real_core, "versions_hint", lambda: "")

    core = make_core(None, [str(tmp_path / "missing"), str(other), str(mm)])
    core.loadSystemConfiguration("scope.cfg")

    assert core._core.cwd_at_load.resolve() == mm.resolve()
    # the relative .cfg path was resolved before the working folder changed
    assert Path(core._core.loaded) == (run / "scope.cfg").resolve()
    assert Path.cwd().resolve() == run.resolve()


def test_dot_keeps_the_working_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(real_core, "versions_hint", lambda: "")
    core = make_core(".", [str(tmp_path.parent)])
    core.loadSystemConfiguration("x.cfg")
    assert core._core.cwd_at_load.resolve() == tmp_path.resolve()


def test_device_working_dir_is_relative_to_the_config_file(tmp_path):
    base = dict(
        config_path="a.cfg",
        affine_transform=[[1, 0, 0], [0, 1, 0]],
        slm_shape_h=8,
        slm_shape_w=8,
    )
    cfg_file = tmp_path / "pyclm_config.toml"
    assert _device_working_dir(PyclmConfig(**base), cfg_file) is None
    assert (
        _device_working_dir(PyclmConfig(**base, device_working_dir="."), cfg_file)
        == "."
    )
    got = _device_working_dir(PyclmConfig(**base, device_working_dir="sdk"), cfg_file)
    assert Path(got) == tmp_path / "sdk"
    assert os.path.isabs(got)
