"""
Export PyCLM experiments to ImageJ hyperstacks: one TIFF per cadence group,
channels = raw channels, then segmentation labels (if any), then tracked
labels (if any), then the DMD pattern warped into camera space (if the
affine transform is known).

Pixel values are written as stored (uint16 camera counts, label ids). What
the file adds is display metadata only: the stack opens one channel at a
time ("color" mode, not an overlay), raw channels gray with a display range
from their own 0.1st to 99.9th percentiles, label and track channels with a
range of 0 to their largest id, and the pattern 0 to 255. Fiji's "Apply LUT"
or an RGB conversion would bake a display range into the pixels; nothing
here does.
"""

from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np
import tifffile
from skimage.transform import downscale_local_mean

from .readers import ExperimentData, GroupData

logger = logging.getLogger(__name__)


def _lut(r, g, b):
    ramp = np.arange(256, dtype=np.uint8)
    zero = np.zeros(256, dtype=np.uint8)
    return np.stack([ramp if r else zero, ramp if g else zero, ramp if b else zero])


GRAY, YELLOW, CYAN, MAGENTA = _lut(1, 1, 1), _lut(1, 1, 0), _lut(0, 1, 1), _lut(1, 0, 1)
GREEN, RED, BLUE = _lut(0, 1, 0), _lut(1, 0, 0), _lut(0, 0, 1)
# one LUT per segmentation table, in the store's order (the default first)
LABEL_LUTS = (YELLOW, GREEN, RED, BLUE)


def pattern_to_camera(
    pattern: np.ndarray,
    affine: np.ndarray,
    shape: tuple[int, int],
    binning: int,
    roi_offset=(0, 0),
) -> np.ndarray:
    """
    Warp a DMD-space pattern back into a (binned) camera frame, values 0-255.
    ``roi_offset`` is the camera ROI origin in unbinned pixels (the affine is
    calibrated in the full frame).
    """
    from pyclm.core.manager import compose_affine

    h, w = shape
    ati = cv2.invertAffineTransform(compose_affine(affine, roi_offset, 1))
    full = cv2.warpAffine(
        np.round(pattern).astype(np.uint8), ati, (w * binning, h * binning)
    )
    if binning > 1:
        full = downscale_local_mean(full.astype(np.float32), (binning, binning))
    return np.clip(full, 0, 255).astype(np.uint16)


def dmd_reach(
    affine,
    slm_shape: tuple[int, int],
    shape: tuple[int, int],
    binning: int = 1,
    roi_offset=(0, 0),
) -> np.ndarray:
    """
    Which pixels of a (binned) camera frame of ``shape`` the DMD can light:
    True where the pixel's center maps inside the DMD through the
    camera-to-SLM ``affine`` (calibrated in the full unbinned frame).
    """
    from pyclm.core.manager import compose_affine

    at = compose_affine(affine, roi_offset, binning).astype(np.float64)
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w]
    u = at[0, 0] * xx + at[0, 1] * yy + at[0, 2]
    v = at[1, 0] * xx + at[1, 1] * yy + at[1, 2]
    sh, sw = slm_shape
    return (u >= -0.5) & (u < sw - 0.5) & (v >= -0.5) & (v < sh - 0.5)


def reach_outline(mask: np.ndarray) -> np.ndarray:
    """The one-pixel edge of a ``dmd_reach`` mask, inside the field."""
    m = np.asarray(mask, dtype=bool)
    if m.all() or not m.any():
        return np.zeros_like(m)
    inner = m.copy()
    inner[1:, :] &= m[:-1, :]
    inner[:-1, :] &= m[1:, :]
    inner[:, 1:] &= m[:, :-1]
    inner[:, :-1] &= m[:, 1:]
    return m & ~inner


def _roi_offset(exp) -> tuple[int, int]:
    roi = getattr(exp, "camera_roi", None)
    return (0, 0) if roi is None else (int(roi[0]), int(roi[1]))


def slm_labels(exp) -> list[str]:
    """The DMD labels of an experiment on several DMDs (OME-Zarr ``slms``), else []."""
    root = getattr(exp, "_root", None)
    try:
        slms = dict(root.attrs["pyclm"]).get("slms") or []
    except Exception:
        return []
    return [str(s.get("label", i)) for i, s in enumerate(slms)]


def pattern_planes(
    exp, group, shape: tuple[int, int], t: int
) -> list[np.ndarray] | None:
    """
    The pattern in force at plan timepoint ``t`` as one frame of ``shape``
    (0-255) per DMD: the stored camera-space planes, or the single overlay of
    ``pattern_overlay`` as a one-item list for an experiment on one DMD.
    """
    cam = exp.camera_pattern_at(t)
    if cam is not None and np.asarray(cam).ndim == 3:
        out = []
        for plane in np.asarray(cam):
            if tuple(plane.shape) != tuple(shape):
                plane = cv2.resize(
                    plane, (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST
                )
            out.append(plane.astype(np.uint16))
        return out
    one = pattern_overlay(exp, group, shape, t)
    return None if one is None else [one]


def _planes_to_levels(planes: np.ndarray) -> np.ndarray:
    """
    One frame (0-255) from one pattern plane per DMD, each DMD its own gray
    level so they stay apart where their patterns tile the field: DMD i adds
    2**i / (2**n - 1) of 255 where it is lit (two DMDs: 85, 170, both 255).
    """
    planes = np.asarray(planes)
    n = planes.shape[0]
    out = np.zeros(planes.shape[1:], np.float64)
    for i, p in enumerate(planes):
        out += (np.asarray(p) > 0) * (2**i)
    return np.round(out * 255.0 / (2**n - 1)).astype(np.uint16)


def pattern_overlay(exp, group, shape: tuple[int, int], t: int) -> np.ndarray | None:
    """
    The pattern in force at plan timepoint ``t`` as a frame of ``shape``
    (values 0-255): the stored camera-space pattern when the store has one
    (resized if the stimulation binning differs from the group's), with the
    pixels the DMD cannot reach set to 0, else the DMD pattern warped back
    through the affine.
    """
    cam = exp.camera_pattern_at(t)
    if cam is not None:
        cam = np.asarray(cam)
        if cam.ndim == 3:  # one plane per DMD (several DMDs in one experiment)
            cam = _planes_to_levels(cam)
        if tuple(cam.shape) != tuple(shape):
            cam = cv2.resize(cam, (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST)
        cam = cam.astype(np.uint16)
        # the method draws over the whole frame; only what the DMD reaches is lit
        slm_shape = getattr(exp, "slm_shape", None)
        grid = getattr(exp, "grid", None)
        if exp.affine_transform is not None and slm_shape is not None and not grid:
            cam[
                ~dmd_reach(
                    exp.affine_transform,
                    slm_shape,
                    shape,
                    group.binning,
                    _roi_offset(exp),
                )
            ] = 0
        return cam
    if exp.affine_transform is None:
        return None
    pat = exp.pattern_at(t)
    if pat is None:
        return None
    pat = np.asarray(pat)
    if pat.ndim == 3:  # one plane per DMD: warp each back, one gray level each
        return _planes_to_levels(
            np.stack(
                [
                    pattern_to_camera(
                        p, exp.affine_transform, shape, group.binning, _roi_offset(exp)
                    )
                    for p in pat
                ]
            )
        )
    return pattern_to_camera(
        pat, exp.affine_transform, shape, group.binning, _roi_offset(exp)
    )


def raw_display_range(planes: np.ndarray, low: float = 0.1, high: float = 99.9):
    """Display range of a raw channel: percentiles of a sample of its pixels."""
    v = np.asarray(planes).ravel()
    if v.size == 0:
        return [0, 1]
    step = max(1, v.size // 2_000_000)
    lo, hi = np.percentile(v[::step], [low, high])
    lo, hi = int(np.floor(lo)), int(np.ceil(hi))
    return [lo, hi if hi > lo else lo + 1]


def label_display_range(planes: np.ndarray):
    """Display range of a label channel: 0 to its largest id."""
    top = int(np.asarray(planes).max(initial=0))
    return [0, max(top, 1)]


def export_group(
    exp: ExperimentData,
    group: GroupData,
    out_path: Path,
    affine: np.ndarray | None = None,
    overlay_pattern: bool = True,
    include_labels: bool = True,
) -> Path | None:
    affine = exp.affine_transform if affine is None else affine
    indices = group.acquired()
    if not indices:
        logger.warning(f"{exp.name}/{group.name}: nothing acquired, no export")
        return None

    shape = group.shape
    label_names = list(group.label_names) if include_labels else []
    use_tracks = include_labels and group.has_tracks
    use_pattern = (
        overlay_pattern
        and affine is not None
        and exp.pattern_at(group.global_t(indices[0])) is not None
    )

    frames = []
    for i in indices:
        planes = []
        for c in group.channels:
            fr = group.frame(i, c)
            planes.append(
                np.zeros(shape, np.uint16) if fr is None else fr.astype(np.uint16)
            )
        for name in label_names:
            for c in group.channels:
                lb = group.labels(i, c, name)
                planes.append(
                    np.zeros(shape, np.uint16) if lb is None else lb.astype(np.uint16)
                )
        if use_tracks:
            for c in group.channels:
                tr = group.tracks(i, c)
                if tr is None:
                    planes.append(np.zeros(shape, np.uint16))
                else:
                    if tr.max() > np.iinfo(np.uint16).max:
                        logger.warning(
                            f"{exp.name}/{group.name}: track ids exceed 65535 and are "
                            "clipped in the ImageJ export; read the zarr store for exact ids"
                        )
                    planes.append(
                        np.clip(tr, 0, np.iinfo(np.uint16).max).astype(np.uint16)
                    )
        if use_pattern:
            pat = exp.pattern_at(group.global_t(i))
            planes.append(
                np.zeros(shape, np.uint16)
                if pat is None
                else pattern_to_camera(
                    pat, affine, shape, group.binning, _roi_offset(exp)
                )
            )
        frames.append(np.stack(planes))

    stack = np.stack(frames)  # (T, C, Y, X)
    n = len(group.channels)
    luts = [GRAY] * n
    ranges = []
    for c in range(n):
        ranges += raw_display_range(stack[:, c])
    k_plane = n
    for k, _name in enumerate(label_names):
        luts += [LABEL_LUTS[k % len(LABEL_LUTS)]] * n
        for c in range(n):
            ranges += label_display_range(stack[:, k_plane + c])
        k_plane += n
    if use_tracks:
        luts += [MAGENTA] * n
        for c in range(n):
            ranges += label_display_range(stack[:, k_plane + c])
        k_plane += n
    if use_pattern:
        luts.append(CYAN)
        ranges += [0, 255]

    metadata = {
        "axes": "TCYX",
        # one channel at a time; "composite" would overlay every channel on opening
        "mode": "color",
        "LUTs": luts,
        "Ranges": ranges,
    }
    kwargs = {}
    if group.interval_s:
        metadata["finterval"] = float(
            group.every_t * group.interval_s
        )  # seconds per frame
    if group.pixel_size_um:
        metadata["unit"] = "um"
        kwargs["resolution"] = (1.0 / group.pixel_size_um, 1.0 / group.pixel_size_um)

    out_path = Path(out_path)
    tifffile.imwrite(out_path, stack, imagej=True, metadata=metadata, **kwargs)
    logger.info(f"exported {exp.name}/{group.name} -> {out_path} {stack.shape}")
    return out_path


def export_imagej(
    exp: ExperimentData,
    out_dir: Path | None = None,
    groups: list[str] | None = None,
    affine: np.ndarray | None = None,
    overlay_pattern: bool = True,
    include_labels: bool = True,
) -> list[Path]:
    """Write one ImageJ hyperstack per cadence group; returns the paths written."""
    out_dir = Path(out_dir) if out_dir is not None else exp.path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, group in exp.groups.items():
        if groups is not None and name not in groups:
            continue
        path = out_dir / f"{exp.name}_{name}.tif"
        result = export_group(exp, group, path, affine, overlay_pattern, include_labels)
        if result is not None:
            written.append(result)
    return written
