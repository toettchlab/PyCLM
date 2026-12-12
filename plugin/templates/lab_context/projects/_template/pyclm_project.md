# Project: <name>

A pointer, kept in the project's own folder (or the root of its
repository) as `pyclm_project.md`. The plugin reads it when a session
starts in that folder. It is not memory: preferences and history stay in
each person's own Claude memory and in the project's own notes.

- Researcher: <name>.
- Microscope(s): <name>.
- Data root: <path>.
- Run records: <for example `runs/` in this repository; or "with the data
  only">.
- Long-term storage and export: <for example "pyclm pack to <path> after
  each session; movies to <path>">.

## Choices

Asked once, on the project's first run (`pyclm-run`); later runs use them.

- ImageJ TIFF stacks after each run: <no (default) | yes>.
- Imaging light and the tool: <for example "545 at 200 ms does not
  activate it" or "scout with 638 only, 50 ms">.
- Experiments that may be stopped when a run falls behind: <decided per
  design; for example "never unlit controls">.
