# Held illumination and one experiment on several DMDs: design note

Status: written 2026-12-07 for a red / far-red condensate tool on the lab's
two-DMD rig. The tool associates under 650 nm and dissociates under 750 nm,
and needs both lights on all the time, patterned by two DMDs on one field,
interrupted only for imaging. Neither was possible: stimulation was always
a timed exposure, and an experiment drove one DMD
(docs/multi-slm-design.md, decision 1). Not yet tested at the microscope
(§4).

## 1. What a user writes

`pyclm_config.toml`:

```toml
[acquisition]
stimulation_timing = "hold"
hold_shutters = ["XCite_650", "XCite_750"]   # default: the current shutter
hold_close_for_imaging = true

[slm.DMD_650]
affine_transform = [[...], [...]]
slm_shape_h = 684
slm_shape_w = 608

[slm.DMD_750]
affine_transform = [[...], [...]]
slm_shape_h = 684
slm_shape_w = 608
```

The experiment TOML:

```toml
[stimulation]
slm = ["DMD_650", "DMD_750"]
exposure = 1          # any value > 0: stimulation on; its length is unused
save = false

    [stimulation.config_groups]
    Turret = "DMD_both"   # the light path that lets both DMDs reach the sample
```

The pattern method returns `np.stack([inner, outer])`.

## 2. Held illumination

The microscope process keeps a small state: the presets of the last
stimulation (the "lit" presets), the shutters it holds open, and whether
the light is interrupted.

1. **A stimulation** sets its presets (as before), does not expose, opens
   the held shutters and leaves them open. A new pattern at a later
   stimulation replaces the DMD image without closing them.
2. **An imaging frame** first waits for its scheduled time with the light
   on, then closes the held shutters (unless `hold_close_for_imaging =
   false`), sets the imaging presets and takes the frame.
3. **After the imaging visit** the lit presets are set again and the
   shutters reopen. The visit is over when the microscope's inbox is empty,
   or when the next frame is not due for `relight_min_wait_s` (0.5 s).
   Frames of one visit (several channels) therefore stay dark between them.
4. **A stage move** to another position closes the held shutters and
   forgets the lit presets, so nothing is relit with the old field's
   pattern; the next stimulation at the new position turns the light on.
   A position event for the same coordinates leaves the light on.
5. **The end of the run, a stop or an error** closes every held shutter
   (a `finally` around the process loop) and blanks the DMDs.

The summary line at the end of the run reports the time the light was
interrupted and the lit fraction.

Decisions:

- **No stimulation frame.** A camera exposure would end with the auto
  shutter closing the light. A stimulation's `save = true` is turned off
  with a warning, and `pyclm check` reports a method that reads the
  stimulation frame as an error.
- **Explicit shutter labels.** On a rig with one light source per DMD the
  current shutter (`Core-Shutter`) is only one of them, so `hold_shutters`
  names them. `MicroscopeCoreInterface.setShutterOpen` gained an optional
  label for this.
- **Close for imaging by default.** Harrison's first idea was to keep the
  LED shutters open and rely on the dichroic move. That is
  `hold_close_for_imaging = false`; the default closes them, because it does
  not depend on the imaging cube blocking 650 and 750 nm.

## 3. One experiment on several DMDs

- `Stimulation.slm` is a label or a list of labels; a one-item list is a
  label. Each label needs an `[slm.<label>]` table.
- The Controller builds `{experiment: [(label, shape, affine)]}` and passes
  it to the SLM buffer (`multi_slm`). The writer's `calibrations` entry is
  the first DMD's, so the HDF5 path and older readers see one affine.
- The SLM buffer splits the method's `(n, H, W)` pattern into planes, sends
  each through its own DMD's affine, and keeps the DMD images as a list with
  ids `<pattern id>:<label>`. A 2D pattern goes to every DMD (with a
  warning); missing planes are dark.
- The microscope's `slm_devices` entry is a tuple of labels, and
  `handle_update_pattern_event` sets one image per DMD. Blanking, the
  default-SLM refusal and `pattern_is_blank` work on the flattened labels.
- OME-Zarr stores each DMD image in `patterns/dmd/0` (contiguous, like grid
  tiles), the camera-space pattern as `(n, H, W)` per pattern in
  `patterns/camera/0`, and `slms` (label, shape, affine per plane) in the
  root attributes. `pattern_at(t)` returns the first DMD's image.
- Refused: DMDs of different shapes (one `patterns/dmd/0` array), HDF5
  output, and grid positions (their pattern is already a list of tiles).

## 4. Testing guide

Dry: `uv run --group test pytest tests/test_held_illumination.py
tests/test_multi_slm.py`, which include a dry run of each feature.

At the microscope, with a fluorescent slide:

1. First light on each DMD alone, then both (docs/known-issues.md 50).
2. `pyclm preview` of the two-plane pattern, then a short run with a disk
   on one DMD and a ring on the other. Image the slide in each DMD's light
   to confirm that the disk sits in the ring's hole (the two affines agree).
3. A held-light run with GFP imaging every 30 s: watch the light (or a
   power meter) to confirm it stays on between frames, goes off for each
   frame, and comes back after it; read the lit fraction in `log.log`.
4. Stop the run with Ctrl+C and with a stop command, and confirm both light
   sources are off and both DMDs dark afterwards.
