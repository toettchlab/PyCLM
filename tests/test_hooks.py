"""``[hooks]`` of pyclm_config.toml: the rig's commands before and after a run."""

import json
import subprocess
import sys

import pytest
from helpers import short_pattern_wait

from pyclm import cli
from pyclm.hooks import HookFailed, run_hooks
from pyclm.schema import PyclmConfig

PY = f'"{sys.executable}"'


def test_hooks_run_in_order_with_the_run_in_their_environment(tmp_path):
    out = tmp_path / "out.txt"
    cmd = (
        f"{PY} -c \"import os; open(r'{out}', 'a').write("
        "os.environ['PYCLM_HOOK'] + ' ' + os.environ.get('PYCLM_OUTCOME', '-') + "
        "' ' + os.path.basename(os.environ['PYCLM_RUN_DIR']) + chr(10))\""
    )
    results = run_hooks(
        [cmd, cmd],
        hook="on_exit",
        run_dir=tmp_path,
        cwd=tmp_path,
        timeout_s=30,
        outcome="stopped",
    )
    assert [r["returncode"] for r in results] == [0, 0]
    assert out.read_text().splitlines() == [f"on_exit stopped {tmp_path.name}"] * 2


def test_a_failing_exit_hook_does_not_stop_the_next(tmp_path):
    out = tmp_path / "ran.txt"
    results = run_hooks(
        [f'{PY} -c "raise SystemExit(3)"', f"{PY} -c \"open(r'{out}', 'w')\""],
        hook="on_exit",
        run_dir=tmp_path,
        cwd=tmp_path,
        timeout_s=30,
    )
    assert results[0]["error"] == "exit code 3"
    assert results[1]["error"] is None
    assert out.exists()


def test_a_failing_start_hook_stops_the_run(tmp_path):
    with pytest.raises(HookFailed, match="does not start"):
        run_hooks(
            [f'{PY} -c "raise SystemExit(1)"'],
            hook="on_start",
            run_dir=tmp_path,
            cwd=tmp_path,
            timeout_s=30,
            stop_on_failure=True,
        )


def test_a_hook_that_hangs_is_stopped(tmp_path):
    results = run_hooks(
        [f'{PY} -c "import time; time.sleep(10)"'],
        hook="on_exit",
        run_dir=tmp_path,
        cwd=tmp_path,
        timeout_s=0.5,
    )
    assert "timed out" in results[0]["error"]


def test_config_hooks_default_to_none():
    cfg = PyclmConfig.model_validate(
        {
            "config_path": "x.cfg",
            "affine_transform": [[1, 0, 0], [0, 1, 0]],
            "slm_shape_h": 10,
            "slm_shape_w": 10,
        }
    )
    assert cfg.hooks.on_start == []
    assert cfg.hooks.on_exit == []
    assert cfg.hooks.run_on_dry is False


def demo(tmp_path, hooks_toml):
    target = tmp_path / "demo"
    assert cli.main(["new", str(target), "--demo"]) == 0
    short_pattern_wait(target)
    (target / "schedule.toml").write_text(
        "[timing]\nsteps = 3\ninterval_seconds = 0.5\nsetup_time_seconds = 0.0\n"
        "time_between_positions = 0.05\n"
    )
    with open(target / "pyclm_config.toml", "a") as f:
        f.write(hooks_toml)
    return target


def test_dry_run_runs_hooks_only_when_asked(tmp_path):
    from pyclm import run_pyclm

    marker = tmp_path / "demo" / "hooks.txt"
    write = (
        f"{PY} -c \"import os; open('hooks.txt', 'a').write("
        "os.environ['PYCLM_HOOK'] + ' ' + os.environ.get('PYCLM_OUTCOME', '-') + chr(10))\""
    )
    toml = (
        "\n[hooks]\n"
        f"on_start = [{json.dumps(write)}]\n"
        f"on_exit = [{json.dumps(write)}]\n"
    )
    target = demo(tmp_path, toml)
    run_pyclm(target, dry=True)
    assert not marker.exists()  # dry runs skip the hooks by default

    target2 = demo(tmp_path / "again", toml + "run_on_dry = true\n")
    marker2 = target2 / "hooks.txt"
    run_pyclm(target2, dry=True)
    assert marker2.read_text().splitlines() == ["on_start -", "on_exit finished"]
    record = json.loads((target2 / "run_record.json").read_text())
    assert [h["hook"] for h in record["hooks"]] == ["on_start", "on_exit"]


def test_exit_hooks_run_when_the_run_fails(tmp_path, monkeypatch):
    from pyclm import run_pyclm
    from pyclm.controller import Controller

    write = (
        f"{PY} -c \"import os; open('hooks.txt', 'a').write("
        "os.environ['PYCLM_HOOK'] + ' ' + os.environ.get('PYCLM_OUTCOME', '-') + chr(10))\""
    )
    target = demo(
        tmp_path,
        f"\n[hooks]\non_exit = [{json.dumps(write)}]\nrun_on_dry = true\n",
    )

    def boom(self):
        raise RuntimeError("the run failed")

    monkeypatch.setattr(Controller, "run", boom)
    with pytest.raises(RuntimeError, match="the run failed"):
        run_pyclm(target, dry=True)
    assert (target / "hooks.txt").read_text().splitlines() == ["on_exit crashed"]


def test_a_failing_start_hook_stops_before_the_microscope(tmp_path):
    from pyclm import run_pyclm

    target = demo(
        tmp_path,
        "\n[hooks]\n"
        f"on_start = [{json.dumps(PY + ' -c ' + chr(34) + 'raise SystemExit(2)' + chr(34))}]\n"
        "run_on_dry = true\n",
    )
    with pytest.raises(HookFailed):
        run_pyclm(target, dry=True)
    assert not list(target.glob("*.zarr"))


def test_subprocess_is_the_default_runner():
    import inspect

    assert inspect.signature(run_hooks).parameters["run"].default is subprocess.run
