# `pyclm_config.toml`

*With the plugin, Claude writes and checks this file during microscope setup
([Setting up a new microscope with Claude](agent_microscope_setup.md)); this
page is the reference it works from.*

One file per microscope: the Micro-Manager configuration, the DMD
calibration, how the stage moves, and how data are written. PyCLM looks for
it in the experiment directory, then in the working directory, or takes it
from `--config`. A name with a label, `pyclm_config.<label>.toml`, is found
the same way; a directory may hold only one. `pyclm check` reports every
problem in it.

## A commented example

Place a `pyclm_config.toml` in the experiment directory, or pass it with `--config`. PyCLM searches the experiment directory first, then the working directory.

```toml
# Absolute path to your MicroManager .cfg file
config_path = "C:/Program Files/Micro-Manager-2.0/MyScope.cfg"

# SLM (DMD) pixel dimensions [height, width]
slm_shape_h = 1140
slm_shape_w = 912

# Affine transform from camera pixel coordinates to SLM pixel coordinates.
# This is a 2x3 matrix [[a, b, tx], [c, d, ty]].
# Obtain it by running the MicroManager Projector plugin calibration.
affine_transform = [[-0.29, -0.002, 939.9], [0.004, -0.579, 1505.2]]

# Optional. MicroManager focus (Z) device selected at startup. Default "ZDrive".
focus_device = "ZDrive"

# Optional. How the stage moves to a position: "basic" (default; XY then Z),
# "pfs" (Nikon Perfect Focus: move, apply the position's PFS offset, wait for
# the lock), "pfs_keep" (as "pfs", but while the lock holds at the same offset
# only XY moves and the lock is waited for; faster), or
# "package.module:ClassName" for your own PositionMover. `pyclm timing <dir>`
# measures a visit with the configured mover.
# `pyclm run` reads this; a mover passed to run_pyclm() in code takes precedence.
position_mover = "pfs"

# Optional. Seconds to wait after the hardware reports ready, before each snap.
# Default 1.0. Lower it on a fast, stable stage; it is paid once per acquisition.
settle_time_seconds = 1.0

# Optional. Seconds the microscope waits at a stimulation for the experiment's
# pattern. Default 5.0. When none arrives in time, the experiment's current
# pattern stays on the DMD, or a blank one if the DMD shows another experiment's.
slm_await_seconds = 5.0

# Optional. Default false: a config group already at the preset a frame needs
# is not set again (each setConfig waits for the hardware, 30-170 ms even when
# nothing moves). Set true to set every group before every frame, for a device
# that changes state behind Micro-Manager's back. A frame with
# [device_properties] makes the next frame set every group again.
reapply_config_groups = false

# Optional. Camera ROI [x, y, width, height] in unbinned pixels, set when a run
# (or `pyclm preview --snap`) starts. The DMD usually lights only part of the
# field: `pyclm check` prints the region it covers and suggests it here, so
# that every pixel imaged can be stimulated. Omit to leave the camera as it is.
# The affine above stays calibrated in the full frame; PyCLM composes the offset.
camera_roi = [256, 128, 1536, 1792]

# Optional. Default true: MicroManager initializes device adapters in parallel
# threads. false initializes the devices one at a time, in the order of the .cfg,
# for adapters that share a vendor library which is not thread-safe (two DMDs of
# one vendor, for example).
parallel_device_initialization = true

# Optional. The working folder while MicroManager loads the devices. Some
# vendor adapters (the Mightex Polygon) look for their SDK folder in the working
# folder. By default PyCLM loads the devices from the MicroManager folder, as
# the MicroManager GUI does, whatever folder the run was started in; "." keeps
# the run's own working folder, a path (relative to this file) uses another.
# device_working_dir = "C:/Program Files/Micro-Manager-2.0"

# Optional. Your own pattern / segmentation / tracking methods: Python files
# (relative to this file) or module names. Each method class they define is
# available by its `name` in the experiment TOMLs, to `pyclm run`, `check`
# and `preview` alike. See [Custom pattern methods](custom_pattern_methods.md).
methods = ["my_patterns.py"]

# Optional. How the microscope spends its time per frame. The first three are
# off by default; try them on your rig and keep the ones that hold up (the log
# ends each run with a line of what they saved).
[acquisition]
settle = "every_frame"         # or "after_move": wait settle_time_seconds only for
                               # the first frame after a stage move
camera_capture = "snap"        # or "sequence": a one-image sequence acquisition
                               # instead of snapImage (faster on some cameras)
stimulation_timing = "camera"  # or "shutter": a stimulation whose frame is not saved
                               # ([stimulation] save = false) and that no method reads
                               # is the shutter held open for the exposure, no camera;
                               # or "hold": see "Light held on between frames" below
reapply_camera_settings = false  # true: set exposure and binning before every frame
# hold_shutters = ["XCite_L", "XCite_R"]  # "hold" only: the shutters kept open
# hold_close_for_imaging = true           # "hold" only: close them for imaging frames

# Optional. How data is stored and exported.
[output]
format = "ome-zarr"          # the only format written
pattern_policy = "on_change" # ome-zarr only: store each distinct pattern once ("on_change"),
                             # only at timepoints with a saved imaging frame ("imaging"),
                             # or not at all ("none"); stored in camera and DMD coordinates
export_imagej = false        # true: write ImageJ hyperstacks next to the data after the run

# Optional. More SLMs (DMDs) than MicroManager's default one: a table per device,
# named by its MicroManager device label, with its own calibration. An experiment
# sends its pattern there with `slm = "DMD2"` in [stimulation]; see "More than one
# DMD" below.
[slm.DMD2]
affine_transform = [[0.55, 0.006, 188.8], [-0.015, 1.11, 81.2]]
slm_shape_h = 684
slm_shape_w = 608
```

By default (`format = "ome-zarr"`) each experiment is written as an
[OME-Zarr](https://ngff.openmicroscopy.org/) store (`<experiment>.zarr/`) that
Fiji, napari, QuPath and plain Python (`zarr`, `dask`) open directly, with one
image per acquisition cadence so channels imaged every N timepoints never show
blank frames, segmentation as NGFF labels, DMD patterns stored once per
distinct pattern, and a `frames.parquet`/`frames.csv` table of every frame and
stimulation event. Whichever format is used, `pyclm.io.open(path)` reads it
and `pyclm export` (or, with `export_imagej = true`, the run itself) produces ImageJ stacks. See
[Data format and export](data_format.md) for the full description.

With `stimulation_timing = "shutter"` the light is on for the exposure
plus however long the shutter takes to open and close, whereas a camera
exposure keeps the auto-shutter open for the camera's own overhead too, so
the dose per stimulation can change. On the lab's rig the shutter timed
the light much more consistently than a snap, which leaves the light on
for as long as the camera takes. Measure the dose with a power meter (or
compare responses) before switching an experiment series over, so its
results stay comparable. The shutter is
Micro-Manager's current shutter (`Core-Shutter`), the one the stimulation's
config groups select.

## Every key

Generated from the schema (`pyclm.schema`) at build time, so it matches the
code. Unknown keys are errors.

```{pyclm-schema} PyclmConfig
```

`[acquisition]`:

```{pyclm-schema} AcquisitionConfig
```

`[output]`:

```{pyclm-schema} OutputConfig
```

`[hooks]`:

```{pyclm-schema} HooksConfig
```

`[slm.<label>]`:

```{pyclm-schema} SlmConfig
```

## Light held on between frames

Some optogenetic tools need light all the time, not a pulse per
timepoint. With `stimulation_timing = "hold"` a stimulation does not
expose anything: it sets the stimulation's presets, its pattern is already
on the DMD, and the light is switched on and left on. Before each imaging
frame the held shutters close (`hold_close_for_imaging = false` leaves them
open and relies on the imaging presets, a dichroic or turret move, to keep
the stimulation light off the sample) and the imaging presets are set. Once
the imaging visit is over, which is when nothing else is queued or the next
frame is not due for half a second, the last stimulation's presets come
back and the shutters open again. A new pattern at the next stimulation
replaces the DMD image without switching the light off.

- `hold_shutters` names the shutter devices to keep open, for example the
  light source of each DMD. Empty: the current shutter (`Core-Shutter`) the
  stimulation's presets select.
- No stimulation frame is taken: set `save = false` in `[stimulation]`
  (`pyclm check` says so), and a method cannot read the stimulation frame.
- The light is on only while the stage is on the field. A stage move to
  another position closes the held shutters until the next stimulation
  there, so for constant light run one position per run. `pyclm check`
  warns when a held-light run has more than one position.
- The end of the run, a stop and an error all close the held shutters and
  blank the DMDs. The run's summary line in `log.log` reports how long the
  light was interrupted and the lit fraction of the run.

## Commands before and after every run

`[hooks]` runs the rig's own commands around each hardware run, without a
watcher or wrapper script:

```toml
[hooks]
on_start = ['python "C:\rig\tools\cam_keep_cold.py" --wait']
on_exit = [
    'python "C:\rig\tools\all_off.py" --no-dmd',
    'python "C:\rig\tools\cam_keep_cold.py"',
]
timeout_seconds = 300   # per command
run_on_dry = false      # dry runs skip the hooks unless true
```

- `on_start` runs before the microscope is loaded. A command that fails or
  times out stops the run.
- `on_exit` runs after the microscope's devices are released (so a command
  can open the camera or a port), however the run ended: finished, stopped,
  an error or Ctrl+C. A failing command is logged and the next one runs.
- Commands are full command lines, run through the shell in the directory of
  `pyclm_config.toml`. Use absolute paths for scripts that expect their own
  working directory. Each gets `PYCLM_RUN_DIR`, `PYCLM_HOOK` and, for
  `on_exit`, `PYCLM_OUTCOME` (`finished`, `stopped`, `crashed`,
  `interrupted`) in its environment, so a script can act on how the run
  ended.
- Output goes to `log.log`; each command's exit code and time go to
  `run_record.json` under `hooks`.
- Nothing runs when the process is killed outright or the computer loses
  power. Put the steps that make the rig safe in `on_start` as well, so the
  next run cleans up after one that died.

If your microscope has no SLM, set the shape to the physical DMD resolution anyway — PyCLM will skip hardware calls when no SLM device is detected.

## More than one DMD

The top-level `affine_transform` and `slm_shape_h` / `slm_shape_w` describe
MicroManager's default SLM device (`Core-SLM`). Every further DMD gets an
`[slm.<label>]` table, named by its MicroManager device label, with its own
affine and shape, calibrated the same way (unbinned, full camera frame).
An experiment chooses its DMD in its TOML:

```toml
[stimulation]
slm = "DMD2"        # omit for MicroManager's default SLM
exposure = 100

    [stimulation.config_groups]
    Channel = "DMD2_405"   # the preset that routes that DMD's light source to the sample
```

One experiment usually drives one DMD, and two experiments of one run can
drive two. An experiment can also drive several DMDs at once, for example
two wavelengths patterned on one field:

```toml
[stimulation]
slm = ["DMD_650", "DMD_750"]   # one [slm.<label>] table each
```

Its pattern method then returns one plane per DMD, an `(n, H, W)` array in
camera coordinates with plane k going to the k-th label, and each plane goes
through its own DMD's affine. A 2D pattern goes to every DMD. The DMDs must
have one shape, the output must be OME-Zarr, and grid positions are not
supported. The store records each DMD's label, shape and affine as `slms`
in its attributes; each pattern's DMD images are stored one after the other,
with ids `<pattern id>:<label>`, and the camera-space pattern keeps its
planes. A table for MicroManager's default SLM is accepted when every
experiment names its SLM (otherwise PyCLM refuses to start, as below).
The stimulation's config groups do everything else the second light path
needs (its light source as `Core-Shutter`, mirrors, filters), as for a single
DMD. All DMDs in use are blanked when a run starts and ends, and each
experiment's data records the shape and affine of its own DMD.

Three things to get right in the `.cfg`:

- **Name the default SLM.** MicroManager makes the SLM device loaded last
  its default. Add `Property,Core,SLM,<label>` after the devices, so that the
  experiments without `slm` use the DMD you mean. PyCLM refuses to start
  when an `[slm.<label>]` table names the default SLM while other experiments
  rely on the default.
- **Initialization order.** If both DMDs are driven through one vendor
  library, set `parallel_device_initialization = false` and load the devices
  in the order the library needs.
- **One adapter instance per device.** Some adapters can open only the first
  device of their kind, or keep their serial port in a variable all their
  devices share; MicroManager then needs a second copy of the adapter under
  another library name. `pyclm check` only verifies that a device of each
  label exists.
