# Using PyCLM with Claude Code

PyCLM comes with a plugin for [Claude Code](https://claude.com/claude-code),
a coding agent that runs in a terminal on the microscope PC. With the
plugin, Claude can set PyCLM up on a microscope, write and check an
experiment, run it, follow it and export the data. It runs the `pyclm`
commands described elsewhere in this documentation. Light goes on cells
only after you approve a design, and decisions about the science stay
with you.

## Installation and setup

On the microscope PC:

1. Install Claude Code ([instructions](https://code.claude.com/docs/en/quickstart))
   and sign in with your Claude account.
2. Install the plugin:

   ```bash
   claude plugin marketplace add toettchlab/PyCLM
   claude plugin install pyclm@pyclm-plugins
   ```

3. Make sure `python` (3.8 or later) is on the `PATH`. The plugin's
   start-of-session note needs it. On Windows, use Python from python.org
   with "Add to PATH" ticked.

PyCLM itself (1.3 or later) is installed by Claude if it is missing, or by
hand with `pip install "closed-loop-microscopy[gui]>=1.3"`.

Then start Claude Code (`claude`) and set up once per lab and once per
microscope:

- *"Set up PyCLM for our lab."* creates the **lab context folder**: the
  lab's approval rules, roles and data conventions (`lab.md`), a note and
  the calibrated `pyclm_config.toml` for each microscope, and a `proposals/`
  folder. Every session reads it. Sessions never edit it; they write
  proposals that an admin accepts or declines. The plugin sets no approval
  rules of its own; it follows `lab.md`.
- *"Set up PyCLM on this microscope."* covers the install, the Micro-Manager
  device interface, the `.cfg` presets, DMD calibration on a fluorescent
  slide, and first light ([First-time setup](first_time_setup.md) is the
  same work by hand).

To update the plugin: `claude plugin marketplace update pyclm-plugins`,
then `claude plugin update pyclm@pyclm-plugins`.

## Launching

On a PC that one person uses, start `claude` in a project folder. On a
microscope PC that several people share, the lab context's
`launcher\Start-PyCLM.bat` (a desktop shortcut) asks who you are, which
project, and which session, then starts Claude Code there:

```{figure} imgs/plugin/hierarchy.svg
:alt: Person, project and session

Each **person** has a profile with their own Claude sign-in, settings,
history and plugin. A **project** is a folder shared by everyone on the PC.
A **session** is one conversation, new or continued.
```

The start file also shows when a PyCLM run holds the microscope, offers to
update the plugin, and can offer a guest profile that is deleted on exit.
`launcher\Start-MicroManager.bat` opens Micro-Manager with that microscope's
start-up steps and refuses while a run holds the microscope. Settings for one
PC go in `launcher\local.json` (copy `local.example.json`).

## Next

- [A run, step by step](agent_run.md): the six steps and where you come in,
  with a real example.
- [What you approve](agent_approvals.md): the decisions that stay with
  you and what Claude does on its own.
- [Setting up a new microscope with Claude](agent_microscope_setup.md).
- [Checks before light goes on cells](light_checks.md).
- [Following a run from elsewhere](agent_remote.md): Remote Control and
  phone notifications.

## Without the plugin

Three of the skills (`pyclm-microscope-bringup`, `pyclm-design-experiment`,
`pyclm-write-pattern-method`) are also in
[`.claude/skills/`](https://github.com/toettchlab/PyCLM/tree/main/.claude/skills).
Start Claude Code in a clone of PyCLM to use them, or copy them into another
folder's `.claude/skills/`. Everything Claude does is a `pyclm` command you
can run yourself ([the `pyclm` command](command_line.md)).
