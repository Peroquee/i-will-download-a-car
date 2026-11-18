# ruff: noqa: E501
"""Loading a channel's whole back catalogue on the subscriptions page (issue #137), in the node DOM:
the question with the count, the progress line, Pause / Continue / Cancel and the job list's note.
The server's side is tested in test_backcatalog.py and test_backcatalog_api.py."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import page, sent_bodies

pytestmark = pytest.mark.unit

LIST = "#subs-youtube-list"
PREVIEW = "POST /api/subscriptions/5/backcatalog/preview"
START = "POST /api/subscriptions/5/backcatalog"


def channel(backcatalog=None, **extra):
    return {
        "id": 5,
        "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg",
        "channel_name": "Blender",
        "enabled": True,
        "backfill": 0,
        "created_at": "2026-11-01T00:00:00.000Z",
        "last_checked": None,
        "last_error": None,
        "target": "video",
        "audio_only": False,
        "max_height": None,
        "poll_minutes": None,
        "poll_at": None,
        "poll_mode": None,
        "following": True,
        "follower_count": 1,
        "skipped": {"count": 0, "by_reason": {}, "recent": []},
        "smart": None,
        "logo": False,
        "backcatalog": backcatalog,
        **extra,
    }


def run(status="running", reason=None, **extra):
    return {
        "status": status,
        "reason": reason,
        "paused_until": None,
        "total": 840,
        "done": 120,
        "failed": 0,
        "waiting": 3,
        "started_at": "2026-11-18T10:00:00.000Z",
        **extra,
    }


def preview(**extra):
    return {
        "count": 840,
        "listed": 900,
        "known": 50,
        "skipped": {"live": 4, "premiere": 1, "short": 5},
        "estimate_bytes": 300 * 1024**3,
        "estimate_partial": False,
        "free_bytes": 900 * 1024**3,
        "rate_limit": 1048576,
        "run": None,
        **extra,
    }


def subs_page(subscription, steps, language="en", **answers):
    return page(
        "/",
        "#subscriptions",
        language,
        steps=steps,
        answers={"/api/subscriptions": {"subscriptions": [subscription]}, **answers},
    )


def text_of(out, selector=LIST):
    return out["reads"][selector]["text"]


def action(name):
    return f'[data-backcatalog-action="{name}"]'


def held(path):
    return {path: {"__hold": True}}


def released(path, answer):
    return {"release": path, "answer": answer}


@needs_node
def test_a_channel_without_a_run_offers_the_action_and_nothing_else():
    out = subs_page(channel(), [{"read": action("load")}, {"count": action("pause")}])
    assert out["errors"] == []
    assert out["reads"][action("load")]["text"] == "Load whole channel"
    assert out["reads"][action("load")]["cls"] == "ghost small"
    assert out["counts"][action("pause")] == 0
    assert "Back catalogue" not in text_of(subs_page(channel(), [{"read": LIST}]))


@needs_node
def test_the_action_counts_first_then_asks_with_the_numbers_and_starts_only_after_start():
    steps = [
        {"click": action("load")},
        {"read": LIST},
        {"count": action("start")},
    ]
    counting = subs_page(channel(), steps, **held(PREVIEW))
    assert counting["errors"] == []
    assert "Counting the channel's videos" in text_of(counting)
    assert counting["counts"][action("start")] == 0, "nothing to press while it counts"
    assert sent_bodies(counting, "POST", "/api/subscriptions/5/backcatalog") == []

    asked = subs_page(
        channel(),
        [
            {"click": action("load")},
            released(PREVIEW, preview()),
            {"read": LIST},
            {"read": action("start")},
        ],
        **held(PREVIEW),
    )
    text = text_of(asked)
    assert asked["errors"] == []
    assert "840 videos are not downloaded yet, about 300 GB (estimate)." in text
    assert "(at most 1.0 MB/s)" in text
    assert "New videos wait at most until the video that is downloading has finished." in text
    assert (
        "Not included: 10 live streams, premieres and Shorts, and 50 videos that are already known."
        in text
    )
    assert "Free on the drive" not in text, "plenty of room: no warning"
    assert asked["reads"][action("start")]["cls"] == "ghost small"
    assert [
        item for item in asked["sent"] if item["url"] == "/api/subscriptions/5/backcatalog"
    ] == []


@needs_node
def test_the_question_is_in_german_too_and_warns_when_the_disk_is_tight():
    out = subs_page(
        channel(),
        [
            {"click": action("load")},
            released(PREVIEW, preview(free_bytes=250 * 1024**3)),
            {"read": LIST},
        ],
        language="de",
        **held(PREVIEW),
    )
    text = text_of(out)
    assert "840 Videos sind noch nicht geladen, etwa 300 GB (Schätzung)." in text
    assert "Neue Videos warten höchstens bis die laufende Folge fertig ist." in text
    assert "Frei auf dem Laufwerk: 250 GB." in text


@needs_node
def test_a_lower_bound_estimate_says_at_least():
    out = subs_page(
        channel(),
        [
            {"click": action("load")},
            released(PREVIEW, preview(estimate_partial=True)),
            {"read": LIST},
        ],
        **held(PREVIEW),
    )
    assert "at least 300 GB (estimate)" in text_of(out)


@needs_node
def test_nothing_to_load_says_so_and_offers_close_only():
    out = subs_page(
        channel(),
        [
            {"click": action("load")},
            released(PREVIEW, preview(count=0, estimate_bytes=None)),
            {"read": LIST},
            {"count": action("start")},
            {"count": action("close")},
        ],
        **held(PREVIEW),
    )
    assert "Nothing to load" in text_of(out)
    assert out["counts"] == {action("start"): 0, action("close"): 1}


@needs_node
def test_not_now_closes_the_question_and_starts_nothing():
    out = subs_page(
        channel(),
        [
            {"click": action("load")},
            released(PREVIEW, preview()),
            {"click": action("not-now")},
            {"read": LIST},
            {"count": action("load")},
        ],
        **held(PREVIEW),
    )
    assert "840 videos" not in text_of(out)
    assert out["counts"][action("load")] == 1
    assert [item for item in out["sent"] if item["url"] == "/api/subscriptions/5/backcatalog"] == []


@needs_node
def test_start_sends_one_post_with_nothing_in_it_and_closes_the_question():
    out = subs_page(
        channel(),
        [
            {"click": action("load")},
            released(PREVIEW, preview()),
            {"click": action("start")},
            {"read": LIST},
        ],
        **{**held(PREVIEW), START: {"__status": 201, "body": {"run": run(done=0)}}},
    )
    assert out["errors"] == []
    starts = [
        item
        for item in out["sent"]
        if item["method"] == "POST" and item["url"] == "/api/subscriptions/5/backcatalog"
    ]
    assert len(starts) == 1
    assert not starts[0].get("body")
    assert "840 videos are not downloaded yet" not in text_of(out)


@needs_node
def test_a_listing_error_is_shown_in_the_row_with_close():
    out = subs_page(
        channel(),
        [
            {"click": action("load")},
            released(
                PREVIEW,
                {
                    "__status": 502,
                    "body": {"detail": "YouTube asks for a check", "kind": "bot_check"},
                },
            ),
            {"read": LIST},
            {"count": action("close")},
        ],
        **held(PREVIEW),
    )
    assert "The channel could not be counted." in text_of(out)
    assert out["counts"][action("close")] == 1


@needs_node
@pytest.mark.parametrize(
    ("backcatalog", "line"),
    [
        (run(), "Back catalogue: 120 / 840 · running"),
        (run(failed=3), "Back catalogue: 120 / 840 · running, 3 failed"),
        (run("paused", "manual"), "Back catalogue: 120 / 840 · paused"),
        (
            run("paused", "bot_check", paused_until="2026-11-18T18:40:00.000Z"),
            "Back catalogue: 120 / 840 · paused, YouTube asks for a check; continues ",
        ),
        (
            run("paused", "network", paused_until="2026-11-18T18:40:00.000Z"),
            "paused, YouTube cannot be reached; continues ",
        ),
        (
            run("paused", "disk"),
            "stopped, the disk is getting full; press Continue when there is room again",
        ),
        (run("done", done=840), "Back catalogue: 840 / 840 · finished"),
        (run("cancelled"), "Back catalogue: 120 / 840 · cancelled"),
    ],
)
def test_the_progress_line_names_the_state_and_the_reason(backcatalog, line):
    out = subs_page(channel(backcatalog), [{"read": LIST}])
    assert out["errors"] == []
    assert line in text_of(out)


@needs_node
def test_german_progress_lines():
    assert "Backkatalog: 120 / 840 · läuft" in text_of(
        subs_page(channel(run()), [{"read": LIST}], language="de")
    )
    paused = subs_page(
        channel(run("paused", "bot_check", paused_until="2026-11-18T18:40:00.000Z")),
        [{"read": LIST}],
        language="de",
    )
    assert "pausiert, YouTube verlangt eine Prüfung; weiter " in text_of(paused)


@needs_node
@pytest.mark.parametrize(
    ("backcatalog", "buttons"),
    [
        (run(), {"pause": 1, "continue": 0, "cancel": 1, "load": 0}),
        (run("paused", "manual"), {"pause": 0, "continue": 1, "cancel": 1, "load": 0}),
        (run("done"), {"pause": 0, "continue": 0, "cancel": 0, "load": 1}),
        (run("cancelled"), {"pause": 0, "continue": 0, "cancel": 0, "load": 1}),
    ],
)
def test_the_buttons_follow_the_state_of_the_run(backcatalog, buttons):
    out = subs_page(channel(backcatalog), [{"count": action(name)} for name in buttons])
    assert {name: out["counts"][action(name)] for name in buttons} == buttons


@needs_node
def test_pause_and_continue_send_their_post():
    paused = subs_page(
        channel(run()),
        [{"click": action("pause")}],
        **{"POST /api/subscriptions/5/backcatalog/pause": {"run": run("paused", "manual")}},
    )
    assert [item["url"] for item in paused["sent"] if item["method"] == "POST"] == [
        "/api/subscriptions/5/backcatalog/pause"
    ]
    resumed = subs_page(
        channel(run("paused", "manual")),
        [{"click": action("continue")}],
        **{"POST /api/subscriptions/5/backcatalog/continue": {"run": run()}},
    )
    assert [item["url"] for item in resumed["sent"] if item["method"] == "POST"] == [
        "/api/subscriptions/5/backcatalog/continue"
    ]


@needs_node
def test_cancel_takes_two_clicks_and_says_what_stays():
    once = subs_page(
        channel(run()),
        [{"click": action("cancel")}, {"read": action("cancel")}, {"read": LIST}],
    )
    assert once["reads"][action("cancel")]["text"] == "Really cancel?"
    assert "What is already downloaded stays; waiting videos are removed." in text_of(once)
    assert once["reads"][action("cancel")]["cls"] == "ghost small danger"
    assert [item for item in once["sent"] if item["method"] == "POST"] == []
    twice = subs_page(
        channel(run()),
        [{"click": action("cancel")}, {"click": action("cancel")}],
        **{"POST /api/subscriptions/5/backcatalog/cancel": {"run": run("cancelled")}},
    )
    assert [item["url"] for item in twice["sent"] if item["method"] == "POST"] == [
        "/api/subscriptions/5/backcatalog/cancel"
    ]


@needs_node
def test_a_podcast_has_no_back_catalogue_action():
    podcast = {
        "id": 9, "kind": "podcast", "title": "A Show", "feed_url": "https://example.org/feed.xml",
        "enabled": True, "last_checked": None, "last_error": None, "following": True,
        "follower_count": 1, "target": "podcast", "poll_minutes": None, "poll_at": None,
        "poll_mode": None, "logo": False, "smart": None,
    }  # fmt: skip
    out = page(
        "/", "#subscriptions", "en",
        steps=[{"count": action("load")}, {"read": "#subs-podcast-list"}],
        answers={"/api/subscriptions": {"subscriptions": []}, "/api/podcasts": {"podcasts": [podcast]}},
    )  # fmt: skip
    assert out["errors"] == []
    assert out["counts"][action("load")] == 0
    assert "A Show" in out["reads"]["#subs-podcast-list"]["text"]


@needs_node
def test_the_job_list_names_a_back_catalogue_job_in_its_meta_line():
    def job(number, backcatalog):
        return {
            "id": number, "type": "youtube", "kind": "youtube", "label": f"Blender - Video {number}",
            "status": "queued", "error": None, "note": None, "progress": None, "can_retry": False,
            "can_cancel": True, "shared": False, "dismissed": False, "high_priority": False,
            "backcatalog": backcatalog, "queue_position": number, "created_at": "2026-11-18T10:00:00.000Z",
            "updated_at": "2026-11-18T10:00:00.000Z",
        }  # fmt: skip

    out = page(
        "/dashboard", "", "en",
        steps=[{"read": "#dash-active-list"}],
        answers={"/api/dashboard": {"active": [job(1, True), job(2, False)], "recent": [], "disk": None, "deploy": None, "vpn": {"current": {"state": "ok"}, "history": []}}},
    )  # fmt: skip
    text = out["reads"]["#dash-active-list"]["text"]
    assert out["errors"] == []
    assert text.count("Back catalogue") == 1
