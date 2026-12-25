"""Vault and EncryptedText, through a real SQLite database."""

import logging
import stat
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import Integer, Text, select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from jigkit.crypto import (
    DecryptionError,
    EncryptedText,
    Vault,
    VaultNotConfiguredError,
    derive_key,
)
from jigkit.db import create_engine, create_sessionmaker, session_scope
from jigkit.migrations import render_item

vault = Vault()


class Base(DeclarativeBase):
    """A metadata of this module's own, apart from the shared Base."""


class Mailbox(Base):
    """A row with an encrypted, nullable column."""

    __tablename__ = "mailboxes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    password: Mapped[str | None] = mapped_column(EncryptedText(vault))


#: The errors the settings table's lenient column was handed, in order.
UNREADABLE: list[DecryptionError] = []


class Settings(Base):
    """A single row whose secrets read as unset when no key decrypts them."""

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    token: Mapped[str | None] = mapped_column(EncryptedText(vault, on_error="none"))
    apprise_url: Mapped[str | None] = mapped_column(
        EncryptedText(vault, on_error=UNREADABLE.append)
    )


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """A SQLite database with the mailboxes table, and the vault given a key."""
    vault.configure("current secret")
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


async def _save(engine: AsyncEngine, password: str | None) -> None:
    async with session_scope(create_sessionmaker(engine)) as session:
        session.add(Mailbox(id=1, password=password))


async def _load(engine: AsyncEngine) -> str | None:
    async with session_scope(create_sessionmaker(engine)) as session:
        return (await session.execute(select(Mailbox.password))).scalar_one()


async def _raw(engine: AsyncEngine) -> str | None:
    async with engine.connect() as connection:
        return (await connection.execute(text("SELECT password FROM mailboxes"))).scalar_one()


async def _save_again(engine: AsyncEngine, password: str) -> None:
    async with session_scope(create_sessionmaker(engine)) as session:
        mailbox = await session.get(Mailbox, 1)
        assert mailbox is not None
        mailbox.password = password


class TestEncryptedText:
    async def test_a_value_reads_back_as_written(self, engine: AsyncEngine) -> None:
        await _save(engine, "hunter2 ✓")

        assert await _load(engine) == "hunter2 ✓"

    async def test_the_database_holds_only_ciphertext(self, engine: AsyncEngine) -> None:
        await _save(engine, "hunter2")

        stored = await _raw(engine)
        assert stored is not None
        assert "hunter2" not in stored
        assert vault.decrypt(stored) == "hunter2"

    async def test_none_is_stored_as_null(self, engine: AsyncEngine) -> None:
        await _save(engine, None)

        assert await _raw(engine) is None
        assert await _load(engine) is None

    async def test_a_value_encrypted_with_another_key_is_refused(self, engine: AsyncEngine) -> None:
        await _save(engine, "hunter2")
        vault.configure("another secret")

        with pytest.raises(DecryptionError, match="another key"):
            await _load(engine)

    async def test_a_previous_key_still_decrypts(self, engine: AsyncEngine) -> None:
        await _save(engine, "hunter2")
        vault.configure("next secret", "current secret")

        assert await _load(engine) == "hunter2"
        await _save_again(engine, "changed")
        vault.configure("next secret")
        assert await _load(engine) == "changed"

    def test_renders_in_migrations_as_plain_text(self) -> None:
        assert render_item("type", EncryptedText(vault), None) == "sa.Text()"
        assert render_item("column", EncryptedText(vault), None) is False


class TestVault:
    def test_an_unconfigured_vault_refuses_to_encrypt_or_decrypt(self) -> None:
        unconfigured = Vault()

        assert not unconfigured.configured
        with pytest.raises(VaultNotConfiguredError, match="vault.load"):
            unconfigured.encrypt("x")
        with pytest.raises(VaultNotConfiguredError):
            unconfigured.decrypt("x")

    def test_something_that_is_not_a_token_is_refused(self) -> None:
        configured = Vault()
        configured.configure("secret")

        assert configured.configured
        with pytest.raises(DecryptionError):
            configured.decrypt("plaintext left in the column")
        with pytest.raises(DecryptionError):
            configured.decrypt("not ascii ✓")

    def test_load_creates_an_owner_only_key_file_and_reuses_it(self, tmp_path: Path) -> None:
        path = tmp_path / "keys" / "vault.key"
        first = Vault()
        first.load(path)
        token = first.encrypt("hunter2")

        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        contents = path.read_text()
        second = Vault()
        second.load(path)
        assert second.decrypt(token) == "hunter2"
        assert path.read_text() == contents

    def test_load_accepts_previous_secrets(self, tmp_path: Path) -> None:
        old = Vault()
        old.configure("old secret")
        token = old.encrypt("hunter2")

        rotated = Vault()
        rotated.load(tmp_path / "vault.key", "old secret")

        assert rotated.decrypt(token) == "hunter2"

    def test_the_derived_key_is_deterministic_and_per_secret(self) -> None:
        assert derive_key("a") == derive_key("a")
        assert derive_key("a") != derive_key("b")
        assert len(derive_key("a")) == 44


class TestUnreadableValues:
    """A key file lost or replaced, under each ``on_error``."""

    @pytest.fixture
    async def replaced(self, engine: AsyncEngine) -> AsyncEngine:
        """A settings row written with one key, read back with another."""
        UNREADABLE.clear()
        async with session_scope(create_sessionmaker(engine)) as session:
            session.add(Settings(id=1, name="kept", token="t0ken", apprise_url="mailto://x"))
        vault.configure("a replaced key file")
        return engine

    async def test_an_unreadable_value_reads_as_unset_and_warns_once(
        self, replaced: AsyncEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.WARNING, logger="jigkit.crypto")
        factory = create_sessionmaker(replaced)
        for _ in range(3):
            async with session_scope(factory) as session:
                row = await session.get(Settings, 1)
                assert row is not None
                assert (row.name, row.token, row.apprise_url) == ("kept", None, None)

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        # Once for each of the two stored values, however often the row is loaded.
        assert len(warnings) == 2
        assert "t0ken" not in caplog.text and "mailto" not in caplog.text

    async def test_the_function_is_told_of_each_unreadable_read(
        self, replaced: AsyncEngine
    ) -> None:
        async with session_scope(create_sessionmaker(replaced)) as session:
            await session.get(Settings, 1)

        assert len(UNREADABLE) == 1
        assert isinstance(UNREADABLE[0], DecryptionError)

    async def test_a_new_value_is_written_with_the_current_key(self, replaced: AsyncEngine) -> None:
        factory = create_sessionmaker(replaced)
        async with session_scope(factory) as session:
            row = await session.get(Settings, 1)
            assert row is not None
            row.token = "fresh"
        async with replaced.connect() as connection:
            stored = (await connection.execute(text("SELECT token FROM settings"))).scalar_one()

        assert vault.decrypt(stored) == "fresh"
        async with session_scope(factory) as session:
            assert (await session.get(Settings, 1)).token == "fresh"

    async def test_assigning_none_clears_an_unreadable_value(self, replaced: AsyncEngine) -> None:
        factory = create_sessionmaker(replaced)
        async with session_scope(factory) as session:
            row = await session.get(Settings, 1)
            assert row is not None and row.token is None
            row.token = None
        async with replaced.connect() as connection:
            stored = (await connection.execute(text("SELECT token FROM settings"))).scalar_one()

        assert stored is None

    def test_values_compare_as_strings_but_none_never_equals_none(self) -> None:
        column = EncryptedText(vault)

        assert column.compare_values("a", "a") is True
        assert column.compare_values("a", "b") is False
        assert column.compare_values("a", None) is False
        assert column.compare_values(None, None) is False

    def test_on_error_must_be_one_it_knows(self) -> None:
        with pytest.raises(ValueError, match="on_error"):
            EncryptedText(vault, on_error="ignore")  # type: ignore[arg-type]
