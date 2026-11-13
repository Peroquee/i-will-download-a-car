"""Unit tests for ytp.torrentfile: bencode decoding and encoding, the v1 infohash and inspect().

Every bad input must raise ValueError and nothing else; the fuzz tests check that for mutated
and random bytes.
"""

from __future__ import annotations

import contextlib
import random
from pathlib import Path
from typing import Any

import pytest

from ytp import torrentfile

FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "torrents" / "hello.torrent"
EXPECTED_INFOHASH = "1211a2552cbe5a70fcd0c61660d464b3f625624c"


def _info(changes: dict[str, Any]) -> dict[str, Any]:
    """A valid single-file info dict; a None value in `changes` removes that key."""
    info: dict[str, Any] = {
        "name": b"hello.txt",
        "piece length": 16384,
        "pieces": b"\x00" * 20,
        "length": 12,
    }
    for key, value in changes.items():
        if value is None:
            info.pop(key, None)
        else:
            info[key] = value
    return info


def _torrent(info: dict[str, Any], announce: bytes = b"https://tracker.example/announce") -> bytes:
    return torrentfile.encode({"announce": announce, "info": info})


def _mutate(rng: random.Random, data: bytes) -> bytes:
    buf = bytearray(data)
    kind = rng.randrange(5)
    if kind == 0 and buf:  # flip (overwrite) one byte
        buf[rng.randrange(len(buf))] = rng.randrange(256)
    elif kind == 1 and buf:  # delete one byte
        del buf[rng.randrange(len(buf))]
    elif kind == 2:  # insert one random byte
        buf.insert(rng.randrange(len(buf) + 1), rng.randrange(256))
    elif kind == 3:  # truncate
        return bytes(buf[: rng.randrange(len(buf) + 1)])
    elif kind == 4 and buf:  # duplicate a slice in place
        i = rng.randrange(len(buf))
        j = rng.randrange(i, len(buf) + 1)
        buf[j:j] = buf[i:j]
    return bytes(buf)


def test_the_fixture_infohash_is_the_hard_coded_expected_value():
    data = FIXTURE.read_bytes()

    assert torrentfile.infohash_v1(data) == EXPECTED_INFOHASH


def test_inspect_reads_name_size_count_and_infohash_from_the_fixture():
    info = torrentfile.inspect(FIXTURE.read_bytes())

    assert info.name == "hello.txt"
    assert info.total_size == 12
    assert info.file_count == 1
    assert info.infohash == EXPECTED_INFOHASH


def test_encode_then_decode_round_trips_a_nested_value():
    value = {
        b"ints": [1, -5, 0, 1234567890],
        b"bytes": [b"", b"xyz", b"\x00\xff"],
        b"nested": {b"k": [b"v", [0, [b""]]]},
        b"zero": 0,
        b"neg": -1,
        b"empty": b"",
    }

    assert torrentfile.decode(torrentfile.encode(value)) == value


def test_encode_sorts_dict_keys_on_output():
    assert torrentfile.encode({b"zeta": 1, b"alpha": 2}) == b"d5:alphai2e4:zetai1ee"
    assert torrentfile.encode({"b": 1, "a": 2}) == b"d1:ai2e1:bi1ee"


def test_encode_refuses_a_bool_with_a_value_error():
    with pytest.raises(ValueError, match="booleans"):
        torrentfile.encode(True)


def test_encode_refuses_a_float_with_a_value_error():
    with pytest.raises(ValueError, match="cannot bencode float"):
        torrentfile.encode(1.5)


def test_decode_refuses_a_dict_with_unsorted_keys():
    with pytest.raises(ValueError, match="not sorted"):
        torrentfile.decode(b"d1:bi1e1:ai2ee")


def test_changing_only_the_announce_keeps_the_infohash():
    first = _torrent(_info({}), announce=b"https://tracker.example/one")
    second = _torrent(_info({}), announce=b"https://tracker.example/two")

    assert first != second
    assert torrentfile.infohash_v1(first) == torrentfile.infohash_v1(second)


def test_a_multi_file_torrent_sums_the_sizes_and_counts_the_files():
    files = [
        {"length": 5, "path": [b"dir", b"x.bin"]},
        {"length": 7, "path": [b"dir", b"x.bin"]},
    ]
    data = _torrent(_info({"length": None, "files": files}))

    info = torrentfile.inspect(data)

    assert info.total_size == 12
    assert info.file_count == 2


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"name": None}, "no name"),
        ({"name": b""}, "no name"),
        ({"pieces": None}, "no pieces"),
        ({"piece length": None}, "no pieces"),
        ({"files": [{"length": 1, "path": [b"x"]}]}, "length is malformed"),
        ({"length": None}, "neither"),
        ({"length": None, "files": []}, "neither"),
        ({"length": None, "files": [{"length": -1, "path": [b"x"]}]}, "malformed"),
        ({"length": None, "files": [{"length": 3, "path": [b"dir", b""]}]}, "malformed"),
        ({"length": None, "files": [{"length": 3, "path": b"x"}]}, "malformed"),
        ({"length": -1}, "length is malformed"),
    ],
    ids=[
        "no-name",
        "empty-name",
        "no-pieces",
        "no-piece-length",
        "length-and-files",
        "neither-length-nor-files",
        "empty-files",
        "negative-file-length",
        "empty-path-component",
        "path-not-a-list",
        "negative-length",
    ],
)
def test_inspect_refuses_a_malformed_info_dict(changes: dict[str, Any], match: str):
    data = _torrent(_info(changes))

    with pytest.raises(ValueError, match=match):
        torrentfile.inspect(data)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"d",
        b"de",
        b"le",
        b"i12e",
        b"d4:infoi1ee",
        b"d4:infodeex",
        b"i-0e",
        b"i01e",
        b"i-e",
        b"3:ab",
        b"03:abc",
        b"d1:bi1e1:ai2ee",
        b"d1:ai1e1:ai2ee",
        b"di1e1:ae",
        b"d4:info",
        b"\xff",
    ],
    ids=[
        "empty",
        "unclosed-dict",
        "no-info",
        "list-not-dict",
        "int-not-dict",
        "info-not-dict",
        "data-after-end",
        "negative-zero-int",
        "leading-zero-int",
        "bare-minus-int",
        "string-cut-off",
        "leading-zero-string-length",
        "unsorted-keys",
        "duplicate-key",
        "non-string-key",
        "cut-off-after-info-key",
        "unknown-lead-byte",
    ],
)
def test_infohash_refuses_malformed_bencode_with_a_value_error(data: bytes):
    with pytest.raises(ValueError, match=r"."):
        torrentfile.infohash_v1(data)


def test_decode_refuses_33_nested_lists_as_too_deep():
    with pytest.raises(ValueError, match="nested"):
        torrentfile.decode(b"l" * 33 + b"e" * 33)


def test_decode_accepts_32_nested_lists():
    expected: list[Any] = []
    for _ in range(31):
        expected = [expected]

    assert torrentfile.decode(b"l" * 32 + b"e" * 32) == expected


def test_a_deeply_nested_value_inside_info_is_refused_as_nested():
    deep: list[Any] = []
    for _ in range(40):
        deep = [deep]
    data = _torrent(_info({"extra": deep}))

    with pytest.raises(ValueError, match="nested"):
        torrentfile.infohash_v1(data)
    with pytest.raises(ValueError, match="nested"):
        torrentfile.inspect(data)


def test_decode_accepts_an_empty_string():
    assert torrentfile.decode(b"0:") == b""


def test_a_value_one_byte_over_the_size_limit_is_refused_as_too_large():
    data = b"x" * (torrentfile.MAX_BYTES + 1)

    with pytest.raises(ValueError, match="MiB"):
        torrentfile.decode(data)


@pytest.mark.parametrize("value", ["abc", None, 5], ids=["str", "none", "int"])
def test_decode_refuses_a_non_bytes_input_with_a_value_error(value: Any):
    with pytest.raises(ValueError, match="bytes"):
        torrentfile.decode(value)


def test_fuzzing_the_fixture_only_ever_raises_value_error():
    rng = random.Random(1234)
    original = FIXTURE.read_bytes()

    for _ in range(2000):
        data = _mutate(rng, original)
        with contextlib.suppress(ValueError):
            torrentfile.infohash_v1(data)
        with contextlib.suppress(ValueError):
            torrentfile.inspect(data)


def test_fuzzing_random_bytes_only_ever_raises_value_error():
    rng = random.Random(1234)

    for _ in range(500):
        data = bytes(rng.randrange(256) for _ in range(rng.randrange(65)))
        with contextlib.suppress(ValueError):
            torrentfile.decode(data)
        with contextlib.suppress(ValueError):
            torrentfile.infohash_v1(data)
        with contextlib.suppress(ValueError):
            torrentfile.inspect(data)
