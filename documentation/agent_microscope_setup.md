# Setting up a new microscope with Claude

Say *"Set up PyCLM on this microscope"* (or, to aim for a first real run
the same day, *"Set up PyCLM on this microscope and run an experiment
today"*). Claude works through the steps below in order and checks each
one before the next. [First-time setup](first_time_setup.md) is the same
work by hand.

## Before the day

These can be done the day before, and save the first hour:

- Claude Code installed and signed in on the microscope PC, the plugin
  installed, and `python` on the `PATH` ([Using PyCLM with Claude
  Code](agent_skills.md)).
- Micro-Manager opens the `.cfg` you use, with the imaging channels and
  the light path to the DMD as presets.
- The name of the DMD's Micro-Manager device adapter. It decides which
  pymmcore version PyCLM needs.
- A fluorescent slide for calibration and first light.

## What Claude does, and where you come in

| Step | What happens | Where you come in |
| --- | --- | --- |
| Inventory | camera, DMD, stage, focus lock, light sources, objectives | answer what it cannot read from the `.cfg` |
| Install | PyCLM in its own environment, pymmcore matched to the DMD adapter's device interface | admin rights, if the lab needs them |
| Micro-Manager configuration | `pyclm check --mm-config` checks presets and pixel sizes | confirm the pixel size for each objective |
| Calibration | camera-to-DMD affine (Projector plugin, or a spot grid on the slide when the plugin fails); camera-to-stage orientation | put the slide on the stage and focus |
| First light | a whole-field pattern lit edge to edge, then a bar moving the right way | look at the result, or at the eyepiece when the camera cannot see the light |
| Focus | the position mover (`basic`, `pfs`, `pfs_keep`) and a timed visit to each position (`pyclm timing`) | |
| Record | a microscope note in the lab context: calibration, checks that work on this rig, known faults | an admin accepts it |

Calibration and anything else in `pyclm_config.toml` are admin decisions
in the default `lab.md`.

The microscope's file is described on [`pyclm_config.toml`](pyclm_config.md);
problems that come up during setup are on [Troubleshooting](troubleshooting.md).
