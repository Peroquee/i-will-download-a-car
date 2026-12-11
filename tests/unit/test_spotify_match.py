"""app/ytp/spotify_match.py: which YouTube video is a Spotify track (#162). No network."""

from __future__ import annotations

import pytest

from ytp.spotify_match import Candidate, Track, best_match, core_title, query_for

TRACK = Track(("Daft Punk",), "Get Lucky (feat. Pharrell Williams)", "Random Access Memories", 369)


def video(video_id, title, channel, duration):
    return Candidate(video_id, title, channel, duration)


def test_the_topic_channel_beats_the_official_video_and_other_uploads():
    hits = [
        video("fan", "Daft Punk - Get Lucky (cover) ", "Some Fan", 369),
        video("off", "Daft Punk - Get Lucky (Official Video)", "Daft Punk", 371),
        video("top", "Get Lucky (feat. Pharrell Williams)", "Daft Punk - Topic", 369),
    ]
    assert best_match(TRACK, hits).video_id == "top"


def test_the_official_video_wins_without_a_topic_channel():
    hits = [
        video("rip", "Daft Punk Get Lucky", "Random Uploader", 369),
        video("off", "Daft Punk - Get Lucky (Official Video)", "Daft Punk", 370),
    ]
    assert best_match(TRACK, hits).video_id == "off"


def test_the_duration_window_is_enforced_and_configurable():
    hit = video("a", "Daft Punk - Get Lucky", "Daft Punk", 385)  # 16 s off
    assert best_match(TRACK, [hit]) is None
    assert best_match(TRACK, [hit], tolerance=20).video_id == "a"
    edge = video("b", "Daft Punk - Get Lucky", "Daft Punk", 379)  # exactly 10 s
    assert best_match(TRACK, [edge]).video_id == "b"


@pytest.mark.parametrize(
    "title",
    [
        "Daft Punk - Get Lucky (Live at Coachella)",
        "Get Lucky - Daft Punk (cover by Anna)",
        "Daft Punk - Get Lucky karaoke",
        "Daft Punk - Get Lucky (sped up)",
        "Daft Punk - Get Lucky slowed + reverb",
        "Daft Punk - Get Lucky nightcore",
        "Daft Punk - Get Lucky (8D audio)",
        "Daft Punk - Get Lucky (instrumental)",
        "Daft Punk - Get Lucky (Remix)",
    ],
)
def test_other_versions_are_rejected(title):
    assert best_match(TRACK, [video("x", title, "Daft Punk", 369)]) is None


def test_a_version_is_accepted_when_spotify_names_it_too():
    live = Track(("Daft Punk",), "Get Lucky - Live", "Alive", 369)
    assert best_match(live, [video("x", "Daft Punk - Get Lucky (Live)", "Daft Punk", 369)])


def test_no_match_is_none_never_a_guess():
    assert best_match(TRACK, []) is None
    other = video("x", "Daft Punk - Around the World", "Daft Punk", 369)
    assert best_match(TRACK, [other]) is None  # right artist and length, wrong song
    stranger = video("y", "Get Lucky", "Somebody", 369)
    assert best_match(TRACK, [stranger]) is None  # no artist named anywhere


def test_a_hit_without_a_duration_or_a_track_without_one_is_never_confident():
    assert best_match(TRACK, [video("x", "Daft Punk - Get Lucky", "Daft Punk", None)]) is None
    unknown = Track(("Daft Punk",), "Get Lucky", "", None)
    assert best_match(unknown, [video("x", "Daft Punk - Get Lucky", "Daft Punk", 369)]) is None


def test_a_tie_goes_to_the_closer_duration_then_to_the_search_order():
    near = video("near", "Daft Punk - Get Lucky", "Daft Punk", 368)
    far = video("far", "Daft Punk - Get Lucky", "Daft Punk", 375)
    assert best_match(TRACK, [far, near]).video_id == "near"
    first = video("first", "Daft Punk - Get Lucky", "Daft Punk", 369)
    second = video("second", "Daft Punk - Get Lucky", "Daft Punk", 369)
    assert best_match(TRACK, [first, second]).video_id == "first"


def test_accents_and_punctuation_do_not_matter():
    track = Track(("Beyoncé",), "Halo", "I Am... Sasha Fierce", 261)
    assert best_match(track, [video("x", "Beyonce - Halo", "Beyoncé", 262)]).video_id == "x"


def test_a_title_word_inside_another_word_is_not_a_match():
    track = Track(("Muse",), "Hysteria", "Absolution", 227)
    assert best_match(track, [video("x", "Muse - Hysterical", "Muse", 227)]) is None


def test_core_title_and_query():
    assert core_title("Hello - Remastered 2011") == "hello"
    assert core_title("Song (feat. Someone) [Deluxe]") == "song"
    assert core_title("A - B") == "a b"  # a dash that is no remaster tail stays
    assert query_for(TRACK) == "Daft Punk - Get Lucky (feat. Pharrell Williams)"
