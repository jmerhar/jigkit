"""retry_after: the wait a Retry-After header asks for, in either form, kept within bounds."""

from __future__ import annotations

import httpx
import pytest

from jigkit.retry import retry_after

#: Sun, 06 Nov 1994 08:49:37 GMT, the date RFC 9110 uses in its examples.
NOW = 784111777.0


def headers(value: str | None) -> httpx.Headers:
    return httpx.Headers({} if value is None else {"Retry-After": value})


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("120", 120.0),
        (" 30 ", 30.0),
        ("Sun, 06 Nov 1994 08:50:37 GMT", 60.0),
        ("Sun, 06 Nov 1994 08:40:37 GMT", 45.0),
        (None, 45.0),
        ("", 45.0),
        ("soon", 45.0),
        ("-5", 45.0),
        ("1.5", 45.0),
        ("0", 45.0),
        ("Sun, 06 Nov 1994 08:50:37", 45.0),
    ],
)
def test_reads_seconds_or_a_date_and_falls_back_to_the_default(
    value: str | None, expected: float
) -> None:
    assert retry_after(headers(value), default=45, clock=lambda: NOW) == expected


def test_keeps_the_wait_within_its_bounds() -> None:
    assert retry_after(headers("0"), default=0.2) == 1.0
    assert retry_after(headers("3600"), default=60, maximum=300) == 300
    assert retry_after(headers("5"), default=60, minimum=10) == 10
    assert retry_after(headers(None), default=600, maximum=120) == 120


def test_reads_any_mapping_with_get() -> None:
    assert retry_after({"retry-after": "7"}, default=60) == 7.0
