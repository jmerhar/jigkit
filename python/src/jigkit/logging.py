"""Where an application's log goes, and how its level changes while it runs.

Two destinations. The stream is what ``docker logs`` shows. The file survives the container
being recreated; it belongs in the mounted data directory, so it can be read from the host, and
it rotates (``jigkit.logrotate``), because nothing else rotates a file inside a container: daily
or at a size cap, compressed, kept for a retention period within a total budget.

One file per process: rotation renames and removes files, which a second process writing the same
file would not see. A second long-running process passes its own ``name``.

The level can change at runtime, because the moment DEBUG is needed is the moment something is
failing, and restarting to get it loses whatever state was interesting.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from jigkit.logrotate import DailyRotatingFileHandler

if TYPE_CHECKING:
    from jigkit.settings import AppSettings

FORMAT = "%(asctime)s %(levelname)-7s %(name)s %(message)s"

#: The levels an application offers to choose from.
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

#: A new file at this size, if the day has not ended first.
MAX_BYTES = 10 * 1024 * 1024
#: How long finished files are kept, and how much all of the files may take together.
RETENTION_DAYS = 365
BUDGET_BYTES = 100 * 1024 * 1024
MEGABYTE = 1024 * 1024

#: Loggers that hold a level of their own and so are set alongside the root; uvicorn gives its
#: access and error loggers one, and raising the root alone would leave them where they were.
FOLLOW_ROOT = ("uvicorn", "uvicorn.access", "uvicorn.error")

#: Loggers held at WARNING however low the application goes. httpx logs every request's URL at
#: INFO and httpcore logs headers at DEBUG, and URLs and headers carry credentials: push-monitor
#: tokens, bot tokens, session cookies. httpx2 and httpcore2, which jigkit's own HTTP clients
#: use, log the same under their own names.
QUIET = ("httpx", "httpcore", "httpx2", "httpcore2")

# Marks the handlers this module installed, so a repeated call replaces them rather than stacking
# a second copy that logs every line twice.
_MARKER = "_jigkit_handler"


def configure_logging(
    level: str | AppSettings = "INFO",
    *,
    log_file: Path | None = None,
    name: str | None = None,
    quiet: Iterable[str] = QUIET,
    max_bytes: int = MAX_BYTES,
    retention_days: int = RETENTION_DAYS,
    budget_bytes: int = BUDGET_BYTES,
    timezone: str = "UTC",
) -> Path | None:
    """Install the stream handler, and the rotating file handler when there is a file.

    Given the application's settings, the level, the file and its limits and time zone come from
    them; otherwise from the keywords, with a file only when ``log_file`` is given. ``name``
    writes ``<name>.log`` beside the file instead, for a second long-running process.

    Idempotent: calling it again replaces the handlers it installed rather than adding more.
    Returns the file's path, or None when there is no file or it could not be opened. An
    unwritable data directory does not stop the application, since the stream still carries
    everything.
    """
    if not isinstance(level, str):
        settings = level
        level = settings.log_level
        log_file = settings.resolved_log_file
        max_bytes = settings.log_max_mb * MEGABYTE
        retention_days = settings.log_retention_days
        budget_bytes = settings.log_budget_mb * MEGABYTE
        timezone = settings.timezone
    if log_file is not None and name is not None:
        log_file = log_file.with_name(f"{name}.log")

    quiet = tuple(quiet)
    apply_level(level, quiet=quiet)

    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _MARKER, False)]:
        root.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(FORMAT)
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    setattr(stream, _MARKER, True)
    root.addHandler(stream)

    if log_file is None:
        return None
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = DailyRotatingFileHandler(
            log_file,
            max_bytes=max_bytes,
            retention_days=retention_days,
            budget_bytes=budget_bytes,
            timezone=timezone,
        )
    except OSError:
        logging.getLogger(__name__).warning(
            "could not open %s for writing; logging to the stream only", log_file, exc_info=True
        )
        return None
    file_handler.setFormatter(formatter)
    setattr(file_handler, _MARKER, True)
    root.addHandler(file_handler)
    return log_file


def apply_level(level: str, *, quiet: Iterable[str] = QUIET) -> int:
    """Set the level of the root logger and of the loggers that follow it, and return it.

    The ``quiet`` loggers never go below WARNING.
    """
    resolved = resolve_level(level)
    logging.getLogger().setLevel(resolved)
    for name in FOLLOW_ROOT:
        logging.getLogger(name).setLevel(resolved)
    for name in quiet:
        logging.getLogger(name).setLevel(max(resolved, logging.WARNING))
    return resolved


def resolve_level(level: str) -> int:
    """The numeric level for a name, INFO for anything unrecognised."""
    value = logging.getLevelNamesMapping().get(level.strip().upper())
    return value if value is not None else logging.INFO
