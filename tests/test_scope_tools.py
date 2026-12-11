"""
`pyclm timing`, `pyclm pulse` and `pyclm pick` on the virtual microscope and
on synthetic tiles: visit times are written and read back by `pyclm check`,
pulses run and leave the DMD blank, and picks are confluent, apart, and
short wells are reported instead of filled.
"""

import json

import numpy as np
import pytest

from pyclm import cli
from pyclm.pick import choose, score_tiles
from pyclm.scope_tools import bar_image, load_visits
from pyclm.stitch import Field


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    from pyclm.demo import create_demo

    d = tmp_path_factory.mktemp("scope") / "demo"
    create_demo(d)
    return d


def test_timing_writes_visits_and_check_uses_them(demo):
    assert cli.main(["timing", str(demo), "--dry", "--rounds", "2"]) == 0
    visits = load_visits(demo)
    assert visits["visits"] == 4  # 2 positions x 2 rounds
    assert visits["median_s"] >= 0
    assert "busiest_fraction" in visits
    assert (demo / "timing" / "visits.csv").exists()

    from pyclm.check import check_directory
    from pyclm.core.experiments import MicroscopePosition
    from pyclm.directories import write_position_list

    # the timing budget needs the positions listed (the demo maps them in dry_run.yml)
    write_position_list(
        demo / "PositionList.pos",
        [
            MicroscopePosition(0, 0, 0, label="bar.00"),
            MicroscopePosition(2000, 0, 0, label="cells.00"),
        ],
    )
    text = check_directory(demo).text()
    assert "from pyclm timing" in text


def test_pulse_on_the_virtual_microscope(demo, monkeypatch):
    import pyclm.scope_tools as st

    monkeypatch.setattr(st.time, "sleep", lambda s: None)
    said = []
    fired = st.light_pulses(
        demo, count=2, ms=1, gap_s=0, settle_s=0, dry=True, say=said.append
    )
    assert fired == 4  # 2 whole-field + 2 bar pulses
    assert "DMD blank" in said


def test_bar_image():
    img = bar_image((10, 80), 20, 5)
    assert img[0, :5].min() == 255
    assert img[0, 5:20].max() == 0
    assert img[0, 20:25].min() == 255


def _tile(name, x, value, holes=0.0, px=1.0, size=100):
    rng = np.random.default_rng(abs(hash(name)) % 2**32)
    img = np.full((size, size), 100.0) + rng.normal(0, 3, (size, size))
    img += value
    if holes:
        img[:, : int(size * holes)] = 100.0  # bare glass at the camera floor
    return Field(name, img.astype(np.uint16), float(x), 0.0, px, 0)


def test_score_and_choose_tiles():
    fields = [
        _tile("B7.r0c0", 0, 1000),
        _tile("B7.r0c1", 100, 1000),  # next to c0: too close to pick both
        _tile("B7.r0c2", 500, 1000),
        _tile("B7.r0c3", 900, 1000, holes=0.4),  # 40% bare: not confluent
        _tile("C7.r0c0", 5000, 3000),
    ]
    scores = score_tiles(fields, min_confluence=0.9)
    by = {s.name: s for s in scores}
    assert by["B7.r0c3"].eligible is False
    assert by["B7.r0c0"].confluence > 0.9
    short = choose(scores, {"B7": 3, "C7": 1}, min_gap_um=300)
    picked = {s.name for s in scores if s.picked}
    assert "B7.r0c3" not in picked
    assert not {"B7.r0c0", "B7.r0c1"} <= picked
    assert short == {"B7": 1}  # never relaxed to fill the well
    assert "C7.r0c0" in picked


def test_pick_on_a_dry_run(tmp_path_factory):
    from pyclm.demo import create_demo
    from pyclm.run_pyclm import run_pyclm

    d = tmp_path_factory.mktemp("pick") / "demo"
    create_demo(d)
    run_pyclm(d, dry=True)
    code = cli.main(
        ["pick", str(d), "--n", "bar=1", "cells=1", "--min-confluence", "0"]
    )
    assert code == 0
    data = json.loads((d / "picks" / "picks.json").read_text())
    assert len(data["picks"]) == 2
    assert (d / "picks" / "picks.png").exists()
