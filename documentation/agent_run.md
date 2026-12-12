# A run, step by step

```{figure} imgs/plugin/six_steps.svg
:alt: The six steps of a run

The six steps of a run, and where you come in.
```

The exchanges below follow an illustrative bar-speed experiment. The last
section is a real run.

## 1. Describe

Say what you want in plain words. Claude reads the lab and microscope notes,
and fills in the rest from them and from earlier runs. If something it
cannot know is missing (the pattern, the dose, the timing or the controls),
it asks, usually in one message. It proposes values; you decide.

```{admonition} You
:class: chat-you
I have optoEGFR cells in wells B2-C4, and I want to compare moving bars of
light ranging from 15 to 120 µm/h. Do 3 replicates per bar speed and image
one dark position per well.
```

```{admonition} Claude
:class: chat-claude
I'm setting up a directory for today's bar experiments now.
```

## 2. Position

If a **plate map** for your vessel and a focus from a previous session are
stored, Claude asks whether to reuse the z and focus-lock settings, use the
sample as it is in focus now, or open Micro-Manager so you can focus. It then
asks how to choose fields. Scouting is optional: you can give positions, ask
for a couple of random fields, or use the spot already in focus. On an
immersion objective it offers to keep a run in one well. If you choose a
scout, it scouts around the well without light and proposes fields on the
**Positions page** (`pyclm pick`: confluent fields of even density, apart;
wells with too few are reported, not filled). The first time in a project it
asks before scouting, since imaging light can activate some light-sensitive
tools. Before
saying how many fields fit in the interval, it times a visit to each one
(`pyclm timing`).

A plate map records where one vessel format's wells sit on the stage and where
focus is. When there is none, Claude asks whether you want to help set one up:
you focus one or two wells and say which they are. You can also skip it and
use the well in focus. Claude adds a confirmation each time a well turns up
where the map says, and relies on the map once positions have proven
consistent between sessions. Maps are kept with the microscope in the lab
context folder.

```{admonition} Claude
:class: chat-claude
Scouted the six wells with no light and picked 18 fields: 3 per bar speed
(15, 30, 60 and 120 µm/h), spread over the wells, and one dark field in each
well. The Positions page is open.
```

```{admonition} You
:class: chat-you
Approve the positions.
```

## 3. Review

Claude writes the experiment folder, runs `pyclm check`, previews the pattern
on real frames at every timepoint, and rehearses a few timepoints on the
virtual microscope. The **Design page** shows the result. What needs your
approval is set in `lab.md`.

```{admonition} Claude
:class: chat-claude
`pyclm check`: no errors, 1 warning (a 40x pixel-size preset, unused at
20x). Preview and rehearsal look right; the Design page is open. Start the
run?
```

```{admonition} You
:class: chat-you
Approve the design and start.
```

## 4. Run

Claude starts the run with `pyclm run --detached`, so it continues if the
terminal or Claude is closed, and checks that the first timepoint arrives.
One run holds the microscope at a time. On a microscope whose note records
light-delivery problems, Claude first offers light pulses to watch at the
eyepiece (`pyclm pulse`).

```{admonition} You
:class: chat-you
Plot KTR activity over time, live, grouped by condition.
```

```{admonition} Claude
:class: chat-claude
Started detached (pid 47572), so it keeps going if this window closes. t 1
of 30, light at the 12 bar fields only, no errors. The KTR plot, one line
per bar speed and one for the dark fields, is at the top of the Running page and updates with each timepoint.
```

## 5. Follow

`pyclm watch` checks the run every minute for lateness, errors, focus and
brightness. Flags are reported with their evidence and never stop a run on
their own. The **Running page** is rebuilt every 5 minutes and can lead with a
live analysis figure.

```{admonition} You
:class: chat-you
Send a notification to my phone if any field goes out of focus.
```

```{admonition} Claude
:class: chat-claude
Will do; I check the watcher's flags every minute. t 15 of 30, at most 5 s
late, no flags so far. KTR activity under the bars has been falling since
t 6; the dark fields are flat.
```

If a run keeps falling behind, Claude stops experiments only in an order you
approved with the design (`pyclm lag`); otherwise it reports the flag.

Notifications to a phone need Remote Control on
([Following a run from elsewhere](agent_remote.md)), and the Claude session
to stay open.

## 6. Export

When the run ends, Claude exports and packs the data and writes the session
record. On a project's first run it asks whether runs should also write
ImageJ stacks; the default is no, and `pyclm export` writes them later from
any run. The run record (`run_record.json`) and what was learned go to the
project; changes for the lab go to `proposals/`.

```{admonition} You
:class: chat-you
We're done. Export it for Fiji and copy it to the lab drive.
```

```{admonition} Claude
:class: chat-claude
Exported ImageJ hyperstacks (`pyclm export`) and a movie per field with the
pattern overlaid (`pyclm export --movies`), packed and verified the stores
on the lab drive (`pyclm pack`), and wrote the run record.
```

Throughout, Claude keeps a log of each decision you make, each question it
asks and each step you do by hand, and writes it into the session record
at the end ([What you approve](agent_approvals.md)).

## A real run

A 30-minute moving-bar run on an MDCK monolayer, on a Nikon Ti2 with a DMD
that had run PyCLM before. The researcher had focused one field in well B7
and asked for the run
with an unlit control, the design and positions shown on pages, and no
scouting outside B7. Claude asked about the bar, cadence and scouting in one
message, scouted a 3 × 3 grid with no light, and opened two pages:

```{figure} imgs/plugin/page_design.jpg
:alt: The Design page

**Design page**: the bar on each lit field and the unlit control at t = 0,
the light program, the settings, and the `pyclm check` output.
```

```{figure} imgs/plugin/page_positions.jpg
:alt: The Positions page

**Positions page**: the scout with the picked fields outlined and numbered
in their condition's color, and why they were picked.
```

After the researcher approved both, Claude started the run detached and kept
the Running page up to date. Midway, the researcher asked for reporter
intensity against position relative to the bar, and Claude added it to the
page:

```{figure} imgs/plugin/page_running.jpg
:alt: The Running page at the end of the run

**Running page** at the end: the live figure, the newest frame of every
field, and each position's health.
```

The run finished 30 of 30 timepoints at all three positions with no errors or
dropped frames. Claude needed the researcher three times beyond the first
message: the design questions, the approval, and which PyCLM install to use.
