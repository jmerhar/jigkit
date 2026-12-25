"""The logged-in user's own account."""

from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from conftest import NOTIFY_URL, PASSWORD
from fastapi import FastAPI
from jigkit.testing.notify import RecordingSender
from sqlalchemy import event, text


@contextmanager
def begins(app: FastAPI) -> Iterator[list[str]]:
    """The BEGIN statements the application's database connections run meanwhile."""
    seen: list[str] = []

    def record(_connection, _cursor, statement, *_args) -> None:
        if statement.startswith("BEGIN"):
            seen.append(statement)

    engine = app.state.services.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


async def test_the_name_and_language_can_be_changed(client: httpx.AsyncClient, user) -> None:
    response = await client.put("/api/account", json={"name": "Ana Silva", "language": "pt-PT"})

    assert response.json()["name"] == "Ana Silva" and response.json()["language"] == "pt-PT"
    cleared = await client.put("/api/account", json={"name": "Ana", "language": "xx"})
    assert cleared.json()["language"] is None


async def test_a_new_password_logs_out_every_other_browser(client, user, new_client) -> None:
    async with new_client() as phone:
        await phone.post("/api/auth/login", json={"login": "ana", "password": PASSWORD})
        wrong = await client.put(
            "/api/account/password", json={"current": "nope", "new": "a new password"}
        )
        short = await client.put(
            "/api/account/password", json={"current": PASSWORD, "new": "short"}
        )
        changed = await client.put(
            "/api/account/password", json={"current": PASSWORD, "new": "a new password"}
        )

        assert (wrong.status_code, wrong.json()["detail"]) == (403, "wrong_password")
        assert (short.status_code, short.json()["detail"]) == (422, "password_too_short")
        assert changed.status_code == 204
        assert (await phone.get("/api/auth/me")).status_code == 401
        assert (await client.get("/api/auth/me")).status_code == 200


async def test_a_test_notification_goes_to_the_configured_url(
    client: httpx.AsyncClient, user, sender: RecordingSender
) -> None:
    assert (await client.post("/api/account/test-notification")).status_code == 204

    (sent,) = sender.sent
    assert sent.urls == [NOTIFY_URL] and "Ana" in sent.body


async def test_a_change_takes_the_write_lock_and_a_test_notification_does_not(
    app: FastAPI, client: httpx.AsyncClient, user
) -> None:
    # Sending waits on the network; holding the write lock meanwhile would stall every writer.
    with begins(app) as sent:
        await client.post("/api/account/test-notification")
    with begins(app) as changed:
        await client.put("/api/account", json={"name": "Ana", "language": None})

    assert sent == []
    assert changed == ["BEGIN IMMEDIATE"]


async def test_a_read_only_route_leaves_a_stale_session_for_the_next_request(
    app: FastAPI, client: httpx.AsyncClient, user
) -> None:
    engine = app.state.services.engine
    stale = "2000-01-01 00:00:00.000000"
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE session SET last_seen_at = :t"), {"t": stale})

    async def last_seen() -> str:
        async with engine.connect() as connection:
            return (await connection.execute(text("SELECT last_seen_at FROM session"))).scalar()

    await client.post("/api/account/test-notification")
    assert await last_seen() == stale
    await client.get("/api/auth/me")
    assert await last_seen() != stale


async def test_a_notification_that_fails_says_so(client, user, sender: RecordingSender) -> None:
    sender.accept = False
    response = await client.post("/api/account/test-notification")

    assert (response.status_code, response.json()["detail"]) == (502, "notification_failed")


async def test_without_a_url_there_is_nothing_to_send(client, user, settings) -> None:
    settings.notify_url = None
    me = (await client.get("/api/auth/me")).json()
    response = await client.post("/api/account/test-notification")

    assert me["notifications"] is False
    assert (response.status_code, response.json()["detail"]) == (404, "notifications_off")
