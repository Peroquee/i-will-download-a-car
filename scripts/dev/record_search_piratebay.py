#!/usr/bin/env python3
"""record_search_piratebay.py: record apibay.org answers for the Pirate Bay adapter tests.

LEGAL WARNING: use only queries for content that may legally be downloaded (free software,
public domain, Creative Commons). This script only records search answers; it downloads nothing.

DEVELOPMENT script, never run by the tests. It writes into tests/fixtures/search/piratebay/:

* `search.json`        - the real answer of `q.php` for `--query` (default "big buck bunny"),
* `resolve_<id>.json`  - the real answer of `t.php` for the first hit,
* `empty.json`         - the real "No results returned" placeholder answer.

`hostile.json` is hand-written and is not touched. Usage (network allowed):

    scripts/dev/record_search_piratebay.py --query "sintel"

Recording is a deliberate, reviewed act: the fixtures are committed, so a re-run shows up in the
diff. Only the standard library is used.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "tests" / "fixtures" / "search" / "piratebay"
USER_AGENT = "youtube-premium/0.1.0 (+https://github.com/Peroquee/i-will-download-a-car)"
TIMEOUT = 30.0


def get(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310 (fixed host)
        return json.loads(answer.read().decode("utf-8"))


def write(folder: Path, name: str, data: Any) -> None:
    path = folder / name
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(REPO_ROOT)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--query", default="big buck bunny")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    q = urllib.parse.urlencode([("q", args.query), ("cat", "")])
    hits = get(f"https://apibay.org/q.php?{q}")
    write(args.output, "search.json", hits)
    first = next((h for h in hits if isinstance(h, dict) and h.get("id") not in ("0", 0)), None)
    if first is not None:
        time.sleep(1.0)  # one request per second, like the adapter
        torrent_id = str(first["id"])
        answer = get(f"https://apibay.org/t.php?id={torrent_id}")
        write(args.output, f"resolve_{torrent_id}.json", answer)
    time.sleep(1.0)
    empty = urllib.parse.urlencode([("q", "zzqqxx-no-such-torrent-zzqqxx"), ("cat", "")])
    write(args.output, "empty.json", get(f"https://apibay.org/q.php?{empty}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
