"""Alembic's environment, shared: the whole body of an application's ``alembic/env.py``.

An application's env.py becomes::

    from jigkit.migrations import run_migrations

    from myapp.config import get_settings
    from myapp.models import Base

    run_migrations(get_settings().resolved_database_url, Base.metadata)

Migrations run through jigkit's own engine, so ``alembic upgrade head`` and the running
application can never disagree about which database is meant or how it is connected to.

A second process that leaves the migrations to another, such as a worker beside a web server,
checks the schema is current before it starts with :func:`schema_is_current` or
:func:`wait_for_current_schema`.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from logging.config import fileConfig
from pathlib import Path
from typing import Any

from alembic import context
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, MetaData, event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from .db import create_engine, is_sqlite
from .models import UtcDateTime


def render_item(obj_type: str, obj: object, autogen_context: Any) -> str | bool:  # noqa: ARG001
    """Render jigkit's column types as the plain types they are built on.

    :class:`~jigkit.models.UtcDateTime` renders as ``sa.DateTime()`` and
    :class:`~jigkit.crypto.EncryptedText` as ``sa.Text()``. A migration has to keep running years
    later, and one that imports an application or library class stops working when that class
    moves. At the DDL level each type is exactly its plain counterpart.

    ``jigkit.crypto`` is looked up among the loaded modules rather than imported: it needs the
    ``crypto`` extra, and while it is not loaded no column can be an ``EncryptedText``.

    Everything else returns False, Alembic's "use the default rendering"; None would render the
    item as an empty string.
    """
    if obj_type != "type":
        return False
    if isinstance(obj, UtcDateTime):
        return "sa.DateTime()"
    crypto = sys.modules.get("jigkit.crypto")
    if crypto is not None and isinstance(obj, crypto.EncryptedText):
        return "sa.Text()"
    return False


def run_migrations(url: str, metadata: MetaData) -> None:
    """Run the migrations Alembic was asked for against the database at ``url``.

    Online, this applies them; offline (``alembic upgrade --sql``), it prints the SQL instead.
    The logging configuration in alembic.ini is applied first, as Alembic's own template does.
    """
    if context.config.config_file_name is not None:
        fileConfig(context.config.config_file_name)
    if context.is_offline_mode():
        _run_offline(url, metadata)
    else:
        asyncio.run(_run_online(url, metadata))


def _configure_options(metadata: MetaData) -> dict[str, Any]:
    """The Alembic options both modes share.

    ``render_as_batch`` is required for SQLite, which cannot ALTER a column or a constraint:
    batch mode copies the table instead. Set unconditionally, it keeps generated migrations
    portable between backends.
    """
    return {
        "target_metadata": metadata,
        "render_as_batch": True,
        "compare_type": True,
        "render_item": render_item,
    }


def _run_offline(url: str, metadata: MetaData) -> None:
    """Emit the migrations' SQL to stdout instead of running it."""
    context.configure(
        url=url,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **_configure_options(metadata),
    )
    with context.begin_transaction():
        context.run_migrations()


def _run(connection: Connection, metadata: MetaData) -> None:
    """Apply migrations on a live connection, then prove they left no dangling references."""
    context.configure(connection=connection, **_configure_options(metadata))
    with context.begin_transaction():
        context.run_migrations()
    if connection.dialect.name == "sqlite":
        dangling = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if dangling:
            raise RuntimeError(f"the migrations left rows pointing at nothing: {dangling}")


def _without_foreign_keys(dbapi_connection: Any, _record: object) -> None:
    """Turn SQLite's foreign keys off for the migrations.

    Batch mode rebuilds a table by copying it, dropping the original and renaming the copy. With
    foreign keys on, dropping the original runs every ON DELETE rule that points at it, so
    rebuilding a parent table would delete or orphan every child row. The check after the
    migrations stands in for the enforcement left off during them.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=OFF")
    finally:
        cursor.close()


def _sqlite_file(url: str) -> Path | None:
    """The file the SQLite database at ``url`` lives in; None in memory or for a URI filename."""
    database = make_url(url).database
    if database and database != ":memory:" and not database.startswith("file:"):
        return Path(database)
    return None


def _ensure_sqlite_directory(url: str) -> None:
    """Create the directory a SQLite file lives in, which SQLite will not do itself."""
    database = _sqlite_file(url)
    if database is not None:
        database.parent.mkdir(parents=True, exist_ok=True)


async def _run_online(url: str, metadata: MetaData) -> None:
    """Apply migrations against the database at ``url``."""
    engine = create_engine(url)
    if is_sqlite(url):
        _ensure_sqlite_directory(url)
        # Registered after create_engine's own listener, which turns foreign keys on for every
        # connection, so this one runs last and wins.
        event.listen(engine.sync_engine, "connect", _without_foreign_keys)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run, metadata)
    finally:
        await engine.dispose()


async def schema_is_current(url: str, script_location: str | os.PathLike[str]) -> bool:
    """Whether the database at ``url`` is at the head revision of the migrations.

    ``script_location`` is the Alembic script directory, or the application's alembic.ini file,
    read as Alembic reads it, which is needed when it sets ``version_locations``. A relative
    directory, and a relative ``script_location`` inside the ini file, are taken from the
    working directory, as Alembic takes them; ``script_location = %(here)s/alembic`` in the ini
    file makes it independent of where the process runs. The database's revisions must be
    exactly the migrations' heads, so one that is behind, or ahead of the code checking it, is
    not current.

    A SQLite file that does not exist yet, or a database without Alembic's version table, is not
    current; the file is not created, though an existing empty one is set up as SQLite
    databases are (:func:`~jigkit.db.apply_sqlite_pragmas`). A database named by a ``file:``
    URI, or in memory, is always connected to. Any other failure to connect raises.
    """
    heads = set(_script_directory(script_location).get_heads())
    database = _sqlite_file(url) if is_sqlite(url) else None
    if database is not None and not database.exists():
        return False
    engine = create_engine(url)
    try:
        async with engine.connect() as connection:
            current = await connection.run_sync(_current_heads)
    finally:
        await engine.dispose()
    return current == heads


def _script_directory(location: str | os.PathLike[str]) -> ScriptDirectory:
    """The migrations at ``location``: a script directory, or an alembic.ini naming one."""
    path = Path(location)
    if path.is_file():
        return ScriptDirectory.from_config(Config(path))
    return ScriptDirectory(os.fspath(path))


def _current_heads(connection: Connection) -> set[str]:
    """The revisions the database on ``connection`` is at; empty without a version table."""
    return set(MigrationContext.configure(connection).get_current_heads())


def _waitable_errors() -> tuple[type[BaseException], ...]:
    """The errors :func:`wait_for_current_schema` waits through.

    SQLAlchemy's wrapped driver errors and network errors, and asyncpg's own errors when it is
    loaded: some versions of SQLAlchemy let an error from asyncpg's connect, such as
    ``CannotConnectNowError`` from a server still starting, through unwrapped. asyncpg is looked
    up rather than imported, since only the ``postgres`` extra provides it, and a connection
    through it has loaded it before any of its errors can arise.
    """
    errors: list[type[BaseException]] = [DBAPIError, OSError]
    asyncpg = sys.modules.get("asyncpg")
    if asyncpg is not None:
        errors += [asyncpg.PostgresError, asyncpg.InterfaceError]
    return tuple(errors)


async def wait_for_current_schema(
    url: str,
    script_location: str | os.PathLike[str],
    *,
    timeout: float,
    interval: float = 1.0,
) -> None:
    """Return once :func:`schema_is_current`, checking every ``interval`` seconds.

    Raises :class:`TimeoutError` when the schema is still not current after ``timeout`` seconds,
    so a worker started beside the process that runs the migrations waits for them rather than
    failing on a race, but does not wait forever for migrations that never ran. A database it
    cannot reach yet, finds locked or still starting, or that refuses it (any error from the
    driver, or from the network; see :func:`_waitable_errors`) counts as not current; the last
    such error is the ``TimeoutError``'s cause.
    """
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while True:
        try:
            if await schema_is_current(url, script_location):
                return
            last = None
        except Exception as error:
            if not isinstance(error, _waitable_errors()):
                raise
            last = error
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"the database schema is not at the migrations' head after {timeout:g}s"
            ) from last
        await asyncio.sleep(interval)
