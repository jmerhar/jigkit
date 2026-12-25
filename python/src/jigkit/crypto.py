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
the key file loses every value encrypted with it. A column declared with
``EncryptedText(vault, on_error="none")`` then reads as unset rather than failing every query
that loads its row, so the application can ask for the value again.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import Text, TypeDecorator

from .secrets import load_or_create_secret

logger = logging.getLogger(__name__)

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
    secret always gives the same key. HKDF does not stretch a secret, so it must be a generated,
    random one, never a password a person chose.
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


#: What :class:`EncryptedText` does with a stored value no key decrypts: ``"raise"`` the
#: :class:`DecryptionError`, read it as ``"none"``, or read it as None after calling a function
#: with the error.
OnError = Literal["raise", "none"] | Callable[[DecryptionError], object]


class EncryptedText(TypeDecorator[str]):
    """A string column stored as ciphertext, encrypted and decrypted with ``vault``.

    ``None`` is stored as NULL, unencrypted. In migrations it renders as ``sa.Text()``
    (see :func:`jigkit.migrations.render_item`), which is what it is at the DDL level.

    The database cannot compare, sort or index the plaintext: each encryption of a value gives
    different ciphertext, so a filter such as ``column == "x"`` matches nothing. Only ``IS NULL``
    and ``IS NOT NULL`` mean what they say; anything else is done in Python after loading.

    ``on_error`` decides what a stored value that none of the vault's keys decrypts reads as.
    By default it raises :class:`DecryptionError`. With ``"none"`` it reads as None, so a lost
    or replaced key file leaves the value unset rather than every query on its row failing, and
    the next value written is encrypted with the current key. A function instead of ``"none"``
    is called with the error first, for an application to tell an unreadable value from one
    never set; its return value is ignored. Either way a WARNING is logged once per stored
    value, naming neither the value nor its ciphertext. The stored value stays until a new one
    is written; assigning None writes NULL over it, since for this type None is never taken as
    unchanged from None.
    """

    impl = Text
    cache_ok = True

    def __init__(self, vault: Vault, on_error: OnError = "raise") -> None:
        """A column encrypted with ``vault``'s keys, unreadable values handled by ``on_error``."""
        if not callable(on_error) and on_error not in ("raise", "none"):
            raise ValueError(f'on_error must be "raise", "none" or a function, not {on_error!r}')
        super().__init__()
        self.vault = vault
        self.on_error = on_error
        #: Digests of the unreadable values already warned about, so a row loaded repeatedly
        #: logs once.
        self._warned: set[bytes] = set()

    def compare_values(self, x: Any, y: Any) -> bool:
        """Whether the ORM may take ``x`` as unchanged from ``y``; never so for None and None.

        An unreadable value loads as None, so assigning None to clear it would otherwise look
        like no change and leave the ciphertext in place. Assigning None to a value that really
        was NULL then writes NULL again, which costs one redundant UPDATE.
        """
        if x is None and y is None:
            return False
        return bool(x == y)

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:  # noqa: ARG002
        """Encrypt a value on its way into the database."""
        if value is None:
            return None
        return self.vault.encrypt(value)

    def process_result_value(self, value: str | None, dialect: Any) -> str | None:  # noqa: ARG002
        """Decrypt a stored value on its way out of the database."""
        if value is None:
            return None
        if self.on_error == "raise":
            return self.vault.decrypt(value)
        try:
            return self.vault.decrypt(value)
        except DecryptionError as error:
            digest = hashlib.sha256(value.encode("utf-8")).digest()
            if digest not in self._warned:
                self._warned.add(digest)
                logger.warning(
                    "an encrypted value could not be decrypted with the vault's keys "
                    "and reads as unset; writing a new value replaces it"
                )
            if callable(self.on_error):
                self.on_error(error)
            return None
