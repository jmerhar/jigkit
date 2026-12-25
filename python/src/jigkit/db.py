"""The async database engine, its sessions, and the transaction boundary.

SQLite is the default backend and gets the pragmas its schema assumptions depend on; PostgreSQL
(the ``postgres`` extra) gets a pre-ping, so a connection the server dropped is replaced instead
of failing the next request.

On SQLite a plain transaction is left to the driver, which runs reads on their own and begins a
transaction at the first write. A transaction that will write can instead take the write lock
when it begins, and hold reads, writes and savepoints in one transaction:
``session_scope(factory, write=True)``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import Connection, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import ConnectionPoolEntry

#: Milliseconds a SQLite connection waits for a lock before giving up.
SQLITE_BUSY_TIMEOUT_MS = 5000

#: The execution option that makes a SQLite connection begin its transaction with
#: ``BEGIN IMMEDIATE``; :func:`session_scope` sets it for ``write=True``. Other backends ignore it.
WRITE_OPTION = "jigkit_write"


def is_sqlite(url: str) -> bool:
    """Whether ``url`` names a SQLite database, whose pragmas another backend would reject."""
    return url.startswith("sqlite")


def apply_sqlite_pragmas(dbapi_connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """Turn on the SQLite behaviour a schema with foreign keys assumes.

    ``foreign_keys`` is off by default in SQLite, which silently makes every ``ON DELETE`` rule a
    no-op. WAL lets background work write while a request reads, instead of the two blocking each
    other, and the busy timeout makes a writer wait for a lock rather than fail at once.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
    finally:
        cursor.close()


def _is_autocommit(connection: Connection) -> bool:
    """Whether ``connection`` runs under SQLAlchemy's AUTOCOMMIT isolation level.

    Given as an execution option or, failing that, to ``create_engine`` itself, which SQLAlchemy
    keeps on the dialect as ``_on_connect_isolation_level``.
    """
    level = connection.get_execution_options().get("isolation_level")
    if level is None:
        level = getattr(connection.dialect, "_on_connect_isolation_level", None)
    return level == "AUTOCOMMIT"


def begin_writing_transaction(connection: Connection) -> None:
    """Begin a SQLite transaction with ``BEGIN IMMEDIATE`` when it carries :data:`WRITE_OPTION`.

    Otherwise nothing is emitted and the sqlite3 driver keeps its own handling: each read runs
    on its own, seeing the latest commits, and a transaction begins at the first write, waiting
    under the busy timeout for the write lock. That leaves a read and the write that depends on
    it unprotected: another connection can commit between them. ``BEGIN IMMEDIATE`` takes the
    write lock first, waiting for it under the busy timeout, so everything until the commit is
    one transaction that no other writer can come between, and savepoints inside it work. The
    driver begins nothing of its own while it is open.

    Under the AUTOCOMMIT isolation level nothing is emitted either: each statement commits
    itself, and some, such as VACUUM, cannot run inside a transaction at all.
    """
    if connection.get_execution_options().get(WRITE_OPTION, False) and not _is_autocommit(
        connection
    ):
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def is_database_locked(error: BaseException) -> bool:
    """Whether ``error`` is SQLite's "database is locked": a lock it could not take in time.

    That covers another connection holding the write lock past the busy timeout, and a
    transaction whose snapshot another connection's commit has overtaken (``SQLITE_BUSY`` and
    its extended codes such as ``SQLITE_BUSY_SNAPSHOT``). Any other error, from any backend, is
    not.
    """
    if not isinstance(error, OperationalError):
        return False
    code = getattr(error.orig, "sqlite_errorcode", None)
    return code is not None and code & 0xFF == sqlite3.SQLITE_BUSY


def create_engine(url: str, **kwargs: Any) -> AsyncEngine:
    """Build an async engine for ``url``, with the backend's connection setup wired in.

    On SQLite that is :func:`apply_sqlite_pragmas` and :func:`begin_writing_transaction`.
    Keyword arguments go to SQLAlchemy's ``create_async_engine``.
    """
    if is_sqlite(url):
        engine = create_async_engine(url, **kwargs)
        event.listen(engine.sync_engine, "connect", apply_sqlite_pragmas)
        event.listen(engine.sync_engine, "begin", begin_writing_transaction)
        return engine
    kwargs.setdefault("pool_pre_ping", True)
    return create_async_engine(url, **kwargs)


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """A session factory that leaves loaded objects usable after a commit.

    ``expire_on_commit=False`` so a handler can read the object it just saved without a second
    round trip, which under async would be implicit IO hidden behind attribute access.
    """
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


def _session(factory: async_sessionmaker[AsyncSession], write: bool) -> AsyncSession:
    """A session from ``factory``, bound for writing transactions when ``write`` is set.

    Writing needs the factory's engine, given :data:`WRITE_OPTION`; a factory bound to a
    connection, as in a test that runs everything inside one outer transaction, is used as it
    is, since that connection's transaction is already open. A factory bound to nothing, or to
    several engines through ``binds``, cannot be made to write and is refused.
    """
    if not write:
        return factory()
    bind = factory.kw.get("bind")
    if isinstance(bind, AsyncEngine):
        return factory(bind=bind.execution_options(**{WRITE_OPTION: True}))
    if bind is None:
        raise ValueError("write=True needs a sessionmaker bound to an engine or a connection")
    return factory()


def is_writing(session: AsyncSession) -> bool:
    """Whether ``session`` came from ``session_scope(factory, write=True)``."""
    bind = session.bind
    return isinstance(bind, AsyncEngine) and bool(bind.get_execution_options().get(WRITE_OPTION))


@asynccontextmanager
async def session_scope(
    factory: async_sessionmaker[AsyncSession], *, write: bool = False
) -> AsyncIterator[AsyncSession]:
    """A transaction that commits on success and rolls back on any exception.

    Read-only blocks commit too. On PostgreSQL that ends them as a no-op COMMIT instead of a
    ROLLBACK, which keeps the server's rollback ratio meaningful.

    Without ``write``, SQLite transactions are the driver's own (see
    :func:`begin_writing_transaction`). ``write=True`` is for a block that reads and then writes
    what it read, or uses savepoints: on SQLite each of its transactions, including one begun
    after a commit inside the block, begins with ``BEGIN IMMEDIATE``, so no other writer can
    come between its reads and its writes. It holds the write lock until the block ends, so
    other writers wait for the whole block; a block that waits on the network should not use
    it. Other backends begin as usual.
    """
    async with _session(factory, write) as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
