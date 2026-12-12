# Following a run from elsewhere

A session on the microscope PC can be followed and driven from elsewhere
with Remote Control, for example from a laptop, a phone, or a project on
claude.ai where the experiment was planned:

- **From a session already running:** type `/remote-control` (or `/rc`). The
  conversation so far carries over; open it at claude.ai/code or in the
  Claude app.
- **From a terminal on the microscope PC:** `claude remote-control --name
  <scope>` in the project folder waits for a connection from claude.ai/code
  or the Claude app.
- **From a Claude project:** in the Claude desktop app on the microscope PC,
  turn on Remote Control (Settings, Claude Code, Remote Control) and add the
  projects folder. A conversation in the project can then start a session on
  that PC, with the plugin and the lab context as they are there.

While Remote Control is on, Claude can send push notifications to the Claude
app on your phone (turn them on in `/config`).

The session runs on the microscope PC under the account that started it,
and the PC must stay on. Approvals are still typed in the conversation, and
a plan made in the project is a folder Claude checks against this microscope
before asking to run it (*"Run the plan in this folder."*).
