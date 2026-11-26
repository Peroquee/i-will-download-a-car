"""Which Mediathek items a subscription wants, and what number each gets (issue #154).

Pure functions, no database and no network: `ytp.mediathek_poller` feeds them what the API
answered and what the subscription already knows. Everything here is decided from the items'
own fields; the titles and descriptions are untrusted text and are only ever compared, cut and
written through a serializer (`episode_nfo`), never pasted into markup or a path.

**Matching.** A programme is the API's `topic`. The API finds it with a word search, so
`Tatort` also finds `Tatort - Hintergrund`; an item belongs to a subscription only when its
topic equals the subscribed one (case and accents ignored) and, if a broadcaster is chosen, its
`channel` equals that one.

**Filters** (`judge`), in this order, the first that applies names the reason:

* audio description: the title names it (`Audiodeskription`, `Hörfassung`) or the video address
  does (`...audiodeskription...`: the API files these as extra items with the same title);
* sign language: `Gebärdensprache` or `DGS` in the title, or in the address;
* extras: `Trailer`, `Vorschau`, `Teaser`, `Making of` as whole words in the title;
* the subscription's own words (whole words, case-insensitive), and
* a duration under the minimum (default 10 minutes; a clip is caught here).

Words match as whole words only, so `Trailer` does not hit `Trailerpark` and `DGS` does not hit
`DGSX`. A missing duration never filters an item out.

**Duplicates** (`is_duplicate`): the same episode often appears again (another id, a repeat, an
audio-description version). An item is a duplicate when an earlier item of the subscription has
the same title (without version suffixes, accents and punctuation ignored) and a duration within
a minute; if one of the durations is unknown, when the broadcast days are the same.

**Numbers** (`number_for`). Jellyfin wants a season and an episode, the API has neither:

1. the numbers the title states (`S01E03`, `Staffel 2, Folge 5`, `Folge 3`, `(3/8)`: the #149 parser
   `search.episodes` and the adapter's `episode_numbers`), unless that (season, episode) is
   already taken in this subscription by another episode;
2. otherwise by the broadcast date, which never changes: **season = the year, episode = MMDD**
   (12 April 2026 is `S2026E0412`), in the server's time zone. Two episodes on one day: the next
   free number (`E0413` is used for the second one if the 13th is free, else the next free).

A running count within the year was rejected on purpose: a late-found or repeated episode would
renumber everything after it and rename files Jellyfin already knows. MMDD sorts by date and an
assigned number is stored and never changes.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, tzinfo
from xml.etree import ElementTree

from .search import episodes
from .search.adapters.mediathekview import ProgrammeItem as Item
from .search.adapters.mediathekview import episode_numbers

QUALITIES = ("hd", "normal", "low")
MAX_SKIP_WORDS = 20
MAX_WORD_LENGTH = 40
DEFAULT_MIN_MINUTES = 10
MAX_MIN_MINUTES = 600
DURATION_SLACK_SECONDS = 60
SAME_DAY_SECONDS = 86_400
MAX_PLOT = 1000

# The default word lists (answer of the owner's review: `Interview` and `Clip` are NOT here, they
# hit real episode titles; the minimum duration catches clips). Whole words, case-insensitive.
AUDIO_DESCRIPTION_WORDS = ("Audiodeskription", "Hörfassung")
SIGN_LANGUAGE_WORDS = ("Gebärdensprache", "DGS")
EXTRA_WORDS = ("Trailer", "Vorschau", "Teaser", "Making of")
# Pieces of the video address that say the same as the words above (matched as substrings of the
# lower-case path: they are specific enough not to hit anything else).
AUDIO_DESCRIPTION_URL_PARTS = ("audiodeskription", "audiodescription")
SIGN_LANGUAGE_URL_PARTS = ("gebaerdensprache", "gebardensprache", "_dgs_")

REASONS = (
    "before",
    "audio_description",
    "sign_language",
    "extra",
    "words",
    "short",
    "duplicate",
    "host",
    "no_url",
)


@dataclass(frozen=True)
class Filters:
    """A subscription's filters (the columns of `mediathek_subscriptions`)."""

    min_minutes: int = DEFAULT_MIN_MINUTES
    skip_audio_description: bool = True
    skip_sign_language: bool = True
    skip_extras: bool = True
    skip_words: tuple[str, ...] = ()


# ------------------------------------------------------------------------------- folding


def fold(text: str) -> str:
    """Case, accents, apostrophes and punctuation do not count (the #149 series key)."""
    return episodes.series_key(text)


def same_text(a: str, b: str) -> bool:
    return fold(a) == fold(b) and bool(fold(a))


def belongs(item: Item, topic: str, broadcaster: str) -> bool:
    """Is the item of this programme (and broadcaster; '' = any)?"""
    if not same_text(item.topic, topic):
        return False
    return not broadcaster or same_text(item.channel, broadcaster)


def clean_words(words: Iterable[object]) -> tuple[str, ...]:
    """The subscription's own words: trimmed, no empty ones, no duplicates (case ignored), each at
    most `MAX_WORD_LENGTH` characters and at most `MAX_SKIP_WORDS` words. Raises ValueError for a
    list that is too long or a word that is too long or not text."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for word in words:
        if not isinstance(word, str):
            raise ValueError("every word must be text")
        text = " ".join(word.split())
        if not text:
            continue
        if len(text) > MAX_WORD_LENGTH:
            raise ValueError(f"a word may have at most {MAX_WORD_LENGTH} characters")
        key = text.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(text)
    if len(cleaned) > MAX_SKIP_WORDS:
        raise ValueError(f"at most {MAX_SKIP_WORDS} words")
    return tuple(cleaned)


# ------------------------------------------------------------------------------- filters


def _whole_word(word: str) -> re.Pattern[str]:
    parts = [re.escape(part) for part in word.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)", re.IGNORECASE)


_WORD_PATTERNS: dict[str, re.Pattern[str]] = {}


def has_word(text: str, words: Iterable[str]) -> bool:
    """Does `text` hold one of the words as a whole word (case-insensitive)?"""
    for word in words:
        pattern = _WORD_PATTERNS.get(word)
        if pattern is None:
            if len(_WORD_PATTERNS) > 500:
                _WORD_PATTERNS.clear()
            pattern = _WORD_PATTERNS[word] = _whole_word(word)
        if pattern.search(text):
            return True
    return False


def _url_path(*urls: str) -> str:
    return " ".join(urls).casefold()


def judge(item: Item, filters: Filters) -> str | None:
    """Why the subscription leaves this item out (one of `REASONS`), or None to take it."""
    addresses = _url_path(item.url_hd, item.url, item.url_low)
    if filters.skip_audio_description and (
        has_word(item.title, AUDIO_DESCRIPTION_WORDS)
        or any(part in addresses for part in AUDIO_DESCRIPTION_URL_PARTS)
    ):
        return "audio_description"
    if filters.skip_sign_language and (
        has_word(item.title, SIGN_LANGUAGE_WORDS)
        or any(part in addresses for part in SIGN_LANGUAGE_URL_PARTS)
    ):
        return "sign_language"
    if filters.skip_extras and has_word(item.title, EXTRA_WORDS):
        return "extra"
    if filters.skip_words and has_word(item.title, filters.skip_words):
        return "words"
    if (
        filters.min_minutes > 0
        and item.duration_s is not None
        and item.duration_s < filters.min_minutes * 60
    ):
        return "short"
    return None


# ------------------------------------------------------------------------------- duplicates

_VERSION_GROUP = re.compile(
    r"[\(\[][^()\[\]]*(?:Audiodeskription|Hörfassung|Gebärdensprache|\bDGS\b)[^()\[\]]*[\)\]]",
    re.IGNORECASE,
)
_VERSION_TAIL = re.compile(
    r"\s*[-\u2013:]\s*(?:mit\s+)?(?:Audiodeskription|Hörfassung|Gebärdensprache)\s*$",
    re.IGNORECASE,
)


def title_key(title: str) -> str:
    """The title folded for the duplicate rule, without the marker of a special version."""
    plain = _VERSION_GROUP.sub(" ", title)
    plain = _VERSION_TAIL.sub("", plain)
    return fold(plain)


@dataclass(frozen=True)
class Known:
    """What a subscription remembers of an earlier item (a row of `mediathek_episodes`)."""

    title_key: str
    duration_s: int | None
    published: int | None


def is_duplicate(item: Item, known: Iterable[Known]) -> bool:
    key = title_key(item.title)
    if not key:
        return False
    for earlier in known:
        if earlier.title_key != key:
            continue
        if item.duration_s is not None and earlier.duration_s is not None:
            if abs(item.duration_s - earlier.duration_s) <= DURATION_SLACK_SECONDS:
                return True
        elif (
            item.published is not None
            and earlier.published is not None
            and abs(item.published - earlier.published) <= SAME_DAY_SECONDS
        ):
            return True
    return False


# ------------------------------------------------------------------------------- numbers


def aired_on(item: Item, zone: tzinfo, fallback: datetime) -> date:
    """The broadcast day in the server's time zone (`fallback`'s day when the API gave no time)."""
    moment = datetime.fromtimestamp(item.published, UTC) if item.published is not None else fallback
    return moment.astimezone(zone).date()


def number_for(
    item: Item, taken: set[tuple[int, int]], zone: tzinfo, fallback: datetime
) -> tuple[int, int]:
    """The (season, episode) of an item: the numbers its title states if they are free, else
    season = year and episode = MMDD of the broadcast day, the next free number on a clash."""
    stated_season, stated_episode = episode_numbers(item.title)
    metadata: dict[str, object] = {"title": item.topic}
    if stated_episode is not None:
        metadata["season"] = stated_season
        metadata["episode"] = stated_episode
    parsed = episodes.for_hit(item.title, "direct", "series", metadata)
    if parsed is not None and not parsed.pack and parsed.episodes:
        number = (parsed.season, parsed.episodes[0])
        if number not in taken:
            return number
    day = aired_on(item, zone, fallback)
    season = day.year
    episode = day.month * 100 + day.day
    while (season, episode) in taken:
        episode += 1
    if episode > episodes.MAX_EPISODE:  # nine thousand clashes on one day: not a real programme
        raise ValueError("no free episode number")
    return season, episode


# ------------------------------------------------------------------------------- the .nfo

# XML 1.0 allows these characters only; a serializer does not remove the others.
_XML_BAD = re.compile("[^\x09\x0a\x0d\x20-퟿-�\U00010000-\U0010ffff]")


def xml_text(value: str, limit: int) -> str:
    """Text for an XML element: characters XML 1.0 cannot hold are dropped, controls become
    spaces, runs of white space collapse, the length is cut."""
    visible = "".join(
        " "
        if unicodedata.category(ch)[0] == "C" or unicodedata.category(ch) in {"Zl", "Zp"}
        else ch
        for ch in _XML_BAD.sub("", value)
    )
    return " ".join(visible.split())[:limit]


def episode_nfo(
    *, title: str, show: str, season: int, episode: int, aired: date, plot: str = ""
) -> bytes:
    """The `.nfo` Jellyfin reads next to an episode: title, show, season, episode, air date, plot.

    Built with a real XML serializer (`xml.etree`), which escapes `<`, `>` and `&` in every text;
    the texts are first cleaned of what XML 1.0 cannot hold. UTF-8 with a declaration.
    """
    root = ElementTree.Element("episodedetails")
    for tag, value in (
        ("title", xml_text(title, 300)),
        ("showtitle", xml_text(show, 300)),
        ("season", str(season)),
        ("episode", str(episode)),
        ("aired", aired.isoformat()),
        ("plot", xml_text(plot, MAX_PLOT)),
    ):
        if tag == "plot" and not value:
            continue
        ElementTree.SubElement(root, tag).text = value
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


# ------------------------------------------------------------------------------- quality


def pick_url(item: Item, quality: str) -> list[str]:
    """The candidate addresses in the order to try: the chosen quality first, then the lower ones
    (HD, then normal, then low, as the search download does), never a higher one than chosen."""
    order = {"hd": (item.url_hd, item.url, item.url_low), "normal": (item.url, item.url_low),
             "low": (item.url_low,)}  # fmt: skip
    return [address for address in order.get(quality, order["hd"]) if address]
