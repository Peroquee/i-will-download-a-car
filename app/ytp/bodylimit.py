"""A limit on the size of a request body, before any handler reads it (#111).

Starlette buffers a whole body when a handler calls `request.body()` or `request.json()`, and
uvicorn has no limit of its own, so one POST to the public `/api/auth/login` could make the app
allocate as much memory as the sender liked. This middleware refuses it first:

* a `Content-Length` over the limit is answered `413` at once, the body is never read;
* a body without a length (chunked) is counted while it streams in; the read that passes the
  limit raises `HTTPException(413)`, which Starlette (and FastAPI's body parsing, which re-raises
  it) turns into the same JSON answer.

The limit is `MAX_REQUEST_BYTES` for every route. The biggest real body is the YouTube cookies
file (1 MiB, `youtube_cookies.MAX_BYTES`, which keeps its own, more helpful message); everything
else is a small JSON object. The reverse proxy has the same limit (`request_body { max_size 2MB }`
in `proxy/Caddyfile`), so a request that would be refused here does not reach the app at all.
"""

from __future__ import annotations

import json
from collections.abc import MutableMapping
from typing import Any

from starlette.exceptions import HTTPException

MAX_REQUEST_BYTES = 2 * 1024 * 1024
TOO_LARGE = "the request is too large"
_BODY = json.dumps({"detail": TOO_LARGE}).encode()


class BodyLimitMiddleware:
    def __init__(self, app: Any, *, limit: int = MAX_REQUEST_BYTES):
        self.app = app
        self.limit = limit

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                if value.isdigit() and int(value) > self.limit:
                    await send(
                        {
                            "type": "http.response.start",
                            "status": 413,
                            "headers": [
                                (b"content-type", b"application/json"),
                                (b"content-length", str(len(_BODY)).encode()),
                                (b"connection", b"close"),
                            ],
                        }
                    )
                    await send({"type": "http.response.body", "body": _BODY})
                    return
                break
        seen = 0

        async def counted() -> MutableMapping[str, Any]:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:
                    raise HTTPException(413, TOO_LARGE)
            return message

        await self.app(scope, counted, send)
