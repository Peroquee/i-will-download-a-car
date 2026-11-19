"""Download again (#138) in the page: the one question of every place that asks, in the node DOM.

The input page (a magnet, a video, a feed episode: the question is the dialog's notice, Yes is the
primary button, No is Cancel), the search (one hit, a selection with ONE question and its count,
an episode) and the job list (the cancel question's look). The rules of the server are in
test_redownload*.py; here the page shows the question, sends `redownload: true` only after a yes,
and changes nothing after a no."""

# ruff: noqa: E501

from __future__ import annotations

import json

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_download_dialog import FEED, FEED_PROBE
from tests.unit.test_page_scripts import (
    DONE_JOB,
    MAGNET_LINK,
    VIDEO,
    dashboard_jobs,
    open_dialog,
    page,
    sent_bodies,
)
from tests.unit.test_search_dialog import QUEUED, mix, mixed_page
from tests.unit.test_search_podcasts_page import answer, episodes_answer, run, show
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit

ASKED = {
    "__status": 200,
    "body": {"id": 4, "status": "done", "duplicate": True, "can_redownload": True},
}
AGAIN = {"__status": 201, "body": {"id": 4, "status": "queued", "duplicate": False}}
HOLD = {"__hold": True}


# --- the helpers of logic.js ---------------------------------------------------------------------


@needs_node
def test_only_a_finished_duplicate_with_the_field_is_a_question():
    def is_it(reply):
        return run_node(f"L.isRedownloadable({json.dumps(reply)})")

    assert is_it({"status": 200, "data": {"duplicate": True, "can_redownload": True}}) is True
    assert is_it({"status": 200, "data": {"duplicate": True, "can_redownload": False}}) is False
    assert is_it({"status": 200, "data": {"duplicate": True}}) is False, "an older answer: no field"
    assert is_it({"status": 201, "data": {"duplicate": False, "can_redownload": True}}) is False
    assert is_it({"status": 409, "data": {"duplicate": True, "can_redownload": True}}) is False
    assert is_it(None) is False
    assert is_it({"status": 200}) is False


@needs_node
def test_a_body_gets_the_yes_and_the_original_is_not_changed():
    body = {"magnet": "m", "metadata": {"type": "movies"}}
    out = run_node(
        f"(function () {{ var b = {json.dumps(body)}; var c = L.withRedownload(b); return [b, c]; }})()"
    )
    assert out[0] == body
    assert out[1] == {**body, "redownload": True}


@needs_node
def test_the_question_names_the_count_only_for_a_selection():
    t = "function (key, vars) { return key + ':' + JSON.stringify(vars || {}); }"
    assert run_node(f"L.redownloadNotice(1, {t})") == "redownload.one:{}"
    assert run_node(f"L.redownloadNotice(3, {t})") == 'redownload.many:{"n":3}'


# --- the input page ----------------------------------------------------------------------------------


MAGNET_STEPS = [
    *open_dialog(MAGNET_LINK),
    {"set": "#media-type", "value": "movies"},
    {"fire": "#media-type", "type": "change"},
    {"set": "#f-movie-title", "value": "A Film"},
    {"set": "#f-year", "value": "2000"},
]


@needs_node
def test_a_finished_magnet_asks_in_the_dialog_and_yes_queues_it_again():
    out = page(
        "/",
        answers={"POST /api/magnet": HOLD},
        steps=[
            *MAGNET_STEPS,
            {"submit": "#dl-form"},
            release_post("/api/magnet", ASKED),
            {"read": "#dl-notice"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"submit": "#dl-form"},
            release_post("/api/magnet", AGAIN),
            {"read": "#download-dialog"},
            {"read": "#result"},
            {"read": "#link"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#dl-notice"]["text"] == "Already downloaded. Download again?"
    assert out["reads"]["#dl-notice"]["hidden"] is False
    assert out["reads"]["#dl-submit"]["text"] == "Download again"
    assert out["reads"]["#dl-cancel"]["text"] == "No"
    first, second = sent_bodies(out, "POST", "/api/magnet")
    assert "redownload" not in first
    assert second == {**first, "redownload": True}
    assert out["reads"]["#download-dialog"]["open"] is False
    assert "Job #4 created" in out["reads"]["#result"]["text"]
    assert out["reads"]["#link"]["value"] == "", "queued: the field is cleared"


@needs_node
def test_no_leaves_everything_as_it_is_and_says_what_is_there():
    out = page(
        "/",
        answers={"POST /api/magnet": HOLD},
        steps=[
            *MAGNET_STEPS,
            {"submit": "#dl-form"},
            release_post("/api/magnet", ASKED),
            {"click": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"read": "#result"},
            {"read": "#link"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert len(sent_bodies(out, "POST", "/api/magnet")) == 1, "nothing was sent after the no"
    assert out["reads"]["#download-dialog"]["open"] is False
    assert "Already in the system" in out["reads"]["#result"]["text"]
    assert out["reads"]["#link"]["value"] == MAGNET_LINK, "nothing changed: the link stays"


@needs_node
def test_a_server_refusal_after_the_yes_stays_in_the_dialog_and_the_question_stays():
    refused = {"__status": 409, "body": {"detail": "qBittorrent is not configured"}}
    out = page(
        "/",
        answers={"POST /api/magnet": HOLD},
        steps=[
            *MAGNET_STEPS,
            {"submit": "#dl-form"},
            release_post("/api/magnet", ASKED),
            {"submit": "#dl-form"},
            release_post("/api/magnet", refused),
            {"read": "#download-dialog"},
            {"read": "#dl-error"},
            {"read": "#dl-submit"},
            {"read": "#dl-notice"},
        ],
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert "qBittorrent is not configured" in out["reads"]["#dl-error"]["text"]
    assert out["reads"]["#dl-submit"]["text"] == "Download again"
    assert out["reads"]["#dl-notice"]["hidden"] is False


@needs_node
def test_a_finished_video_asks_the_same_question_and_yes_sends_the_same_body_again():
    out = page(
        "/",
        answers={"POST /api/youtube/download": HOLD},
        steps=[
            *open_dialog(VIDEO),
            {"submit": "#dl-form"},
            release_post("/api/youtube/download", ASKED),
            {"read": "#dl-notice"},
            {"submit": "#dl-form"},
            release_post("/api/youtube/download", AGAIN),
            {"read": "#download-dialog"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#dl-notice"]["text"] == "Already downloaded. Download again?"
    first, second = sent_bodies(out, "POST", "/api/youtube/download")
    assert second == {**first, "redownload": True}
    assert out["reads"]["#download-dialog"]["open"] is False


@needs_node
def test_a_finished_feed_episode_asks_and_the_german_texts_are_there():
    out = page(
        "/",
        language="de-DE",
        answers={"POST /api/podcasts/probe": FEED_PROBE, "POST /api/podcasts/episode": HOLD},
        steps=[
            *open_dialog(FEED),
            {"tick": 1},
            {"set": "#pc-episode", "value": "k" * 40},
            {"submit": "#dl-form"},
            release_post("/api/podcasts/episode", ASKED),
            {"read": "#dl-notice"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
            {"submit": "#dl-form"},
            release_post("/api/podcasts/episode", AGAIN),
            {"read": "#result"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#dl-notice"]["text"] == "Schon geladen. Nochmal herunterladen?"
    assert out["reads"]["#dl-submit"]["text"] == "Nochmal herunterladen"
    assert out["reads"]["#dl-cancel"]["text"] == "Nein"
    first, second = sent_bodies(out, "POST", "/api/podcasts/episode")
    assert second == {**first, "redownload": True}
    assert "Folge als Auftrag #4 angelegt" in out["reads"]["#result"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is False


def release_post(path, answer):
    return {"release": f"POST {path}", "answer": answer}


# --- the search: one hit ---------------------------------------------------------------------------------


def one_done_hit_page(steps, **answers):
    hits = [mix("direct", 1, "movies", title="Film 1", year=2001)]
    return mixed_page(hits, steps, **{"POST /api/search/download": HOLD, **answers})


@needs_node
def test_a_finished_hit_asks_in_the_dialog_and_yes_queues_it_again_with_its_row_saying_so():
    out = one_done_hit_page(
        [
            {"click": "#search-download-1"},
            {"submit": "#dl-form"},
            release_post("/api/search/download", ASKED),
            {"read": "#dl-notice"},
            {"read": "#dl-submit"},
            {"read": "#download-dialog"},
            {"read": "#search-group-mix-hits"},
            {"submit": "#dl-form"},
            release_post("/api/search/download", AGAIN),
            {"read": "#download-dialog"},
            {"read": "#search-group-mix-hits"},
        ]
    )
    assert out["reads"]["#dl-notice"]["text"] == "Already downloaded. Download again?"
    assert out["reads"]["#dl-submit"]["text"] == "Download again"
    first, second = sent_bodies(out, "POST", "/api/search/download")
    assert "redownload" not in first
    assert second == {**first, "redownload": True}
    assert out["reads"]["#download-dialog"]["open"] is False
    assert "queued again (job #4)" in out["reads"]["#search-group-mix-hits"]["text"]


@needs_node
def test_no_for_a_hit_closes_the_dialog_and_the_row_says_it_is_already_downloaded():
    out = one_done_hit_page(
        [
            {"click": "#search-download-1"},
            {"submit": "#dl-form"},
            release_post("/api/search/download", ASKED),
            {"click": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"read": "#search-group-mix-hits"},
            {"read": "#search-download-1"},
        ]
    )
    assert len(sent_bodies(out, "POST", "/api/search/download")) == 1
    assert out["reads"]["#download-dialog"]["open"] is False
    assert "Already downloaded (job #4)" in out["reads"]["#search-group-mix-hits"]["text"]
    assert out["reads"]["#search-download-1"]["active"] == "search-download-1"


# --- the search: a selection, ONE question ------------------------------------------------------------------


def three_hits():
    return [
        mix("direct", n, "movies", published=n, title=f"Film {n}", year=2000 + n) for n in (1, 2, 3)
    ]


BULK_STEPS = [
    {"click": "#search-select-all"},
    {"click": "#search-float-download"},
    {"submit": "#dl-form"},
    release_post("/api/search/download", QUEUED),
    release_post("/api/search/download", ASKED),
    release_post("/api/search/download", ASKED),
]


@needs_node
def test_a_selection_with_finished_hits_asks_once_with_the_count_and_yes_sends_only_those_again():
    out = mixed_page(
        three_hits(),
        [
            *BULK_STEPS,
            {"read": "#dl-notice"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"read": "#dl-search-note"},
            {"submit": "#dl-form"},
            release_post("/api/search/download", AGAIN),
            release_post("/api/search/download", AGAIN),
            {"read": "#download-dialog"},
            {"read": "#search-bulk-result"},
            {"read": "#search-group-mix-hits"},
        ],
        **{"POST /api/search/download": HOLD},
    )
    assert out["reads"]["#dl-notice"]["text"] == "2 of them already downloaded: download again?"
    assert out["reads"]["#dl-submit"]["text"] == "Download again"
    assert out["reads"]["#dl-cancel"]["text"] == "No"
    bodies = sent_bodies(out, "POST", "/api/search/download")
    assert [b["item_id"] for b in bodies] == ["direct1", "direct2", "direct3", "direct2", "direct3"]
    assert all("redownload" not in b for b in bodies[:3])
    assert all(b["redownload"] is True for b in bodies[3:])
    assert out["reads"]["#download-dialog"]["open"] is False, (
        "the second read: closed after the yes"
    )
    rows = out["reads"]["#search-group-mix-hits"]["text"]
    assert rows.count("queued again (job #4)") == 2
    assert "queued (job #7)" in rows
    assert out["reads"]["#search-bulk-result"]["text"] == "3 queued"


@needs_node
def test_no_for_a_selection_queues_only_the_new_ones_and_the_rows_say_already_downloaded():
    out = mixed_page(
        three_hits(),
        [
            *BULK_STEPS,
            {"click": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"read": "#search-bulk-result"},
            {"read": "#search-group-mix-hits"},
        ],
        **{"POST /api/search/download": HOLD},
    )
    assert len(sent_bodies(out, "POST", "/api/search/download")) == 3, (
        "nothing was sent after the no"
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    rows = out["reads"]["#search-group-mix-hits"]["text"]
    assert rows.count("Already downloaded (job #4)") == 2
    assert out["reads"]["#search-bulk-result"]["text"].startswith("1 queued")


@needs_node
def test_a_selection_without_finished_hits_asks_nothing():
    out = mixed_page(
        three_hits(),
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"submit": "#dl-form"},
            *[release_post("/api/search/download", QUEUED)] * 3,
            {"read": "#download-dialog"},
            {"read": "#dl-notice"},
        ],
        **{"POST /api/search/download": HOLD},
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#dl-notice"]["hidden"] is True


# --- the search: an episode -----------------------------------------------------------------------------------


EPISODE_STEPS = [
    {"click": "#search-episodes-toggle-1"},
    {"click": "#search-episode-download-1-1"},
    {"submit": "#dl-form"},
]


@needs_node
def test_a_finished_episode_asks_and_yes_sends_the_same_body_with_the_yes():
    out = run(
        [
            *EPISODE_STEPS,
            release_post("/api/search/episode-download", ASKED),
            {"read": "#dl-notice"},
            {"read": "#download-dialog"},
            {"submit": "#dl-form"},
            release_post(
                "/api/search/episode-download",
                {"__status": 201, "body": {"id": 4, "status": "queued", "duplicate": False}},
            ),
            {"read": ".search-episode .search-hit-result"},
            {"read": "#download-dialog"},
        ],
        answer(show()),
        {
            "POST /api/search/episodes": episodes_answer(1, 2, False),
            "POST /api/search/episode-download": HOLD,
        },
    )
    assert out["reads"]["#dl-notice"]["text"] == "Already downloaded. Download again?"
    first, second = sent_bodies(out, "POST", "/api/search/episode-download")
    assert second == {**first, "redownload": True}
    assert "Episode queued as job #4" in out["reads"][".search-episode .search-hit-result"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is False


@needs_node
def test_no_for_an_episode_says_so_in_its_row():
    out = run(
        [
            *EPISODE_STEPS,
            release_post("/api/search/episode-download", ASKED),
            {"click": "#dl-cancel"},
            {"read": ".search-episode .search-hit-result"},
            {"read": "#download-dialog"},
        ],
        answer(show()),
        {
            "POST /api/search/episodes": episodes_answer(1, 2, False),
            "POST /api/search/episode-download": HOLD,
        },
    )
    assert len(sent_bodies(out, "POST", "/api/search/episode-download")) == 1
    assert (
        "Already downloaded (job #4)" in out["reads"][".search-episode .search-hit-result"]["text"]
    )
    assert out["reads"]["#download-dialog"]["open"] is False


# --- the job list ------------------------------------------------------------------------------------------------


AGAINABLE = {**DONE_JOB, "can_redownload": True}


@needs_node
def test_a_finished_job_has_the_button_and_the_question_looks_like_the_cancel_question():
    out = dashboard_jobs(
        [AGAINABLE],
        0,
        {"read": "#dash-recent-list"},
        {"click": '#dash-recent-list [data-action="redownload"]'},
        {"count": "#dash-recent-list .job-confirm"},
        {"read": "#dash-recent-list .job-confirm"},
        {"click": '#dash-recent-list [data-action="redownload-no"]'},
        {"count": "#dash-recent-list .job-confirm"},
    )
    assert out["errors"] == [], out["errors"]
    assert "Download again" in out["reads"]["#dash-recent-list"]["text"]
    assert (
        out["reads"]["#dash-recent-list .job-confirm"]["text"]
        == "Download this again?Yes, download againNo"
    )
    assert out["counts"]["#dash-recent-list .job-confirm"] == 0, (
        "No closes the question: still only the button"
    )
    assert not any(url.endswith("/redownload") for _, url in out["fetched"])


@needs_node
def test_yes_asks_the_server_and_the_list_is_fetched_again():
    out = dashboard_jobs(
        [AGAINABLE],
        0,
        {"click": '#dash-recent-list [data-action="redownload"]'},
        {"click": '#dash-recent-list [data-action="redownload-yes"]'},
    )
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/jobs/8/redownload"] in out["fetched"]
    assert out["fetched"].count(["GET", "/api/jobs?limit=50"]) >= 2


@needs_node
def test_a_job_that_cannot_be_downloaded_again_has_no_button_and_the_german_text_is_there():
    plain = dashboard_jobs([DONE_JOB], 0, {"read": "#dash-recent-list"})
    assert "Download again" not in plain["reads"]["#dash-recent-list"]["text"]
    german = dashboard_jobs([AGAINABLE], 0, {"read": "#dash-recent-list"}, language="de")
    assert "Nochmal herunterladen" in german["reads"]["#dash-recent-list"]["text"]


@needs_node
def test_a_refusal_of_the_server_is_said_in_the_row():
    out = dashboard_jobs(
        [AGAINABLE],
        0,
        {"click": '#dash-recent-list [data-action="redownload"]'},
        {"click": '#dash-recent-list [data-action="redownload-yes"]'},
        {"read": "#dash-recent-list"},
    )
    # the stub answers /api/jobs/8/redownload with nothing: a 404 -> the general text
    assert "could not be started" in out["reads"]["#dash-recent-list"]["text"]
