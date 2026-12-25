"""The async database engine, its sessions, and the transaction boundary.

SQLite is the default backend and gets the pragmas its schema assumptions depend on; PostgreSQL
(the ``postgres`` extra) gets a pre-ping, so a connection the server dropped is replaced instead
of failing the next request.

On SQLite, SQLAlchemy rather than the driver begins each transaction, so savepoints
(``begin_nested``) behave as documented, and a transaction that will write can take the write
lock when it begins: ``session_scope(factory, write=True)``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import Connection, event
from sqlalchemy.engine.interfaces import DBAPIConnection, Dialect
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


def leave_transactions_to_sqlalchemy(
    dbapi_connection: DBAPIConnection, _record: ConnectionPoolEntry
) -> None:
    """Stop the sqlite3 driver beginning and ending transactions on its own.

    By default it begins one silently before a data-changing statement and commits before some
    others, which leaves reads outside the transaction and breaks SAVEPOINT. With its isolation
    level unset it does neither, and :func:`begin_sqlite_transaction` begins each one instead.
    """
    dbapi_connection.isolation_level = None  # type: ignore[attr-defined]


def _keep_driver_out_of_transactions(dialect: Dialect) -> None:
    """Make ``dialect`` leave the driver's isolation level unset after setting a level.

    SQLAlchemy sets the level on a connection given an ``isolation_level`` option, and again when
    it returns that connection to the pool. For any level but AUTOCOMMIT the sqlite3 dialect
    sets the driver's level to ``""``, which would turn the driver's own transaction handling
    back on for every later user of the pooled connection.
    """
    set_level = dialect.set_isolation_level

    def set_isolation_level(dbapi_connection: DBAPIConnection, level: Any) -> None:
        """Set ``level``, then leave the driver's transaction handling off again."""
        set_level(dbapi_connection, level)
        dbapi_connection.isolation_level = None  # type: ignore[attr-defined]

    dialect.set_isolation_level = set_isolation_level  # type: ignore[method-assign]


def _is_autocommit(connection: Connection) -> bool:
    """Whether ``connection`` runs under SQLAlchemy's AUTOCOMMIT isolation level.

    Given as an execution option or, failing that, to ``create_engine`` itself, which SQLAlchemy
    keeps on the dialect as ``_on_connect_isolation_level``.
    """
    level = connection.get_execution_options().get("isolation_level")
    if level is None:
        level = getattr(connection.dialect, "_on_connect_isolation_level", None)
    return level == "AUTOCOMMIT"


def begin_sqlite_transaction(connection: Connection) -> None:
    """Begin SQLAlchemy's transaction on SQLite, as ``BEGIN IMMEDIATE`` for a writing one.

    A plain (deferred) transaction that reads and then writes fails at once with "database is
    locked" when another connection has committed since its read: SQLite cannot move its
    snapshot forward, and the busy timeout does not apply. ``BEGIN IMMEDIATE`` takes the write
    lock first, waiting for it under the busy timeout, so the transaction cannot be overtaken.
    It is used when the connection carries the :data:`WRITE_OPTION` execution option.

    Under the AUTOCOMMIT isolation level nothing is emitted: each statement commits itself, and
    some, such as VACUUM, cannot run inside a transaction at all.
    """
    if _is_autocommit(connection):
        return
    write = connection.get_execution_options().get(WRITE_OPTION, False)
    connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")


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

    On SQLite that is :func:`apply_sqlite_pragmas`, :func:`leave_transactions_to_sqlalchemy` and
    :func:`begin_sqlite_transaction`. Keyword arguments go to SQLAlchemy's
    ``create_async_engine``.
    """
    if is_sqlite(url):
        engine = create_async_engine(url, **kwargs)
        event.listen(engine.sync_engine, "connect", apply_sqlite_pragmas)
        event.listen(engine.sync_engine, "connect", leave_transactions_to_sqlalchemy)
        event.listen(engine.sync_engine, "begin", begin_sqlite_transaction)
        _keep_driver_out_of_transactions(engine.sync_engine.dialect)
        return engine
    kwargs.setdefault("pool_pre_ping", True)
    return create_async_engine(url, **kwargs)


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """A session factory that leaves loaded objects usable after a commit.

    ``expire_on_commit=False`` so a handler can read the object it just saved without a second
    round trip, which under async would be implicit IO hidden behind attribute access.
    """
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


def _writing(factory: async_sessionmaker[AsyncSession]) -> AsyncEngine:
    """``factory``'s engine, with :data:`WRITE_OPTION` on every connection it gives out."""
    bind = factory.kw.get("bind")
    if not isinstance(bind, AsyncEngine):
        raise ValueError("write=True needs a sessionmaker bound to one engine")
    return bind.execution_options(**{WRITE_OPTION: True})


@asynccontextmanager
async def session_scope(
    factory: async_sessionmaker[AsyncSession], *, write: bool = False
) -> AsyncIterator[AsyncSession]:
    """A transaction that commits on success and rolls back on any exception.

    Read-only blocks commit too. On PostgreSQL that ends them as a no-op COMMIT instead of a
    ROLLBACK, which keeps the server's rollback ratio meaningful.

    ``write=True`` is for a block that will write: on SQLite each of its transactions begins
    with ``BEGIN IMMEDIATE`` (see :func:`begin_sqlite_transaction`), so it waits for another
    process's write rather than failing after it, and so does one begun after a commit inside
    the block. It holds the write lock until the block ends, so other writers wait for the whole
    block. Other backends begin as usual. It needs a factory bound to one engine, as
    :func:`create_sessionmaker` makes.
    """
    session = factory(bind=_writing(factory)) if write else factory()
    async with session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
