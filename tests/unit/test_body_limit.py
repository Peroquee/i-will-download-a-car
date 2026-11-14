"""A request body is limited before any handler reads it (#111)."""

from __future__ import annotations

import asyncio
import json

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from tests.helpers.accounts_app import ADMIN, PASSWORD, client_for, running
from ytp.bodylimit import MAX_REQUEST_BYTES, BodyLimitMiddleware

pytestmark = [pytest.mark.real_auth, pytest.mark.security]

LIMIT = 1000


class Reads:
    """An ASGI app that reads its body (like `request.body()`) and says how much it got."""

    called = False

    async def __call__(self, scope, receive, send):
        self.called = True
        request = Request(scope, receive)
        size = len(await request.body())
        await JSONResponse({"size": size})(scope, receive, send)


async def asgi_post(app, path, chunks, *, declared=None, headers=()):
    """A POST made by hand, so a body can arrive in pieces without a Content-Length (chunked)
    and the test can count how many pieces the app asked for."""
    sent: list[dict] = []
    asked = 0
    queue = list(chunks)

    async def receive():
        nonlocal asked
        asked += 1
        if queue:
            return {"type": "http.request", "body": queue.pop(0), "more_body": bool(queue)}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    raw_headers = [(b"host", b"testserver"), (b"content-type", b"application/json"), *headers]
    if declared is not None:
        raw_headers.append((b"content-length", str(declared).encode()))
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
    }
    await app(scope, receive, send)
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body, asked


def test_a_declared_length_over_the_limit_is_refused_without_reading_the_body():
    inner = Reads()
    app = BodyLimitMiddleware(inner, limit=LIMIT)
    status, body, asked = asyncio.run(
        asgi_post(app, "/", [b"x" * 10], declared=LIMIT + 1)  # the body is never looked at
    )
    assert status == 413
    assert json.loads(body) == {"detail": "the request is too large"}
    assert asked == 0
    assert not inner.called


def test_a_body_without_a_length_is_counted_while_it_streams_and_stops_at_the_limit():
    inner = Reads()
    app = BodyLimitMiddleware(Starlette(routes=[Route("/", inner, methods=["POST"])]), limit=LIMIT)
    chunks = [b"x" * 400 for _ in range(100)]  # 40,000 bytes, announced by nobody
    status, body, asked = asyncio.run(asgi_post(app, "/", chunks))
    assert status == 413
    assert b"the request is too large" in body  # (plain text from this bare Starlette app)
    assert asked == 3, "the third piece passes 1000 bytes: nothing after it is read"


def test_a_body_within_the_limit_gets_through_unchanged():
    app = BodyLimitMiddleware(
        Starlette(routes=[Route("/", Reads(), methods=["POST"])]), limit=LIMIT
    )
    status, body, _ = asyncio.run(asgi_post(app, "/", [b"x" * 400, b"y" * 500], declared=900))
    assert status == 200
    assert json.loads(body) == {"size": 900}


def test_the_limit_is_two_mebibytes_and_above_the_cookies_file():
    from ytp import youtube_cookies

    assert MAX_REQUEST_BYTES == 2 * 1024 * 1024
    assert MAX_REQUEST_BYTES > youtube_cookies.MAX_BYTES, "the cookies file keeps its own message"


# --- the real app: the login (no account needed) and one JSON route ---------------------------


def test_the_login_refuses_a_huge_body_before_reading_it(tmp_path):
    with running(tmp_path) as client:
        browser = client_for(client, None)
        answer = browser.post("/api/auth/login", content=b"{" + b"x" * (MAX_REQUEST_BYTES + 1))
        assert answer.status_code == 413
        assert answer.json() == {"detail": "the request is too large"}
        assert "content-security-policy" in answer.headers, "a 413 carries the security headers"


def test_the_login_reads_at_most_its_own_small_limit_even_when_the_length_is_unknown(tmp_path):
    """No Content-Length (chunked): `read_body` counts the pieces and gives up at 4096 bytes."""
    with running(tmp_path) as client:
        chunks = [b"x" * 1000 for _ in range(50)]
        status, _, asked = asyncio.run(asgi_post(client.app, "/api/auth/login", chunks))
        assert status == 413
        assert asked <= 6, f"the login asked for {asked} pieces of a 50 piece body"


def test_a_json_route_behind_the_login_refuses_a_huge_body_with_413_not_400(tmp_path):
    """FastAPI turns any error while parsing a body into 400 unless it is an HTTPException: the
    streamed refusal must arrive as the same 413 (here through the real magnet route)."""
    with running(tmp_path) as client:
        token = client_for(client, ADMIN).cookies
        cookie = "; ".join(f"{c.name}={c.value}" for c in token.jar)
        chunks = [b"x" * 100_000 for _ in range(30)]  # 3 MB, no length announced
        status, body, _ = asyncio.run(
            asgi_post(client.app, "/api/magnet", chunks, headers=[(b"cookie", cookie.encode())])
        )
        assert status == 413, body
        assert json.loads(body)["detail"] == "the request is too large"


def test_an_ordinary_request_is_not_affected(tmp_path):
    with running(tmp_path) as client:
        answer = client_for(client, None).post(
            "/api/auth/login", json={"username": ADMIN, "password": PASSWORD}
        )
        assert answer.status_code == 200


# --- create_account reads its body once, and the role is checked as text -----------------------


def test_create_account_takes_the_role_from_the_one_read_body(tmp_path):
    with running(tmp_path) as client:
        admin = client_for(client, ADMIN)
        made = admin.post(
            "/api/accounts",
            json={"username": "newadmin", "password": "a long enough password", "role": "admin"},
        )
        assert made.status_code == 201
        assert made.json()["account"]["role"] == "admin"
        plain = admin.post(
            "/api/accounts", json={"username": "newuser", "password": "a long enough password"}
        )
        assert plain.json()["account"]["role"] == "user"


@pytest.mark.parametrize("role", [5, ["admin"], "", "x" * 21])
def test_create_account_refuses_a_role_that_is_not_a_short_text(tmp_path, role):
    with running(tmp_path) as client:
        answer = client_for(client, ADMIN).post(
            "/api/accounts",
            json={"username": "carol", "password": "a long enough password", "role": role},
        )
        assert answer.status_code == 422
        assert "role" in answer.json()["detail"]
