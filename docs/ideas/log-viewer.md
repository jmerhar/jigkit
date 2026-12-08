# Idea: reading the log from an admin page

Not built; an outline of a possible later addition to jigkit.

## What it would do

An administrator reads the end of the application's log in the browser, without a shell on the
host. Useful when the application runs somewhere its operator rarely logs in to.

## Shape

- **A router** that returns the last lines of the current log file, and optionally of the
  finished ones, behind the application's own admin check. It reads the file
  `jigkit.logging.configure_logging` writes, and decompresses a finished `.log.gz` on request.
- **A Svelte page** that shows the lines, refreshes on request or on an interval, and filters by
  level or text.

## Things to settle

- **Secrets in the log.** jigkit keeps the HTTP clients' loggers quiet because URLs and headers
  carry credentials, but an application's own messages may still hold something sensitive.
  Showing the log in a browser widens who can read it, so it needs the strictest role the
  application has, and perhaps redaction.
- **Size.** It reads a bounded number of lines from the end, never a whole file into memory.
- **More than one process.** Each writes its own file; the page would list them.
