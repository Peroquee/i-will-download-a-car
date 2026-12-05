# ruff: noqa: E501, UP031
"""The status of a downloaded hit in the search result list (issue #158).

Two layers: the pure state mapping of `logic.js` as tables, and the page's real scripts in the node DOM
(search.js, search_dialog.js and app.js together): a hit is downloaded through the dialog, the page's
5 s poll of GET /api/jobs (the one the input page already runs) is run by hand with staged answers,
and the row, the season group, the live region and the poll's `limit` are read back.
"""

from __future__ import annotations

import json

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import grouped_page
from tests.unit.test_search_dialog import mix, mix_answer
from tests.unit.test_search_seasons_page import answer as season_answer
from tests.unit.test_search_seasons_page import ep_hit
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit


def queued(job_id):
    return {
        "__status": 201,
        "body": {
            "id": job_id,
            "type": "direct",
            "kind": "direct",
            "target": "movies",
            "status": "queued",
        },
    }


def job(job_id, status, progress=None, **more):
    return {
        "id": job_id, "status": status, "progress": progress, "error": None, "note": None,
        "can_retry": status in ("failed", "cancelled"), "can_redownload": status == "done", **more,
    }  # fmt: skip


def jobs(*rows):
    return {"jobs": list(rows), "counts": {}}


# --- the state mapping -----------------------------------------------------------------------------

STATE_TABLE = [
    # (job, expected state, percent)
    ({"status": "queued", "progress": None}, "queued", None),
    ({"status": "downloading", "progress": None}, "running", None),  # a source with no percent
    ({"status": "downloading", "progress": 0}, "running", 0),
    ({"status": "downloading", "progress": 42.6}, "running", 43),
    ({"status": "downloading", "progress": 250}, "running", 100),  # never past the end
    ({"status": "organizing", "progress": 100}, "running", 100),
    ({"status": "done", "progress": 100}, "done", None),
    ({"status": "failed", "error": "boom"}, "failed", None),
    ({"status": "cancelled"}, "none", None),
    ({"status": "something new"}, "none", None),
    (None, "none", None),
]


@needs_node
def test_the_state_of_a_job_as_a_table():
    got = run_node(
        "(function(){var rows=%s;return rows.map(function(j){var s=L.hitDownloadState(j);"
        "return [s.state, s.percent === undefined ? null : s.percent];});})()"
        % json.dumps([r[0] for r in STATE_TABLE])
    )
    assert got == [[state, percent] for _, state, percent in STATE_TABLE]


@needs_node
def test_a_failed_job_keeps_a_short_reason_and_says_whether_it_can_be_retried():
    long = "x" * 300
    got = run_node(
        "(function(){return [L.hitDownloadState({status:'failed',error:%s,can_retry:true}),"
        "L.hitDownloadState({status:'failed',error:'  two\\n lines ',can_retry:false}),"
        "L.hitDownloadState({status:'failed'})];})()" % json.dumps(long)
    )
    assert len(got[0]["reason"]) == 120
    assert got[0]["reason"].endswith("…")
    assert got[0]["canRetry"] is True
    assert got[1]["reason"] == "two lines"
    assert got[1]["canRetry"] is False
    assert got[2]["reason"] == ""


@needs_node
def test_settled_states_are_the_ones_that_need_no_more_polling():
    got = run_node(
        "(function(){return ['queued','running','done','failed','none'].map(function(s){"
        "return L.downloadSettled({state:s});});})()"
    )
    assert got == [False, False, True, True, True]


ROUNDS = [
    # (entry id, answer ids, expected state, dropped?) ; entry = {id, misses 0, state queued}
    (5, [9, 7, 5], "queued", False),  # found
    (5, [9, 7], "none", True),  # older than everything in the answer: fell off the newest jobs
    (5, [], "queued", False),  # an empty answer: the poll may have started before the job existed
    (12, [9, 7], "queued", False),  # newer than the answer: not seen yet, kept for a few rounds
]


@needs_node
@pytest.mark.parametrize(("entry_id", "answer_ids", "state", "dropped"), ROUNDS)
def test_a_missing_job_is_unknown_and_never_stays_queued(entry_id, answer_ids, state, dropped):
    rows = [{"id": i, "status": "queued"} for i in answer_ids]
    got = run_node(
        "(function(){var r=L.downloadRound({id:%d,misses:0,state:{state:'queued'}},%s);"
        "return [r.state.state, r.drop];})()" % (entry_id, json.dumps(rows))
    )
    assert got == [state, dropped]


@needs_node
def test_a_job_that_never_shows_up_is_given_up_after_a_few_rounds():
    got = run_node(
        "(function(){var e={id:12,misses:0,state:{state:'queued'}};var out=[];"
        "for(var i=0;i<5;i+=1){var r=L.downloadRound(e,[{id:9,status:'queued'}]);e.misses=r.misses;"
        "out.push(r.drop);if(r.drop)break;}return out;})()"
    )
    assert got == [False, False, True], f"gives up after {3} rounds, not never"


GROUPS = [
    # (episode states, total, done, running, queued, failed, percent)
    ([], 0, 0, 0, 0, 0, None),
    ([{"state": "none"}, None], 0, 0, 0, 0, 0, None),
    ([{"state": "queued"}, {"state": "queued"}], 2, 0, 0, 2, 0, 0),
    ([{"state": "done"}, {"state": "queued"}], 2, 1, 0, 1, 0, 50),
    ([{"state": "done"}, {"state": "running", "percent": 50}], 2, 1, 1, 0, 0, 75),
    ([{"state": "done"}, {"state": "running", "percent": None}], 2, 1, 1, 0, 0, None),
    ([{"state": "done"}, {"state": "failed"}], 2, 1, 0, 0, 1, 100),
    ([{"state": "done"}, {"state": "done"}], 2, 2, 0, 0, 0, 100),
]


@needs_node
@pytest.mark.parametrize(
    ("states", "total", "done", "running", "queued", "failed", "percent"), GROUPS
)
def test_a_group_summarises_its_episodes(states, total, done, running, queued, failed, percent):
    got = run_node("L.groupDownloadSummary(%s)" % json.dumps(states))
    assert got == {
        "total": total, "done": done, "running": running, "queued": queued, "failed": failed,
        "percent": percent,
    }  # fmt: skip


# --- the page --------------------------------------------------------------------------------------

DOWNLOAD = [
    {"click": "#search-select-all"},
    {"click": "#search-float-download"},
    {"submit": "#dl-form"},
]


def films(count):
    return [
        mix("direct", n, "movies", published=n, title=f"Film {n}", year=2000 + n)
        for n in range(1, count + 1)
    ]


def run_page(steps, hits, *, ids=(11,), **answers):
    held = {"POST /api/search/download": {"__hold": True}}
    release = [{"release": "POST /api/search/download", "answer": queued(job_id)} for job_id in ids]
    out = grouped_page([*DOWNLOAD, *release, *steps], mix_answer(*hits), "mix", **held, **answers)
    assert out["errors"] == [], out["errors"]
    return out


def poll(*rows):
    return [{"restage": "/api/jobs", "body": jobs(*rows)}, {"poll": True}]


def limits(out):
    """The `limit` of every GET /api/jobs the page made, in order."""
    return [
        int(url.split("limit=")[1]) for method, url in out["fetched"]
        if method == "GET" and url.startswith("/api/jobs?")
    ]  # fmt: skip


@needs_node
def test_a_queued_hit_shows_a_sliding_bar_then_the_percent_then_done():
    out = run_page(
        [
            {"read": ".search-hit-progress"},
            {"read": ".search-hit-bar"},
            *poll(job(11, "downloading", None)),
            {"read": ".search-hit-bar"},
            {"read": ".search-hit-progress-text"},
            *poll(job(11, "downloading", 42)),
            {"read": ".search-hit-bar"},
            {"read": ".search-hit-progress-text"},
            *poll(job(11, "done", 100)),
            {"read": ".search-hit-progress"},
            {"read": ".search-hit-bar"},
            {"read": ".search-hit-progress-text"},
            {"poll": True},
        ],
        films(1),
    )
    reads = out["reads"]
    # (a `read` of the same selector overwrites the earlier one: the last state of each is what is left)
    assert "is-done" in reads[".search-hit-progress"]["cls"]
    assert reads[".search-hit-bar"]["hidden"] is True, "done: no bar, the marker words"
    assert reads[".search-hit-progress-text"]["text"] == "Already downloaded"
    seen = limits(out)
    assert seen[-1] == 50, "nothing is tracked any more: the poll is the plain one again"
    assert 200 in seen, "while tracking, the poll asks for the most jobs the route gives"


@needs_node
def test_each_step_of_one_hit_in_order():
    answers = [
        [job(11, "queued")],
        [job(11, "downloading", None)],
        [job(11, "downloading", 42)],
        [job(11, "organizing", 100)],
    ]
    seen = []
    for rounds in range(1, len(answers) + 1):  # one page per step: a read overwrites the one before
        out = run_page(
            [
                *[step for rows in answers[:rounds] for step in poll(*rows)],
                {"read": ".search-hit-progress-text"},
                {"read": ".search-hit-bar"},
            ],
            films(1),
        )
        bar = out["reads"][".search-hit-bar"]
        seen.append(
            (
                out["reads"][".search-hit-progress-text"]["text"],
                bar["attrs"].get("aria-valuenow"),
                "indeterminate" in bar["cls"],
            )
        )
    assert seen == [
        ("queued", None, True),
        ("downloading", None, True),  # a source with no percent: the sliding bar
        ("downloading \u00b7 42 %", "42", False),
        ("being filed", "100", False),
    ]


@needs_node
def test_a_failed_hit_names_the_reason_and_try_again_asks_the_existing_route():
    out = run_page(
        [
            *poll(job(11, "failed", error="the source said no")),
            {"read": ".search-hit-progress-text"},
            {"read": ".search-hit-retry"},
            {
                "restage": "/api/jobs",
                "body": jobs(job(11, "queued")),
            },  # what the job list says after the retry
            {"click": ".search-hit-retry"},
            {"read": ".search-hit-progress-text"},
        ],
        films(1),
        **{"POST /api/jobs/11/retry": {"id": 11, "status": "queued"}},
    )
    assert out["reads"][".search-hit-progress-text"]["text"] == "queued", "retried: back to queued"
    assert ("POST", "/api/jobs/11/retry") in [tuple(item) for item in out["fetched"]]
    failed = run_page(
        [
            *poll(job(11, "failed", error="the source said no")),
            {"read": ".search-hit-progress-text"},
            {"read": ".search-hit-retry"},
        ],
        films(1),
    )
    assert failed["reads"][".search-hit-progress-text"]["text"] == "failed: the source said no"
    assert failed["reads"][".search-hit-retry"]["hidden"] is False


@needs_node
def test_a_job_that_fell_out_of_the_newest_jobs_shows_nothing_and_stops_the_polling():
    out = run_page(
        [
            *poll(job(40, "queued"), job(39, "queued")),  # 11 is older than every job of the answer
            {"read": ".search-hit-progress"},
            {"poll": True},
        ],
        films(1),
    )
    assert out["reads"][".search-hit-progress"]["hidden"] is True, "unknown is not 'queued'"
    seen = limits(out)
    assert seen[-1] == 50, "tracking stopped, so the next poll is the plain one"


@needs_node
def test_polling_asks_for_the_most_jobs_only_while_a_hit_is_waiting_or_running():
    out = run_page(
        [
            *poll(job(11, "downloading", 5)),
            *poll(job(11, "downloading", 60)),
            *poll(job(11, "done", 100)),
            {"poll": True},
            {"poll": True},
        ],
        films(1),
    )
    seen = limits(out)
    assert seen[-2:] == [50, 50]
    first_plain_after = [i for i, n in enumerate(seen) if n == 200]
    assert first_plain_after, "the tracked rounds asked for 200"


@needs_node
def test_several_hits_each_have_their_own_state_and_the_live_region_says_start_and_end_only():
    out = run_page(
        [
            {"tick": True},
            {"read": "#search-download-live"},
            *poll(job(11, "downloading", 10), job(12, "queued"), job(13, "downloading", 90)),
            {"read": "#search-download-live"},
            *poll(job(11, "done", 100), job(12, "failed", error="no"), job(13, "done", 100)),
            {"tick": True},
            {"read": "#search-download-live"},
            {"read": "#search-group-mix-hits"},
        ],
        films(3),
        ids=(11, 12, 13),
    )
    rows = out["reads"]["#search-group-mix-hits"]["text"]
    assert rows.count("Already downloaded") == 2
    assert "failed: no" in rows
    assert (
        out["reads"]["#search-download-live"]["text"] == "2 downloads finished. 1 downloads failed"
    )


@needs_node
def test_a_season_group_summarises_and_each_episode_has_its_own_state():
    hits = [ep_hit(1, 1, [1]), ep_hit(2, 1, [2]), ep_hit(3, 1, [3])]
    out = grouped_page(
        [
            {"check": ".search-season-select", "value": True},
            {"fire": ".search-season-select", "type": "change"},
            {"click": "#search-float-download"},
            {"submit": "#dl-form"},
            {"release": "POST /api/search/download", "answer": queued(21)},
            {"release": "POST /api/search/download", "answer": queued(22)},
            {"release": "POST /api/search/download", "answer": queued(23)},
            *poll(job(21, "done", 100), job(22, "downloading", 50), job(23, "queued")),
            {"read": ".search-season-progress"},
            {"read": ".search-season-progress .search-hit-progress-text"},
            {"read": ".search-season-progress .search-hit-bar"},
            {"count": ".search-season .search-hit-progress.is-done"},
            {"count": ".search-season .search-hit-progress.is-running"},
            {"count": ".search-season .search-hit-progress.is-queued"},
        ],
        season_answer(*hits),
        "tpb",
        **{"POST /api/search/download": {"__hold": True}},
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"][".search-season-progress .search-hit-progress-text"]["text"] == (
        "1 of 3 done · 1 downloading · 1 queued"
    )
    assert out["reads"][".search-season-progress .search-hit-bar"]["attrs"]["aria-valuenow"] == "50"
    assert out["counts"][".search-season .search-hit-progress.is-done"] == 1  # the finished episode
    assert out["counts"][".search-season .search-hit-progress.is-running"] == 2, (
        "the episode and the group"
    )
    assert out["counts"][".search-season .search-hit-progress.is-queued"] == 1


@needs_node
def test_a_new_search_clears_the_status_and_the_tracking():
    out = run_page(
        [
            *poll(job(11, "downloading", 30)),
            {"set": "#search-query", "value": "noch eins"},
            {"submit": "#search-form"},
            {"release": "POST /api/search", "answer": mix_answer(*films(1))},
            {"read": ".search-hit-progress"},
            {"poll": True},
        ],
        films(1),
    )
    assert out["reads"][".search-hit-progress"]["hidden"] is True
    assert limits(out)[-1] == 50


@needs_node
def test_the_status_line_is_no_live_region_and_the_bar_is_a_labelled_progressbar():
    out = run_page(
        [
            *poll(job(11, "downloading", 42)),
            {"read": ".search-hit-progress"},
            {"read": ".search-hit-bar"},
        ],
        films(1),
    )
    box = out["reads"][".search-hit-progress"]
    assert "aria-live" not in box["attrs"], "no per-percent announcements"
    assert "role" not in box["attrs"], "no per-percent announcements"
    bar = out["reads"][".search-hit-bar"]
    assert bar["attrs"]["role"] == "progressbar"
    assert bar["attrs"]["aria-label"] == "downloading · 42 %"
    assert bar["attrs"]["aria-valuenow"] == "42"
