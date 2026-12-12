# Troubleshooting

Problems seen while setting PyCLM up and running it, and what to do.

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| Loading the `.cfg` reports a device-interface mismatch | pymmcore was built for another interface than the DMD adapter | install the pymmcore whose second-to-last number is the adapter's interface ([Installation](installation.md)); never update the interface on a working rig without testing the DMD |
| The DMD adapter fails to load only in `pyclm run --detached` | the vendor SDK is looked for in the working folder (Mightex Polygon) | leave `device_working_dir` at its default, the Micro-Manager folder |
| The stimulation frame is dark | the camera cannot see the stimulation light, the DMD is slower than the exposure, or the light did not fire | check at the eyepiece or on a fluorescent slide first (`pyclm pulse`); then lengthen the exposure or `settle_time_seconds` |
| The light is shifted, rotated or mirrored | the affine is wrong | recalibrate; do not correct for it in a pattern method |
| "SLM buffer did not answer" in `log.log`; "late pattern(s) replaced by a blank one" in the end-of-run summary | a pattern was not ready within `slm_await_seconds` | the run showed a blank pattern rather than another experiment's; check the pattern method's speed, or raise `slm_await_seconds` |
| `late` flags that keep growing | the run cannot keep its interval | `pyclm timing` and `pyclm check` for the budget; drop experiments only in an order approved with the design (`pyclm lag`) |
| A PFS `TimeoutError` | the focus lock was not reached | read the status strings it lists; see "Focus" in the bring-up skill |
| `pyclm run` refuses to start: the microscope is in use | another run holds the lock | `pyclm watch` on that run; a lock left by a crashed run is replaced |
| The viewer says one is already open | a viewer is open on the directory | find that window, or `pyclm gui <dir> --new-window` |
| The viewer refuses an `.hdf5` file | 1.3.0 shows OME-Zarr only | `pyclm export` and `pyclm.io` still read HDF5 runs |
| A device property with a `-` in its label is not set | the label holds the separator | write it `"Device::Property"` |

When the cause is unclear, collect `log.log`, `status.json` and the
output of `pyclm check`, and open an issue on
[GitHub](https://github.com/toettchlab/PyCLM/issues).
