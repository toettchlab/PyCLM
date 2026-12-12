# Checks before light goes on cells

What runs before a run, so that a problem shows up on a slide or in a
rehearsal rather than on cells. With the plugin, Claude does these and
reports the results; each is also a command you can run yourself.

| Check | When | Command |
| --- | --- | --- |
| The files are complete and consistent | every run | `pyclm check <dir>` |
| The pattern does what was meant, on real frames | every new design | `pyclm preview <dir> <experiment> --image frame.tif` (or `--snap`) |
| The run works start to finish | every new design | a short copy of the directory on the virtual microscope, `pyclm run <copy> --dry` |
| Positions fit in the interval | new positions, mover or objective | `pyclm timing <dir>`, then `pyclm check` |
| The DMD lands where the camera sees | setup, and after the light path changes | a `full_on` and a `bar` experiment on a fluorescent slide |
| Light reaches the sample | when the microscope has a history of light-delivery problems | `pyclm pulse <dir> --experiment <name>` at the eyepiece, or a fluorescent slide |

`pyclm check` also compares the timing budget with the interval and says
how full the busiest timepoint is. `pyclm preview` outlines the part of the
field the DMD reaches and reports the lit fraction inside it.

Faults seen on a microscope, such as a light source that did not fire,
go on its note's "Check at session start" list, which Claude reads out at
the start of each session.
