---
name: pyclm-run
description: Start a PyCLM run on the microscope, follow it, tell the person about flags, and chain the next step - with `pyclm run --detached`, `pyclm watch` and `--then`. Use when an experiment directory is ready and the person wants it run, asks how a run is going, wants runs back to back or overnight, or wants a run paused or stopped.
---

# Run an experiment and follow it

This skill starts from an experiment directory that `pyclm check` passes
(`pyclm-design-experiment` makes one, here or ahead of time). It does not decide whether the run
may go ahead: the lab's rule for that is in `lab.md` ("Approval before
running on cells"). Follow that rule. With no lab context, the person
asking for the run is the approval.

## Which PyCLM is this?

First, `pyclm --version` (PyCLM before 1.2 has no `--version`; then
`python -c "import importlib.metadata as m; print(m.version('closed-loop-microscopy'))"`
with that environment's Python) and `pyclm run --help`. This skill is
written for PyCLM 1.3 or later. With 1.2, runs work (`run --detached`,
`watch`, the run lock and the run record) but `pyclm pick`, `timing`,
`pulse` and `lag` do not exist and `run --detached --gui` does not open the
viewer: tell the person, recommend updating, and until then scout and pick
by hand, open the viewer with `pyclm gui <dir>`, and leave out the rest.
With a PyCLM older than 1.2:

- Tell the person which version you found and where (the full path of
  the `pyclm` you ran), and that it has no `--detached` or `watch`.
- Recommend installing 1.3 or later in its own folder
  (`pyclm-microscope-bringup`, step 1), not over an environment another
  project uses. Do not upgrade an install you did not make.
- Do not start a run as a hidden background process to make up for a
  missing `--detached`. If the person wants to run on the old version
  anyway, run it in a terminal they can see, with
  `PYTHONUNBUFFERED=1` and its output in a log file. Follow it by reading
  `status.json` and `log.log` in the directory, not its printed output.
  Tell them that closing that terminal stops the run.

## The decisions log

Keep `<session folder>/decisions.md` from the first exchange: one line per
entry, appended as it happens, never rewritten afterwards.

```
- 14:08 decision: approved positions B7.1-B7.3 ("Approve the positions.")
- 14:12 question: asked the bar speed, dose and cadence in one message
- 14:20 by hand: person focused well B7 in Micro-Manager
- 16:40 decision: stopped b.02 early ("stop the 120 one, it's drifting")
```

- **decision**: every choice the person made that the lab's rules or the
  design skill put to them (positions, design, starting, stopping or
  dropping fields, leaving data out, changing a running experiment), with
  their own words in quotes.
- **question**: each question you asked them, in a few words.
- **by hand**: each step the person did themselves (focus, sample,
  Micro-Manager, a fix you could not make).

Local time, no commentary. `pyclm-close-session` copies it into the
session record.

## The first run of a project

A project's first run on this scope asks two questions that later runs do
not. Ask each once, write the answer in the project pointer
(`pyclm_project.md`, "Choices"), and from then on say which answer a run
uses instead of asking again.

- **ImageJ stacks.** "Should runs in this project also write ImageJ TIFF
  stacks when they end? The default is no: the OME-Zarr stores hold the
  same frames, and `pyclm export <dir>` writes the stacks later from any
  finished run." If yes, set `[output] export_imagej = true` in the
  project's copy of `pyclm_config.toml`. The stacks are written after the
  run has freed the microscope, so they never hold up the next run.
- **Imaging light on the tool.** Only if the person chooses a scout or
  field pick (both optional, see "Fields"), before the first one:
  "Scouting images the sample with <channels, exposure, light source>.
  Some light-sensitive tools are activated by imaging light. Is that a
  concern for these cells, and if so, which channel and how short an
  exposure is safe?" Name the actual channels and exposures. If the
  person is unsure, scout with the dimmest channel that shows the cells.

## 0. A plan made ahead of time

People often design on their own computer and run on the scope later. A
plan is a folder: the experiment directory (or several), with its TOMLs,
and optionally a short plan note and a `pyclm_project.md` pointer. When a
session on the microscope PC starts in such a folder, or the person says
"run the plan in this folder":

1. Read the plan note and the pointer, and say in two lines what the plan
   is and which directories it runs, in what order.
2. Replace what only the scope can know: `pyclm_config.toml` from this
   microscope (its note says where), and today's positions (below,
   "Positions, focus and plate maps"). A plan's own copies of these are
   placeholders; never run with them.
3. `pyclm check` each directory against this scope (`--mm-config` if the
   `.cfg` is not the config's). Presets and pixel size are the usual
   mismatches between a plan and a scope.
4. Then step 1 below. Anything the check changed from the plan goes into
   the summary, so the go-ahead covers it.

## Positions, focus and plate maps

Ask before using a plate map or a stored focus. The person may want the
well that is in focus right now, and finding wells for a new map needs
their help. Ask once per session: after the person has answered, later
runs in the same session reuse that answer, and you say which map and
focus a run uses. A map written in this session (from another program's
plate files, say) still gets the question before its first use.

**Plate maps.** `microscopes/<name>/plates/<format>.toml` in the lab
context holds where one vessel format's wells sit on this stage (two
corner well centers, the pitch) and its focus (z, lock offset), plus a
`[[confirmed]]` entry for each session that found a well where the map
put it (the template's `plates/example-96well.toml` has the fields).

- Ask which vessel is on the stage, if nobody has said.
- No map for it: ask "I can't find a <format> plate map for this scope.
  Would you like to help set up a calibration?" Setting one up needs the
  person to put one well in focus (or two, far apart, for the rotation)
  and say which wells they are. If they would rather use the well in
  focus now, use the stage's current position and make no map.
- A session writes a map directly, without a proposal, when it knows
  enough: the format (a 96-well and a 6-well plate both have a B3) and
  which well each reference position is. If either is a guess, ask, or
  make no map. A vessel format the lab will not use again needs no map.
- A map exists: go to the well the experiment needs only once the person
  has agreed (the focus question below), snap with no DMD light, and if
  the well is where expected add a `[[confirmed]]` entry (date, well,
  offset found minus predicted, z).
- Rely on the map once it has two or more confirmations from different
  days with offsets under a tenth of the pitch. Until then, check one
  well against it before placing fields, and say so.
- If the map is off (a well not where predicted by more than a quarter
  of the pitch), do not correct it silently: say so, find the well with
  the person, and write a new map dated today.

**Focus.** When a plate map or the microscope note has a z and lock
setting from a previous session, ask, as one question with choices:

> I have a height map stored from a previous session. Would you like me
> to reuse the z drive and PFS settings?
> 1. Yes, use the previous settings.
> 2. No, the sample is in focus right now.
> 3. No, open Micro-Manager so I can get the cells in focus.
> 4. Something else (say what).

Name the lab's focus lock in place of "PFS". For 1, set z and the lock,
engage it, snap and look at the frame; if it is not in focus, say so and
offer 3. For 2, read x, y, z and the lock offset from the stage and use
them. For 3, open Micro-Manager yourself (`launcher\Start-MicroManager.bat`
in the lab context, or the program the note names) and ask the person to
focus; when they close it, read x, y, z and the lock offset from the
stage. With nothing stored, ask whether the sample is in focus now or
Micro-Manager should be opened. The GUI and PyCLM cannot hold the
hardware together, so never open it while a run is going, and close
nothing the person has open.

**Fields.** Scouting is an offer, never a required step. Ask how the
person wants to choose fields, and make clear that a scout is optional:
"How should we choose positions? I can scout a grid around the well
center and propose fields (this images the sample first), or use
positions you give me, for example a couple of random fields or the
spot you already have in focus." If the person already has positions,
or wants a few fields placed by hand or at random, take them as given
(write them with `pyclm.directories.write_position_list`) and go to
step 6. On an oil (or water) immersion objective, offer to keep all of
a run's positions in one well: crossing between wells drags the oil
and can cost the focus lock, and staying in one well keeps visits short. Say which wells or conditions that rules out, and let the person
choose.

When the person wants a scout, it is an ordinary run; nothing needs
inventing:

1. A directory with one imaging-only experiment (`[stimulation] exposure
   = 0`), `steps = 1`, and a grid of positions around the well center:
   tiles one field apart less about 5 % overlap, named
   `<well>.r<row>c<col>` so the person can name a tile. Write the
   positions with `pyclm.directories.write_position_list`, never by hand.
2. `pyclm run <scout> --detached`, then `pyclm stitch <scout> --every-s 5`
   for a live overview (`stitched/overview.png`).
3. The overview is only right if the camera-to-stage orientation is
   known (`pyclm-microscope-bringup`, "Camera to stage"; `RIG.md`). If it
   is not, say so, pass `--orientation` from `RIG.md`, and do not guess
   it from a sparse scout.
4. `pyclm pick <scout> --n <well>=<n> ... --channel <channel>` proposes
   fields: it blurs one channel of the scout (no segmentation), keeps tiles
   covered by tissue (`--min-confluence`, 0.9), prefers tiles of typical,
   even density, and keeps fields `--min-gap-um` (300) apart. It writes
   `picks/picks.png` (the stitched scout, picks outlined and numbered,
   sparse tiles dimmed), `picks.csv` and `tiles.csv`. Put `picks.png` on
   the Positions page (`pyclm-session-pages`) and ask the person to confirm
   or change the picks. When a well comes up short, say how many and offer
   choices (the person adds picks, the rules change, or fewer fields); never
   relax the rules yourself.
5. Picked tiles keep their grid stage positions, so a pick needs no
   conversion. Write them as the experiment's `PositionList.pos`.
6. With the positions written, `pyclm timing <dir>` visits each one with
   the configured mover, with no light, and records how long a visit takes.
   `pyclm check` then adds that time to its timing budget and prints how
   full the busiest timepoint is. Run it before proposing how many fields
   fit in the interval, and again after a change of mover or objective.

## 1. Before light goes on cells

Say these in a few lines, then wait for the go-ahead the lab's rule asks
for:

- what runs: experiments, positions, pattern methods, light channel;
- how long: timepoints x interval, plus `setup_time_seconds` and any
  `start_delay_seconds`; when it should end, in the person's local time;
- where the data go and roughly how big (positions x channels x
  timepoints x frame size);
- what `pyclm check` warned about, if anything.

If the lab context has a microscope note, read its "Check at session
start" list out first; a known fault (a light source not firing, a stage
error) changes the plan.

Only when the microscope note records light-delivery problems (a light
source, shutter or DMD that has failed before, including light lost during
a run), confirm the light reaches the sample before the first run of the
session: `pyclm pulse <dir>
--experiment <name> --position <unused field>` fires whole-field then bar
pulses through the DMD while the person watches at the eyepiece (or the
camera images a fluorescent slide). Pick a position no experiment uses.
Tell the person it is about to start and ask what they saw.

Then rehearse on the virtual microscope if nobody has yet. A dry run
takes as long as the real one and writes into the directory, so rehearse
on a copy: copy the directory, set `steps` to 3 and `interval_seconds` to
a few seconds in the copy's schedule, and `pyclm run <copy> --dry`. It
catches method errors and files the run cannot read in a minute; timing
is checked by `pyclm check`'s timing budget, not by the short copy.

## 2. Start it detached

```bash
pyclm run <dir> --detached --gui
```

Always `--detached` when you start the run: an agent's shell, its process
tree, or the terminal can be closed without stopping the run. The command
checks the directory, starts the run in its own process, prints its process
id and writes `detached.json` and `detached.log`. `--gui` opens the live
viewer on the person's screen in a process of its own as well (output in
`viewer.log`); it shows the run's outputs as soon as they exist. Leave
`--gui` out only when the person said not to open windows, or the PC has
no screen (a remote session nobody watches).

- If it refuses because the microscope is in use (a lock held by another
  run, in PyCLM versions with the run lock), say who holds it; never use
  `--force` to take it unless the person who holds it agrees.
- On Windows, if it says the terminal's job object would not let it go,
  the run survives the window closing but not the job. For a run that must
  survive anything, start the same command from a Windows scheduled task,
  and tell the person.

Within two minutes, check that it is acquiring:

```bash
pyclm watch <dir> --once
```

`no_status` right after the start is normal during setup
(`setup_time_seconds`), and `status.json` shows no acquired timepoint
until the first one ends. A `stopped` flag means the process exited: read
the end of `detached.log` and `log.log` and tell the person.

The viewer is read-only and only one opens per directory: if the person
closed it, `pyclm gui <dir> --detached` opens it again, and asking twice
does not stack windows. Never start the viewer in a loop to test it; to
see what it shows, take a snapshot instead, which opens no window:

```bash
pyclm gui <dir> --snapshot view.png [--position <name>] [--t <timepoint>]
```

When you build or start a run, write `<dir>/viewer.toml` from the
design: a name for each position (well and condition, since labels are
often numbers) and, when the plate map is known, each well as a circle in
stage µm (documentation/command_line.md, "The live viewer"). If stage x
falls as the column number rises on this microscope, set `[view] flip_x =
true` so the minimap reads like the plate (the lab context's microscope note
says which). Check it with
`--snapshot view.png --whole-window`. The open viewer picks up changes.

Tell the person things through the viewer as well as the thread: when you
notice something at a timepoint or position (focus lost, a field dropped,
a setting changed, an unlit control), add a `[[notes]]` entry to
`viewer.toml` with `text`, and `position` and `t` (or `t` to `until_t`)
where they apply. The viewer marks it on the timeline and minimap and
writes it on the image. A `SATURATED` line on the image or in the status
bar means clipped pixels: tell the person, and do not change the exposure
or gain of a running run without their word.

When the person wants to see something the viewer does not show (a mask,
a ratio, the cells a method picked), write `<dir>/viewer.py` with an
`@layer` function (`from pyclm.gui.custom import layer`; it gets the frame
and returns a 2D array; documentation/command_line.md, "The live
viewer"), check it with a snapshot, then ask the person to close and
reopen the viewer. A function that fails is shown in the viewer's status
bar and never touches the run.

Make the Running page (`pyclm-session-pages`) once it is acquiring, and
rebuild it at each check. When positions are picked for a run, make the
Positions page before asking for them to be approved. Pages only show the
run; nothing on a page controls it.

## 3. Follow it

Start one watcher per run, in the background, and leave it running:

```bash
pyclm watch <dir> --images
```

It writes `watch/flags.json` every minute and appends to
`watch/flags_log.jsonl`. When the person asks how the run is going, read
`status.json` (timepoint, lateness, errors) and `watch/flags.json`, and
answer in two or three lines: timepoint of total, on time or how late, any
flags since the last answer. Rebuild the Running page with the same check.

How the person hears about a flag while they are away is the lab's
choice (`lab.md`, "Notifications"); it is usually a command for
`--on-flag`, which gets the path of `flags.json` as its last argument.
PyCLM sends no messages itself. Do not invent a notification channel; ask
if `lab.md` says nothing. When the session is under Remote Control and
the person asks to be notified ("tell my phone if a field loses focus"),
Claude Code's own push notification to the Claude app is a channel: keep
the watcher's flags in view (a background monitor on
`watch/flags_log.jsonl`) and send one push per new flag of the kind
asked for, with the flag and timepoint. It reaches the phone only while
this session stays open.

What each flag means and what to look at:

| Flag | First thing to look at |
| --- | --- |
| `stale`, `stopped` | the end of `detached.log`, then `log.log` |
| `late` | `log.log` timing lines; too many positions for the interval? |
| `acquisition_error`, `process_error`, `log_error` | the new `ERROR` lines in `log.log` |
| `dropped_frames` | disk space and write speed of the data drive |
| `brightness`, `saturation`, `focus` | the newest frames in `pyclm gui`; the focus lock |

A flag is information for the person, not a reason to act. Report it with
the evidence (the log line, the frame, the timepoint) and keep the run
going unless the person decides otherwise. The image thresholds are
starting points: a pattern that dims or brightens the field on purpose
trips them, and saying so once is enough.

### When a run falls behind

`late` flags that keep growing mean the run cannot keep its interval. What
may be dropped is the researcher's decision, made before the run: ask for
an order of experiments that may be stopped (and which never may, such as
unlit controls) when the design is approved, and write it in the session
notes. With that order, start beside the watcher:

```bash
pyclm lag <dir> --order <exp> <exp> ...          # report only
pyclm lag <dir> --order <exp> <exp> ... --act    # only if the lab's rule and the person allow it
```

It stops one experiment at a time, only while the lag keeps growing over
several intervals, and logs each decision to `watch/lag.jsonl`. Without
an approved order, report the flag and keep the run going.

## 4. Pause, change, stop

Runs are steered through command files, which the run polls between
timepoints (`documentation/command_line.md`, "Commands to a running
experiment"):

```python
from pyclm.commands import write_command

write_command("<dir>", {"command": "pause"})  # resume, stop_run, set_*, set_pattern
```

`stop_run` ends after the current timepoint and keeps everything
acquired. Send `pause`, `stop_run` or a change only when the person asks
for it, and say what you sent; `status.json` shows `paused` or
`stopping` once it has been read. Never kill the run's process.

## 5. Back to back and overnight

`--then` runs one command once the run says it is done and its files have
settled for 30 s:

```bash
pyclm watch <dir_1> --images --then "pyclm run <dir_2> --detached"
```

- Check every directory in the chain with `pyclm check` (and a dry run)
  before the first one starts; nobody is there to fix the second.
- The lab's approval rule covers each run in the chain: show the whole
  chain at once, so one go-ahead can cover it if the rule allows.
- For an export or a copy after the last run: `--then "pyclm export
  <dir> --movies"` or `--then "pyclm pack <dir> <destination>"`.
- Write the chain down (which directories, in what order, started when)
  in the session's notes, so a later session can see what was planned.

## 6. When it ends

- `status.json` says the run is done; `pyclm watch` says so at its next
  check, up to `--every-s` (60 s) later.
- Tell the person: timepoints acquired of planned, any flags, where the
  data are.
- Offer a preview movie: `pyclm export <dir> --movies` (one MP4 per
  experiment, the light pattern as a cyan overlay, never cropped). Movies
  are 8-bit with a contrast stretch: for looking, not measuring.
- ImageJ stacks only if the project chose them (above); otherwise offer
  `pyclm export <dir>` when someone wants to open the data in Fiji. The
  stacks hold the raw counts; colors and display ranges are display
  settings only.
- When the last planned run of the session has ended, use
  `pyclm-close-session` before the person leaves; do not wait to be asked.
  The start-of-session note lists runs that ended without a session record.
