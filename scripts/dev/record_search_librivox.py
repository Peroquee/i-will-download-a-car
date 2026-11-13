#!/usr/bin/env python3
"""record_search_librivox.py: record the LibriVox answers the adapter tests read (#98).

This is a DEVELOPMENT script, not part of the app and never run by the tests: the unit tests read
the recorded JSON from `tests/fixtures/search/librivox/`. It asks the public LibriVox API once for
a title search and once for the documented by-id lookup, then writes:

* `search.json`      - the real answer for `--query` (default "pride and prejudice"),
* `resolve_<id>.json` - the real answer for the first hit, used by the resolve tests,
* `hostile.json`     - a hand-written hostile answer: markup in titles, foreign hosts, missing,
                       oversized and wrongly typed fields, a path traversal in an Archive URL and
                       books with one, none and several direct files.

Usage (network allowed):

    scripts/dev/record_search_librivox.py
    scripts/dev/record_search_librivox.py --query "sherlock holmes" --limit 10
    scripts/dev/record_search_librivox.py --output /tmp/fixtures

Recording is a deliberate, reviewed act: the fixtures are committed, so a re-run shows up in the
diff. Keep it to one request per file and do not automate it. Only the standard library is used.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "tests" / "fixtures" / "search" / "librivox"
API_URL = "https://librivox.org/api/feed/audiobooks"
USER_AGENT = "youtube-premium/0.1.0 (+https://github.com/Peroquee/i-will-download-a-car)"
TIMEOUT = 30.0


def _get(params: list[tuple[str, str]]) -> dict[str, Any]:
    """One real GET to the API; returns the parsed answer. Raises on any failure."""
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read()
    except (urllib.error.URLError, OSError) as exc:
        raise SystemExit(f"the API could not be reached: {exc}") from exc
    try:
        answer = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"the API sent no usable JSON: {exc}") from exc
    if not isinstance(answer, dict) or not isinstance(answer.get("books"), list):
        raise SystemExit("the API sent an answer without a books list")
    return answer


def record_search(query: str, limit: int) -> dict[str, Any]:
    return _get([("title", query), ("format", "json"), ("extended", "1"), ("limit", str(limit))])


def record_book(book_id: str) -> dict[str, Any]:
    answer = _get([("id", book_id), ("format", "json"), ("extended", "1"), ("limit", "1")])
    if not any(
        isinstance(book, dict) and str(book.get("id")) == book_id for book in answer["books"]
    ):
        raise SystemExit(f"the by-id answer does not contain book {book_id}")
    return answer


def _book(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "990000",
        "title": "Ein Testbuch",
        "url_librivox": "https://librivox.org/test-book/",
        "url_iarchive": "https://www.archive.org/details/test_book_librivox",
        "totaltimesecs": "3600",
        "authors": [{"id": "1", "first_name": "Jane", "last_name": "Doe"}],
        "sections": [],
    }
    base.update(fields)
    return base


def hostile() -> dict[str, Any]:
    """The nasty answer: every entry exercises one refusal or one missing-field path."""
    books: list[Any] = [
        # 1. Markup in the title and in an author, both foreign addresses, an absurd duration.
        _book(
            id="990001",
            title='<script>alert("x")</script> Böses Buch & <b>mehr</b>',
            url_librivox="https://evil.example/book/990001",
            url_iarchive="https://evil.example/details/evil_item",
            authors=[{"first_name": "<b onclick=alert(1)>Evil</b>", "last_name": "Author/Two"}],
            totaltimesecs="9" * 30,
        ),
        # 2. An oversized title: not shown, rather than cut in the middle of markup.
        _book(id="990002", title="Ü" * 600),
        # 3. No id, 4. a wrongly shaped id and 5. entries that are not objects at all.
        _book(id=None, title="Ohne Kennung"),
        _book(id="../../etc/passwd", title="Unsaubere Kennung"),
        "this is not a book",
        5,
        None,
        # 6. Odd author types and a duration that is not a number.
        _book(
            id="990003",
            title="Seltsame Felder",
            authors=[{"first_name": 42, "last_name": None}, "not an author"],
            totaltimesecs="nope",
            url_librivox="",
            url_iarchive="",
        ),
        # 7. No Archive identifier but exactly one section: the direct fallback works.
        _book(
            id="990004",
            title="Ein einziges Kapitel",
            url_iarchive="",
            sections=[
                {
                    "section_number": "1",
                    "listen_url": "https://www.archive.org/download/one_chapter/one_chapter.mp3",
                }
            ],
        ),
        # 8. One section on a host that is not allowed: resolve refuses and names the host.
        _book(
            id="990005",
            title="Fremder Dateihost",
            url_iarchive="",
            sections=[{"listen_url": "https://evil.example/one.mp3"}],
        ),
        # 9. Several sections and no Archive identifier: no direct fallback is invented.
        _book(
            id="990006",
            title="Viele Kapitel ohne Archiv",
            url_iarchive="",
            sections=[
                {"listen_url": "https://www.archive.org/download/many/a.mp3"},
                {"listen_url": "https://www.archive.org/download/many/b.mp3"},
            ],
        ),
        # 10. No url_iarchive but a compress address names the Archive identifier.
        _book(
            id="990007",
            title="Nur die Zip-Adresse",
            url_iarchive="",
            url_zip_file=(
                "https://archive.org/compress/zip_only_book/formats=64KBPS MP3"
                "&file=/zip_only_book.zip"
            ),
        ),
        # 11. A path traversal in the Archive address is never turned into an identifier.
        _book(
            id="990008",
            title="Pfad mit Rückweg",
            url_iarchive="https://archive.org/details/../../etc/passwd",
        ),
        # 12. One section, but not https: refused at resolve.
        _book(
            id="990009",
            title="Unverschlüsselte Datei",
            url_iarchive="",
            sections=[{"listen_url": "http://archive.org/download/plain/a.mp3"}],
        ),
    ]
    return {"books": books}


def write(path: Path, answer: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(answer, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--query", default="pride and prejudice", help="the search text")
    parser.add_argument("--limit", type=int, default=10, help="how many hits to ask for (1-50)")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"the fixtures folder (default: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 50:
        parser.error("--limit must be between 1 and 50")

    search = record_search(args.query, args.limit)
    write(args.output / "search.json", search)
    hits = search["books"]
    if not hits or not isinstance(hits[0], dict) or not hits[0].get("id"):
        raise SystemExit("the search answer has no usable first book to record for resolve")
    book_id = str(hits[0]["id"])
    write(args.output / f"resolve_{book_id}.json", record_book(book_id))
    write(args.output / "hostile.json", hostile())
    print(
        f"wrote {args.output / 'search.json'} ({len(hits)} hits), "
        f"resolve_{book_id}.json and hostile.json"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
