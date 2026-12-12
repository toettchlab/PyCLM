# HDF5 format-1 fixture

`exp.00.hdf5` is a run written by `HDF5WriterV1`, the HDF5 writer PyCLM had
until 1.3.0 removed it. PyCLM still reads this layout (`pyclm.io`,
`pyclm export`), and `tests/test_storage.py` checks that against this file.

It was made at commit 07c23ed with `make_experiment("exp.00", every_t=2,
stim_every_t=1, binning=2)` (stimulation not saved), a 16 x 16 camera ROI
binned to 8 x 8, and four timepoints: a DMD pattern of 5s (12 x 10) at every
step and a 545 frame filled with `t + 1` at t = 0 and 2.
