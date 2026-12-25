"""Text columns encrypted at rest, with the key kept in a file in the data directory.

A database dump or a backup then holds only ciphertext for the columns that need it, such as a
password or a notification URL carrying a token, while the application reads and writes them as
ordinary strings. An application creates one :class:`Vault` at import time, so model columns can
name it, and gives it its key at startup::

    from jigkit.crypto import EncryptedText, Vault

    vault = Vault()


    class Mailbox(Base):
        __tablename__ = "mailboxes"

        id: Mapped[int] = mapped_column(primary_key=True)
        password: Mapped[str | None] = mapped_column(EncryptedText(vault))


    # at startup, in every process that reads or writes the column
    vault.load(settings.data_dir / "vault.key")

Values are encrypted with Fernet (AES-128-CBC with an HMAC-SHA256), so a value altered in the
database, or read with another key, fails to decrypt instead of reading as something else. Losing
the key file loses every value encrypted with it.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import Text, TypeDecorator

from .secrets import load_or_create_secret

#: HKDF's ``info``: binds a derived key to this use, so the same secret used elsewhere yields a
#: different key there.
KEY_INFO = b"jigkit.crypto fernet key"


class VaultNotConfiguredError(RuntimeError):
    """The vault was used before :meth:`Vault.load` or :meth:`Vault.configure` gave it a key."""


class DecryptionError(ValueError):
    """A stored value could not be decrypted with any of the vault's keys.

    Either the value was encrypted with a key the vault was not given, or it was altered.
    """


def derive_key(secret: str) -> bytes:
    """The Fernet key derived from ``secret``: HKDF-SHA256, no salt, info :data:`KEY_INFO`.

    Deriving rather than using the secret directly lets any secret serve, whatever its length or
    alphabet, including one written by :func:`~jigkit.secrets.load_or_create_secret`. The same
    secret always gives the same key.
    """
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=KEY_INFO)
    return base64.urlsafe_b64encode(hkdf.derive(secret.encode("utf-8")))


class Vault:
    """The keys an application's encrypted columns use, given to it once at startup.

    It starts without a key; encrypting or decrypting before :meth:`load` or :meth:`configure`
    raises :class:`VaultNotConfiguredError`. Values are encrypted with the current key and
    decrypted with it or any previous one, so a key can be replaced while values encrypted with
    the old one stay readable until they are written again.
    """

    def __init__(self) -> None:
        """Create a vault with no key."""
        self._fernet: MultiFernet | None = None

    @property
    def configured(self) -> bool:
        """Whether the vault has a key."""
        return self._fernet is not None

    def load(self, path: Path, *previous: str) -> None:
        """Use the secret in ``path`` as the current key, generating the file if it is missing.

        The file is created owner-only by :func:`~jigkit.secrets.load_or_create_secret` and never
        rewritten. ``previous`` are earlier secrets, still accepted for decryption.
        """
        self.configure(load_or_create_secret(path), *previous)

    def configure(self, secret: str, *previous: str) -> None:
        """Use ``secret`` as the current key and ``previous`` for decryption only.

        Each secret is turned into a key with :func:`derive_key`.
        """
        self._fernet = MultiFernet([Fernet(derive_key(s)) for s in (secret, *previous)])

    def encrypt(self, plaintext: str) -> str:
        """``plaintext`` encrypted with the current key, as URL-safe base64 text."""
        return self._require().encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        """The plaintext of ``token``, decrypted with whichever of the vault's keys fits.

        Raises :class:`DecryptionError` when none does.
        """
        try:
            return self._require().decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeEncodeError) as error:
            raise DecryptionError(
                "a stored value could not be decrypted: it was encrypted with another key, "
                "or altered"
            ) from error

    def _require(self) -> MultiFernet:
        """The configured keys, or :class:`VaultNotConfiguredError`."""
        if self._fernet is None:
            raise VaultNotConfiguredError(
                "the vault has no key; call vault.load(path) at startup before using it"
            )
        return self._fernet


class EncryptedText(TypeDecorator[str]):
    """A string column stored as ciphertext, encrypted and decrypted with ``vault``.

    ``None`` is stored as NULL, unencrypted. In migrations it renders as ``sa.Text()``
    (see :func:`jigkit.migrations.render_item`), which is what it is at the DDL level.
    """

    impl = Text
    cache_ok = True

    def __init__(self, vault: Vault) -> None:
        """A column encrypted with ``vault``'s keys."""
        super().__init__()
        self.vault = vault

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:  # noqa: ARG002
        """Encrypt a value on its way into the database."""
        if value is None:
            return None
        return self.vault.encrypt(value)

    def process_result_value(self, value: str | None, dialect: Any) -> str | None:  # noqa: ARG002
        """Decrypt a stored value on its way out of the database."""
        if value is None:
            return None
        return self.vault.decrypt(value)
