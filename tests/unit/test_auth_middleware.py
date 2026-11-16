"""AuthMiddleware off the event loop (#116): a slow session lookup must not stall the API."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from ytp import accounts
from ytp.auth import COOKIE, AuthMiddleware


def test_a_slow_session_lookup_does_not_block_the_event_loop(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow_lookup(db, token):
        started.set()
        release.wait(5.0)  # a write transaction holds the database lock
        return None

    monkeypatch.setattr(accounts, "session_account", slow_lookup)

    async def fake_app(scope, receive, send) -> None:  # pragma: no cover - must not be reached
        raise AssertionError("the session lookup did not finish, so the app must not run")

    async def send(message) -> None:
        pass

    middleware = AuthMiddleware(fake_app, routes=lambda: [], database=lambda: object())
    scope: dict[str, Any] = {
        "type": "http",
        "path": "/api/jobs",
        "method": "GET",
        "headers": [(b"cookie", f"{COOKIE}=a-token".encode())],
    }

    async def main() -> None:
        ticks = 0

        async def ticker() -> None:
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.01)

        ticker_task = asyncio.create_task(ticker())
        request = asyncio.create_task(middleware(scope, {}, send))
        # Wait for the lookup to start without blocking the loop ourselves.
        while not started.is_set():
            await asyncio.sleep(0.01)
        before = ticks
        await asyncio.sleep(0.1)
        assert ticks > before, "the event loop was blocked by the session lookup"
        assert not request.done()
        release.set()
        await request
        ticker_task.cancel()

    asyncio.run(main())
