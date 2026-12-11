"""
Numbers the viewer prints over the image: saturated pixels and the clock.
No Qt here.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

import numpy as np

# full scale of the usual camera bit depths (12-bit stored in uint16 tops at 4095)
CEILINGS = tuple(2**bits - 1 for bits in (8, 10, 11, 12, 14, 16))


@dataclass(frozen=True)
class Saturation:
    value: float  # the clipped value
    count: int  # pixels at it
    fraction: float
    reason: str  # "full scale" or "plateau"

    def text(self, channel: str = "") -> str:
        head = f"{channel}: " if channel else ""
        return (
            f"{head}{self.count:,} px saturated ({100 * self.fraction:.2g} %)"
            f" at {self.value:,.0f}"
        )


def saturation(plane, min_pixels: int = 5) -> Saturation | None:
    """
    Pixels clipped in an integer camera frame, or None.

    Two signs of clipping: any pixel at the full scale of a usual bit depth
    (255, 1023, 4095, 16383, 65535 and so on), or a plateau, many pixels
    sharing exactly the frame's maximum well above the rest of the frame.
    The plateau catches a ceiling below full scale, such as an EM-gain
    camera clipping near 51,500.
    """
    a = np.asarray(plane)
    if a.size == 0 or not np.issubdtype(a.dtype, np.integer):
        return None
    top = a.max()
    value = int(top)
    count = int(np.count_nonzero(a == top))
    fraction = count / a.size
    if value in CEILINGS and value > 0:
        return Saturation(value, count, fraction, "full scale")
    full = np.iinfo(a.dtype).max
    if count < max(min_pixels, 1e-4 * a.size) or value < 0.25 * full:
        return None
    if value <= 4 * max(float(np.median(a[::4, ::4])), 1.0):
        return None  # a flat frame, not a clipped one
    return Saturation(value, count, fraction, "plateau")


def _duration(seconds: float) -> str:
    seconds = round(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min" if not s else f"{m} min {s:02d} s"
    return f"{s} s"


def clock_text(
    t: int | None, interval_s: float | None, completed_at: str | None
) -> str:
    """
    ``t 40  3 h 20 min  14:32:05``: the plan timepoint, the time since the
    start of the run in the plan, and when the frame was taken, if known.
    """
    if t is None:
        return ""
    parts = [f"t {t}"]
    if interval_s:
        parts.append(_duration(t * interval_s))
    if completed_at:
        try:
            parts.append(
                datetime.datetime.fromisoformat(completed_at).strftime("%H:%M:%S")
            )
        except ValueError:
            pass
    return "  ".join(parts)
