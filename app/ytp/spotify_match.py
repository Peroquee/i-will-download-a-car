"""Which YouTube video is a Spotify track (issue #162).

Pure functions, no network: the caller searches YouTube (`ytsearch`, flat entries) and passes the
hits here. The rule is **no confident match = not found**, never a guess:

* the video's duration must be within `tolerance` seconds of the track's (a hit without a
  duration is never confident);
* every word of the track's title (cleaned of `(feat. ..)`, `- Remastered 2011`, brackets) must be
  in the video's title, and the video must name one of the track's artists (its channel or its
  title);
* live, cover, karaoke, sped up, slowed, reverb, nightcore, 8D and instrumental versions are out
  unless Spotify's own title says so;
* of what is left the best is the artist's "- Topic" channel (YouTube's own audio of the
  release), then the artist's own channel, then an "official" title; a tie goes to the closer
  duration, then to the search order.

Why not spotDL's matcher: it works on YouTube Music (a source this app does not use, see
`ytp.youtube.ydl_options`), and its Spotify side has the same access problem. This is 100 lines of
stdlib and tested without a network.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

DEFAULT_TOLERANCE = 10  # seconds, the owner's default

# a version of a song that is not the song, unless the track itself is one
_VERSION_WORDS = (
    "live",
    "cover",
    "karaoke",
    "sped up",
    "speed up",
    "slowed",
    "reverb",
    "nightcore",
    "8d",
    "instrumental",
    "remix",
    "acoustic",
    "reaction",
)
_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_FEAT = re.compile(r"\s(?:feat|ft|featuring|with)\.?\s.*$", re.IGNORECASE)
_REMASTER = re.compile(r"\s-\s.*(?:remaster|mono|stereo|version|edit|mix|live).*$", re.IGNORECASE)
_TOPIC = re.compile(r"\s*-\s*topic$", re.IGNORECASE)


@dataclass(frozen=True)
class Track:
    artists: tuple[str, ...]
    title: str
    album: str = ""
    duration: float | None = None  # seconds
    isrc: str = ""


@dataclass(frozen=True)
class Candidate:
    video_id: str
    title: str
    channel: str
    duration: float | None


def normalise(text: str) -> str:
    """Casefolded, accent-free, punctuation-free, single-spaced."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = "".join(char if char.isalnum() else " " for char in text.casefold())
    return " ".join(text.split())


def core_title(title: str) -> str:
    """The title without brackets, `feat.` parts and `- Remastered` tails, normalised."""
    cleaned = _BRACKETS.sub(" ", title)
    cleaned = _REMASTER.sub("", cleaned)
    cleaned = _FEAT.sub("", cleaned)
    return normalise(cleaned) or normalise(title)


def query_for(track: Track) -> str:
    return f"{track.artists[0]} - {track.title}" if track.artists else track.title


def _has_word(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


def _unwanted_versions(track: Track, candidate: Candidate) -> bool:
    wanted = normalise(track.title)
    shown = normalise(candidate.title)
    return any(_has_word(shown, word) and not _has_word(wanted, word) for word in _VERSION_WORDS)


def _artist_channel(candidate: Candidate, artists: Sequence[str]) -> tuple[bool, bool]:
    """(is a Topic channel of an artist, the channel is an artist's own)."""
    channel = normalise(_TOPIC.sub("", candidate.channel))
    names = [normalise(name) for name in artists if normalise(name)]
    is_topic = bool(_TOPIC.search(candidate.channel)) and channel in names
    own = channel in names or any(name in channel for name in names if len(name) >= 4)
    return is_topic, own


def score(track: Track, candidate: Candidate, tolerance: float) -> tuple[int, float] | None:
    """(points, -duration difference) of a candidate, or None when it cannot be this track."""
    if track.duration is None or candidate.duration is None:
        return None
    difference = abs(candidate.duration - track.duration)
    if difference > tolerance:
        return None
    if _unwanted_versions(track, candidate):
        return None
    title = normalise(candidate.title)
    is_topic, own_channel = _artist_channel(candidate, track.artists)
    words = core_title(track.title).split()
    if not words or not all(_has_word(title, word) for word in words):
        return None
    names = [normalise(name) for name in track.artists if normalise(name)]
    names_artist = own_channel or any(_has_word(title, name) for name in names)
    if not names_artist:
        return None
    points = 0
    if is_topic:
        points += 4
    elif own_channel:
        points += 2
    if "official" in title:
        points += 1
    return points, -difference


def best_match(
    track: Track, candidates: Sequence[Candidate], tolerance: float = DEFAULT_TOLERANCE
) -> Candidate | None:
    """The confident candidate, or None (the track is then listed as not found)."""
    best: Candidate | None = None
    best_score: tuple[int, float] | None = None
    for candidate in candidates:
        value = score(track, candidate, tolerance)
        if value is not None and (best_score is None or value > best_score):
            best, best_score = candidate, value
    return best
