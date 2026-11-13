#!/usr/bin/env python3
"""record_search_mediathekview.py: record the MediathekView answers the adapter tests read (#93).

This is a DEVELOPMENT script, not part of the app and never run by the tests: the unit tests read
the recorded JSON from `tests/fixtures/search/mediathekview/`. It asks the public MediathekViewWeb
API once (the adapter's own query: title and topic, newest first, 25 per page) and writes:

* `search.json`  - the real answer for `--query` (default "Bundestag"), several channels,
* `hostile.json` - a hand-written hostile answer: an unknown download host, an m3u8 playlist, an
                   HTML page, an http address, an address with a login, markup in a title,
                   missing fields, a broken id and a non-object entry.

Usage (network allowed):

    scripts/dev/record_search_mediathekview.py
    scripts/dev/record_search_mediathekview.py --query "Tatort" --size 25
    scripts/dev/record_search_mediathekview.py --output /tmp/fixtures

Recording is a deliberate, reviewed act: the fixtures are committed, so a re-run shows up in the
diff. The API has no published terms; keep it to one request per run and do not automate it.
Only the standard library is used.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "tests" / "fixtures" / "search" / "mediathekview"
API_URL = "https://mediathekviewweb.de/api/query"
USER_AGENT = "youtube-premium/0.1.0 (+https://github.com/Peroquee/i-will-download-a-car)"
TIMEOUT = 30.0
TIMESTAMP = 1794577200  # 2026-11-13, the day the real fixture was recorded
PAGE = "https://www.zdf.de/"


def query_body(query: str, size: int) -> dict[str, Any]:
    return {
        "queries": [{"fields": ["title", "topic"], "query": query}],
        "sortBy": "timestamp",
        "sortOrder": "desc",
        "future": False,
        "offset": 0,
        "size": size,
    }


def record(query: str, size: int) -> dict[str, Any]:
    """One real POST to the API; returns the parsed answer. Raises on any failure."""
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(query_body(query, size), ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "text/plain", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read()
    except (urllib.error.URLError, OSError) as exc:
        raise SystemExit(f"the API could not be reached: {exc}") from exc
    try:
        answer = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"the API sent no usable JSON: {exc}") from exc
    if not isinstance(answer, dict) or not isinstance(answer.get("result"), dict):
        raise SystemExit("the API sent an answer in an unexpected shape")
    if not isinstance(answer["result"].get("results"), list):
        raise SystemExit("the API answer has no result.results list")
    return answer


def _hit(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "channel": "Testkanal",
        "topic": "Testsendung",
        "title": "Testfolge",
        "description": "Nur für die Tests.",
        "timestamp": TIMESTAMP,
        "duration": 60,
        "size": 1048576,
        "url_website": PAGE,
        "url_video": "https://nrodlzdf-a.akamaihd.net/test/normal.mp4",
        "url_video_low": "https://nrodlzdf-a.akamaihd.net/test/low.mp4",
        "url_video_hd": "https://nrodlzdf-a.akamaihd.net/test/hd.mp4",
        "id": "hostileFixture000001",
    }
    base.update(fields)
    return base


def hostile() -> dict[str, Any]:
    """The nasty answer: every entry exercises one refusal or one missing-field path."""
    results: list[Any] = [
        # 1. A download address on a host that is not on the allowed list.
        _hit(
            id="hostileUnknownHost0001",
            title="Unbekannter CDN-Host",
            url_video_hd="https://evil.example/video.mp4",
        ),
        # 2. A stream playlist and 3. a web page, both on an allowed CDN host.
        _hit(
            id="hostileStreamM3U80001",
            title="Stream statt Datei",
            url_video_hd="https://nrodlzdf-a.akamaihd.net/stream/index.m3u8",
        ),
        _hit(
            id="hostileHtmlPage00001",
            title="Webseite statt Datei",
            url_video_hd="https://nrodlzdf-a.akamaihd.net/page/index.html",
        ),
        # 4. Markup in the title: shown as text, never as HTML.
        _hit(
            id="hostileMarkupTitle001",
            title="<b onclick=alert(1)>Böser</b> Titel & <script>alert(2)</script>",
            topic="<b onclick=alert(1)>Böser</b> Titel & <script>alert(2)</script>",
        ),
        # 5. A page on a host that is not allowed: the link is dropped, the hit stays.
        _hit(
            id="hostilePageHost00001",
            title="Unbekannte Webseite",
            url_website="https://evil.example/page",
        ),
        # 6. No id (a stable one is derived) and no addresses or size/duration at all.
        {
            "channel": "Testkanal",
            "topic": "Ohne Adresse",
            "title": "Ein Treffer ohne verwertbare Felder",
            "timestamp": TIMESTAMP,
        },
        # 7. An id of the wrong shape: never used, a stable key is derived instead.
        _hit(id="../../etc/passwd", title="Unsaubere Kennung"),
        # 8. Not https.
        _hit(
            id="hostileHttpAddress01",
            title="Unverschlüsselte Adresse",
            url_video_hd="http://nrodlzdf-a.akamaihd.net/test/hd.mp4",
        ),
        # 9. A login in the address.
        _hit(
            id="hostileCredentials01",
            title="Adresse mit Anmeldung",
            url_video_hd="https://user:secret@nrodlzdf-a.akamaihd.net/test/hd.mp4",
        ),
        # 10. No HD address: the normal one is used; 11. only the low one exists.
        _hit(
            id="hostileNoHd000000001",
            title="Ohne HD",
            url_video_hd="",
        ),
        _hit(
            id="hostileLowOnly000001",
            title="Nur die kleine Fassung",
            url_video_hd="",
            url_video="",
        ),
        # 12. Web page as the only "download" address.
        _hit(
            id="hostileNoDownload001",
            title="Gar keine Datei",
            url_video="",
            url_video_low="",
            url_video_hd="",
        ),
        # 13. Entries that are not usable hits at all.
        "this is not a result object",
        {"channel": "Testkanal", "title": "", "id": "hostileEmptyTitle01"},
        {"channel": "Testkanal", "id": "hostileNoTitle000001"},
    ]
    return {"result": {"results": results, "queryInfo": {}}, "err": None}


def write(path: Path, answer: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(answer, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--query", default="Bundestag", help="the search text to record")
    parser.add_argument("--size", type=int, default=25, help="how many hits to ask for")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"the fixtures folder (default: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args(argv)
    answer = record(args.query, args.size)
    write(args.output / "search.json", answer)
    write(args.output / "hostile.json", hostile())
    hits = len(answer["result"]["results"])
    print(f"wrote {args.output / 'search.json'} ({hits} hits) and hostile.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
