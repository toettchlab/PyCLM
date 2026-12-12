"""Frame writers: the OME-Zarr layout (format 2).

PyCLM 1.3.0 removed the HDF5 (format 1) writer; ``pyclm.io`` still reads
format-1 files.
"""

from .base import (
    PATTERN_POLICIES,
    STORAGE_FORMATS,
    CadenceGroup,
    FrameWriter,
    cadence_groups,
    image_shape,
)
from .ome_zarr import OMEZarrWriter


def make_writer(
    storage_format: str = "ome-zarr", pattern_policy: str = "on_change"
) -> FrameWriter:
    if storage_format == "hdf5":
        raise ValueError(
            "PyCLM 1.3.0 no longer writes HDF5; use the ome-zarr format "
            "(pyclm.io still reads HDF5 runs)"
        )
    if storage_format == "ome-zarr":
        return OMEZarrWriter(pattern_policy=pattern_policy)
    raise ValueError(
        f"unknown storage format {storage_format!r}; expected one of {STORAGE_FORMATS}"
    )


__all__ = [
    "PATTERN_POLICIES",
    "STORAGE_FORMATS",
    "CadenceGroup",
    "FrameWriter",
    "OMEZarrWriter",
    "cadence_groups",
    "image_shape",
    "make_writer",
]
