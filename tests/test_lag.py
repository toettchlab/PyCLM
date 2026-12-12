"""
``pyclm lag``: stops experiments in the approved order only while the lag
keeps growing, waits for each stop to be applied, and writes nothing
without ``--act``.
"""

import json

from pyclm.lag import LagSettings, follow, growing_over, lag_s


def test_growing_over():
    assert growing_over([10, 130, 150, 170], 3, 120)
    assert not growing_over([130, 150, 170], 3, 120)  # too few rounds
    assert not growing_over([10, 130, 120, 170], 3, 120)  # not growing each round
    assert not growing_over([10, 20, 30, 40], 3, 120)  # under the threshold


def test_lag_ignores_stopped_experiments():
    status = {"experiments": {"a": {"lateness_s": 300}, "b": {"lateness_s": 5}}}
    assert lag_s(status, set()) == 300
    assert lag_s(status, {"a"}) == 5


class Run:
    """A fake run: a growing lag, then done; applies commands like the Manager."""

    def __init__(self, directory, lags, apply=True):
        self.dir, self.lags, self.apply, self.t = directory, list(lags), apply, 0.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s
        k = int(self.t // 10)
        done = k >= len(self.lags)
        late = self.lags[min(k, len(self.lags) - 1)]
        status = {
            "done": done,
            "experiments": {n: {"lateness_s": late} for n in ("a", "b", "c")},
        }
        (self.dir / "status.json").write_text(json.dumps(status))
        cmds = self.dir / "commands"
        if self.apply and cmds.exists():
            (cmds / "done").mkdir(exist_ok=True)
            for f in cmds.glob("*.json"):
                f.rename(cmds / "done" / f.name)


def run(tmp_path, lags, **kw):
    r = Run(tmp_path, lags)
    r.sleep(0)
    said = []
    s = LagSettings(order=["c", "a"], round_s=10, poll_s=5, **kw)
    stopped = follow(tmp_path, s, clock=r.clock, sleep=r.sleep, say=said.append)
    return stopped, said


def test_report_only_writes_no_command(tmp_path):
    stopped, said = run(tmp_path, [0, 130, 150, 170, 190, 210, 230, 250])
    assert stopped
    assert stopped[0] == "c"
    assert not (tmp_path / "commands").exists()
    assert "would stop c" in " ".join(said)
    entries = (tmp_path / "watch" / "lag.jsonl").read_text().splitlines()
    assert json.loads(entries[0])["acted"] is False


def test_act_stops_in_order_and_waits_for_each(tmp_path):
    lags = [0, 130, 150, 170, 190, 210, 230, 250, 270, 290, 310, 330]
    stopped, _ = run(tmp_path, lags, act=True)
    assert stopped[:2] == ["c", "a"]  # never b, which is not in the order
    done = list((tmp_path / "commands" / "done").glob("*.json"))
    sent = {json.loads(f.read_text())["experiment"] for f in done}
    assert sent == {"c", "a"}


def test_a_steady_lag_is_left_alone(tmp_path):
    stopped, _ = run(tmp_path, [200] * 10, act=True)
    assert stopped == []
    assert not (tmp_path / "commands").exists()
