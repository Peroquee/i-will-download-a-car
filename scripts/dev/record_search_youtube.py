#!/usr/bin/env python3
"""Record one flat YouTube search answer for the offline fixture of #94.

Run this once, on a machine with network access and the pinned yt-dlp installed, then commit the
answer under `tests/fixtures/search/youtube/`. The tests only read that file; they never ask
YouTube. The query is neither printed nor stored in the fixture.

    PYTHONPATH=app .venv/bin/python scripts/dev/record_search_youtube.py \
        "big buck bunny" tests/fixtures/search/youtube/search_flat.json

The output is the raw `entries` list of `extract_info(..., download=False, process=False)`: the
flat entries the adapter parses, not the search playlist around them.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ytp.search.adapters.youtube import (
    SEARCH_LIMIT,
    SOCKET_TIMEOUT,
    search_options,
    search_with_ytdlp,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="the search text to record")
    parser.add_argument("output", type=Path, help="the JSON file to write")
    parser.add_argument(
        "--proxy",
        default="",
        help="the proxy to ask through (default: direct; the app uses YTDLP_PROXY)",
    )
    args = parser.parse_args()

    options = search_options(args.proxy, SOCKET_TIMEOUT)
    entries = search_with_ytdlp(f"ytsearch{SEARCH_LIMIT}:{args.query}", options, SEARCH_LIMIT)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(entries)} flat entries to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
