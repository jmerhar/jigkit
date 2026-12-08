# Idea: changing the log level from an admin page

Not built; an outline of a possible later addition to jigkit.

## What it would do

An administrator raises the application's log level to DEBUG from its settings page while
something misbehaves, and lowers it again afterwards, without a restart. A restart loses the
state that made the problem interesting, and the moment DEBUG is needed is the moment something
is failing.

`jigkit.logging.apply_level` already changes the level of a running process, including the
loggers that hold a level of their own; what is missing is the API, its storage and a control.

## Shape

- **A router**, `GET` and `PUT /api/log-level`, with `LEVELS` as the choices. The application
  passes its own admin check (a dependency) and two functions that read and save the level, so
  it keeps the value wherever it keeps its other settings (a key-value table, a settings row).
- **A startup hook** that applies the saved level, so a chosen level outlives a restart. The
  `LOG_LEVEL` setting stays the default until a level has been saved.
- **A Svelte control** in `@jmerhar/jigkit`: a labelled select of the levels for a settings page,
  taking the application's words and API calls as props, like the login components.
- **Optional:** a raised level that falls back to INFO after a set time, so a forgotten DEBUG does
  not fill the log budget.

## Things to settle

- Whether a level below the setting's default is allowed (quieter than INFO).
- Whether the audit log records who changed it.
- How it behaves in an application with more than one process: each applies the saved level at
  start, so a change reaches the others only when they next read it.
