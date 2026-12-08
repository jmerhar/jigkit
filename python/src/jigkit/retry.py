"""How long a server asks a client to wait before trying again, from its Retry-After header.

It imports nothing beyond the standard library, and reads the header from any mapping with a
case-insensitive ``get``, such as httpx's or Starlette's headers.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from typing import Protocol


class Headers(Protocol):
    """Response headers: anything whose ``get`` looks a header up by name."""

    def get(self, key: str, default: None = None, /) -> str | None:
        """The header's value, or None."""
        ...


def retry_after(
    headers: Headers,
    *,
    default: float,
    minimum: float = 1.0,
    maximum: float | None = None,
    clock: Callable[[], float] = time.time,
) -> float:
    """The seconds to wait that a response's Retry-After asks for, kept within the bounds.

    The header is either a number of seconds or an HTTP date (RFC 9110). ``default`` stands in
    for a header that is missing, cannot be read, or names a time already past. The result is
    never below ``minimum`` nor above ``maximum``; ``clock`` gives the time now, in seconds since
    the epoch, for the date form.
    """
    value = (headers.get("retry-after") or "").strip()
    wait = _seconds(value, clock) if value else None
    if wait is None or wait <= 0:
        wait = default
    wait = max(wait, minimum)
    return wait if maximum is None else min(wait, maximum)


def _seconds(value: str, clock: Callable[[], float]) -> float | None:
    """The wait a Retry-After value names, or None when it is neither form."""
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    if when.tzinfo is None:
        return None
    return when.timestamp() - clock()


__all__ = ["Headers", "retry_after"]
