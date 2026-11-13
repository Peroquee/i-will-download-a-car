#!/usr/bin/env python3
"""Record the Internet Archive search fixtures once (issue #92).

Needs the network. The tests and CI never run this script: they read the files it writes under
``tests/fixtures/search/internet_archive/``. Run it from the repository root with the app's
virtualenv::

    .venv/bin/python scripts/dev/record_search_fixtures.py

``hostile.json`` is hand-written here on purpose (no network): it has markup in a title, an
identifier that names a foreign host, missing fields, an oversized field and a lone surrogate
(the JSON form of a non-UTF-8 text). Every doc in it must be skipped by the adapter.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

from ytp.safefetch import SafeFetcher  # noqa: E402
from ytp.search.adapters import internet_archive as ia  # noqa: E402
from ytp.search.adapters._http import get_json  # noqa: E402

DEFAULT_OUTPUT = ROOT / "tests" / "fixtures" / "search" / "internet_archive"
SEARCH_QUERY = "Big Buck Bunny"
# An item with several video files and an "Archive BitTorrent" (resolve -> torrent).
TORRENT_ITEM = "BigBuckBunny_124"
# An item with exactly one .mp4 and no licenceurl (resolve -> direct, licence unknown).
DIRECT_ITEM = "336d9cb9d3b5211ca65b6007cd1b4e1f.mp4"

HOSTILE = {
    "responseHeader": {"status": 0},
    "response": {
        "numFound": 5,
        "start": 0,
        "docs": [
            # Markup in the title, but the identifier names a foreign host -> skipped.
            {
                "identifier": "evil.example/../../etc",
                "title": "<script>alert(1)</script>",
                "mediatype": "movies",
            },
            # Missing title and mediatype -> skipped.
            {"identifier": "missing_fields"},
            # Huge field -> skipped (far beyond the adapter's 500-character field limit).
            {"identifier": "huge_title", "title": "x" * 10_000, "mediatype": "movies"},
            # Lone surrogate in the identifier (the JSON form of a non-UTF-8 text) -> skipped.
            {"identifier": "bad\udcff", "title": "Non-UTF-8", "mediatype": "audio"},
            # A foreign address and an oversized creator -> skipped.
            {
                "identifier": "foreign.example/item",
                "title": "<img src=x onerror=alert(1)>",
                "mediatype": "movies",
                "licenseurl": "https://evil.example/licence",
                "creator": "c" * 1_000,
            },
        ],
    },
}


def _write(path: Path, payload: object, *, ascii_only: bool = False) -> None:
    text = json.dumps(payload, ensure_ascii=ascii_only, indent=2, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


def _record(fetcher: SafeFetcher, url: str, path: Path) -> None:
    payload = get_json(
        fetcher,
        url,
        user_agent=ia.USER_AGENT,
        deadline=time.monotonic() + 60.0,
    )
    _write(path, payload)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"fixtures folder (default: {DEFAULT_OUTPUT.relative_to(ROOT)})",
    )
    parser.add_argument("--force", action="store_true", help="overwrite recorded files")
    args = parser.parse_args()
    output: Path = args.output
    output.mkdir(parents=True, exist_ok=True)

    targets = {
        output / "search.json": ia.search_url(SEARCH_QUERY),
        output / f"resolve_{TORRENT_ITEM}.json": ia.metadata_url(TORRENT_ITEM),
        output / f"resolve_{DIRECT_ITEM}.json": ia.metadata_url(DIRECT_ITEM),
    }
    if not args.force and any(path.exists() for path in targets):
        print("a fixture already exists; pass --force to record again", file=sys.stderr)
        return 1

    # Direct connection: the running app goes through the VPN proxy, the recorder does not.
    fetcher = SafeFetcher("")
    for path, url in targets.items():
        _record(fetcher, url, path)
    _write(output / "hostile.json", HOSTILE, ascii_only=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
