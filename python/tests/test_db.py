"""The engine's backend setup and the transaction boundary."""

import asyncio
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from jigkit.db import (
    create_engine,
    create_sessionmaker,
    is_database_locked,
    is_sqlite,
    is_writing,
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


@contextmanager
def statements(engine: AsyncEngine) -> Iterator[list[str]]:
    """The statements ``engine``'s connections run meanwhile."""
    seen: list[str] = []

    def record(_connection, _cursor, statement, *_args) -> None:
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


class TestEngine:
    async def test_sqlite_connections_get_the_pragmas(self, engine: AsyncEngine) -> None:
        async with engine.connect() as connection:
            foreign_keys = (await connection.execute(text("PRAGMA foreign_keys"))).scalar_one()
            journal = (await connection.execute(text("PRAGMA journal_mode"))).scalar_one()
            timeout = (await connection.execute(text("PRAGMA busy_timeout"))).scalar_one()

        assert (foreign_keys, journal, timeout) == (1, "wal", 5000)

    async def test_plain_transactions_are_left_to_the_driver(self, engine: AsyncEngine) -> None:
        with statements(engine) as seen:
            async with session_scope(create_sessionmaker(engine)) as session:
                await session.execute(text("SELECT count(*) FROM items"))
                await session.execute(text("INSERT INTO items VALUES ('x')"))
            async with engine.connect() as connection:
                raw = await connection.get_raw_connection()
                driver_level = raw.dbapi_connection.isolation_level

        # The driver begins its own transaction at the insert, as sqlite3 does by default.
        assert not [statement for statement in seen if statement.startswith("BEGIN")]
        assert driver_level == ""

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


@contextmanager
def holding_the_write_lock(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """Another process's connection, holding the write lock until the block ends."""
    holder = sqlite3.connect(tmp_path / "test.db", isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        yield holder
    finally:
        holder.execute("ROLLBACK")
        holder.close()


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


class TestPlainTransactions:
    async def test_a_read_then_write_waits_for_another_writer(
        self, engine: AsyncEngine, tmp_path: Path
    ) -> None:
        with holding_the_write_lock(tmp_path) as holder:

            async def write() -> None:
                async with session_scope(create_sessionmaker(engine)) as session:
                    await session.execute(text("SELECT count(*) FROM items"))
                    await session.execute(text("INSERT INTO items VALUES ('late')"))

            waiting = asyncio.create_task(write())
            await asyncio.sleep(0.3)
            assert not waiting.done()
            holder.execute("COMMIT")
            holder.execute("BEGIN")
            await waiting

        assert await _count(engine) == 1

    async def test_each_read_sees_the_latest_commits(
        self, engine: AsyncEngine, other: AsyncEngine
    ) -> None:
        async with create_sessionmaker(engine)() as session:
            first = (await session.execute(text("SELECT count(*) FROM items"))).scalar_one()
            await _insert(other, "meanwhile")
            second = (await session.execute(text("SELECT count(*) FROM items"))).scalar_one()

        assert (first, second) == (0, 1)

    async def test_another_writer_can_come_between_a_read_and_its_write(
        self, engine: AsyncEngine, other: AsyncEngine
    ) -> None:
        # Why write=True exists: the count read here is stale by the time it is written.
        async with session_scope(create_sessionmaker(engine)) as session:
            count = (await session.execute(text("SELECT count(*) FROM items"))).scalar_one()
            await _insert(other, "meanwhile")
            await session.execute(text("INSERT INTO items VALUES (:n)"), {"n": f"saw {count}"})

        async with engine.connect() as connection:
            names = (await connection.execute(text("SELECT name FROM items"))).scalars().all()
        assert sorted(names) == ["meanwhile", "saw 0"]


class TestWritingTransactions:
    async def test_the_write_lock_is_taken_when_each_transaction_begins(
        self, engine: AsyncEngine, other: AsyncEngine
    ) -> None:
        async with session_scope(create_sessionmaker(engine), write=True) as session:
            assert is_writing(session)
            # Only a read has run, and still the other writer has to wait.
            await session.execute(text("SELECT count(*) FROM items"))
            await _assert_writer_waits(other, session)
            # A transaction begun after a commit inside the block writes too.
            await session.execute(text("SELECT count(*) FROM items"))
            await _assert_writer_waits(other, session)

        assert await _count(engine) == 4

    async def test_no_other_writer_comes_between_their_reads_and_writes(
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

    async def test_a_lock_not_had_within_the_busy_timeout_is_a_locked_database(
        self, engine: AsyncEngine, tmp_path: Path
    ) -> None:
        def short_timeout(dbapi_connection, _record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA busy_timeout=100")
            cursor.close()

        event.listen(engine.sync_engine, "connect", short_timeout)
        await engine.dispose()
        with (
            holding_the_write_lock(tmp_path),
            pytest.raises(OperationalError, match="database is locked") as raised,
        ):
            async with session_scope(create_sessionmaker(engine), write=True) as session:
                await session.execute(text("SELECT 1"))

        assert is_database_locked(raised.value)
        # The connection goes back to the pool usable.
        await _insert(engine, "after")
        assert await _count(engine) == 1

    @pytest.mark.parametrize(
        "error",
        [
            ValueError("database is locked"),
            OperationalError("SELECT 1", {}, Exception("database is locked")),
        ],
    )
    def test_other_errors_are_not_a_locked_database(self, error: Exception) -> None:
        assert is_database_locked(error) is False

    async def test_a_plain_session_is_not_writing(self, engine: AsyncEngine) -> None:
        async with session_scope(create_sessionmaker(engine)) as session:
            assert not is_writing(session)

    async def test_a_factory_bound_to_a_connection_is_used_as_it_is(
        self, engine: AsyncEngine
    ) -> None:
        async with engine.connect() as connection:
            await connection.begin()
            factory = async_sessionmaker(bind=connection)
            async with session_scope(factory, write=True) as session:
                assert not is_writing(session)
                await session.execute(text("INSERT INTO items VALUES ('inside')"))
            await connection.rollback()

        assert await _count(engine) == 0

    async def test_writing_needs_a_factory_with_a_bind(self) -> None:
        with pytest.raises(ValueError, match="bound to an engine or a connection"):
            async with session_scope(async_sessionmaker(), write=True):
                pass


class TestAutocommit:
    async def test_statements_run_outside_a_transaction(self, engine: AsyncEngine) -> None:
        async with engine.connect() as connection:
            autocommit = await connection.execution_options(
                isolation_level="AUTOCOMMIT", jigkit_write=True
            )
            await autocommit.exec_driver_sql("VACUUM")
        # The pooled connection goes back with the driver's own transaction handling.
        async with engine.connect() as connection:
            raw = await connection.get_raw_connection()
            assert raw.dbapi_connection.isolation_level == ""

    async def test_an_autocommit_engine_runs_statements_outside_a_transaction(
        self, tmp_path: Path
    ) -> None:
        engine = create_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'auto.db'}", isolation_level="AUTOCOMMIT"
        )
        try:
            async with engine.execution_options(jigkit_write=True).connect() as connection:
                await connection.exec_driver_sql("VACUUM")
        finally:
            await engine.dispose()


class TestSavepoints:
    @pytest.fixture
    async def things(self, engine: AsyncEngine) -> AsyncEngine:
        """``engine`` with a table whose primary key a second insert can collide with."""
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE things (id INTEGER PRIMARY KEY)"))
        return engine

    async def test_a_failed_savepoint_rolls_back_alone(self, things: AsyncEngine) -> None:
        async with session_scope(create_sessionmaker(things), write=True) as session:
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
            async with session_scope(create_sessionmaker(things), write=True) as session:
                async with session.begin_nested():
                    await session.execute(text("INSERT INTO things VALUES (1)"))
                raise ValueError("boom")

        assert await _ids(things) == []


async def _ids(engine: AsyncEngine) -> list[int]:
    async with engine.connect() as connection:
        return list((await connection.execute(text("SELECT id FROM things"))).scalars())
