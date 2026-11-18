#!/usr/bin/env python3
"""record_search_podcastindex.py: record the Podcast Index answers the adapter tests read (#136).

A DEVELOPMENT script, never run by the tests or CI. The committed fixtures under
`tests/fixtures/search/podcastindex/` were written by hand from the documented answer shapes,
because recording needs the owner's API key. With the key in the environment this script replaces
`search.json` and `episodes.json` by real answers (one request each):

    PODCASTINDEX_API_KEY=... PODCASTINDEX_API_SECRET=... \
        scripts/dev/record_search_podcastindex.py --query "linux" --output /tmp/fixtures

The key and secret are read from the environment only. They are sent as the API's three headers
and are never printed, logged or written (the output has the answers only). Only the standard
library is used. Review the diff before committing: recording is a deliberate act.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "tests" / "fixtures" / "search" / "podcastindex"
API = "https://api.podcastindex.org/api/1.0/"
USER_AGENT = "youtube-premium/0.1.0 (+https://github.com/Peroquee/i-will-download-a-car; recorder)"
TIMEOUT = 30.0


def _get(path: str, params: list[tuple[str, str]], key: str, secret: str) -> dict[str, Any]:
    stamp = str(int(time.time()))
    headers = {
        "User-Agent": USER_AGENT,
        "X-Auth-Date": stamp,
        "X-Auth-Key": key,
        "Authorization": hashlib.sha1(f"{key}{secret}{stamp}".encode()).hexdigest(),
    }
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, headers=headers), timeout=TIMEOUT
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        # The message of a URLError can carry the address, never the headers.
        raise SystemExit(f"the API could not be read: {type(exc).__name__}") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--query", default="open source")
    parser.add_argument("--max", type=int, default=10)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    key = os.environ.get("PODCASTINDEX_API_KEY", "").strip()
    secret = os.environ.get("PODCASTINDEX_API_SECRET", "").strip()
    if not key or not secret:
        print(
            "set PODCASTINDEX_API_KEY and PODCASTINDEX_API_SECRET in the environment",
            file=sys.stderr,
        )
        return 2
    search = _get("search/byterm", [("q", args.query), ("max", str(args.max))], key, secret)
    feeds = search.get("feeds") or []
    if not feeds:
        print("the search found nothing; try another --query", file=sys.stderr)
        return 1
    episodes = _get(
        "episodes/byfeedid",
        [("id", str(feeds[0]["id"])), ("max", "10"), ("fulltext", "")],
        key,
        secret,
    )
    args.output.mkdir(parents=True, exist_ok=True)
    for name, answer in (("search.json", search), ("episodes.json", episodes)):
        (args.output / name).write_text(
            json.dumps(answer, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(f"wrote search.json and episodes.json to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
