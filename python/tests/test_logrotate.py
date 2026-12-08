"""DailyRotatingFileHandler: a new file each day or at the size cap, compressed, kept within an
age limit and a total budget."""

from __future__ import annotations

import gzip
import logging
import os
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jigkit.logrotate import DailyRotatingFileHandler


class Clock:
    """A clock a test moves by hand."""

    def __init__(self, when: str) -> None:
        self.now = datetime.fromisoformat(when).timestamp()

    def __call__(self) -> float:
        return self.now

    def to(self, when: str) -> None:
        self.now = datetime.fromisoformat(when).timestamp()


@pytest.fixture
def logger() -> Iterator[logging.Logger]:
    """A logger of its own, its handlers closed afterwards."""
    log = logging.getLogger("jigkit.test.logrotate")
    log.propagate = False
    log.setLevel(logging.INFO)
    yield log
    for handler in list(log.handlers):
        log.removeHandler(handler)
        handler.close()


def handler(path: Path, clock: Clock, **limits: int | str) -> DailyRotatingFileHandler:
    options: dict = {"max_bytes": 1000, "retention_days": 30, "budget_bytes": 100_000, **limits}
    made = DailyRotatingFileHandler(path, clock=clock, **options)
    made.setFormatter(logging.Formatter("%(message)s"))
    return made


def names(directory: Path) -> list[str]:
    return sorted(file.name for file in directory.iterdir())


def read(file: Path) -> str:
    return gzip.decompress(file.read_bytes()).decode() if file.suffix == ".gz" else file.read_text()


def test_starts_a_new_file_at_midnight_and_compresses_the_finished_one(
    tmp_path: Path, logger: logging.Logger
) -> None:
    clock = Clock("2026-12-08T23:59:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock))

    logger.info("before midnight")
    clock.to("2026-12-09T00:00:01+00:00")
    logger.info("after midnight")

    assert names(tmp_path) == ["app.2026-12-08.log.gz", "app.log"]
    assert read(tmp_path / "app.2026-12-08.log.gz") == "before midnight\n"
    assert read(tmp_path / "app.log") == "after midnight\n"


def test_the_day_follows_the_time_zone(tmp_path: Path, logger: logging.Logger) -> None:
    # 23:30 UTC is already the next day in Amsterdam.
    clock = Clock("2026-12-08T22:30:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock, timezone="Europe/Amsterdam"))

    logger.info("23:30 in Amsterdam")
    clock.to("2026-12-08T23:30:00+00:00")
    logger.info("00:30 in Amsterdam")

    assert names(tmp_path) == ["app.2026-12-08.log.gz", "app.log"]


def test_starts_a_new_file_at_the_size_cap_numbering_the_days_files(
    tmp_path: Path, logger: logging.Logger
) -> None:
    clock = Clock("2026-12-08T10:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock, max_bytes=100))

    for line in range(4):
        logger.info("%d %s", line, "x" * 60)

    assert names(tmp_path) == [
        "app.2026-12-08.1.log.gz",
        "app.2026-12-08.2.log.gz",
        "app.2026-12-08.log.gz",
        "app.log",
    ]
    assert read(tmp_path / "app.2026-12-08.log.gz").startswith("0 ")
    assert read(tmp_path / "app.log").startswith("3 ")


def test_a_line_longer_than_the_cap_still_goes_into_an_empty_file(
    tmp_path: Path, logger: logging.Logger
) -> None:
    clock = Clock("2026-12-08T10:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock, max_bytes=10))

    logger.info("a line well past ten bytes")

    assert names(tmp_path) == ["app.log"]


def test_finished_files_past_the_retention_go(tmp_path: Path, logger: logging.Logger) -> None:
    for day in ("2026-11-01", "2026-11-07", "2026-11-08"):
        with gzip.open(tmp_path / f"app.{day}.log.gz", "wb") as old:
            old.write(b"old\n")
    (tmp_path / "other.2026-01-01.log.gz").write_bytes(b"not ours")
    (tmp_path / "app.log.1").write_text("an older rotation's file")
    clock = Clock("2026-12-08T23:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock, retention_days=30))

    logger.info("today")
    clock.to("2026-12-09T08:00:00+00:00")
    logger.info("tomorrow")

    assert names(tmp_path) == [
        "app.2026-12-08.log.gz",
        "app.log",
        "app.log.1",
        "other.2026-01-01.log.gz",
    ]


def test_the_oldest_files_go_while_over_the_budget(tmp_path: Path, logger: logging.Logger) -> None:
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        (tmp_path / f"app.{day}.log.gz").write_bytes(os.urandom(400))
    clock = Clock("2026-12-08T23:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock, budget_bytes=700))

    logger.info("today")
    clock.to("2026-12-09T08:00:00+00:00")
    logger.info("tomorrow")

    assert names(tmp_path) == ["app.2026-12-03.log.gz", "app.2026-12-08.log.gz", "app.log"]


def test_a_restart_after_midnight_finishes_the_old_file_first(
    tmp_path: Path, logger: logging.Logger
) -> None:
    path = tmp_path / "app.log"
    path.write_text("written yesterday\n")
    yesterday = datetime(2026, 12, 8, 20, 0, tzinfo=UTC).timestamp()
    os.utime(path, (yesterday, yesterday))
    logger.addHandler(handler(path, Clock("2026-12-09T09:00:00+00:00")))

    logger.info("written today")

    assert read(tmp_path / "app.2026-12-08.log.gz") == "written yesterday\n"
    assert read(path) == "written today\n"


def test_a_restart_the_same_day_carries_on_in_the_same_file(
    tmp_path: Path, logger: logging.Logger
) -> None:
    path = tmp_path / "app.log"
    clock = Clock("2026-12-08T09:00:00+00:00")
    first = handler(path, clock)
    logger.addHandler(first)
    logger.info("one")
    logger.removeHandler(first)
    first.close()
    os.utime(path, (clock.now, clock.now))

    logger.addHandler(handler(path, clock))
    logger.info("two")

    assert names(tmp_path) == ["app.log"]
    assert read(path) == "one\ntwo\n"


def test_an_empty_file_is_not_kept_when_the_day_changes(
    tmp_path: Path, logger: logging.Logger
) -> None:
    clock = Clock("2026-12-08T23:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock))

    clock.to("2026-12-09T01:00:00+00:00")
    logger.info("first line of the day")

    assert names(tmp_path) == ["app.log"]


def test_a_stream_closed_from_outside_is_reopened(tmp_path: Path, logger: logging.Logger) -> None:
    clock = Clock("2026-12-08T10:00:00+00:00")
    made = handler(tmp_path / "app.log", clock)
    logger.addHandler(made)
    made.stream.close()
    made.stream = None  # type: ignore[assignment]

    logger.info("still written")

    assert read(tmp_path / "app.log") == "still written\n"


@pytest.mark.parametrize("limit", ["max_bytes", "retention_days", "budget_bytes"])
def test_limits_must_be_positive(tmp_path: Path, limit: str) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        handler(tmp_path / "app.log", Clock("2026-12-08T10:00:00+00:00"), **{limit: 0})


def test_a_closed_stream_on_a_new_day_still_rotates(tmp_path: Path, logger: logging.Logger) -> None:
    clock = Clock("2026-12-08T22:00:00+00:00")
    made = handler(tmp_path / "app.log", clock)
    logger.addHandler(made)
    logger.info("yesterday")
    made.stream.close()
    made.stream = None  # type: ignore[assignment]
    clock.to("2026-12-09T08:00:00+00:00")

    logger.info("today")

    assert names(tmp_path) == ["app.2026-12-08.log.gz", "app.log"]
    assert read(tmp_path / "app.log") == "today\n"


def test_a_removed_log_directory_is_made_again(tmp_path: Path, logger: logging.Logger) -> None:
    clock = Clock("2026-12-08T23:00:00+00:00")
    logs = tmp_path / "logs"
    logger.addHandler(handler(logs / "app.log", clock))
    logger.info("before")
    shutil.rmtree(logs)
    clock.to("2026-12-09T01:00:00+00:00")

    logger.info("after")

    assert read(logs / "app.log") == "after\n"


def test_a_file_that_cannot_be_compressed_is_kept_uncompressed(
    tmp_path: Path, logger: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock("2026-12-08T23:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock))
    logger.info("yesterday")

    def no_space(*args: object, **kwargs: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(gzip, "open", no_space)
    clock.to("2026-12-09T01:00:00+00:00")
    logger.info("today")

    assert names(tmp_path) == ["app.2026-12-08.log", "app.log"]
    assert read(tmp_path / "app.2026-12-08.log") == "yesterday\n"
    assert read(tmp_path / "app.log") == "today\n"


def test_uncompressed_finished_files_count_for_naming_and_pruning(
    tmp_path: Path, logger: logging.Logger
) -> None:
    (tmp_path / "app.2026-12-08.log").write_text("kept uncompressed\n")
    (tmp_path / "app.2026-10-01.log").write_text("too old\n")
    (tmp_path / "app.2026-12-08.log.gz.partial").write_bytes(b"cut short")
    clock = Clock("2026-12-08T23:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock, retention_days=30))
    logger.info("more of today")
    clock.to("2026-12-09T01:00:00+00:00")

    logger.info("tomorrow")

    assert names(tmp_path) == ["app.2026-12-08.1.log.gz", "app.2026-12-08.log", "app.log"]


def test_a_file_that_cannot_be_renamed_keeps_growing(
    tmp_path: Path, logger: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock("2026-12-08T23:00:00+00:00")
    logger.addHandler(handler(tmp_path / "app.log", clock))
    logger.info("yesterday")

    def refused(self: Path, target: Path) -> Path:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "rename", refused)
    clock.to("2026-12-09T01:00:00+00:00")
    logger.info("today")

    assert names(tmp_path) == ["app.log"]
    assert read(tmp_path / "app.log") == "yesterday\ntoday\n"


def test_a_failure_while_pruning_loses_nothing(
    tmp_path: Path, logger: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = handler(tmp_path / "app.log", Clock("2026-12-08T23:00:00+00:00"))
    logger.addHandler(made)
    logger.info("yesterday")

    def refused() -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(made, "prune", refused)
    made.clock.to("2026-12-09T01:00:00+00:00")  # type: ignore[attr-defined]
    logger.info("today")

    assert read(tmp_path / "app.log") == "today\n"
