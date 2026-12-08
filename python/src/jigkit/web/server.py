"""Running an application with uvicorn, the way every application built on jigkit runs.

- :func:`serve` runs the application, as its container's command.
- :class:`SideServer` runs a second listener for one small ASGI app, such as a webhook route on a
  port of its own, inside the application's process so it shares its services.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import Iterator
from typing import Any

import uvicorn
from starlette.types import ASGIApp

from jigkit.settings import AppSettings

#: Inside the container; the compose file decides what the host publishes.
HOST = "0.0.0.0"  # noqa: S104
PORT = 8000


def serve(
    factory: str,
    settings: AppSettings,
    *,
    reload: bool = False,
    host: str = HOST,
    port: int = PORT,
    **uvicorn_options: Any,
) -> None:
    """Serve the application ``factory`` builds, an import string such as ``myapp.api:create_app``.

    - The logging the application configured is kept (``log_config=None``) instead of
      uvicorn's own handlers replacing it.
    - X-Forwarded-For and X-Forwarded-Proto are believed only from
      ``settings.forwarded_allow_ips``: they decide the client address a login throttle counts
      and whether a session cookie is Secure, so believing them from anyone lets a client
      choose both.
    - No ``Server`` header names the server software.
    - ``reload`` restarts on source changes, for development.

    Further keyword arguments go to ``uvicorn.run``.
    """
    options: dict[str, Any] = {
        "factory": True,
        "host": host,
        "port": port,
        **_options(settings),
        "reload": reload,
    }
    options.update(uvicorn_options)
    uvicorn.run(factory, **options)


def _options(settings: AppSettings) -> dict[str, Any]:
    """The uvicorn options every listener shares; :func:`serve` explains each."""
    return {
        "log_config": None,
        "proxy_headers": True,
        "forwarded_allow_ips": settings.forwarded_allow_ips,
        "server_header": False,
    }


class _QuietServer(uvicorn.Server):
    """A uvicorn server that leaves SIGINT and SIGTERM alone, for the main server to handle."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        """Install no signal handlers: shutdown belongs to the main server."""
        yield


class SideServer:
    """A second listener for ``app``, started and stopped inside the main application's lifespan.

    It serves in the same process and event loop, so ``app`` can use the application's services
    (its database, a running collector) while being published on a port of its own, such as a
    webhook route reachable from outside while the rest stays private. It has :func:`serve`'s
    logging, forwarded-header and Server-header behaviour, runs no lifespan of its own, and
    leaves the process's signals to the main server.
    """

    def __init__(self, app: ASGIApp, settings: AppSettings, *, port: int, host: str = HOST) -> None:
        self._config = uvicorn.Config(
            app, host=host, port=port, lifespan="off", **_options(settings)
        )
        self._server: _QuietServer | None = None
        self._socket: socket.socket | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def port(self) -> int:
        """The port it listens on, which a ``port`` of 0 leaves to the system."""
        if self._socket is None:
            raise RuntimeError("the side server has not been started")
        return self._socket.getsockname()[1]

    async def start(self) -> None:
        """Bind the port, raising when it cannot, and serve on a background task.

        It can be started again once stopped. A start that fails or is cancelled leaves nothing
        running and the port closed.
        """
        if self._task is not None:
            raise RuntimeError("the side server is already running")
        # Bound here rather than by uvicorn, which exits the process on a port it cannot bind.
        family = socket.AF_INET6 if ":" in self._config.host else socket.AF_INET
        self._socket = socket.create_server((self._config.host, self._config.port), family=family)
        # A uvicorn server runs once: its state stays exited after a shutdown.
        self._server = _QuietServer(self._config)
        self._task = asyncio.create_task(self._server.serve(sockets=[self._socket]))
        try:
            while not self._server.started:
                if self._task.done():
                    self._task.result()
                    raise RuntimeError("the side server stopped before it started")
                await asyncio.sleep(0.01)
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        """Finish the requests in flight, close the port and wait for the task."""
        if self._task is None:
            return
        # A task is only ever started on a bound socket, with its server.
        assert self._server is not None and self._socket is not None
        self._server.should_exit = True
        try:
            await self._task
        finally:
            self._task = None
            self._server = None
            self._socket.close()
            self._socket = None
