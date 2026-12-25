"""The engine's backend setup and the transaction boundary."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from jigkit.db import (
    create_engine,
    create_sessionmaker,
    is_database_locked,
    is_sqlite,
    session_scope,
)


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncEngine:
    """A SQLite engine on a throwaway file, with one table."""
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as connection:
        await connection.execute(text("CREATE TABLE items (name TEXT)"))
    yield engine
    await engine.dispose()


async def _count(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        return (await connection.execute(text("SELECT count(*) FROM items"))).scalar_one()


class TestEngine:
    async def test_sqlite_connections_get_the_pragmas(self, engine: AsyncEngine) -> None:
        async with engine.connect() as connection:
            foreign_keys = (await connection.execute(text("PRAGMA foreign_keys"))).scalar_one()
            journal = (await connection.execute(text("PRAGMA journal_mode"))).scalar_one()
            timeout = (await connection.execute(text("PRAGMA busy_timeout"))).scalar_one()

        assert (foreign_keys, journal, timeout) == (1, "wal", 5000)

    async def test_sqlite_driver_leaves_transactions_to_sqlalchemy(
        self, engine: AsyncEngine
    ) -> None:
        async with engine.connect() as connection:
            raw = await connection.get_raw_connection()
            driver_level = raw.dbapi_connection.isolation_level
            level = await connection.get_isolation_level()

        # The driver begins nothing itself, while SQLAlchemy still sees SQLite's own level.
        assert driver_level is None
        assert level == "SERIALIZABLE"

    async def test_other_backends_pre_ping_their_connections(self) -> None:
        # Building the engine opens no connection, so no server is needed.
        engine = create_engine("postgresql+asyncpg://user@localhost/app")
        try:
            assert engine.pool._pre_ping is True
        finally:
            await engine.dispose()

    async def test_an_explicit_pre_ping_setting_is_kept(self) -> None:
        engine = create_engine("postgresql+asyncpg://user@localhost/app", pool_pre_ping=False)
        try:
            assert engine.pool._pre_ping is False
        finally:
            await engine.dispose()

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("sqlite+aiosqlite:///x.db", True),
            ("sqlite:///x.db", True),
            ("postgresql+asyncpg://h/d", False),
        ],
    )
    def test_is_sqlite(self, url: str, expected: bool) -> None:
        assert is_sqlite(url) is expected


class TestSessionScope:
    async def test_commits_on_success(self, engine: AsyncEngine) -> None:
        async with session_scope(create_sessionmaker(engine)) as session:
            await session.execute(text("INSERT INTO items VALUES ('kept')"))

        assert await _count(engine) == 1

    async def test_rolls_back_on_an_exception(self, engine: AsyncEngine) -> None:
        with pytest.raises(ValueError):
            async with session_scope(create_sessionmaker(engine)) as session:
                await session.execute(text("INSERT INTO items VALUES ('lost')"))
                raise ValueError("boom")

        assert await _count(engine) == 0

    async def test_rolls_back_on_cancellation(self, engine: AsyncEngine) -> None:
        # CancelledError is a BaseException, not an Exception, and a cancelled request must not
        # leave half its writes behind.
        with pytest.raises(asyncio.CancelledError):
            async with session_scope(create_sessionmaker(engine)) as session:
                await session.execute(text("INSERT INTO items VALUES ('lost')"))
                raise asyncio.CancelledError

        assert await _count(engine) == 0

    async def test_objects_stay_readable_after_the_commit(self, engine: AsyncEngine) -> None:
        factory = create_sessionmaker(engine)

        assert factory.kw["expire_on_commit"] is False
        assert factory.kw["autoflush"] is False


@pytest.fixture
async def other(tmp_path: Path, engine: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    """A second engine on ``engine``'s file, as a second process would open it."""
    other = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    yield other
    await other.dispose()


async def _insert(engine: AsyncEngine, name: str) -> None:
    async with session_scope(create_sessionmaker(engine)) as session:
        await session.execute(text("INSERT INTO items VALUES (:name)"), {"name": name})


async def _assert_writer_waits(other: AsyncEngine, session: AsyncSession) -> None:
    """Prove ``session`` holds the write lock: ``other``'s insert waits until it commits."""
    waiting = asyncio.create_task(_insert(other, "after"))
    await asyncio.sleep(0.3)
    assert not waiting.done()
    await session.execute(text("INSERT INTO items VALUES ('first')"))
    await session.commit()
    await waiting


class TestConcurrentWriters:
    async def test_a_plain_transaction_overtaken_after_its_read_cannot_write(
        self, engine: AsyncEngine, other: AsyncEngine
    ) -> None:
        # Why write=True exists: SQLite cannot move a reader's snapshot past another
        # connection's commit, and fails at once rather than waiting.
        with pytest.raises(OperationalError, match="database is locked") as raised:
            async with session_scope(create_sessionmaker(engine)) as session:
                await session.execute(text("SELECT count(*) FROM items"))
                await _insert(other, "overtaking")
                await session.execute(text("INSERT INTO items VALUES ('late')"))

        assert await _count(engine) == 1
        assert is_database_locked(raised.value)

    @pytest.mark.parametrize(
        "error",
        [
            ValueError("database is locked"),
            OperationalError("SELECT 1", {}, Exception("database is locked")),
        ],
    )
    def test_other_errors_are_not_a_locked_database(self, error: Exception) -> None:
        assert is_database_locked(error) is False

    async def test_a_writing_transaction_takes_the_write_lock_when_it_begins(
        self, engine: AsyncEngine, other: AsyncEngine
    ) -> None:
        async with session_scope(create_sessionmaker(engine), write=True) as session:
            # Only a read has run, and still the other writer has to wait.
            await session.execute(text("SELECT count(*) FROM items"))
            await _assert_writer_waits(other, session)
            await session.commit()
            # A transaction begun after a commit inside the block writes too.
            await session.execute(text("SELECT count(*) FROM items"))
            await _assert_writer_waits(other, session)

        assert await _count(engine) == 4

    async def test_autocommit_runs_statements_outside_a_transaction(
        self, engine: AsyncEngine
    ) -> None:
        async with engine.connect() as connection:
            autocommit = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await autocommit.exec_driver_sql("VACUUM")
        # The pooled connection goes back with the driver's transaction handling still off.
        async with engine.connect() as connection:
            raw = await connection.get_raw_connection()
            assert raw.dbapi_connection.isolation_level is None

    async def test_an_autocommit_engine_runs_statements_outside_a_transaction(
        self, tmp_path: Path
    ) -> None:
        engine = create_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'auto.db'}", isolation_level="AUTOCOMMIT"
        )
        try:
            async with engine.connect() as connection:
                await connection.exec_driver_sql("VACUUM")
        finally:
            await engine.dispose()

    async def test_writing_needs_a_factory_bound_to_one_engine(self) -> None:
        with pytest.raises(ValueError, match="bound to one engine"):
            async with session_scope(async_sessionmaker(), write=True):
                pass

    async def test_writing_transactions_that_read_first_all_succeed(
        self, engine: AsyncEngine, other: AsyncEngine
    ) -> None:
        async def read_then_write(target: AsyncEngine, number: int) -> None:
            async with session_scope(create_sessionmaker(target), write=True) as session:
                count = (await session.execute(text("SELECT count(*) FROM items"))).scalar_one()
                await asyncio.sleep(0.01)
                await session.execute(
                    text("INSERT INTO items VALUES (:name)"), {"name": f"{number}:{count}"}
                )

        await asyncio.gather(*(read_then_write(engine if n % 2 else other, n) for n in range(8)))

        async with engine.connect() as connection:
            names = (await connection.execute(text("SELECT name FROM items"))).scalars().all()
        # Each saw every write before its own: the counts it read are 0 to 7, once each.
        assert sorted(int(name.split(":")[1]) for name in names) == list(range(8))


class TestSavepoints:
    @pytest.fixture
    async def things(self, engine: AsyncEngine) -> AsyncEngine:
        """``engine`` with a table whose primary key a second insert can collide with."""
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE things (id INTEGER PRIMARY KEY)"))
        return engine

    async def test_a_failed_savepoint_rolls_back_alone(self, things: AsyncEngine) -> None:
        async with session_scope(create_sessionmaker(things)) as session:
            await session.execute(text("INSERT INTO things VALUES (1)"))
            with pytest.raises(IntegrityError):
                async with session.begin_nested():
                    await session.execute(text("INSERT INTO things VALUES (2)"))
                    await session.execute(text("INSERT INTO things VALUES (1)"))
            await session.execute(text("INSERT INTO things VALUES (3)"))

        assert await _ids(things) == [1, 3]

    async def test_a_released_savepoint_is_undone_with_its_transaction(
        self, things: AsyncEngine
    ) -> None:
        with pytest.raises(ValueError):
            async with session_scope(create_sessionmaker(things)) as session:
                async with session.begin_nested():
                    await session.execute(text("INSERT INTO things VALUES (1)"))
                raise ValueError("boom")

        assert await _ids(things) == []


async def _ids(engine: AsyncEngine) -> list[int]:
    async with engine.connect() as connection:
        return list((await connection.execute(text("SELECT id FROM things"))).scalars())
