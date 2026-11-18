"""JSON answers from a source's API, through the ONE safe way out (search, #86).

An adapter never builds an HTTP client of its own: the `SafeFetcher` it is given checks the
address (public, no credentials, https), follows redirects only after checking each one, applies
the proxy, the size limit and the deadline, and identifies the app honestly. These helpers add
only the JSON part: a GET or the POST that MediathekView needs, UTF-8 decoding and `json.loads`,
with a `SourceError` that is safe to show next to the other sources' results.

The source's `deadline` is the monotonic value the service gave `search()`/`resolve()`; the
remaining time becomes the fetcher's deadline, so a slow source cannot hold the thread longer.
"""

from __future__ import annotations

import json
import time
from typing import Any

from ...safefetch import FetchError
from ..base import SourceError

MAX_JSON_BYTES = 2 * 1024 * 1024
MIN_SECONDS = 0.1


def _seconds_left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise SourceError("the source did not answer in time")
    return max(MIN_SECONDS, left)


def _json(fetched) -> Any:
    try:
        text = fetched.body.decode("utf-8")
    except UnicodeDecodeError:
        raise SourceError("the source sent an answer that is not UTF-8") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise SourceError("the source sent an answer that is not JSON") from None


def get_json(
    fetcher: Any,
    url: str,
    *,
    user_agent: str,
    deadline: float,
    max_bytes: int = MAX_JSON_BYTES,
    not_found_empty: bool = False,
    extra_headers: Any = None,
    extra_headers_host: str | None = None,
) -> Any:
    """`GET url` through the SafeFetcher and parse the answer as JSON.

    `not_found_empty` is for an API that answers a search without matches with HTTP 404 and an
    error body (LibriVox): the caller gets `{}` instead of a source warning. `extra_headers`
    (an API's credentials) go only to `extra_headers_host`, that exact host (#136).
    """
    try:
        fetched = fetcher.fetch_bytes(
            url,
            kind="json",
            max_bytes=max_bytes,
            deadline_seconds=_seconds_left(deadline),
            require_https=True,
            user_agent=user_agent,
            **(
                {"extra_headers": extra_headers, "extra_headers_host": extra_headers_host}
                if extra_headers
                else {}
            ),
        )
    except FetchError as error:
        if not_found_empty and error.kind == "not_found":
            return {}
        raise SourceError(
            error.message, status=error.status, retry_after=error.retry_after
        ) from None
    return _json(fetched)


def post_json(
    fetcher: Any,
    url: str,
    payload: Any,
    *,
    user_agent: str,
    deadline: float,
    content_type: str = "text/plain",
    max_bytes: int = MAX_JSON_BYTES,
) -> Any:
    """`POST url` with `payload` as JSON, through the SafeFetcher, and parse the answer.

    `content_type` is the request's Content-Type; MediathekView's API wants `text/plain` for the
    JSON body (that is the API's documented quirk, not a mistake).
    """
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        fetched = fetcher.fetch_bytes(
            url,
            kind="json",
            max_bytes=max_bytes,
            deadline_seconds=_seconds_left(deadline),
            require_https=True,
            method="POST",
            body=body,
            content_type=content_type,
            user_agent=user_agent,
        )
    except FetchError as error:
        raise SourceError(error.message) from None
    return _json(fetched)
