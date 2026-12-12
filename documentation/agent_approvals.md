# What you approve

Claude proposes; you decide. Light goes on cells only after the approval
your lab asks for, and choices that change the science stay with you. Your
lab writes its own rule in the lab context's `lab.md` ("Approval before
running on cells"); with no lab context, asking for a run is the approval.

## Decisions that stay with you

| Decision | When Claude asks |
| --- | --- |
| Which conditions are tested (speeds, doses, drugs) and which are controls | while designing |
| How many positions each condition gets | while designing |
| The final positions of a run | on the Positions page |
| The design, and starting the run | on the Design page |
| Which experiments may be stopped if a run falls behind, and which never | with the design |
| Stopping, pausing or changing a running experiment | when you ask, or with a flag |
| Leaving a position or run out of an analysis | always |
| Admin-only items in `lab.md`: calibration, installs, light power limits | refers you to an admin when you are not one |

Each question comes with a few sentences of the context that matters for
it. A long list of small approvals trains people to approve without
reading, so Claude keeps each one short and about one decision.

The first time in a project, Claude also asks whether imaging light could
activate the tool (before any scouting), and whether runs should write
ImageJ stacks. It records both answers in the project and does not ask
again.

## What Claude does on its own

Building experiment files, `pyclm check`, `pyclm preview`, rehearsals on
the virtual microscope, timing visits without light, watching a run,
reporting flags, exporting, packing and writing records. A flag from
`pyclm watch` is reported with its evidence and never stops a run by
itself.

## The record of your decisions

During a session Claude keeps `decisions.md` in the session folder: one
line per decision you made, with the time and your own words; each
question it asked; and each step you did by hand (focusing, moving the
sample, a fix in Micro-Manager). At the end it writes them into
`session_record.md` in every run directory of the session, with counts,
next to `run_record.json`. A run that ended without a session record is
listed at the start of the next session.
