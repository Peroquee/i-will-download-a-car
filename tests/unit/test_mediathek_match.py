# ruff: noqa: E501
"""What a Mediathek subscription wants and how it numbers it (issue #154): `ytp.mediathek_match`."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import pytest

from tests.helpers.mediathek import fixture_items, make_item
from ytp import mediathek_match as m
from ytp.mediathek_match import Filters, Known

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def stamp(year, month, day, hour=20, minute=15):
    return int(datetime(year, month, day, hour, minute, tzinfo=BERLIN).timestamp())


def reasons(items, filters=None):
    return [(item.title, m.judge(item, filters or Filters())) for item in items]


# --- matching ------------------------------------------------------------------------------------


def test_a_programme_matches_by_its_exact_topic_not_by_a_word():
    """The API's word search returned 'In aller Freundschaft - Die jungen Ärzte' for the query
    'In aller Freundschaft' (recorded answer): the subscription must not take it."""
    items = fixture_items("programme_numbered.json")
    mine = [i for i in items if m.belongs(i, "In aller Freundschaft", "MDR")]
    others = [i for i in items if not m.belongs(i, "In aller Freundschaft", "MDR")]
    assert {i.topic for i in mine} == {"In aller Freundschaft"}
    assert {i.topic for i in others} == {"In aller Freundschaft - Die jungen Ärzte"}
    assert len(mine) == 6
    assert len(others) == 2


def test_case_accents_and_punctuation_do_not_matter_for_the_match():
    item = make_item("a" * 8, "Folge 1", topic="Löwenzahn!", channel="ZDF-tivi")
    assert m.belongs(item, "löwenzahn", "zdf tivi")
    assert not m.belongs(item, "Löwenzahn Spezial", "")


def test_without_a_broadcaster_every_broadcaster_matches():
    item = make_item("b" * 8, "x", topic="Tatort", channel="SRF")
    assert m.belongs(item, "Tatort", "")
    assert not m.belongs(item, "Tatort", "ARD")
    assert m.belongs(item, "tatort", "srf")


def test_a_programme_without_letters_never_matches_everything():
    item = make_item("c" * 8, "x", topic="!!!")
    assert not m.belongs(item, "???", "")


# --- the filters on real answers -------------------------------------------------------------------


def test_the_recorded_tatort_answer_keeps_the_episodes_and_drops_twins_and_trailers():
    found = dict(reasons(fixture_items("programme_unnumbered.json")))
    assert found["Schattenkinder"] is None
    assert found["Krank"] is None
    assert found["Schattenkinder (Audiodeskription)"] == "audio_description"
    assert found["Trailer: Tatort - 4 Finger"] == "extra"
    assert found["Trailer: Tatort - Narrentanz"] == "extra"


def test_the_recorded_sign_language_versions_are_dropped():
    found = dict(reasons(fixture_items("programme_signlanguage.json")))
    assert found["Markt vom 25.11.2026 (Gebärdensprache)"] == "sign_language"
    assert found["Markt vom 25.11.2026"] is None
    assert found["Markt vom 18.11.2026"] is None


def test_the_recorded_numbered_answer_drops_only_the_audio_description_twins():
    found = reasons(fixture_items("programme_numbered.json"))
    dropped = {title for title, reason in found if reason == "audio_description"}
    assert len(dropped) == 4
    assert all("(Audiodeskription)" in title for title in dropped)
    assert all(reason is None for title, reason in found if title not in dropped)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Folge 3: Die Hörfassung", "audio_description"),
        ("tatort - HÖRFASSUNG", "audio_description"),
        ("Der Teaser", "extra"),
        ("Making of: Die Dreharbeiten", "extra"),
        ("Making  of", "extra"),
        ("Vorschau auf die neue Staffel", "extra"),
        ("Folge 5 mit DGS", "sign_language"),
        ("Der Trailerpark", None),  # whole words only
        ("Überteaser", None),
        ("Interview mit dem Autor", None),  # not in the default lists
        ("Clip der Woche", None),  # not in the default lists
        ("Folge 12: Das Ende", None),
    ],
)
def test_default_words_match_whole_words_case_insensitively(title, expected):
    assert m.judge(make_item("d" * 8, title), Filters()) == expected


def test_the_video_address_gives_the_version_away_when_the_title_does_not():
    hd = "https://ctv-videos.daserste.de/int/x/DEGSM1_30107_audiodeskription_1920x1080.mp4"
    assert m.judge(make_item("e" * 8, "Krank", hd=hd), Filters()) == "audio_description"
    sign = "https://ctv-videos.daserste.de/int/x/something_gebaerdensprache_1280x720.mp4"
    assert m.judge(make_item("f" * 8, "Krank", normal=sign), Filters()) == "sign_language"


def test_every_filter_can_be_switched_off():
    off = Filters(0, False, False, False)
    assert (
        m.judge(make_item("g" * 8, "Der Trailer (Audiodeskription) Gebärdensprache"), off) is None
    )


def test_the_subscriptions_own_words_are_whole_words_too():
    filters = Filters(skip_words=("Wiederholung", "Best of"))
    assert m.judge(make_item("h" * 8, "Best of Tatort"), filters) == "words"
    assert m.judge(make_item("i" * 8, "Die Wiederholung"), filters) == "words"
    assert m.judge(make_item("j" * 8, "Wiederholungstäter"), filters) is None


@pytest.mark.parametrize(
    ("seconds", "minimum", "expected"),
    [(599, 10, "short"), (600, 10, None), (32, 10, "short"), (None, 10, None), (5, 0, None)],
)
def test_the_minimum_duration(seconds, minimum, expected):
    item = make_item("k" * 8, "Folge", duration_s=seconds)
    assert m.judge(item, Filters(min_minutes=minimum)) == expected


def test_the_order_of_reasons_is_fixed():
    item = make_item("l" * 8, "Trailer (Audiodeskription)", duration_s=10)
    assert m.judge(item, Filters()) == "audio_description"


def test_own_words_are_cleaned_and_limited():
    assert m.clean_words([" a  b ", "A B", "", "c"]) == ("a b", "c")
    with pytest.raises(ValueError, match="at most"):
        m.clean_words([f"w{i}" for i in range(21)])
    with pytest.raises(ValueError, match="characters"):
        m.clean_words(["x" * 41])
    with pytest.raises(ValueError, match="text"):
        m.clean_words([1])


# --- duplicates ----------------------------------------------------------------------------------


def known_of(item):
    return Known(m.title_key(item.title), item.duration_s, item.published)


def test_an_audio_description_twin_is_a_duplicate_of_its_original():
    original = make_item("m" * 8, "Schattenkinder", duration_s=5293)
    twin = make_item("n" * 8, "Schattenkinder (Audiodeskription)", duration_s=5293)
    assert m.title_key(original.title) == m.title_key(twin.title)
    assert m.is_duplicate(twin, [known_of(original)])


@pytest.mark.parametrize(
    "title",
    [
        "Krank - Audiodeskription",
        "Krank (mit Gebärdensprache)",
        "Krank [Hörfassung]",
        "krank",
        "KRANK!",
    ],
)
def test_version_markers_do_not_make_a_different_title(title):
    assert m.title_key(title) == m.title_key("Krank")


def test_the_duration_may_differ_by_a_minute_but_not_more():
    original = make_item("o" * 8, "Krank", duration_s=5370)
    assert m.is_duplicate(make_item("p" * 8, "Krank", duration_s=5370 + 60), [known_of(original)])
    assert m.is_duplicate(make_item("q" * 8, "Krank", duration_s=5370 - 60), [known_of(original)])
    assert not m.is_duplicate(
        make_item("r" * 8, "Krank", duration_s=5370 + 61), [known_of(original)]
    )


def test_a_different_title_is_never_a_duplicate():
    original = make_item("s" * 8, "Krank", duration_s=5370)
    assert not m.is_duplicate(
        make_item("t" * 8, "Schattenkinder", duration_s=5370), [known_of(original)]
    )


def test_without_a_duration_the_broadcast_day_decides():
    day = stamp(2026, 11, 10)
    original = make_item("u" * 8, "Krank", duration_s=None, published=day)
    assert m.is_duplicate(
        make_item("v" * 8, "Krank", duration_s=None, published=day + 3600), [known_of(original)]
    )
    assert not m.is_duplicate(
        make_item("w" * 8, "Krank", duration_s=None, published=day + 2 * 86400),
        [known_of(original)],
    )


def test_an_item_with_an_empty_title_key_is_never_a_duplicate():
    assert not m.is_duplicate(make_item("x" * 8, "!!!"), [Known("", 100, None)])


# --- numbers ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "numbers"),
    [
        ("Folge 1023: Wenn die Pflicht ruft (S26/E18)", (26, 18)),
        ("Folge 50: Wettersturz (S05/E02)", (5, 2)),
        ("Staffel 9, Folge 1", (9, 1)),
        ("Mit S01E03", (1, 3)),
        ("Folge 3: Teil", (1, 3)),
        ("Der Titel (3/8)", (1, 3)),
    ],
)
def test_numbers_the_title_states_are_used(title, numbers):
    item = make_item("y" * 8, title, topic="X")
    assert m.number_for(item, set(), BERLIN, NOW) == numbers


def test_the_recorded_numbered_episodes_get_their_own_numbers():
    items = [
        i for i in fixture_items("programme_numbered.json") if i.topic == "In aller Freundschaft"
    ]
    numbers = {i.title: m.number_for(i, set(), BERLIN, NOW) for i in items}
    assert numbers["Folge 1023: Wenn die Pflicht ruft (S26/E18)"] == (26, 18)
    assert numbers["Folge 1022: Selbstbestimmung (S26/E17)"] == (26, 17)
    assert numbers["Folge 1021: Gefangenes Herz (S26/E16)"] == (26, 16)


def test_a_title_without_numbers_is_numbered_by_the_broadcast_date():
    item = make_item("z" * 8, "Schattenkinder", published=stamp(2026, 4, 12))
    assert m.number_for(item, set(), BERLIN, NOW) == (2026, 412)


def test_two_episodes_on_one_day_get_the_next_free_number():
    day = stamp(2026, 4, 12)
    first = make_item("a1" * 4, "Eins", published=day)
    second = make_item("a2" * 4, "Zwei", published=day + 3600)
    third = make_item("a3" * 4, "Drei", published=day + 7200)
    taken: set[tuple[int, int]] = set()
    numbers = []
    for item in (first, second, third):
        number = m.number_for(item, taken, BERLIN, NOW)
        taken.add(number)
        numbers.append(number)
    assert numbers == [(2026, 412), (2026, 413), (2026, 414)]


def test_a_clash_with_a_stated_number_falls_back_to_the_date():
    taken = {(1, 3)}
    item = make_item("b1" * 4, "Folge 3: Noch einmal", published=stamp(2026, 6, 2))
    assert m.number_for(item, taken, BERLIN, NOW) == (2026, 602)


def test_the_date_is_the_servers_local_day_not_utc():
    late = int(datetime(2026, 12, 31, 23, 30, tzinfo=UTC).timestamp())  # 00:30 on 1 Jan in Berlin
    item = make_item("b2" * 4, "Silvester", published=late)
    assert m.number_for(item, set(), BERLIN, NOW) == (2027, 101)
    assert m.number_for(item, set(), UTC, NOW) == (2026, 1231)


def test_an_item_without_a_time_is_numbered_by_the_day_it_was_found():
    item = make_item("b3" * 4, "Ohne Zeit", published=None)
    assert m.number_for(item, set(), BERLIN, NOW) == (2026, 1126)
    assert m.aired_on(item, BERLIN, NOW) == date(2026, 11, 26)


def test_numbers_stay_the_same_when_an_older_episode_turns_up_late():
    """The reason for MMDD: a late find must not renumber what Jellyfin already knows."""
    taken: set[tuple[int, int]] = set()
    early = make_item("b4" * 4, "A", published=stamp(2026, 3, 1))
    late = make_item("b5" * 4, "B", published=stamp(2026, 9, 1))
    first = m.number_for(late, taken, BERLIN, NOW)
    taken.add(first)
    second = m.number_for(early, taken, BERLIN, NOW)
    assert first == (2026, 901)
    assert second == (2026, 301)


def test_a_whole_season_pack_title_is_not_an_episode_number():
    item = make_item("b6" * 4, "Staffel 2 komplett", published=stamp(2026, 5, 5))
    assert m.number_for(item, set(), BERLIN, NOW) == (2026, 505)


# --- the .nfo ----------------------------------------------------------------------------------------

HOSTILE = '</title><evil attr="1"/>&amp; <![CDATA[x]]> \x00\x07\x1b ]]> \ud800'.replace(
    "\ud800", ""
)


def parse(data: bytes) -> ElementTree.Element:
    return ElementTree.fromstring(data)  # a ParseError here means the XML is not well-formed


def test_the_nfo_holds_title_show_numbers_date_and_plot():
    data = m.episode_nfo(
        title="Schattenkinder",
        show="Tatort",
        season=2026,
        episode=412,
        aired=date(2026, 4, 12),
        plot="Ein Fall.",
    )
    assert data.startswith(b"<?xml version='1.0' encoding='utf-8'?>")
    root = parse(data)
    assert root.tag == "episodedetails"
    assert {child.tag: child.text for child in root} == {
        "title": "Schattenkinder",
        "showtitle": "Tatort",
        "season": "2026",
        "episode": "412",
        "aired": "2026-04-12",
        "plot": "Ein Fall.",
    }


@pytest.mark.security
def test_a_hostile_title_and_plot_stay_text_inside_their_elements():
    data = m.episode_nfo(
        title=HOSTILE, show=HOSTILE, season=1, episode=1, aired=date(2026, 1, 1), plot=HOSTILE
    )
    root = parse(data)  # well-formed although the input holds markup, NUL and control characters
    assert [child.tag for child in root] == [
        "title",
        "showtitle",
        "season",
        "episode",
        "aired",
        "plot",
    ]
    assert root.find("evil") is None
    assert root.find("title/evil") is None
    title = root.findtext("title")
    assert "</title><evil" in title
    assert "&amp;" in title
    assert "<![CDATA[x]]>" in title
    assert "\x00" not in title
    assert "\x07" not in title
    assert "\x1b" not in title
    # on the wire the markup characters are escaped
    assert b"<evil" not in data
    assert b"<![CDATA[" not in data
    assert b"\x00" not in data


@pytest.mark.security
def test_the_texts_are_cut_and_collapsed():
    data = m.episode_nfo(
        title="x" * 1000,
        show="s\n\n  t",
        season=0,
        episode=1,
        aired=date(2026, 1, 1),
        plot="p" * 5000,
    )
    root = parse(data)
    assert len(root.findtext("title")) == 300
    assert root.findtext("showtitle") == "s t"
    assert len(root.findtext("plot")) == m.MAX_PLOT


def test_an_empty_plot_has_no_element():
    root = parse(m.episode_nfo(title="a", show="b", season=1, episode=1, aired=date(2026, 1, 1)))
    assert root.find("plot") is None


@pytest.mark.parametrize("text", ["\ud800", "a￾b", "\x0b\x0c"])
def test_characters_xml_cannot_hold_are_dropped(text):
    cleaned = m.xml_text(text, 50)
    assert re.fullmatch("[^\x00-\x08\x0b\x0c\x0e-\x1f]*", cleaned)
    ElementTree.fromstring(f"<a>{cleaned}</a>")


# --- the address to download ---------------------------------------------------------------------------


def test_the_quality_order_never_goes_above_the_chosen_one():
    item = make_item(
        "c1" * 4, "x", hd="https://h/hd.mp4", normal="https://h/n.mp4", low="https://h/l.mp4"
    )
    assert m.pick_url(item, "hd") == ["https://h/hd.mp4", "https://h/n.mp4", "https://h/l.mp4"]
    assert m.pick_url(item, "normal") == ["https://h/n.mp4", "https://h/l.mp4"]
    assert m.pick_url(item, "low") == ["https://h/l.mp4"]
    assert m.pick_url(make_item("c2" * 4, "x", hd="", normal="", low=""), "hd") == []


def test_an_item_survives_the_trip_through_its_payload():
    item = make_item("c3" * 4, "Titel", description="Beschreibung", published=123, duration_s=7)
    again = m.Item.from_payload(item.as_payload())
    assert again == item
    assert m.Item.from_payload("not json") is None
    assert m.Item.from_payload({"api_id": "", "title": "x"}) is None
    assert m.Item.from_payload([1]) is None
