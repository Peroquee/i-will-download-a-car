"""Reading a .torrent file: bencode and the v1 infohash (issue #89, search #86).

Internet Archive hands out .torrent files, not magnet links. The app fetches the file (through
SafeFetcher, at most 2 MiB), computes the infohash here so the job can be keyed by it like a
magnet job, and uploads the file itself to qBittorrent (`QbitClient.add_torrent_file`), which
is what makes the archive's web seeds work.

Standard library only. The decoder is strict: the input is untrusted (it came from the
internet), so anything that is not exactly bencode is a `ValueError`: bad syntax, a missing or
wrong `info`, data after the end, more than `MAX_DEPTH` nested lists or dicts, or more than
`MAX_BYTES` of input. No other exception type escapes `decode` or `infohash_v1`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

MAX_BYTES = 2 * 1024 * 1024  # a .torrent of a whole collection is a few hundred KiB
MAX_DEPTH = 32
_DIGITS = frozenset(b"0123456789")


class _Decoder:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.depth = 0
        self.info_span: tuple[int, int] | None = None  # the bytes of the top-level `info` value
        self.result: Any = None

    def value(self) -> Any:
        if self.pos >= len(self.data):
            raise ValueError("bencode ended early")
        lead = self.data[self.pos]
        if lead in _DIGITS:
            return self.string()
        if lead == 0x69:  # i
            return self.integer()
        if lead == 0x6C:  # l
            return self.container(list)
        if lead == 0x64:  # d
            return self.container(dict)
        raise ValueError(f"unexpected byte {lead:#04x} at offset {self.pos}")

    def integer(self) -> int:
        end = self.data.find(b"e", self.pos + 1)
        if end < 0:
            raise ValueError("integer without an end")
        text = self.data[self.pos + 1 : end]
        if (
            not text
            or text == b"-"
            or (text.startswith(b"-0"))
            or (text != b"0" and text.lstrip(b"-").startswith(b"0"))
        ):
            raise ValueError("malformed integer")
        if any(c not in _DIGITS for c in text.lstrip(b"-")):
            raise ValueError("malformed integer")
        self.pos = end + 1
        return int(text)

    def string(self) -> bytes:
        colon = self.data.find(b":", self.pos)
        if colon < 0:
            raise ValueError("string length without a colon")
        text = self.data[self.pos : colon]
        if not text or any(c not in _DIGITS for c in text) or (len(text) > 1 and text[0] == 0x30):
            raise ValueError("malformed string length")
        length = int(text)
        start = colon + 1
        if start + length > len(self.data):
            raise ValueError("string is cut off")
        self.pos = start + length
        return self.data[start : self.pos]

    def container(self, kind: type) -> Any:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ValueError(f"more than {MAX_DEPTH} nested lists or dicts")
        self.pos += 1
        items: Any = kind()
        last_key: bytes | None = None
        while True:
            if self.pos >= len(self.data):
                raise ValueError("list or dict without an end")
            if self.data[self.pos] == 0x65:  # e
                self.pos += 1
                self.depth -= 1
                return items
            if kind is list:
                items.append(self.value())
                continue
            key = self.value()
            if not isinstance(key, bytes):
                raise ValueError("dict key is not a string")
            if last_key is not None and key <= last_key:
                raise ValueError("dict keys are not sorted and unique")
            last_key = key
            start = self.pos
            items[key] = self.value()
            if self.depth == 1 and key == b"info":
                self.info_span = (start, self.pos)


def _decode(data: bytes) -> _Decoder:
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("bencode input must be bytes")
    if len(data) > MAX_BYTES:
        raise ValueError(f"input is larger than {MAX_BYTES // (1024 * 1024)} MiB")
    decoder = _Decoder(bytes(data))
    decoder.result = decoder.value()
    if decoder.pos != len(decoder.data):
        raise ValueError(f"{len(decoder.data) - decoder.pos} bytes of data after the end")
    return decoder


def decode(data: bytes) -> Any:
    """The bencoded value in `data`, which must hold exactly one value (ValueError otherwise)."""
    return _decode(data).result


def encode(value: Any) -> bytes:
    """bencode for tests and tools: bytes, int, list, dict with bytes keys (sorted on output)."""
    if isinstance(value, bool):
        raise ValueError("bencode has no booleans")
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, (bytes, bytearray)):
        return b"%d:%s" % (len(value), bytes(value))
    if isinstance(value, str):
        return encode(value.encode())
    if isinstance(value, (list, tuple)):
        return b"l" + b"".join(encode(item) for item in value) + b"e"
    if isinstance(value, dict):
        keys = [k.encode() if isinstance(k, str) else k for k in value]
        if any(not isinstance(k, bytes) for k in keys):
            raise ValueError("dict keys must be bytes")
        items = sorted(zip(keys, value.values(), strict=True))
        return b"d" + b"".join(encode(k) + encode(v) for k, v in items) + b"e"
    raise ValueError(f"cannot bencode {type(value).__name__}")


@dataclass(frozen=True)
class TorrentInfo:
    infohash: str  # 40 lower-case hex characters
    name: str  # the `info.name`, decoded leniently (for display only; never a file name)
    total_size: int  # bytes of all files
    file_count: int


def _info_dict(data: bytes) -> tuple[dict, bytes]:
    """The `info` dict and its exact bencoded bytes (the hash is over those, not a re-encoding:
    the file's own byte order is what every client hashes)."""
    decoder = _decode(data)
    outer = decoder.result
    if not isinstance(outer, dict):
        raise ValueError("a .torrent is a bencoded dict")
    info = outer.get(b"info")
    if not isinstance(info, dict) or decoder.info_span is None:
        raise ValueError("the .torrent has no info dict")
    start, end = decoder.info_span
    return info, decoder.data[start:end]


def infohash_v1(torrent_bytes: bytes) -> str:
    """SHA-1 of the bencoded `info` dict, 40 lower-case hex characters. ValueError if the input is
    not a well-formed single-value bencoded .torrent with an info dict."""
    _, raw = _info_dict(torrent_bytes)
    return hashlib.sha1(raw, usedforsecurity=False).hexdigest()


def inspect(torrent_bytes: bytes) -> TorrentInfo:
    """Infohash, name, total size and file count. ValueError for anything that is not a sane v1
    .torrent: no `name`, no `piece length`/`pieces`, neither `length` nor `files`, or a `files`
    list with a broken entry."""
    info, raw = _info_dict(torrent_bytes)
    name = info.get(b"name")
    if not isinstance(name, bytes) or not name:
        raise ValueError("the torrent has no name")
    if not isinstance(info.get(b"piece length"), int) or not isinstance(info.get(b"pieces"), bytes):
        raise ValueError("the torrent has no pieces")
    if b"length" in info:
        length = info[b"length"]
        if not isinstance(length, int) or length < 0 or b"files" in info:
            raise ValueError("the torrent's length is malformed")
        total, count = length, 1
    else:
        files = info.get(b"files")
        if not isinstance(files, list) or not files:
            raise ValueError("the torrent has neither a length nor a files list")
        total = 0
        for entry in files:
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get(b"length"), int)
                or entry[b"length"] < 0
                or not isinstance(entry.get(b"path"), list)
                or not entry[b"path"]
                or not all(isinstance(part, bytes) and part for part in entry[b"path"])
            ):
                raise ValueError("a file entry of the torrent is malformed")
            total += entry[b"length"]
        count = len(files)
    return TorrentInfo(
        infohash=hashlib.sha1(raw, usedforsecurity=False).hexdigest(),
        name=name.decode("utf-8", errors="replace"),
        total_size=total,
        file_count=count,
    )
