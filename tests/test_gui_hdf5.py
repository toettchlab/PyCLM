"""The viewer opens OME-Zarr outputs only; HDF5 runs are refused (PyCLM 1.3.0)."""

import os
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# skipped where napari or Qt cannot load (see test_gui_widgets.py)
pytest.importorskip("qtpy.QtWidgets", exc_type=ImportError)
pytest.importorskip("napari", exc_type=ImportError)

from pyclm.gui import gui_controller

HDF5_FIXTURE = Path(__file__).parent / "resources" / "hdf5_format1" / "exp.00.hdf5"


def test_viewer_refuses_hdf5_outputs(tmp_path):
    path = tmp_path / HDF5_FIXTURE.name
    shutil.copy(HDF5_FIXTURE, path)

    with pytest.raises(ValueError, match="does not open HDF5"):
        gui_controller._open_output(path)
    # a directory of HDF5 runs is refused, not watched for new outputs
    with pytest.raises(SystemExit, match="does not open HDF5"):
        gui_controller.main([str(tmp_path)])
    with pytest.raises(SystemExit, match="does not open HDF5"):
        gui_controller.main([str(tmp_path), "--src", f"{path}:imaging_545/545"])
