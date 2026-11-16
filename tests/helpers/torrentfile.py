"""bencode for building .torrent fixtures in tests (the app only decodes them)."""

from __future__ import annotations

from typing import Any


def encode(value: Any) -> bytes:
    """bencode for tests: bytes, int, list, dict with bytes keys (sorted on output)."""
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
