"""A log file that starts afresh each day or at a size cap, compresses what it finished, and keeps
history within an age limit and a total budget.

The active file keeps its name (``app.log``). A finished file is compressed beside it, named for
the day its lines were written: ``app.2026-12-08.log.gz``, then ``app.2026-12-08.1.log.gz`` and on
for the further files of a day that reached the size cap more than once. A finished file older
than the retention goes, and so do the oldest finished files while all of them and the active file
together exceed the budget.

Rotation loses no lines when the file system refuses it: a file that cannot be compressed is kept
uncompressed under its day's name, one that cannot be renamed goes on growing until the next
rotation, and a removed log directory is made again.

Only one process may write a given file: rotation renames and removes files, which another
process writing the same file would not see.
"""

from __future__ import annotations

import contextlib
import gzip
import logging
import re
import shutil
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from logging.handlers import BaseRotatingHandler
from pathlib import Path
from zoneinfo import ZoneInfo


class DailyRotatingFileHandler(BaseRotatingHandler):
    """Writes to ``path``, rotating it at local midnight in ``timezone`` or once it would pass
    ``max_bytes``, and keeping finished files for ``retention_days`` within ``budget_bytes``.

    ``clock`` gives the time now, in seconds since the epoch; tests pass their own.
    """

    def __init__(
        self,
        path: Path,
        *,
        max_bytes: int,
        retention_days: int,
        budget_bytes: int,
        timezone: str = "UTC",
        clock: Callable[[], float] = time.time,
    ) -> None:
        if max_bytes < 1 or retention_days < 1 or budget_bytes < 1:
            raise ValueError("max_bytes, retention_days and budget_bytes must be positive")
        self.path = Path(path)
        self.max_bytes = max_bytes
        self.retention_days = retention_days
        self.budget_bytes = budget_bytes
        self.zone = ZoneInfo(timezone)
        self.clock = clock
        self._finished = re.compile(
            rf"^{re.escape(self.path.stem)}\.(\d{{4}}-\d{{2}}-\d{{2}})(?:\.(\d+))?"
            rf"{re.escape(self.path.suffix)}(?:\.gz)?$"
        )
        super().__init__(self.path, "a", encoding="utf-8")
        # The day the active file's lines belong to: the day it was last written, so a restart
        # after midnight starts a new file before writing.
        written = self.path.stat().st_mtime if self.path.exists() else self.clock()
        self._day = self._date(written)

    def shouldRollover(self, record: logging.LogRecord) -> bool:  # noqa: N802
        """Whether the active file is finished: the day has changed, or this record would take it
        past the size cap. An empty file is never rotated for its size."""
        if self._date(self.clock()) != self._day:
            return True
        if self.stream is None:
            self.stream = self._open()
        size = self.stream.tell()
        return size > 0 and size + len(self.format(record).encode("utf-8")) + 1 > self.max_bytes

    def doRollover(self) -> None:  # noqa: N802
        """Move the active file to its day's name, start a new one, compress the finished one,
        and prune."""
        if self.stream is not None:
            self.stream.close()
            self.stream = None  # type: ignore[assignment]
        finished = None
        if self.path.exists() and self.path.stat().st_size > 0:
            target = self._next_name(self._day)
            try:
                self.path.rename(target)
                finished = target
            except OSError:
                pass
        self._day = self._date(self.clock())
        self.stream = self._open()
        if finished is not None:
            self._compress(finished)
        with contextlib.suppress(OSError):
            self.prune()

    def _open(self):  # type: ignore[no-untyped-def]
        """Open the active file, making its directory again if it was removed."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        return super()._open()

    def _compress(self, finished: Path) -> None:
        """Gzip a finished file beside itself, keeping it uncompressed if that fails."""
        compressed = finished.with_name(f"{finished.name}.gz")
        partial = finished.with_name(f"{finished.name}.gz.partial")
        try:
            with finished.open("rb") as source, gzip.open(partial, "wb") as out:
                shutil.copyfileobj(source, out)
            partial.replace(compressed)
            finished.unlink()
        except OSError:
            partial.unlink(missing_ok=True)

    def prune(self) -> None:
        """Remove finished files past the retention, then the oldest while over the budget."""
        oldest = self._date(self.clock()) - timedelta(days=self.retention_days)
        # A compression the process did not live to finish leaves its partial file behind.
        for partial in self.path.parent.glob(f"{self.path.stem}.*{self.path.suffix}.gz.partial"):
            partial.unlink(missing_ok=True)
        finished = sorted(self._finished_files())
        kept = []
        for day, _index, file in finished:
            if day < oldest:
                file.unlink(missing_ok=True)
            else:
                kept.append(file)
        total = sum(file.stat().st_size for file in kept)
        total += self.path.stat().st_size if self.path.exists() else 0
        for file in kept:
            if total <= self.budget_bytes:
                break
            total -= file.stat().st_size
            file.unlink(missing_ok=True)

    def _finished_files(self) -> list[tuple[date, int, Path]]:
        """This file's finished files, each with its day and its place in that day."""
        found = []
        for file in self.path.parent.iterdir():
            match = self._finished.match(file.name)
            if match:
                found.append((date.fromisoformat(match[1]), int(match[2] or 0), file))
        return found

    def _next_name(self, day: date) -> Path:
        """The first finished name for ``day`` unused compressed or not, without ``.gz``."""
        base = f"{self.path.stem}.{day.isoformat()}"
        index = 0
        while True:
            name = base if index == 0 else f"{base}.{index}"
            target = self.path.with_name(f"{name}{self.path.suffix}")
            if not target.exists() and not target.with_name(f"{target.name}.gz").exists():
                return target
            index += 1

    def _date(self, timestamp: float) -> date:
        """The local day ``timestamp`` falls on."""
        return datetime.fromtimestamp(timestamp, self.zone).date()


__all__ = ["DailyRotatingFileHandler"]
