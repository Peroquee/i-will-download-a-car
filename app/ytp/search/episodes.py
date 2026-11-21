"""Recognise the episode of a season in a hit's title (issue #149).

The search groups the episodes of one season under one row. For that the server says, per hit,
which series, season and episode(s) its title names: one parser for every source, here.

Recognised (the first form that matches wins, the most specific first):

* `S01E03`, `s1e3`, `S1 E3`, `S01.E03`; a double episode `S01E03-E04`, `S01E03E04` and a range
  `S01E03-E05` (episodes 3, 4, 5);
* `1x03` (one or two digits for the season, two or three for the episode);
* `Staffel 1 Folge 3`, `Season 1 Episode 3`, `Saison 1 Episode 3` (also `Ep`), with optional
  separators between the two parts;
* a whole season: `S01` on its own, `Staffel 1`, `Season 1`, also with `Complete` / `Komplett`
  (then `pack` is true and there is no episode list).

What must NOT match: a resolution (`1080p`, `2160p`, `1920x1080`), a codec (`x264`), `S1` or `E3`
inside a word, a year, and a film called "Episode 1" (an episode number needs a season).

The series name is the text before the marker with dots and underscores turned into spaces,
bracketed groups, a trailing year and release tags removed. Its `key` is that name folded for
comparison: case and accents ignored, apostrophes and punctuation dropped. Two releases of one
show ("The.Show.S01E03.1080p", "The Show (2019) S01E04 WEB-DL") get the same key.

Only torrent and direct hits that suggest a series or a film are looked at (`for_hit`): a YouTube
video, a podcast or a sound file is never an episode of a season here. The organizer's filing
parser (`organizer.parse_episode`, for files inside a torrent) and the adapters' own metadata
(`piratebay`, `mediathekview`) are not changed; `for_hit` falls back to their season and episode
when the title says none (Mediathek's `Folge 3` and `(3/8)`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_SEASON = 9999
MAX_EPISODE = 9999
MAX_RANGE = 60  # `S01E01-E99` is a typo or a pack, not 99 episodes
ELIGIBLE_KINDS = ("torrent", "direct")
ELIGIBLE_TARGETS = ("series", "movies")

_NOT_BEFORE = r"(?<![0-9A-Za-zÄÖÜäöüß])"
_NOT_AFTER = r"(?![0-9A-Za-zÄÖÜäöüß])"
_SEP = r"[\s._/-]*"

# S01E03, S1 E3, S01.E03, followed by more episodes: E04, -E04, -04, .E04
_SXXEYY = re.compile(
    _NOT_BEFORE
    + r"S(\d{1,4})"
    + _SEP
    + r"E(\d{1,4})"
    + r"((?:\s*[-\u2013]\s*E?\d{1,4}|[\s._]?E\d{1,4})*)"
    + _NOT_AFTER,
    re.IGNORECASE,
)
_NXNN = re.compile(_NOT_BEFORE + r"(\d{1,2})x(\d{2,3})" + _NOT_AFTER, re.IGNORECASE)
_WORDS = re.compile(
    _NOT_BEFORE
    + r"(?:Staffel|Season|Saison)\s*(\d{1,4})\s*[,;:\u2013.-]?\s*"
    + r"(?:Folge|Episode|Ep)\.?\s*(\d{1,4})"
    + _NOT_AFTER,
    re.IGNORECASE,
)
_PACK_WORDS = re.compile(
    _NOT_BEFORE + r"(?:Complete[\s._-]+)?(?:Staffel|Season|Saison)\s*(\d{1,4})" + _NOT_AFTER,
    re.IGNORECASE,
)
_PACK_S = re.compile(_NOT_BEFORE + r"S(\d{1,2})" + _NOT_AFTER, re.IGNORECASE)
_SEASON_WORD_AT_END = re.compile(r"[\s-]*(?:Staffel|Season|Saison)\s*\d{1,4}\W*$", re.IGNORECASE)
_PACK_PREFIX = re.compile(r"(?:Complete|Komplett|Kompletter?|Full)\W*$", re.IGNORECASE)

_SEPARATORS = re.compile(r"[._]+")
_BRACKETS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}")
_TRAILING_YEAR = re.compile(r"[\s(\[-]*(?:19|20)\d{2}[\s)\]]*$")
_TAGS = re.compile(
    r"\b(?:2160p|1080[pi]|720p|480p|4k|uhd|hdr10?|web[- ]?dl|web[- ]?rip|webrip|blu[- ]?ray|"
    r"bdrip|brrip|hdtv|dvdrip|x26[45]|h[. ]?26[45]|hevc|xvid|aac|ac3|dts|german|deutsch|"
    r"multi|dl|proper|repack|internal|complete|komplett)\b",
    re.IGNORECASE,
)
_EDGE = " \t-\u2013:,;|/\\"


@dataclass(frozen=True)
class Episode:
    """What a title says about a season: `episodes` is empty for a whole-season pack."""

    series: str
    key: str
    season: int
    episodes: tuple[int, ...] = ()
    pack: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "series": self.series,
            "key": self.key,
            "season": self.season,
            "episodes": list(self.episodes),
            "pack": self.pack,
        }


def series_key(name: str) -> str:
    """The name folded for comparison: case, accents, apostrophes and punctuation do not count."""
    folded = unicodedata.normalize("NFKD", re.sub("['\u2019`\u00b4]", "", name.casefold()))
    plain = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9]+", plain.replace("ß", "ss")))


def clean_series(prefix: str) -> str:
    """The series name out of the text before the marker ("" when nothing is left)."""
    text = _SEPARATORS.sub(" ", prefix)
    text = _BRACKETS.sub(" ", text)
    text = _SEASON_WORD_AT_END.sub("", text.strip())
    text = _PACK_PREFIX.sub("", text.strip())
    text = _TAGS.sub(" ", text)
    text = _TRAILING_YEAR.sub("", " ".join(text.split()))
    return " ".join(text.split()).strip(_EDGE)


def _number(value: str, limit: int) -> int | None:
    number = int(value)
    return number if 0 <= number <= limit else None


def _episodes(first: str, rest: str) -> tuple[int, ...] | None:
    """The episode numbers of `E03` plus what follows it; None for an out-of-range number."""
    numbers = [int(first)]
    ranged = "-" in rest or "\u2013" in rest
    for found in re.findall(r"\d{1,4}", rest):
        numbers.append(int(found))
    if ranged and len(numbers) >= 2 and numbers[0] < numbers[-1] <= numbers[0] + MAX_RANGE:
        numbers = list(range(numbers[0], numbers[-1] + 1))
    if any(not 1 <= number <= MAX_EPISODE for number in numbers):
        return None
    return tuple(sorted(set(numbers)))


def recognise(title: str) -> Episode | None:
    """The series, season and episode(s) a title names, or None when it names none."""
    if not isinstance(title, str) or not title.strip():
        return None
    text = title.strip()
    found = _SXXEYY.search(text)
    if found:
        season = _number(found.group(1), MAX_SEASON)
        episodes = _episodes(found.group(2), found.group(3) or "")
        if season is not None and episodes:
            return _make(text[: found.start()], season, episodes, False)
    found = _NXNN.search(text)
    if found:
        season = _number(found.group(1), MAX_SEASON)
        episodes = _episodes(found.group(2), "")
        if season is not None and episodes:
            return _make(text[: found.start()], season, episodes, False)
    found = _WORDS.search(text)
    if found:
        season = _number(found.group(1), MAX_SEASON)
        episodes = _episodes(found.group(2), "")
        if season is not None and episodes:
            return _make(text[: found.start()], season, episodes, False)
    for pattern in (_PACK_S, _PACK_WORDS):
        found = pattern.search(text)
        if found:
            season = _number(found.group(1), MAX_SEASON)
            if season is not None:
                return _make(text[: found.start()], season, (), True)
    return None


def _make(prefix: str, season: int, episodes: tuple[int, ...], pack: bool) -> Episode:
    series = clean_series(prefix)
    return Episode(series, series_key(series), season, episodes, pack)


def _season_of(metadata: Mapping[str, Any]) -> int:
    """The season an adapter's own metadata names: a number (Mediathek) or a list (Pirate Bay);
    season 1 when it says none."""
    season = metadata.get("season", 1)
    if isinstance(season, list | tuple) and season:
        season = season[0]
    if isinstance(season, bool) or not isinstance(season, int) or not 0 <= season <= MAX_SEASON:
        return 1
    return season


def for_hit(title: str, kind: str, target: str, metadata: Mapping[str, Any]) -> Episode | None:
    """The episode of a search hit, or None (a hit that is no series episode stays a plain row).

    Only torrent and direct hits that suggest a series or a film are looked at. The title is
    parsed first; when it names no season, the adapter's own `season`/`episode` metadata of a
    series hit is used (Mediathek's `Folge 3` / `(3/8)`). A series hit's `title` metadata is the
    name the download dialog already uses, so it is the series name when there is one."""
    if kind not in ELIGIBLE_KINDS or target not in ELIGIBLE_TARGETS:
        return None
    parsed = recognise(title)
    if parsed is None and target == "series":
        number = metadata.get("episode")
        if isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= MAX_EPISODE:
            parsed = Episode("", "", _season_of(metadata), (number,), False)
    if parsed is None:
        return None
    name = metadata.get("title") if target == "series" else None
    series = name.strip() if isinstance(name, str) and name.strip() else parsed.series
    key = series_key(series)
    if not key:
        return None  # nothing to group by
    return Episode(series, key, parsed.season, parsed.episodes, parsed.pack)
