"""A small fake Jellyfin API on localhost: library refresh, virtual folders, public info, and (#156)
users, the items of a library by path, collections (BoxSets) and playlists with `IsPublic`."""

from __future__ import annotations

import hashlib
import http.server
import json
import threading
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

API_KEY = "test-api-key-value"  # a test value, not a secret
MOVIES_ID = "a" * 32
SERIES_ID = "b" * 32
BOOKS_ID = "c" * 32
YOUTUBE_ID = "d" * 32
MUSIC_ID = "e" * 32


def default_users() -> list[dict]:
    return [
        {"Id": "u" * 32, "Name": "viewer", "Policy": {"IsAdministrator": False}},
        {"Id": "a1" * 16, "Name": "admin", "Policy": {"IsAdministrator": True}},
        {"Id": "b2" * 16, "Name": "gone", "Policy": {"IsAdministrator": True, "IsDisabled": True}},
    ]


def default_libraries() -> list[dict]:
    return [
        {"Name": "Filme", "ItemId": MOVIES_ID, "CollectionType": "movies",
         "Locations": ["/media/jellyfin/Filme"]},
        {"Name": "Serien", "ItemId": SERIES_ID, "CollectionType": "tvshows",
         "Locations": ["/media/jellyfin/Serien"]},
        {"Name": "Hörbücher", "ItemId": BOOKS_ID, "CollectionType": "books",
         "Locations": ["/media/jellyfin/Hörbücher/", "/other/place"]},
        {"Name": "Youtube", "ItemId": YOUTUBE_ID, "CollectionType": "homevideos",
         "Locations": ["/media/jellyfin/Youtube"]},
        {"Name": "Musik", "ItemId": MUSIC_ID, "CollectionType": "music",
         "Locations": ["/media/jellyfin/Musik"]},
    ]  # fmt: skip


@dataclass
class Seen:
    method: str
    path: str
    query: str
    headers: dict[str, str]
    body: str = ""


@dataclass
class FakeJellyfin:
    libraries: list[dict] = field(default_factory=default_libraries)
    status_override: int | None = None  # answer every authenticated call with this status
    seen: list[Seen] = field(default_factory=list)
    # Like Jellyfin 10.11: only POST /Library/Refresh indexes files that are new on disk; the
    # per-library POST /Items/{id}/Refresh just re-reads what is already indexed.
    disk: list[str] = field(default_factory=list)
    indexed: list[str] = field(default_factory=list)
    # #156: what Jellyfin knows after a scan (item id -> {Id, Name, Path, Type}), the users, the
    # BoxSets and the playlists the app made (id -> state)
    items: dict[str, dict] = field(default_factory=dict)
    users: list[dict] = field(default_factory=lambda: default_users())
    collections: dict[str, dict] = field(default_factory=dict)
    playlists: dict[str, dict] = field(default_factory=dict)
    counter: int = 0

    def __post_init__(self) -> None:
        self.server: http.server.ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def calls(self, path: str) -> list[Seen]:
        return [s for s in self.seen if s.path == path]

    def new_id(self) -> str:
        self.counter += 1
        return f"{self.counter:032x}"

    def scan(self) -> None:
        """What a library scan does: every file on disk becomes an item (once)."""
        known = {item["Path"] for item in self.items.values()}
        for path in self.disk:
            if path in known:
                continue
            item_id = hashlib.sha1(path.encode()).hexdigest()[:32]
            kind = "Audio" if path.rsplit(".", 1)[-1] in {"m4a", "opus", "mp3"} else "Video"
            self.items[item_id] = {
                "Id": item_id, "Name": path.rsplit("/", 1)[-1], "Path": path, "Type": kind,
            }  # fmt: skip

    def item_id(self, path: str) -> str:
        return hashlib.sha1(path.encode()).hexdigest()[:32]

    # ---------------------------------------------- users, items, collections, playlists

    def _under(self, parent: str) -> list[dict]:
        for library in self.libraries:
            if library["ItemId"] == parent:
                roots = [loc.rstrip("/") + "/" for loc in library["Locations"]]
                return [i for i in self.items.values() if i["Path"].startswith(tuple(roots))]
        if parent in self.collections:
            return [self.items[i] for i in self.collections[parent]["members"] if i in self.items]
        return []

    def playlist_api(self, method: str, path: str, query: dict, text: str):
        """(status, body) for the calls of #156, or None for a path that is not one of them."""
        first = lambda key: (query.get(key) or query.get(key.lower()) or [""])[0]  # noqa: E731
        ids = [i for i in first("ids").split(",") if i]
        body = json.loads(text) if text else {}
        if path == "/Users" and method == "GET":
            return 200, self.users
        if path == "/Items" and method == "GET":
            if first("Ids") or first("ids"):
                wanted = first("Ids") or first("ids")
                found = []
                for item_id in wanted.split(","):
                    if item_id in self.items:
                        found.append(self.items[item_id])
                    elif item_id in self.collections:
                        found.append({"Id": item_id, "Name": self.collections[item_id]["name"]})
                    elif item_id in self.playlists:
                        found.append({"Id": item_id, "Name": self.playlists[item_id]["name"]})
                return 200, {"Items": found, "TotalRecordCount": len(found)}
            below = sorted(self._under(first("ParentId")), key=lambda i: i["Path"])
            start, limit = int(first("StartIndex") or 0), int(first("Limit") or 100)
            return 200, {"Items": below[start : start + limit], "TotalRecordCount": len(below)}
        if path == "/Collections" and method == "POST":
            new = self.new_id()
            self.collections[new] = {"name": first("name"), "members": list(ids)}
            return 200, {"Id": new}
        if path.startswith("/Collections/") and path.endswith("/Items"):
            collection = self.collections.get(path.split("/")[2])
            if collection is None:
                return 404, None
            if method == "POST":
                collection["members"] += [i for i in ids if i not in collection["members"]]
            elif method == "DELETE":
                collection["members"] = [i for i in collection["members"] if i not in ids]
            return 204, None
        if path == "/Playlists" and method == "POST":
            new = self.new_id()
            self.playlists[new] = {
                "name": body.get("Name"),
                "user": body.get("UserId"),
                "public": body.get("IsPublic") is True,
                "media": body.get("MediaType"),
                "entries": [(i, self.new_id()) for i in body.get("Ids", [])],
            }
            return 200, {"Id": new}
        if path.startswith("/Playlists/"):
            parts = path.split("/")
            playlist = self.playlists.get(parts[2])
            if playlist is None:
                return 404, None
            if len(parts) == 3 and method == "POST":
                if "IsPublic" in body:
                    playlist["public"] = body["IsPublic"] is True
                return 204, None
            if parts[3:] == ["Items"] and method == "GET":
                return 200, {
                    "Items": [{"Id": i, "PlaylistItemId": e} for i, e in playlist["entries"]]
                }
            if parts[3:] == ["Items"] and method == "POST":
                playlist["entries"] += [(i, self.new_id()) for i in ids]
                return 204, None
            if parts[3:] == ["Items"] and method == "DELETE":
                gone = {e for e in first("entryIds").split(",") if e}
                playlist["entries"] = [(i, e) for i, e in playlist["entries"] if e not in gone]
                return 204, None
            if len(parts) == 7 and parts[3] == "Items" and parts[5] == "Move":
                entries = playlist["entries"]
                at = next((n for n, (_, e) in enumerate(entries) if e == parts[4]), None)
                if at is None:
                    return 404, None
                entries.insert(int(parts[6]), entries.pop(at))
                return 204, None
        return None

    def start(self, port: int = 0) -> FakeJellyfin:
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, code: int, body: str = ""):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_any(self, method: str):
                parts = urlsplit(self.path)
                headers = {k.lower(): v for k, v in self.headers.items()}
                length = int(headers.get("content-length") or 0)
                text = self.rfile.read(length).decode() if length else ""
                fake.seen.append(Seen(method, parts.path, parts.query, headers, text))
                if parts.path == "/System/Info/Public":
                    return self.reply(200, json.dumps({"Version": "10.10.7", "ServerName": "jf"}))
                if fake.status_override is not None:
                    return self.reply(fake.status_override)
                if headers.get("authorization") != f'MediaBrowser Token="{API_KEY}"':
                    return self.reply(401, "Unauthorized")
                if parts.path == "/Library/VirtualFolders" and method == "GET":
                    return self.reply(200, json.dumps(fake.libraries))
                if parts.path == "/Library/Refresh" and method == "POST":
                    fake.indexed = list(fake.disk)
                    fake.scan()
                    return self.reply(204)
                answer = fake.playlist_api(method, parts.path, parse_qs(parts.query), text)
                if answer is not None:
                    code, body = answer
                    return self.reply(code, json.dumps(body) if body is not None else "")
                if parts.path.startswith("/Items/") and parts.path.endswith("/Refresh"):
                    item = parts.path.split("/")[2]
                    known = {lib["ItemId"] for lib in fake.libraries}
                    return self.reply(204 if item in known else 404)
                self.reply(404)

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_DELETE(self):
                self.handle_any("DELETE")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
