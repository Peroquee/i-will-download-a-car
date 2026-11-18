"""Small pictures for the tests of #133: valid bytes without an image library."""

from __future__ import annotations

import struct
import zlib

# The magic bytes are what the app looks at; the rest only has to be a plausible prefix.
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 32
WEBP = b"RIFF" + struct.pack("<I", 40) + b"WEBPVP8 " + b"\x00" * 32
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"></svg>'
HTML = b"<!doctype html><html><body>not a picture</body></html>"
GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"


def png(width: int = 8, height: int = 8, colour: tuple[int, int, int] = (201, 162, 39)) -> bytes:
    """A real, decodable truecolour PNG (the UI tests show it in the browser)."""
    raw = b"".join(b"\x00" + bytes(colour) * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
