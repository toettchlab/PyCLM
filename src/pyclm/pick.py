"""
``pyclm pick``: propose fields from a scout.

::

    pyclm pick <scout dir> --n B7=6 B8=6 C7=6 --channel 545

A scout is an imaging-only run over a grid of tiles named
``<well>.<anything>`` (``B7.r2c3``). For each tile it takes the newest frame
of one channel (the one the run images anyway, often a nuclear or membrane
marker; no segmentation) and scores it:

- **confluence**: the fraction of the tile covered by tissue. The frame is
  blurred over about 5 µm so nuclei and cell borders fill in; a pixel is
  tissue above ``floor + 0.3 * (median - floor)``, where the floor is the 1st
  percentile of the well's tiles and the median the well's median tile.
- **density**: the tile's mean signal above the floor, relative to the
  well's median tile (1 = typical for the well).
- **evenness**: the spread of that signal over a 4 x 4 grid of blocks of the
  tile (coefficient of variation); low is flat.

Tiles with confluence under ``--min-confluence`` are not picked. The rest
are ranked by how far their density is from the well's typical tile plus
their unevenness, and picked best first, skipping any closer than
``--min-gap-um`` edge to edge to one already picked. When a well has too few
tiles left, it says so and picks fewer; it never relaxes the rules by
itself.

It writes ``<dir>/picks/tiles.csv`` (every tile's scores), ``picks.csv``
(the proposed fields with their stage x, y), ``picks.json`` (the same, for a
page), and ``picks.png``: the stitched scout with picked fields outlined in
green and numbered, tiles too sparse for a pick dimmed. These are proposals
for the person to confirm or change, not a final list.
"""

from __future__ import annotations

import csv
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .stitch import Field, newest_fields, overview


@dataclass
class TileScore:
    name: str
    well: str
    x_um: float
    y_um: float
    width_um: float
    height_um: float
    confluence: float
    density: float
    unevenness: float
    eligible: bool
    score: float
    picked: int = 0  # 1, 2, ... in pick order; 0 not picked


def well_of(name: str) -> str:
    return name.split(".", 1)[0]


def _blur(image: np.ndarray, sigma_px: float) -> np.ndarray:
    import cv2

    return cv2.GaussianBlur(
        np.asarray(image, np.float32), (0, 0), max(0.5, float(sigma_px))
    )


def score_tiles(
    fields: list[Field],
    min_confluence: float = 0.9,
    blur_um: float = 5.0,
    tissue_fraction: float = 0.3,
) -> list[TileScore]:
    """Confluence, density and evenness of every tile, relative to its well."""
    by_well: dict[str, list[Field]] = {}
    for f in fields:
        by_well.setdefault(well_of(f.name), []).append(f)
    scores = []
    for well, tiles in by_well.items():
        sample = np.concatenate(
            [np.asarray(f.image, np.float32).ravel()[::13] for f in tiles]
        )
        floor = float(np.percentile(sample, 1))
        median = float(np.median([np.median(f.image) for f in tiles]))
        span = max(median - floor, 1e-6)
        for f in tiles:
            img = np.asarray(f.image, np.float32)
            blurred = _blur(img, blur_um / f.pixel_size_um)
            confluence = float((blurred > floor + tissue_fraction * span).mean())
            above = np.clip(img - floor, 0, None)
            density = float(above.mean() / span)
            h, w = above.shape
            blocks = [
                above[
                    i * h // 4 : (i + 1) * h // 4, j * w // 4 : (j + 1) * w // 4
                ].mean()
                for i in range(4)
                for j in range(4)
            ]
            m = float(np.mean(blocks))
            unevenness = float(np.std(blocks) / m) if m > 0 else 1.0
            eligible = confluence >= min_confluence
            scores.append(
                TileScore(
                    f.name,
                    well,
                    f.x_um,
                    f.y_um,
                    w * f.pixel_size_um,
                    h * f.pixel_size_um,
                    round(confluence, 3),
                    round(density, 3),
                    round(unevenness, 3),
                    eligible,
                    round(abs(density - 1.0) + unevenness, 4),
                )
            )
    return scores


def _gap_um(a: TileScore, b: TileScore) -> float:
    """Edge-to-edge distance between two fields (0 if they overlap)."""
    dx = abs(a.x_um - b.x_um) - (a.width_um + b.width_um) / 2
    dy = abs(a.y_um - b.y_um) - (a.height_um + b.height_um) / 2
    return float(np.hypot(max(dx, 0.0), max(dy, 0.0)))


def choose(
    scores: list[TileScore], wanted: dict[str, int], min_gap_um: float = 300.0
) -> dict[str, int]:
    """Mark picks on ``scores`` (best first, apart); returns how many each well is short."""
    short = {}
    for well, n in wanted.items():
        tiles = sorted(
            (s for s in scores if s.well == well and s.eligible), key=lambda s: s.score
        )
        chosen: list[TileScore] = []
        for s in tiles:
            if len(chosen) == n:
                break
            if all(_gap_um(s, c) >= min_gap_um for c in chosen):
                chosen.append(s)
        for k, s in enumerate(chosen, 1):
            s.picked = k
        if len(chosen) < n:
            short[well] = n - len(chosen)
    return short


def picture(fields: list[Field], scores: list[TileScore], max_px: int = 3000):
    """The stitched scout with picks outlined and numbered; sparse tiles dimmed."""
    by_name = {s.name: s for s in scores}
    dimmed = []
    for f in fields:
        s = by_name.get(f.name)
        img = np.asarray(f.image, np.float32)
        if s is not None and not s.eligible:
            img = img * 0.45
        dimmed.append(Field(f.name, img, f.x_um, f.y_um, f.pixel_size_um, f.t))
    marks = {s.name: f"{s.well} {s.picked}" for s in scores if s.picked}
    return overview(dimmed, max_px, f"picks, {time.strftime('%H:%M')}", marks)


def pick(
    directory: Path,
    wanted: dict[str, int],
    channel: str | None = None,
    min_gap_um: float = 300.0,
    min_confluence: float = 0.9,
    orientation: str = "identity",
    out: Path | None = None,
    say=print,
) -> dict:
    """Score the scout's tiles, propose picks, write the files; returns a summary."""
    import cv2

    directory = Path(directory)
    out = Path(out) if out else directory / "picks"
    fields, missing = newest_fields(directory, channel, orientation)
    for m in missing:
        say(f"  {m}")
    unknown = sorted(set(wanted) - {well_of(f.name) for f in fields})
    if unknown:
        say(f"no scout tiles named <well>.<...> for: {' '.join(unknown)}")
    scores = score_tiles(fields, min_confluence)
    short = choose(scores, wanted, min_gap_um)
    out.mkdir(parents=True, exist_ok=True)
    cols = list(asdict(scores[0])) if scores else ["name"]
    with open(out / "tiles.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(asdict(s) for s in scores)
    picks = sorted((s for s in scores if s.picked), key=lambda s: (s.well, s.picked))
    with open(out / "picks.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(asdict(s) for s in picks)
    summary = {
        "scout": str(directory),
        "channel": channel,
        "rules": {"min_gap_um": min_gap_um, "min_confluence": min_confluence},
        "wanted": wanted,
        "short": short,
        "picks": [asdict(s) for s in picks],
    }
    (out / "picks.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if fields:
        cv2.imwrite(str(out / "picks.png"), picture(fields, scores))
    say(f"{len(picks)} field(s) proposed in {len(wanted)} well(s) -> {out}")
    for well, n in short.items():
        say(
            f"  {well}: {n} short (too few confluent tiles {min_gap_um:g} um apart); "
            "ask the person to add picks, or to change the rules"
        )
    return summary
