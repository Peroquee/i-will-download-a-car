"""The submission form (issue #25): serving, same-origin protection, content rules, i18n, and
the browser-side helpers (run with node when it is installed; skipped otherwise)."""

# ruff: noqa: E501  (long literals in tables and the node one-liners)

from __future__ import annotations

import json
import re
import subprocess

import pytest
from starlette.testclient import TestClient

from tests.helpers.app import ENV
from tests.helpers.fakes import FakeInternet
from tests.helpers.i18n import translations
from tests.helpers.node import NODE, needs_node, require_node
from ytp.config import Settings
from ytp.main import create_app
from ytp.web import STATIC_DIR, cross_site

# The qBittorrent categories (and the media types) the server knows.
METADATA_TYPES = ("movies", "series", "audiobooks", "music")

HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
CSS = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
APP_JS = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
AUTH_JS = (STATIC_DIR / "auth.js").read_text(encoding="utf-8")
LOGIC_JS = (STATIC_DIR / "logic.js").read_text(encoding="utf-8")
COLLAPSE_JS = (STATIC_DIR / "collapse.js").read_text(encoding="utf-8")
SEARCH_JS = (STATIC_DIR / "search.js").read_text(encoding="utf-8")
SEARCH_DIALOG_JS = (STATIC_DIR / "search_dialog.js").read_text(encoding="utf-8")
MEDIATHEK_JS = (STATIC_DIR / "mediathek.js").read_text(encoding="utf-8")
MAGNET = "magnet:?xt=urn:btih:" + "a" * 40


@pytest.fixture
def client(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    settings = Settings.from_env({**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(config)})
    with TestClient(create_app(settings), base_url="http://nas.lan") as test_client:
        test_client.app.state.internet = FakeInternet()
        yield test_client


# --- serving ----------------------


def test_the_form_is_served_at_the_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    assert "<html" in response.text
    assert re.search(r'src="/static/app\.js\?v=[0-9a-f]{12}"', response.text)


@pytest.mark.parametrize(
    "name",
    [
        "app.css",
        "app.js",
        "logic.js",
        "collapse.js",
        "search.js",
        "favicon.svg",
        "favicon-alert.svg",
    ],
)
def test_the_static_files_are_served(client, name):
    response = client.get(f"/static/{name}")
    assert response.status_code == 200
    assert len(response.content) > 100


@pytest.mark.security
@pytest.mark.parametrize(
    "path",
    ["/static/", "/static", "/static/nope.js", "/static/../config.py", "/static/%2e%2e/config.py",
     "/static/..%2fconfig.py", "/static/../../etc/passwd"],
)  # fmt: skip
def test_nothing_but_the_four_files_comes_out_of_static(client, path):
    response = client.get(path)
    assert response.status_code in {404, 307, 308}
    assert b"class Settings" not in response.content


def test_there_is_no_api_documentation_page(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


# --- security headers ----------------------


@pytest.mark.security
@pytest.mark.parametrize("path", ["/", "/input", "/static/app.js", "/health", "/api/vpn", "/nope"])
def test_every_answer_carries_the_security_headers(client, path):
    headers = client.get(path).headers
    csp = headers["content-security-policy"]
    assert "default-src 'none'" in csp
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["x-frame-options"] == "DENY"


@pytest.mark.security
def test_no_cors_headers_are_ever_sent(client):
    response = client.options(
        "/api/magnet",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-origin" not in client.get("/api/vpn").headers


# --- same-origin check ------------------------------------------------------------------------------------


def post_probe(client, **headers):
    """A state-changing request whose body is invalid on purpose: 422 = it got through, 403 = refused."""
    return client.post("/api/youtube/probe", json={"url": "not a link"}, headers=headers)


@pytest.mark.security
@pytest.mark.parametrize(
    "headers",
    [
        {},  # curl and scripts send neither header
        {"Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},
        {"Sec-Fetch-Site": "same-origin", "Origin": "http://nas.lan"},
        {"Origin": "http://nas.lan"},
        {"Origin": "HTTP://NAS.LAN"},
    ],
)
def test_requests_from_this_site_or_from_programs_pass(client, headers):
    assert post_probe(client, **headers).status_code == 422


@pytest.mark.security
@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site", "Origin": "http://nas.lan"},
        {"Sec-Fetch-Site": "same-origin", "Origin": "http://evil.example"},
        {"Origin": "http://evil.example"},
        {"Origin": "http://nas.lan:8081"},  # another port is another origin
        {"Origin": "http://nas.lan.evil.example"},
        {"Origin": "null"},
        {"Origin": ""},
        {"Origin": "http://"},
    ],
)
def test_requests_from_other_sites_are_refused_before_anything_happens(client, headers):
    response = post_probe(client, **headers)
    assert response.status_code == 403
    assert response.json() == {
        "detail": "This request does not come from this site and was refused."
    }
    assert "content-security-policy" in response.headers


@pytest.mark.security
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/magnet", {"magnet": MAGNET, "metadata": {"type": "music", "artist": "a", "album": "b"}}),
        ("POST", "/api/youtube/download", {"url": "https://youtu.be/dQw4w9WgXcQ", "channel": "c", "title": "t"}),
        ("POST", "/api/youtube/probe", {"url": "https://youtu.be/dQw4w9WgXcQ"}),
        ("POST", "/api/subscriptions", {"channel": "@kurzgesagt"}),
        ("DELETE", "/api/subscriptions/1", None),
        ("POST", "/api/subscriptions/1/poll", None),
        ("POST", "/api/podcasts/probe", {"feed": "https://podcast.example/feed.xml"}),
        ("POST", "/api/podcasts/episode", {"feed": "https://podcast.example/feed.xml", "key": "0" * 40}),
        ("POST", "/api/podcasts", {"feed": "https://podcast.example/feed.xml"}),
        ("DELETE", "/api/podcasts/1", None),
        ("POST", "/api/podcasts/1/poll", None),
    ],
)  # fmt: skip
def test_every_state_changing_route_is_protected_and_nothing_is_created(client, method, path, body):
    response = client.request(method, path, json=body, headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    assert client.app.state.db.query("SELECT COUNT(*) FROM jobs")[0][0] == 0


@pytest.mark.security
@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_the_other_unsafe_methods_are_checked_too(client, method):
    response = client.request(method, "/api/magnet", headers={"Origin": "http://evil.example"})
    assert response.status_code == 403


def test_reading_is_not_restricted_by_origin(client):
    assert client.get("/api/vpn", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


def test_the_host_is_what_the_origin_is_compared_with(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    settings = Settings.from_env({**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(config)})
    with TestClient(create_app(settings), base_url="http://192.168.178.123:8081") as c:
        ok = c.post(
            "/api/youtube/probe",
            json={"url": "x"},
            headers={"Origin": "http://192.168.178.123:8081"},
        )
        assert ok.status_code == 422
        refused = c.post(
            "/api/youtube/probe", json={"url": "x"}, headers={"Origin": "http://192.168.178.123"}
        )
        assert refused.status_code == 403


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, False),
        ({b"sec-fetch-site": b"same-origin"}, False),
        ({b"sec-fetch-site": b"Cross-Site"}, True),
        ({b"origin": b"http://h", b"host": b"h"}, False),
        ({b"origin": b"http://h", b"host": b"other"}, True),
        ({b"origin": b"null", b"host": b"h"}, True),
        ({b"origin": b"http://h"}, True),
    ],
)
def test_cross_site_decision_table(headers, expected):
    assert cross_site(headers) is expected


# --- the page's content rules ----------------------


@pytest.mark.security
def test_nothing_is_loaded_from_another_site():
    for name, text in {
        "html": HTML,
        "css": CSS,
        "app.js": APP_JS,
        "logic.js": LOGIC_JS,
        "collapse.js": COLLAPSE_JS,
        "search.js": SEARCH_JS,
    }.items():  # fmt: skip
        assert not re.search(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//""", text), name
        assert "@import" not in text, name
        assert not re.search(r"url\(\s*[\"']?(?:https?:)?//", text), name
        assert not re.search(r"fetch\(\s*[\"']https?:", text), name
        assert "googleapis" not in text, name
        assert "gstatic" not in text, name
        assert "cdn" not in text.lower(), name


@pytest.mark.security
def test_no_inline_code_so_the_policy_can_forbid_it():
    assert not re.search(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", HTML)
    assert not re.search(r"\son(?:click|load|submit|change|input|error)\s*=", HTML, re.IGNORECASE)
    assert " style=" not in HTML
    assert "<style" not in HTML
    assert "eval(" not in APP_JS + LOGIC_JS + SEARCH_JS
    assert "innerHTML" not in APP_JS, "text is always set with textContent"
    assert "innerHTML" not in SEARCH_JS, "server text is always set with textContent (#95)"


def test_the_page_is_mobile_friendly_and_declares_utf_8():
    assert '<meta charset="utf-8">' in HTML
    assert 'name="viewport" content="width=device-width, initial-scale=1"' in HTML
    assert "@media (max-width: 520px)" in CSS
    assert "font-size: 16px" in CSS, "16 px inputs keep phones from zooming"
    assert "min-height: 44px" in CSS, "touch targets"


def test_buttons_are_compact_on_a_computer_and_stay_large_on_a_phone():
    """Issue #50: desktop buttons about 32 px high like GitLab's; the 44 px touch targets stay
    for phones."""
    assert re.search(r"\nbutton \{ font: inherit; min-height: 44px; \}", CSS), "phone size"
    desktop = re.search(r"@media \(min-width: 521px\) \{(.*?)\n\}", CSS, re.S)
    assert desktop, "desktop button rules"
    block = desktop.group(1)
    assert re.search(r"button \{[^}]*min-height: 32px", block, re.S)
    assert re.search(r"button\.primary \{[^}]*padding: 6px 12px", block, re.S)


def test_every_page_has_a_headline_with_its_name():
    """Issue #58: page headlines, about twice the size of a section title."""
    expected = {
        "login-title": "login.title",
        "input-title": "nav.input",
        "dashboard-title": "nav.dashboard",
        "subs-title": "subs.title",
        "settings-title": "settings.title",
    }
    for element_id, key in expected.items():
        tag = re.search(rf'<h1 id="{element_id}"[^>]*>', HTML)
        assert tag, f"{element_id} is not an h1"
        assert 'class="page-title"' in tag.group(0)
        assert f'data-i18n="{key}"' in tag.group(0)
    rule = re.search(r"\.page-title \{[^}]*\}", CSS).group(0)
    assert "font-size: 34px" in rule


def test_delete_buttons_are_crimson_with_light_text():
    assert "--danger-bg: #ba1436" in CSS
    assert "--danger-ink: #f2e6c9" in CSS
    rule = re.search(r"button\.danger \{[^}]*\}", CSS).group(0)
    assert "background: var(--danger-bg)" in rule
    assert "color: var(--danger-ink)" in rule


def test_alert_severities_have_their_own_colours():
    """Issue #64: warnings orange, errors in the delete-button crimson, info green."""
    assert "--warn: #e8913a" in CSS
    warning_chip = re.search(
        r"\.alert-chip\.alert-warning, \.alert-item\.alert-warning \{[^}]*\}", CSS
    ).group(0)
    assert "border-left-color: var(--warn)" in warning_chip
    error_chip = re.search(
        r"\.alert-chip\.alert-error, \.alert-item\.alert-error \{[^}]*\}", CSS
    ).group(0)
    assert "border-left-color: var(--danger-bg)" in error_chip
    assert "background: var(--danger-bg)" in re.search(
        r"\.alert-count\.error \.dot \{[^}]*\}", CSS
    ).group(0)
    assert "background: var(--warn)" in re.search(
        r"\.alert-count\.warning \.dot \{[^}]*\}", CSS
    ).group(0)


def test_the_sidebar_is_glued_to_the_top_left_of_the_screen():
    """Issue #57: the logo and the menu must sit at the screen's left edge, not inside a
    centred container, and stay there while the page scrolls."""
    assert '<div class="layout">' in HTML
    assert '<div class="sidebar">' in HTML
    assert HTML.index('class="sidebar"') < HTML.index('id="topnav"')
    assert HTML.index('id="lang"') < HTML.index('class="wrap"')
    desktop = re.search(r"@media \(min-width: 800px\) \{(.*?)\n\}", CSS, re.S)
    assert desktop, "desktop layout rules"
    rules = desktop.group(1)
    sidebar = re.search(r"\.sidebar \{[^}]*\}", rules, re.S).group(0)
    assert "position: fixed" in sidebar
    assert "inset: 0 auto 0 0" in sidebar
    assert "#vpn, #update-banner, #alert-strip, .wrap { margin-left: 210px; }" in rules


def test_buttons_keep_their_rounded_shape_while_the_rest_is_flat():
    """Issue #55: the compact buttons should stay as rounded as they were before #53."""
    for selector in (r"button\.primary", r"button\.ghost"):
        rule = re.search(selector + r" \{[^}]*\}", CSS).group(0)
        assert "border-radius: 10px" in rule, selector


def test_the_page_is_flat_and_a_failed_job_is_flagged_not_framed():
    """Issue #53: no card frame or drop shadow, elements separated by thin lines instead of
    rounded outlines, and a red left bar instead of a red border around a failed job."""
    card = re.search(r"\.card \{[^}]*\}", CSS).group(0)
    assert "border" not in card
    assert "box-shadow" not in card
    job = re.search(r"\.job \{[^}]*\}", CSS).group(0)
    assert "border-bottom: 1px solid var(--line)" in job
    assert "border-radius" not in job
    failed = re.search(r"\.job-failed \{[^}]*\}", CSS).group(0)
    assert "border-left: 3px solid var(--bad)" in failed
    assert "background" not in failed


def test_separator_lines_only_sit_between_sections():
    """Issue #83: no line starts the input form or a dashboard tab, none ends a list, and the
    status rail's own border never doubles with a separator next to it."""
    first_fields = re.search(r"form > \.panel \{[^}]*\}", CSS).group(0)
    assert "border-top: 0" in first_fields
    jobs = re.search(r"\.jobs \{[^}]*\}", CSS).group(0)
    assert "border" not in jobs, "a tab's first section must not start with a line"
    between = re.search(r"\.jobs \+ \.jobs \{[^}]*\}", CSS).group(0)
    assert "border-top: 1px solid var(--line)" in between
    trailing = re.search(r"\.job:last-child \{[^}]*\}", CSS).group(0)
    assert "border-bottom: 0" in trailing
    sub = re.search(r"\.nav-sub \{[^}]*\}", CSS).group(0)
    assert "border" not in sub, "the grouped sub-navigation brings no separator"
    summaries = re.search(
        r"\.dash-status \+ \.dash-summary,\s*\.dash-summary\[hidden\] \+ \.dash-summary,\s*"
        r'body:not\(\[data-role="admin"\]\) \.dash-status \+ \.dash-summary \+ \.dash-summary '
        r"\{[^}]*\}",
        CSS,
    ).group(0)
    assert "border-top: 0" in summaries
    # the rail itself is a bordered card, not a separator: its border stays
    rail = re.search(r"\.dash-status \{[^}]*\}", CSS).group(0)
    assert "border-top: 1px solid var(--line)" in rail
    assert "border-bottom: 1px solid var(--line)" in rail
    # separators are drawn by CSS only: no <hr>, and the lists are empty in the markup
    assert not re.search(r"<hr\b", HTML)
    for list_id in ("dash-active-list", "dash-recent-list"):
        assert re.search(rf'<ul id="{list_id}"[^>]*></ul>', HTML), list_id


def test_every_input_has_a_label():
    ids = re.findall(r'<(?:input|select)[^>]*\bid="([\w-]+)"', HTML)
    for input_id in ids:
        if input_id.startswith("mode-") or input_id == "subscribe" or input_id == "pack":
            assert f'for="{input_id}"' in HTML
            continue
        assert f'for="{input_id}"' in HTML, f"{input_id} has no label"


def test_the_ids_the_script_uses_exist_in_the_page():
    used = set(re.findall(r'\$\("([\w-]+)"\)', APP_JS))
    present = set(re.findall(r'\bid="([\w-]+)"', HTML))
    assert used <= present, sorted(used - present)


# --- the fields match the server ----------------------


def test_the_media_types_offered_are_the_ones_the_server_knows():
    select = re.search(r'<select id="media-type".*?</select>', HTML, re.S)
    assert select
    options = re.findall(r'<option value="(\w+)"', select.group(0))
    assert options == list(METADATA_TYPES)


def test_the_fields_per_type_are_exactly_the_servers_fields():
    from ytp.metadata import AudiobookMetadata, MovieMetadata, MusicMetadata, SeriesMetadata

    models = {
        "movies": MovieMetadata,
        "series": SeriesMetadata,
        "audiobooks": AudiobookMetadata,
        "music": MusicMetadata,
    }
    for media_type, model in models.items():
        block = re.search(
            rf'<div class="type-fields" data-type="{media_type}"[^>]*>(.*?)\n\s*</div>\n(?=\n|\s*<div class="type-fields"|\s*</section>)',
            HTML,
            re.S,
        )
        assert block, media_type
        fields = set(re.findall(r'data-field="(\w+)"', block.group(1)))
        assert fields == set(model.model_fields) - {"type"}, media_type


# --- i18n ----------------------


def test_german_and_english_have_exactly_the_same_keys():
    t = translations(HTML)
    assert set(t["de"]) == set(t["en"])
    assert len(t["de"]) > 70


def test_no_translation_is_empty_and_german_differs_from_english():
    t = translations(HTML)
    for lang in ("de", "en"):
        assert all(value.strip() for value in t[lang].values()), lang
    same = [k for k in t["de"] if t["de"][k] == t["en"][k]]
    assert set(same) <= {
        "popup.tab_videos",  # the same word in both languages (#150)
        "subs.group_playlists",  # #156
        "subs.spotify",  # a name (#162)
        "popup.tab_streams",
        "sb.label",  # a name (#152): SponsorBlock, Sponsor, Intro
        "sb.meta",
        "sb.cat.sponsor",
        "sb.cat.intro",
        "link.label",
        "mode.youtube",
        "field.title",
        "type.music",
        "field.album",
        "mode.magnet",
        "yt.title",
        "mode.podcast",
        "type.podcast",
        "subs.target_podcast",
        "yt.podcast",
        "yt.album",
        "nav.dashboard",  # the same word in both languages
        "vpn.details",
        "login.user",  # "Name"
        "accounts.name",
        "search.sub_name",  # "Name" (#136)
        "role.admin",  # "Administrator"
        "dash.vpn",
        "dash.vpn_tab",
        "dash.storage_downloads",  # "Downloads" in both languages (#82)
        "dash.internet",
        "dash.watchdog",
        "dash.internet_ok",
        "dash.watchdog_blind",
        # The check mode is called "smart" in both languages (#80).
        "sched.mode_short.smart",
        "sched.mode_smart_short",
        "sched.smart_on",
        # Short labels of the segmented choices (#160) that read the same in both languages.
        "yt.target_video_short",
        "pl.target_video_short",
        # Resolution labels are the same in both languages (#47).
        "yt.resolution_2160",
        "yt.resolution_1440",
        "yt.resolution_1080",
        "yt.resolution_720",
        "yt.resolution_480",
        "yt.resolution_360",
    }, same


def test_every_key_used_in_the_page_and_the_script_exists():
    t = translations(HTML)["en"]
    used = set(re.findall(r'data-i18n(?:-placeholder|-label)?="([\w.-]+)"', HTML))
    used |= {k for k in re.findall(r'\bt\("([\w.]+)"', APP_JS) if not k.endswith(".")}
    used |= {k for k in re.findall(r'\bt\("([\w.]+)"', SEARCH_JS) if not k.endswith(".")}
    used |= {k for k in re.findall(r'\bt\("([\w.]+)"', SEARCH_DIALOG_JS) if not k.endswith(".")}
    used |= {k for k in re.findall(r'\bt\("([\w.]+)"', MEDIATHEK_JS) if not k.endswith(".")}
    # The metadata editor's labels come from Logic.searchFields (the same keys the form uses).
    used |= {
        "field.title", "field.year", "field.show", "field.season", "field.episode",
        "field.author", "field.book", "field.artist", "field.album", "yt.channel", "yt.title",
        "type.movies", "type.series", "type.audiobooks", "type.music", "yt.target_video",
    }  # fmt: skip
    used |= {
        f"vpn.{s}"
        for s in ("ok", "down", "blind", "starting", "unknown", "mismatch", "stale", "reconnecting")
    }
    used |= {
        f"vpn.d.{s}"
        for s in ("down", "mismatch", "blind", "starting", "unknown", "reconnecting", "tunnel")
    }
    used |= {f"status.{s}" for s in ("queued", "downloading", "organizing", "done", "failed")}
    used |= {f"time.{u}" for u in ("now", "minutes", "hours", "days")}
    used |= {"subs.polling", "subs.poll", "subs.confirm", "subs.remove"}
    missing = {k for k in used if k not in t}
    assert not missing, sorted(missing)


def test_every_server_error_and_probe_kind_has_a_text():
    from ytp.api import PROBE_STATUS

    t = translations(HTML)
    for lang in ("de", "en"):
        for kind in PROBE_STATUS:
            assert f"kind.{kind}" in t[lang], (lang, kind)
        from ytp.podcasts_api import KIND, STATUS

        for kind in STATUS:
            assert f"kind.{KIND.get(kind, f'feed_{kind}')}" in t[lang], (lang, kind)
        for error_type in (
            "missing", "feed_invalid", "name_empty", "name_too_long", "name_path_separator", "name_control_character",
            "name_dots_only", "year_out_of_range", "int_parsing", "greater_than_equal",
            "less_than_equal", "magnet_invalid", "video_url_invalid", "channel_invalid",
            "extra_forbidden", "season_invalid", "episode_multi_season",
        ):  # fmt: skip
            assert f"err.{error_type}" in t[lang], (lang, error_type)


def test_the_page_names_umlauts_correctly():
    t = translations(HTML)["de"]
    assert t["type.audiobooks"] == "Hörbuch"
    assert "Künstler" in t["field.artist"]


# --- the browser helpers, with node ----------------------


def run_node(expression: str):
    require_node()
    script = f"const L = require({json.dumps(str(STATIC_DIR / 'logic.js'))}); console.log(JSON.stringify({expression}));"
    result = subprocess.run(
        [NODE, "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
@pytest.mark.parametrize(
    ("text", "mode"),
    [
        ("https://youtu.be/dQw4w9WgXcQ", "youtube"),
        ("  https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        ("http://music.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
        ("MAGNET:?xt=urn:btih:abc", "magnet"),
        ("magnet:?xt=urn:btih:abc", "magnet"),
        ("https://vimeo.com/1", "podcast"),
        ("https://feeds.example.org/show.xml", "podcast"),
        ("http://podcast.example/feed", "podcast"),
        ("https://youtube.com.evil.example/x", "podcast"),
        ("ftp://example.org/feed", None),
        ("https://", None),
        ("hello", None),
        ("", None),
    ],
)
def test_the_link_type_is_detected(text, mode):
    assert run_node(f"L.detectMode({json.dumps(text)})") == mode


@needs_node
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://youtu.be/dQw4w9WgXcQ", True),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3", True),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", True),
        ("https://www.youtube.com/watch?v=short", False),
        ("https://www.youtube.com/@channel", False),
        ("magnet:?xt=urn:btih:" + "a" * 40, False),
    ],
)
def test_only_a_video_address_triggers_the_lookup(text, expected):
    assert run_node(f"L.looksLikeVideoUrl({json.dumps(text)})") is expected


@needs_node
def test_payloads_match_what_the_server_expects(client):
    cases = [
        ("movies", {"title": " Big Buck Bunny ", "year": "2008"}),
        ("movies", {"title": "Trilogy", "year": "2001", "paket": True}),
        ("series", {"title": "Tatort", "season": "3", "episode": "7", "pack": False}),
        ("series", {"title": "Tatort", "season": "3", "episode": "7", "pack": True}),
        ("series", {"title": "Tatort", "season": "3", "episode": "", "pack": False}),
        ("audiobooks", {"author": "Michael Ende", "title": "Momo"}),
        ("music", {"artist": "Kraftwerk", "album": "Autobahn"}),
    ]
    for media_type, values in cases:
        payload = run_node(
            f"L.magnetPayload({json.dumps(MAGNET)}, {json.dumps(media_type)}, {json.dumps(values)})"
        )
        response = client.post("/api/magnet", json=payload)
        assert response.status_code in {201, 503}, (media_type, response.status_code, response.text)
        assert response.status_code != 422
    normal = run_node(f"L.magnetPayload({json.dumps(MAGNET)}, 'movies', {json.dumps(cases[0][1])})")
    assert "paket" not in normal["metadata"], "a normal movie sends no paket key (#84)"
    package = run_node(
        f"L.magnetPayload({json.dumps(MAGNET)}, 'movies', {json.dumps(cases[1][1])})"
    )
    assert package["metadata"]["paket"] is True
    pack = run_node(f"L.magnetPayload({json.dumps(MAGNET)}, 'series', {json.dumps(cases[3][1])})")
    assert "episode" not in pack["metadata"], "a season pack has no episode"


@needs_node
@pytest.mark.parametrize(
    ("body", "field", "error_type"),
    [
        ({"magnet": "http://x/y", "metadata": {"type": "music", "artist": "a", "album": "b"}}, "link", "magnet_invalid"),
        ({"magnet": MAGNET, "metadata": {"type": "movies", "title": "", "year": 1066}}, "year", "year_out_of_range"),
        ({"magnet": MAGNET, "metadata": {"type": "movies", "title": "", "year": 2000}}, "title", "name_empty"),
        ({"magnet": MAGNET, "metadata": {"type": "series", "title": "t", "season": 0}}, "season", "greater_than_equal"),
        ({"magnet": MAGNET, "metadata": {"type": "audiobooks", "author": "a/b", "title": "t"}}, "author", "name_path_separator"),
        ({"magnet": MAGNET, "metadata": {"type": "music", "artist": "a", "album": "../x"}}, "album", "name_path_separator"),
    ],
)  # fmt: skip
def test_server_422s_are_mapped_to_the_right_form_field(client, body, field, error_type):
    detail = client.post("/api/magnet", json=body).json()["detail"]
    mapped = run_node(f"L.serverErrors({json.dumps(detail)})")
    assert field in mapped
    assert mapped[field]["type"] == error_type


@needs_node
def test_youtube_422s_are_mapped_too(client):
    detail = client.post(
        "/api/youtube/download", json={"url": "https://vimeo.com/1", "channel": "", "title": "a/b"}
    ).json()["detail"]
    mapped = run_node(f"L.serverErrors({json.dumps(detail)})")
    assert set(mapped) == {"link", "channel", "title"}
    assert mapped["link"]["type"] == "video_url_invalid"


@needs_node
def test_the_client_season_parser_matches_the_server():
    assert run_node("L.parseSeasons('1-3,5')") == [1, 2, 3, 5]
    assert run_node("L.parseSeasons(' 3, 1 ')") == [1, 3]
    assert run_node("L.parseSeasons(' 1 - 3 ')") == [1, 2, 3]
    assert run_node("L.parseSeasons('0')") == [0]
    assert run_node("L.parseSeasons('1000')") == [1000]
    assert run_node("L.parseSeasons('2024')") == [2024]
    assert run_node("L.parseSeasons('2020-2024')") == [2020, 2021, 2022, 2023, 2024]
    assert run_node("L.parseSeasons('1-50').length") == 50
    for bad in ("", "x", "1-", "3-1", "0-50", "1-51", "10000", "1-9999", "1,", "1 2", "1.5"):
        assert run_node(f"L.parseSeasons({json.dumps(bad)})") is None, bad


@needs_node
def test_the_first_look_in_the_browser_catches_empty_fields_and_a_bad_year():
    year = 2026
    assert run_node(f"L.clientErrors('magnet', 'movies', '', {{title: '', year: ''}}, {year})") == {
        "link": "err.required", "title": "err.required", "year": "err.required",
    }  # fmt: skip
    assert run_node(
        f"L.clientErrors('magnet', 'movies', 'm', {{title: 't', year: '1066'}}, {year})"
    ) == {"year": "err.year_out_of_range"}
    assert (
        run_node(f"L.clientErrors('magnet', 'movies', 'm', {{title: 't', year: '2027'}}, {year})")
        == {}
    )
    assert run_node(
        f"L.clientErrors('magnet', 'series', 'm', {{title: 't', season: 'x'}}, {year})"
    ) == {"season": "err.season_invalid"}
    for season in ("2", "1-3", "1,2,5", "1-3,5", "0", " 1 - 3 ", "1000", "2024", "2020-2024"):
        assert (
            run_node(
                f"L.clientErrors('magnet', 'series', 'm', "
                f"{{title: 't', season: {json.dumps(season)}}}, {year})"
            )
            == {}
        ), season
    assert run_node(
        f"L.clientErrors('magnet', 'series', 'm', {{title: 't', season: '1-51'}}, {year})"
    ) == {"season": "err.season_invalid"}
    assert run_node(
        f"L.clientErrors('magnet', 'series', 'm', "
        f"{{title: 't', season: '1-3', episode: '5'}}, {year})"
    ) == {"episode": "err.episode_multi_season"}
    assert (
        run_node(
            f"L.clientErrors('magnet', 'series', 'm', "
            f"{{title: 't', season: '1-3', episode: '5', pack: true}}, {year})"
        )
        == {}
    )
    assert (
        run_node(
            f"L.clientErrors('magnet', 'series', 'm', "
            f"{{title: 't', season: '3', episode: '5'}}, {year})"
        )
        == {}
    )
    assert run_node(
        f"L.clientErrors('youtube', 'movies', 'u', {{channel: '', title: 'x'}}, {year})"
    ) == {"channel": "err.required"}


@needs_node
def test_the_text_template_fills_in_values():
    assert run_node("L.format('Job #{id} ({status})', {id: 7, status: 'done'})") == "Job #7 (done)"
    assert run_node("L.format('no {missing} here', {})") == "no {missing} here"


# --- smart check times (#80) ----------------------


@needs_node
@pytest.mark.parametrize(
    ("minute", "lang", "expected"),
    [
        (0, "en", "12 am"),
        (9 * 60, "en", "9 am"),
        (12 * 60, "en", "12 pm"),
        (17 * 60, "en", "5 pm"),
        (17 * 60 + 30, "en", "5:30 pm"),
        (0, "de", "0 Uhr"),
        (9 * 60, "de", "9 Uhr"),
        (17 * 60 + 30, "de", "17:30 Uhr"),
    ],
)
def test_a_time_of_day_in_the_page_language(minute, lang, expected):
    assert run_node(f"L.clockText({minute}, {json.dumps(lang)})") == expected


@needs_node
@pytest.mark.parametrize(
    ("slots", "lang", "expected"),
    [
        ([{"weekday": 1, "minute": 1020}], "en", "Tue 5 pm"),
        (
            [{"weekday": 1, "minute": 1020}, {"weekday": 4, "minute": 1020}],
            "en",
            "Tue and Fri 5 pm",
        ),
        (
            [{"weekday": 1, "minute": 1020}, {"weekday": 4, "minute": 1020}],
            "de",
            "Di und Fr 17 Uhr",
        ),
        # every weekday: "daily", not seven names
        ([{"weekday": day, "minute": 540} for day in range(7)], "en", "daily 9 am"),
        ([{"weekday": day, "minute": 540} for day in range(7)], "de", "täglich 9 Uhr"),
        # a run of weekdays, then one more day with another time
        (
            [{"weekday": day, "minute": 540} for day in range(5)] + [{"weekday": 5, "minute": 660}],
            "en",
            "Mon–Fri 9 am, Sat 11 am",  # noqa: RUF001 - the UI uses an en dash for day ranges
        ),
        # times within 20 min on different days share one time
        (
            [{"weekday": 1, "minute": 1020}, {"weekday": 2, "minute": 1030}],
            "en",
            "Tue and Wed 5 pm",
        ),
        # at most three groups, then an ellipsis
        (
            [
                {"weekday": 0, "minute": 540},
                {"weekday": 2, "minute": 600},
                {"weekday": 4, "minute": 660},
                {"weekday": 6, "minute": 720},
            ],
            "en",
            "Mon 9 am, Wed 10 am, Fri 11 am, …",
        ),
        ([], "en", ""),
        ([{"weekday": 9, "minute": 0}, {"weekday": 1, "minute": -1}], "en", ""),
        ("not a list", "en", ""),
    ],
)
def test_the_learned_slots_as_a_phrase(slots, lang, expected):
    assert run_node(f"L.slotsText({json.dumps(slots)}, {json.dumps(lang)})") == expected


@needs_node
@pytest.mark.parametrize(
    ("iso", "zone", "lang", "expected"),
    [
        # 15:50 UTC is 16:50 in Berlin (CET in November), a Tuesday
        ("2026-11-10T15:50:00Z", "Europe/Berlin", "en", "Tue 4:50 pm"),
        ("2026-11-10T15:50:00Z", "Europe/Berlin", "de", "Di 16:50 Uhr"),
        ("2026-11-10T15:50:00Z", "UTC", "en", "Tue 3:50 pm"),
        ("2026-11-13T00:30:00Z", "Europe/Berlin", "en", "Fri 1:30 am"),
        ("not a time", "Europe/Berlin", "en", ""),
        ("2026-11-10T15:50:00Z", "Not/AZone", "en", ""),
    ],
)
def test_an_iso_time_in_the_servers_zone(iso, zone, lang, expected):
    assert (
        run_node(f"L.whenText({json.dumps(iso)}, {json.dumps(zone)}, {json.dumps(lang)})")
        == expected
    )


# --- the job list (#26) ----------------------


@needs_node
@pytest.mark.parametrize(
    ("iso", "expected"),
    [
        ("2026-11-01T10:00:00.000Z", {"unit": "now", "n": 0}),
        ("2026-11-01T09:59:30.000Z", {"unit": "now", "n": 0}),
        ("2026-11-01T09:58:00.000Z", {"unit": "minutes", "n": 2}),
        ("2026-11-01T07:00:00.000Z", {"unit": "hours", "n": 3}),
        ("2026-10-29T10:00:00.000Z", {"unit": "days", "n": 3}),
        ("2026-11-01T10:05:00.000Z", {"unit": "now", "n": 0}),  # a clock a little ahead
        ("not a time", None),
    ],
)
def test_the_age_of_a_timestamp(iso, expected):
    now = "Date.parse('2026-11-01T10:00:00.000Z')"
    assert run_node(f"L.age({json.dumps(iso)}, {now})") == expected


@needs_node
def test_job_kinds_map_to_known_translations():
    t = translations(HTML)["en"]
    for kind in ("movies", "series", "audiobooks", "music", "youtube", "podcast"):
        assert run_node(f"L.kindKey({json.dumps(kind)})") in t
    assert run_node("L.kindKey('nonsense')") is None


def test_the_input_page_has_one_line_about_the_downloads_and_no_job_list():
    """The jobs are on the dashboard (#38); the input page only says how much runs, waits and
    failed, with a small progress bar, and the whole line links to the dashboard."""
    line = re.search(r'<a id="jobs-mini"[^>]*>(.*?)</a>', HTML, re.S)
    assert line
    assert 'href="/dashboard"' in line.group(0)
    assert 'data-view="input"' in line.group(0)
    for element_id in ("jobs-mini-text", "jobs-mini-bar"):
        assert f'id="{element_id}"' in line.group(1)
    for gone in ("jobs-list", "jobs-banner", "jobs-filter", "jobs-empty"):
        assert f'id="{gone}"' not in HTML, gone
    assert "innerHTML" not in APP_JS
    assert "/api/jobs" in APP_JS
    assert "visibilityState" in APP_JS, "polling pauses while the tab is hidden"


@needs_node
@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"jobs": [{"status": "downloading", "progress": 40}, {"status": "downloading", "progress": 61},
                   {"status": "queued"}, {"status": "organizing"}],
          "counts": {"queued": 3, "downloading": 2, "organizing": 1, "failed": 1}},
         {"running": 3, "waiting": 3, "failed": 1, "progress": 51}),
        ({"jobs": [], "counts": {}}, {"running": 0, "waiting": 0, "failed": 0, "progress": None}),
        (None, {"running": 0, "waiting": 0, "failed": 0, "progress": None}),
    ],
)  # fmt: skip
def test_the_downloads_line_counts_and_averages_the_progress(data, expected):
    assert run_node(f"L.jobsSummary({json.dumps(data)})") == expected


# --- the VPN bar (#28) ----------------------


@needs_node
@pytest.mark.parametrize(
    ("data", "view", "alert"),
    [
        ({"state": "ok"}, "ok", False),
        ({"state": "ok", "egress": "ok", "egress_country": "Switzerland"}, "ok", False),
        ({"state": "down", "paused": True}, "down", True),
        ({"state": "ok", "egress": "mismatch"}, "mismatch", True),
        ({"state": "unknown", "egress": "mismatch"}, "mismatch", True),
        ({"state": "blind"}, "blind", True),
        ({"state": "starting"}, "starting", False),
        ({"state": "unknown"}, "unknown", False),
        ({"state": "something new"}, "unknown", False),
        ({}, "unknown", False),
        (None, "unknown", False),
        ("ok", "unknown", False),
    ],
)
def test_the_vpn_view_is_never_ok_unless_the_watchdog_says_so(data, view, alert):
    result = run_node(f"L.vpnView({json.dumps(data)})")
    assert result["view"] == view
    assert result["alert"] is alert


@needs_node
def test_the_vpn_view_passes_on_only_safe_details():
    result = run_node(
        "L.vpnView({state: 'ok', egress: 'ok', egress_country: 'Switzerland', paused: true,"
        " since: '2026-11-01T10:00:00Z', ip: '1.2.3.4'})"
    )
    assert result == {
        "view": "ok", "cause": "", "alert": False, "paused": True,
        "since": "2026-11-01T10:00:00Z", "country": "Switzerland",
    }  # fmt: skip
    assert (
        run_node("L.vpnView({state: 'down', egress: 'ok', egress_country: 'X'})")["country"] is None
    )


@needs_node
@pytest.mark.parametrize(
    ("data", "view", "cause", "alert", "since"),
    [
        # gluetun says running but the tunnel is not connected yet: amber, no alarm (#81)
        ({"state": "ok", "tunnel": "reconnecting", "tunnel_since": "2026-11-10T13:33:00Z",
          "since": "2026-11-10T09:00:00Z"}, "reconnecting", "", False, "2026-11-10T13:33:00Z"),
        # an outage because of the tunnel: red, says why, and counts from when the tunnel broke
        ({"state": "down", "cause": "tunnel", "tunnel": "down", "tunnel_since": "2026-11-10T13:33:00Z",
          "since": "2026-11-10T13:37:00Z"}, "down", "tunnel", True, "2026-11-10T13:33:00Z"),
        ({"state": "down", "cause": "stopped", "since": "2026-11-10T13:37:00Z"},
         "down", "stopped", True, "2026-11-10T13:37:00Z"),
        ({"state": "ok", "tunnel": "connected"}, "ok", "", False, None),
        # never "reconnecting" unless the watchdog is ok, and the leak verdict still wins
        ({"state": "down", "tunnel": "reconnecting"}, "down", "", True, None),
        ({"state": "ok", "egress": "mismatch", "tunnel": "reconnecting"}, "mismatch", "", True, None),
        ({"state": "unknown", "tunnel": "reconnecting"}, "unknown", "", False, None),
    ],
)  # fmt: skip
def test_a_tunnel_that_is_not_connected_is_shown_as_such_not_as_running(
    data, view, cause, alert, since
):
    result = run_node(f"L.vpnView({json.dumps(data)})")
    assert (result["view"], result["cause"], result["alert"], result["since"]) == (
        view, cause, alert, since,
    )  # fmt: skip


@needs_node
@pytest.mark.parametrize(
    "status",
    [
        {"state": "ok"},
        {"state": "ok", "egress": "ok", "tunnel": "connected"},
        {"state": "ok", "egress": "mismatch"},
        {"state": "unknown", "egress": "mismatch"},
        {"state": "weird", "egress": "mismatch"},
        {"state": "down", "egress": "mismatch"},
        {"state": "down", "cause": "tunnel", "tunnel": "reconnecting"},
        {"state": "blind"},
        {"state": "starting"},
        {"state": "weird"},
        {"state": "ok", "tunnel": "reconnecting"},
        {},
    ],
)
def test_the_vpn_bar_rule_matches_the_server(status):
    """#75: monitor.vpn_view and Logic.vpnView answer the same, so the two copies cannot drift."""
    from ytp.monitor import vpn_view

    assert run_node(f"L.vpnView({json.dumps(status)}).view") == vpn_view(status)


@needs_node
@pytest.mark.parametrize(
    ("view", "cause", "key"),
    [
        ("down", "tunnel", "vpn.d.tunnel"), ("down", "stopped", "vpn.d.down"),
        ("down", "", "vpn.d.down"), ("reconnecting", "", "vpn.d.reconnecting"),
        ("blind", "", "vpn.d.blind"), ("ok", "", None),
    ],
)  # fmt: skip
def test_the_explanation_under_the_vpn_state_names_the_tunnel(view, cause, key):
    info = {"view": view, "cause": cause}
    assert run_node(f"L.vpnDetailKey({json.dumps(info)})") == key


def test_the_tunnel_texts_exist_in_both_languages_and_say_tunnel():
    t = translations(HTML)
    for lang in ("de", "en"):
        for key in ("vpn.reconnecting", "vpn.d.reconnecting", "vpn.d.tunnel"):
            assert key in t[lang], (lang, key)
    assert "tunnel" in t["en"]["vpn.d.tunnel"].lower()
    assert "Tunnel" in t["de"]["vpn.d.tunnel"]


def test_the_vpn_indicator_and_problem_banner_are_part_of_the_page():
    assert HTML.index('id="vpn"') < HTML.index('class="wrap"')
    assert 'id="vpn-detail"' in HTML
    assert "position: sticky" in CSS
    assert ".vpn-indicator:not(.vpn-ok) .vpn-dot" in CSS
    assert ".vpn-banner .vpn-link" in CSS
    assert "favicon-alert.svg" in APP_JS
    assert "visibilityState" in APP_JS


def test_the_subscribe_checkbox_is_enabled_and_explains_what_it_does():
    assert re.search(r'<input id="subscribe" type="checkbox">', HTML)
    assert "yt.subscribe_soon" not in HTML
    assert "/api/subscriptions" in APP_JS


def test_the_logo_and_the_navigation_are_a_sidebar_and_the_page_descriptions_are_gone():
    """Issue #56: logo top left, the navigation under it, the language at the bottom, and no
    descriptions above the pages."""
    assert 'id="title"' not in HTML
    assert 'class="subtitle"' not in HTML
    assert 'data-i18n="subs.how_to_add"' not in HTML
    assert HTML.index('class="logo"') < HTML.index('id="topnav"')
    assert HTML.index('id="topnav"') < HTML.index('id="lang"')
    assert HTML.index('id="lang"') < HTML.index('class="page"')
    assert re.search(r'<main class="card" aria-label="youtube-premium">', HTML)


def test_every_navigation_item_has_a_decorative_icon():
    nav = re.search(r'<nav id="topnav".*?</nav>', HTML, re.S).group(0)
    assert nav.count('class="nav-icon"') == 6
    for icon in re.findall(r'<svg class="nav-icon"[^>]*>', nav):
        assert 'aria-hidden="true"' in icon


def test_the_account_is_a_circle_with_the_first_letter_of_the_name():
    rule = re.search(r"\.account-chip \{[^}]*\}", CSS).group(0)
    assert "border-radius: 50%" in rule
    assert "width: 40px" in rule
    assert "account.username.charAt(0).toUpperCase()" in AUTH_JS


def test_the_colours_and_the_rounding_follow_the_new_palette():
    """Issue #56: a lighter background, buttons a little lighter than it, former yellow buttons
    almost white, delete buttons pastel red, and inputs rounded like buttons. The page's value was
    darkened later by #134; this keeps pinning the palette to a variable."""
    assert "--bg: #121b24" in CSS
    inputs = re.search(
        r'input\[type="text"\], input\[type="password"\], input\[type="number"\], '
        r'input\[type="time"\], select \{[^}]*\}',
        CSS,
    )
    assert inputs
    assert "border-radius: 10px" in inputs.group(0)
    primary = re.search(r"button\.primary \{[^}]*\}", CSS).group(0)
    assert "background: #ece7dc" in primary
    ghost = re.search(r"button\.ghost \{[^}]*\}", CSS).group(0)
    assert "background: var(--button)" in ghost
    danger = re.search(r"button\.danger \{[^}]*\}", CSS).group(0)
    assert "background: var(--danger-bg)" in danger


def test_the_navigation_has_its_own_lighter_grey_surface():
    """Issue #134: the menu (computer sidebar and phone panel) is lighter and greyer than the
    darker page, and the keyboard focus ring is solid gold on either surface."""
    assert "--nav-bg: #252b2f" in CSS
    phone = re.search(r"\.topnav\.open \{[^}]*\}", CSS).group(0)
    assert "background: var(--nav-bg)" in phone
    desktop = CSS[CSS.index("@media (min-width: 800px)") :]
    sidebar = re.search(r"\.sidebar \{[^}]*\}", desktop).group(0)
    assert "background: var(--nav-bg)" in sidebar
    assert "box-shadow: 0 0 0 3px var(--gold);" in CSS
    assert "box-shadow: 0 0 0 3px var(--gold-soft" not in CSS
    assert "inset 0 0 0 3px var(--gold-soft" not in CSS


def test_the_navigation_does_not_show_chromes_blue_tap_highlight():
    """#134 review: a phone's tap painted a blue square over the Settings chevron. The
    navigation keeps its own chosen and focus look; only the browser's highlight is off."""
    rule = re.search(
        r"\.nav-menu, \.nav-toggle, \.nav-item, \.nav-sub-item, \.nav-howto "
        r"\{[^}]*-webkit-tap-highlight-color: transparent",
        CSS,
    )
    assert rule, "the navigation controls must not paint the browser's tap highlight"


def test_the_subscriptions_are_a_view_for_managing_them_without_a_form():
    """Subscribing happens with the main form ("subscribe to the channel"); the subscriptions view
    only lists them, with "check now" and "remove"."""
    start = HTML.index('<section id="subscriptions"')
    view = HTML[start : HTML.index('<section id="dashboard"', start)]
    assert 'data-view="subscriptions"' in view
    assert "<form" not in view
    assert "<input" not in view
    for element_id in (
        "subs-list", "subs-empty", "subs-result", "subs-load-error",
        "subs-youtube-group", "subs-youtube-list", "subs-podcast-group", "subs-podcast-list",
    ):  # fmt: skip
        assert f'id="{element_id}"' in view
    for gone in (
        "subs-form",
        "subs-channel",
        "subs-backfill",
        "subs-add",
        "subs-target",
        "subs-audio",
    ):
        assert f'id="{gone}"' not in HTML, gone
    for route in ("/api/subscriptions", "/poll"):
        assert route in APP_JS
    assert "innerHTML" not in APP_JS
    assert 'method: "DELETE"' in APP_JS or '"DELETE"' in APP_JS
    assert "window.confirm" not in APP_JS, "the two-step button is used instead of a dialog"


# --- the How to guide (#33) ----------------------


def test_the_guide_is_a_dialog_with_a_close_button_and_a_visible_opener():
    assert re.search(r'<dialog id="howto"[^>]*aria-labelledby="howto-title"', HTML)
    assert 'id="howto-title"' in HTML
    assert re.search(r'<button type="button" id="howto-open"[^>]*aria-haspopup="dialog"', HTML)
    assert 'id="howto-close"' in HTML
    nav = re.search(r'<nav id="topnav".*?</nav>', HTML, re.S)
    assert nav
    assert 'id="howto-open"' in nav.group(0), "the guide is an item of the main navigation"
    modal = (STATIC_DIR / "modal.js").read_text(encoding="utf-8")
    assert "showModal" in modal, "the native dialog gives Esc and a focus trap"
    assert "Modal.open" in APP_JS, "the guide goes through the one helper"
    assert "Modal.close" in APP_JS


def test_every_illustration_has_a_text_alternative_in_both_languages():
    illustrations = re.findall(r"<svg class=\"ill\"[^>]*>", HTML)
    assert len(illustrations) == 6, "five steps and the YouTube part"
    translations_ = translations(HTML)
    for tag in illustrations:
        assert 'role="img"' in tag
        key = re.search(r'data-i18n-label="([\w.]+)"', tag).group(1)
        for lang in ("de", "en"):
            assert len(translations_[lang][key]) > 20, (lang, key)


def test_the_guide_covers_the_five_steps_and_youtube_and_magnet_links():
    t = translations(HTML)["en"]
    for key in ("howto.s1.title", "howto.s2.title", "howto.s3.title", "howto.s4.title",
                "howto.s5.title", "howto.yt.title", "howto.find.title", "howto.find.legal"):  # fmt: skip
        assert key in t
    assert "magnet:?xt=urn:btih:" in HTML, "an example of what a magnet link looks like"
    assert "allowed to download" in t["howto.find.legal"]


def test_the_guide_loads_nothing_from_another_site():
    start = HTML.index('<dialog id="howto"')
    dialog = HTML[start : HTML.index("</dialog>", start)]
    assert not re.search(r"(?:src|href|xlink:href)\s*=", dialog), (
        "no links, images or scripts inside"
    )
    assert "http://" not in dialog.replace("http://www.w3.org/2000/svg", "")
    assert "https://" not in dialog


def test_the_guide_has_no_list_of_sources():
    """The owner decided: the guide explains what a magnet link looks like and where the button
    usually is, and that only things one may download belong here. No list of places to get
    torrents, no data file for one."""
    assert not (STATIC_DIR / "howto-sources.json").exists()
    assert 'id="howto-sources"' not in HTML
    for text in (HTML, APP_JS, CSS):
        assert "howto-sources" not in text
        assert "howto.source" not in text
    t = translations(HTML)
    for lang in ("de", "en"):
        assert not [k for k in t[lang] if k.startswith("howto.source") or k == "howto.find.sources"]


def test_the_sources_file_is_not_served(client):
    assert client.get("/static/howto-sources.json").status_code == 404


def test_the_guide_button_is_called_anleitung_and_how_to():
    t = translations(HTML)
    assert t["de"]["howto.button"] == "Anleitung"
    assert t["en"]["howto.button"] == "How to"
    assert t["de"]["howto.title"] == "Anleitung"
    assert t["en"]["howto.title"] == "How to"


def test_the_guide_explains_the_magnet_link_and_the_legal_notice():
    t = translations(HTML)
    assert "magnet:?xt=urn:btih:" in t["en"]["howto.find.looks"]
    assert "magnet symbol" in t["en"]["howto.find.where"]
    assert "allowed to download" in t["en"]["howto.find.legal"]
    assert "herunterladen darfst" in t["de"]["howto.find.legal"]


# --- podcasts (#34) -------------------------------------------------------------------------


def test_the_page_has_the_podcast_panel_and_the_script_builds_it_without_innerhtml():
    for element_id in ("dl-feed", "pc-status", "f-podcast", "pc-episode",
                       "pc-subscribe", "pc-backfill"):  # fmt: skip
        assert f'id="{element_id}"' in HTML
    assert '"/api/podcasts/probe"' in APP_JS
    logic = (STATIC_DIR / "logic.js").read_text(encoding="utf-8")
    for route in ("/api/podcasts/episode", "/api/podcasts"):  # built by Logic.dialogRequests
        assert f'"{route}"' in logic
    assert "innerHTML" not in APP_JS
    assert "textContent" in APP_JS


def test_episode_titles_from_a_feed_are_only_ever_set_as_text():
    """A feed controls the titles: they must reach the page through textContent, never as HTML."""
    block = APP_JS[APP_JS.index("function fillEpisodes") : APP_JS.index("function runFeedProbe")]
    assert "option.textContent" in block
    assert "innerHTML" not in block
    assert "outerHTML" not in APP_JS
    assert "insertAdjacentHTML" not in APP_JS


def test_the_subscription_view_lists_channels_and_podcasts():
    assert '"/api/podcasts"' in APP_JS
    assert 'sub.kind === "podcast"' in APP_JS


@needs_node
def test_feed_addresses_trigger_the_feed_lookup_not_the_video_lookup():
    assert run_node("L.looksLikeFeedUrl('https://feeds.example/show.xml')") is True
    assert run_node("L.looksLikeFeedUrl('https://youtu.be/dQw4w9WgXcQ')") is False
    assert run_node("L.looksLikeFeedUrl('magnet:?xt=urn:btih:abc')") is False
    assert run_node("L.looksLikeVideoUrl('https://feeds.example/show.xml')") is False


@needs_node
@pytest.mark.parametrize(("values", "backlog"), [
    ({"name": " My Cast ", "episode": "", "subscribe": False, "backfill": "0", "all": True},
     {"feed": "https://p.example/f", "name": "My Cast"}),
    ({"name": "", "episode": "", "subscribe": False, "backfill": "0", "all": True},
     {"feed": "https://p.example/f"}),
    ({"name": "X", "episode": "", "subscribe": False, "backfill": "0", "all": False}, None),
])  # fmt: skip
def test_all_episodes_makes_its_own_request_with_exactly_the_fields_the_server_takes(
    client, values, backlog
):
    got = run_node(f"L.podcastPayloads(' https://p.example/f ', {json.dumps(values)})")
    assert got == {"episode": None, "subscribe": None, "backlog": backlog}
    if backlog is not None:
        response = client.post("/api/podcasts/backlog", json=backlog)
        assert response.status_code != 422, response.text  # no extra or missing field


@needs_node
@pytest.mark.parametrize(
    ("values", "episode", "subscribe"),
    [
        ({"name": " My Cast ", "episode": "k" * 40, "subscribe": False, "backfill": "0"},
         {"feed": "https://p.example/f", "key": "k" * 40, "name": "My Cast"}, None),
        ({"name": "", "episode": "", "subscribe": True, "backfill": "3"},
         None, {"feed": "https://p.example/f", "backfill": 3}),
        ({"name": "X", "episode": "k" * 40, "subscribe": True, "backfill": ""},
         {"feed": "https://p.example/f", "key": "k" * 40, "name": "X"},
         {"feed": "https://p.example/f", "backfill": 0, "name": "X"}),
        ({"name": "X", "episode": "", "subscribe": False, "backfill": "0"}, None, None),
    ],
)  # fmt: skip
def test_podcast_payloads_match_what_the_server_expects(client, values, episode, subscribe):
    got = run_node(f"L.podcastPayloads(' https://p.example/f ', {json.dumps(values)})")
    assert got == {"episode": episode, "subscribe": subscribe, "backlog": None}
    # and the server accepts exactly these shapes (field names, no extras): 422 only for content
    for body, path in (
        (got["episode"], "/api/podcasts/episode"),
        (got["subscribe"], "/api/podcasts"),
    ):
        if body is not None:
            response = client.post(path, json=body)
            assert response.status_code != 422 or response.json()["detail"][0]["loc"][1] != "extra"
            assert not any(
                e["type"] == "extra_forbidden"
                for e in response.json().get("detail", [])
                if isinstance(response.json().get("detail"), list)
            )


@needs_node
def test_the_first_look_for_a_podcast_wants_a_folder_and_something_to_do():
    run = "L.clientErrors('podcast', null, %s, %s, 2026)"
    ok = {"name": "X", "episode": "k", "subscribe": False, "backfill": "0"}
    assert run_node(run % (json.dumps("https://p.example/f"), json.dumps(ok))) == {}
    nothing = {"name": "X", "episode": "", "subscribe": False, "backfill": "0"}
    assert run_node(run % (json.dumps("https://p.example/f"), json.dumps(nothing))) == {
        "episode": "pc.nothing"
    }
    nameless = {"name": " ", "episode": "k", "subscribe": False, "backfill": "0"}
    assert run_node(run % (json.dumps("https://p.example/f"), json.dumps(nameless))) == {
        "name": "err.required"
    }
    assert run_node(run % (json.dumps(""), json.dumps(ok))) == {"link": "err.required"}
    for bad in ("21", "x", "-1"):
        wrong = {**ok, "subscribe": True, "backfill": bad}
        assert run_node(run % (json.dumps("https://p.example/f"), json.dumps(wrong))) == {
            "backfill": "err.int_out_of_range_20"
        }


@needs_node
def test_server_422s_for_a_feed_land_on_the_right_fields():
    detail = [
        {"loc": ["body", "feed"], "type": "feed_invalid", "msg": "no"},
        {"loc": ["body", "key"], "type": "string_pattern_mismatch", "msg": "bad"},
        {"loc": ["body", "backfill"], "type": "less_than_equal", "msg": "big"},
    ]
    got = run_node(f"L.serverErrors({json.dumps(detail)})")
    assert set(got) == {"link", "key", "backfill"}


# --- YouTube as a podcast episode (#35) ------------------------------------------------------


def test_the_page_has_the_target_choice_and_the_audio_checkbox():
    for element_id in (
        "yt-target",
        "yt-audio",
        "yt-audio-row",
        "yt-channel-label",
        "yt-title-label",
    ):
        assert f'id="{element_id}"' in HTML
    # A segmented choice of three radio buttons since #160 (a select only for long lists).
    target = re.search(r'<div class="segmented" id="yt-target".*?</div>', HTML, re.S)
    assert target
    assert re.findall(
        r'<input type="radio" name="yt-target" [^>]*value="(\w+)"', target.group(0)
    ) == [
        "video",
        "podcast",
        "music",
    ]
    assert "<select" not in target.group(0)
    assert 'id="yt-audio-row" data-dlg="audio"' in HTML, (
        "audio only is its own part of the dialog: Logic.dialogFields shows it for podcast and music"
    )


def test_the_resolution_choices_come_from_the_server_not_the_markup():
    """#75: /api/youtube/options sends the fixed choices; every list on the page is built from
    them, so a new height is a server change and no page file keeps its own copy."""
    select = re.search(r'<select id="yt-resolution".*?</select>', HTML, re.S)
    assert select
    assert "<option" not in select.group(0), "the markup has no built-in choices"
    assert 'id="yt-resolution-row"' in HTML
    for source in (APP_JS, AUTH_JS):
        assert "2160, 1440, 1080" not in source, "a hardcoded resolution list came back"
    assert '<option value="2160"' not in HTML


@needs_node
@pytest.mark.parametrize(
    ("choices", "expected"),
    [
        ([0, 2160, 1440, 1080, 720, 480, 360], [0, 2160, 1440, 1080, 720, 480, 360]),
        ([0, 720], [0, 720]),
        ([0, "2160", -1, 1.5, 720], [0, 720]),
        ([], []),
        (None, []),
        ("0, 720", []),
    ],
)
def test_the_resolution_choices_are_taken_from_the_server(choices, expected):
    assert run_node(f"L.resolutionChoices({json.dumps(choices)})") == expected


@needs_node
def test_the_youtube_payload_carries_the_resolution_cap_only_for_video():
    url = "https://youtu.be/dQw4w9WgXcQ"
    assert (
        run_node(f"L.youtubePayload('{url}', 'B', 'T', 'video', false, null, 720)")["max_height"]
        == 720
    )
    assert (
        run_node(f"L.youtubePayload('{url}', 'B', 'T', 'video', false, null, 0)")["max_height"] == 0
    )
    assert "max_height" not in run_node(
        f"L.youtubePayload('{url}', 'B', 'T', 'podcast', false, null, 720)"
    )
    assert "max_height" not in run_node(
        f"L.youtubePayload('{url}', 'B', 'T', 'podcast', true, null, 720)"
    )
    assert "max_height" not in run_node(f"L.youtubePayload('{url}', 'B', 'T')")


@needs_node
def test_the_youtube_payload_only_carries_the_target_when_it_is_a_podcast():
    plain = run_node(
        "L.youtubePayload(' https://youtu.be/dQw4w9WgXcQ ', ' Blender ', ' Big ', 'video', true)"
    )
    assert plain == {"url": "https://youtu.be/dQw4w9WgXcQ", "channel": "Blender", "title": "Big"}, (
        "audio only never goes with a video"
    )
    assert run_node("L.youtubePayload('https://youtu.be/dQw4w9WgXcQ', 'B', 'T')") == plain | {
        "channel": "B",
        "title": "T",
    }
    episode = run_node(
        "L.youtubePayload('https://youtu.be/dQw4w9WgXcQ', 'B', 'T', 'podcast', false)"
    )
    assert episode == {
        "url": "https://youtu.be/dQw4w9WgXcQ",
        "channel": "B",
        "title": "T",
        "target": "podcast",
    }
    audio = run_node("L.youtubePayload('https://youtu.be/dQw4w9WgXcQ', 'B', 'T', 'podcast', true)")
    assert audio["audio_only"] is True


@needs_node
def test_the_payloads_carry_high_priority_only_when_asked():
    magnet = run_node("L.magnetPayload('m', 'movies', {title: 't', year: '2000'}, true)")
    assert magnet["high_priority"] is True
    assert "high_priority" not in run_node(
        "L.magnetPayload('m', 'movies', {title: 't', year: '2000'})"
    )
    youtube = run_node(
        "L.youtubePayload('https://youtu.be/dQw4w9WgXcQ', 'B', 'T', 'video', false, null, 720, true)"
    )
    assert youtube["high_priority"] is True
    assert "high_priority" not in run_node(
        "L.youtubePayload('https://youtu.be/dQw4w9WgXcQ', 'B', 'T')"
    )
    episode = run_node("L.podcastPayloads('https://p.example/f', {episode: 'k'}, true)")
    assert episode["episode"]["high_priority"] is True
    normal = run_node("L.podcastPayloads('https://p.example/f', {episode: 'k'})")
    assert "high_priority" not in normal["episode"]


@needs_node
def test_the_subscribe_payload():
    assert run_node("L.subscribePayload(' @x ', null, 3)") == {"channel": "@x", "backfill": 3}
    assert run_node("L.subscribePayload('@x', ' My Cast ', null, 'podcast', true)") == {
        "channel": "@x", "name": "My Cast", "target": "podcast", "audio_only": True,
    }  # fmt: skip
    assert run_node("L.subscribePayload('@x', '', 0, 'video', true)") == {
        "channel": "@x",
        "backfill": 0,
    }


@needs_node
def test_the_subscribe_payload_carries_the_subscription_resolution_only_when_given():
    assert run_node("L.subscribePayload('@x', null, 0, 'video', false, 720)") == {
        "channel": "@x",
        "backfill": 0,
        "max_height": 720,
    }
    assert "max_height" not in run_node("L.subscribePayload('@x', null, 0, 'video', false, null)")
    assert "max_height" not in run_node("L.subscribePayload('@x', null, 0, 'podcast', false, 720)")


@needs_node
def test_what_the_page_sends_is_accepted_by_the_server(client):
    url = "https://youtu.be/dQw4w9WgXcQ"
    for call in (
        f"L.youtubePayload('{url}', 'B', 'T', 'podcast', true)",
        f"L.youtubePayload('{url}', 'B', 'T', 'podcast', false)",
        f"L.youtubePayload('{url}', 'B', 'T', 'video', false)",
        f"L.youtubePayload('{url}', 'B', 'T', 'video', false, null, null, true)",
    ):
        response = client.post("/api/youtube/download", json=run_node(call))
        assert response.status_code in {200, 201}, (call, response.text)


# --- YouTube as music (#36) ---------------------------------------------------------------------


def test_the_page_has_the_music_fields():
    for element_id in ("yt-album-row", "f-yt-album", "f-yt-album-error", "yt-subscribe-row"):
        assert f'id="{element_id}"' in HTML
    assert 'id="yt-album-row" class="row" data-dlg="album"' in HTML, (
        "the album field is its own part of the dialog: Logic.dialogFields shows it for music only"
    )
    assert 'for="f-yt-album"' in HTML


@needs_node
def test_the_music_payload_carries_the_album_only_when_given():
    url = "https://youtu.be/dQw4w9WgXcQ"
    single = run_node(f"L.youtubePayload('{url}', 'Kraftwerk', 'Autobahn', 'music', true, '  ')")
    assert single == {
        "url": url,
        "channel": "Kraftwerk",
        "title": "Autobahn",
        "target": "music",
        "audio_only": True,
    }
    album = run_node(
        f"L.youtubePayload('{url}', 'Kraftwerk', 'Autobahn', 'music', true, ' YouTube ')"
    )
    assert album["album"] == "YouTube"
    video = run_node(f"L.youtubePayload('{url}', 'K', 'A', 'video', true, 'X')")
    assert "album" not in video
    assert "target" not in video
    podcast = run_node(f"L.youtubePayload('{url}', 'K', 'A', 'podcast', false, 'X')")
    assert "album" not in podcast


@needs_node
def test_what_the_page_sends_for_music_is_accepted_by_the_server(client):
    url = "https://youtu.be/dQw4w9WgXcQ"
    for call in (
        f"L.youtubePayload('{url}', 'Kraftwerk', 'Autobahn', 'music', true, '')",
        f"L.youtubePayload('{url}', 'Kraftwerk', 'Autobahn', 'music', false, 'Album')",
    ):
        response = client.post("/api/youtube/download", json=run_node(call))
        assert response.status_code in {200, 201}, (call, response.text)


def test_subscribing_from_the_form_offers_the_older_videos_too():
    row = re.search(
        r'<div id="yt-subscribe-row" data-dlg="subscribe">(.*?)\n\s*</div>\n\s*</section>',
        HTML,
        re.S,
    )
    assert row
    assert 'id="yt-backfill-row" class="row sub-option" data-dlg="backfill"' in row.group(1)
    assert re.search(r'<input id="yt-backfill"[^>]*value="0"', row.group(1))
    assert 'for="yt-backfill"' in row.group(1)


@needs_node
@pytest.mark.parametrize(
    ("backfill", "subscribe", "expected"),
    [("0", True, {}), ("15", True, {}), ("", True, {}),
     ("16", True, {"backfill": "err.int_out_of_range"}), ("x", True, {"backfill": "err.int_out_of_range"}),
     ("16", False, {})],
)  # fmt: skip
def test_the_older_videos_are_checked_only_when_subscribing(backfill, subscribe, expected):
    values = {"channel": "c", "title": "t", "subscribe": subscribe, "backfill": backfill}
    assert run_node(f"L.clientErrors('youtube', null, 'u', {json.dumps(values)}, 2026)") == expected


def test_a_422_on_the_album_lands_on_the_album_field():
    assert 'album: $("f-yt-album")' in APP_JS
    assert 'dlKind === "video"' in APP_JS


# --- the alert strip and the dashboard (#38) ----------------------

DASH_JS = (STATIC_DIR / "dashboard.js").read_text(encoding="utf-8")
ALERT_KINDS = (
    "vpn_down", "vpn_tunnel", "vpn_blind", "egress_mismatch", "watchdog_silent", "vpn_recovered",
    "job_failed", "feed_error", "disk_low",
    "update_done", "update_blocked", "update_rolled_back", "update_rolled_back_db",
    "update_halted", "update_checks", "backlog_paused", "youtube_unavailable",
)  # fmt: skip


def test_the_dashboard_script_is_served_and_follows_the_same_rules(client):
    assert client.get("/static/dashboard.js").status_code == 200
    assert 'src="/static/dashboard.js"' in HTML
    assert HTML.index("dashboard.js") < HTML.index("/static/app.js")
    assert "innerHTML" not in DASH_JS, "server text is always set with textContent"
    assert "eval(" not in DASH_JS
    assert not re.search(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//""", DASH_JS)
    assert not re.search(r"fetch\(\s*[\"']https?:", DASH_JS)


def test_the_ids_the_dashboard_script_uses_exist_in_the_page():
    used = set(re.findall(r'\$\("([\w-]+)"\)', DASH_JS))
    present = set(re.findall(r'\bid="([\w-]+)"', HTML))
    assert used <= present, sorted(used - present)


def test_every_key_the_dashboard_uses_exists_in_both_languages():
    t = translations(HTML)
    used = {k for k in re.findall(r'\bt\("([\w.]+)"', DASH_JS) if not k.endswith((".", "_"))}
    used |= {f"dash.backlog_{s}" for s in ("running", "paused", "done", "cancelled")}  # #45
    used |= {f"alert.sev.{s}" for s in ("info", "warning", "error")}
    used |= {
        f"vpn.{s}"
        for s in ("ok", "down", "blind", "starting", "unknown", "mismatch", "reconnecting")
    }
    for kind in ALERT_KINDS:
        used |= {f"alert.{kind}.{part}" for part in ("title", "what", "did", "todo")}
    for lang in ("de", "en"):
        assert not {k for k in used if k not in t[lang]}, lang


def test_alert_texts_only_use_values_the_monitor_provides():
    """A placeholder with no value would show as "{label}" to the owner."""
    from ytp.monitor import AlertMonitor  # noqa: F401  (the params below mirror its alerts)

    provided = {
        "job_failed": {"label", "reason", "job_id", "type"},
        "feed_error": {"source", "name", "reason"},
        "disk_low": {"free_percent", "free_gb"},
        # the automatic update (#42, scripts/ops/autodeploy.py)
        "update_done": {"sha", "from_sha", "migrations"},
        "update_blocked": {"sha", "reason"},
        "update_rolled_back": {"sha", "from_sha", "reason"},
        "update_rolled_back_db": {"sha", "from_sha", "reason"},
        "update_halted": {"sha", "reason"},
        "update_checks": {"sha"},
        # the back catalogue stopped for lack of room (#45, podcast_backlog.py)
        "backlog_paused": {"podcast", "free_gb", "done", "total"},
        # YouTube gives no channel lists at all (feeds.SERVICE_WIDE, monitor.check_feeds)
        "youtube_unavailable": {"reason"},
    }
    t = translations(HTML)
    for lang in ("de", "en"):
        for kind in ALERT_KINDS:
            for part in ("title", "what", "did", "todo"):
                placeholders = set(re.findall(r"\{(\w+)\}", t[lang][f"alert.{kind}.{part}"]))
                assert placeholders <= provided.get(kind, set()), (lang, kind, part, placeholders)


def test_the_strip_sits_under_the_vpn_bar_and_the_dashboard_is_a_view_of_the_same_page():
    assert HTML.index('id="vpn"') < HTML.index('id="alert-strip"') < HTML.index('class="wrap"')
    assert 'id="topnav"' in HTML
    assert 'id="dashboard"' in HTML
    assert 'data-view="dashboard"' in HTML
    assert 'data-view="input"' in HTML
    assert "[hidden] { display: none !important; }" in CSS


@needs_node
@pytest.mark.parametrize(
    ("value", "lang", "expected"),
    [
        (0, "en", "0 B"), (1536, "en", "1.5 KB"), (1536, "de", "1,5 KB"),
        (250 * 1024**2, "en", "250 MB"), (3 * 1024**3, "en", "3.0 GB"),
        (-1, "en", None), (None, "en", None), ("12", "en", None),
    ],
)  # fmt: skip
def test_sizes_are_formatted_with_the_decimal_mark_of_the_language(value, lang, expected):
    assert run_node(f"L.formatBytes({json.dumps(value)}, {json.dumps(lang)})") == expected


@needs_node
@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "< 1 min"), (59, "< 1 min"), (60, "1 min"), (3000, "50 min"), (3700, "1 h 2 min"),
        (7200, "2 h"), (200000, "2 d 7 h"), (8640000, None), (-5, None), (None, None),
    ],
)  # fmt: skip
def test_the_remaining_time_is_short_and_unknown_stays_unknown(seconds, expected):
    assert run_node(f"L.formatEta({json.dumps(seconds)})") == expected


@needs_node
def test_speed_is_empty_when_nothing_moves():
    assert run_node("L.formatSpeed(0, 'en')") is None
    assert run_node("L.formatSpeed(2048, 'en')") == "2.0 KB/s"


@needs_node
@pytest.mark.parametrize(
    ("path", "view"),
    [("/dashboard", "dashboard"), ("/dashboard/", "dashboard"), ("/", "search"),
     ("/input", "input"), ("/input/", "input"), ("/settings", "settings"), ("/settings/", "settings"),
     ("/accounts", "settings"), ("/accounts/", "settings"), ("/accountsx", "search"),
     ("/search", "search"), ("/search/", "search"), ("/searchx", "search"),
     ("/settingsx", "search"), ("/dashboardx", "search"), ("/inputx", "search"), ("", "search"),
     (None, "search")],
)  # fmt: skip
def test_the_path_decides_the_view(path, view):
    assert run_node(f"L.pageView({json.dumps(path)})") == view


@needs_node
@pytest.mark.parametrize(
    ("path", "hash_", "view"),
    [("/", "#subscriptions", "subscriptions"), ("/", "", "search"), ("/", "#other", "search"),
     ("/", "#download", "input"), ("/", "#input", "input"), ("/input", "#subscriptions", "input"),
     ("/dashboard", "#subscriptions", "dashboard"), ("/accounts", "#subscriptions", "settings"),
     ("/settings", "#subscriptions", "settings"), ("/search", "#subscriptions", "search")],
)  # fmt: skip
def test_the_subscriptions_hash_is_a_view_of_its_own(path, hash_, view):
    assert run_node(f"L.pageView({json.dumps(path)}, {json.dumps(hash_)})") == view


@needs_node
@pytest.mark.parametrize(
    ("path", "hash_", "admin", "tab"),
    [
        ("/settings", "", True, "account"),
        ("/settings", "#users", True, "users"),
        ("/settings", "#subscriptions", True, "subscriptions"),
        ("/settings", "#sources", True, "sources"),
        ("/settings", "#notifications", True, "notifications"),
        ("/settings", "#experimental", True, "experimental"),
        ("/settings", "#unknown", True, "account"),
        ("/accounts", "", True, "users"),
        ("/accounts", "#sources", True, "users"),
        ("/settings", "#users", False, "account"),
        ("/accounts", "", False, "account"),
    ],
)  # fmt: skip
def test_the_settings_path_and_hash_pick_the_tab(path, hash_, admin, tab):
    assert (
        run_node(f"L.settingsTab({json.dumps(path)}, {json.dumps(hash_)}, {json.dumps(admin)})")
        == tab
    )


# --- the search page (#95) ----------------------------------------------------------------


def test_the_search_page_is_served_at_search(client):
    response = client.get("/search")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert re.search(r'src="/static/search\.js\?v=[0-9a-f]{12}"', response.text)


def test_the_settings_page_is_served_at_settings_and_the_old_accounts_link(client):
    for path in ("/settings", "/accounts"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["cache-control"] == "no-cache", path


def test_the_navigation_has_a_settings_entry_for_every_signed_in_account():
    nav = re.search(r'<nav id="topnav".*?</nav>', HTML, re.S).group(0)
    tag = re.search(r'<a id="nav-settings"[^>]*>.*?</a>', nav, re.S)
    assert tag, "no settings entry in the navigation"
    assert 'href="/settings"' in tag.group(0)
    assert 'data-i18n="nav.settings"' in tag.group(0)
    assert "data-admin-only" not in tag.group(0), "Konto is for every account"


def test_the_sidebar_groups_the_sub_pages_and_has_a_phone_menu():
    assert 'id="dash-tabs"' not in HTML, "the in-page tab row is gone"
    assert 'id="settings-tabs"' not in HTML
    for name in ("dashboard", "settings"):
        assert f'data-nav-group="{name}"' in HTML
        toggle = re.search(rf'<button[^>]*id="nav-{name}-toggle"[^>]*>', HTML).group(0)
        assert 'class="nav-toggle"' in toggle
        assert f'aria-controls="nav-{name}-sub"' in toggle
        assert 'aria-expanded="false"' in toggle
        assert f'id="nav-{name}-sub" class="nav-sub"' in HTML
    menu = re.search(r'<button[^>]*id="menu-open"[^>]*>', HTML).group(0)
    assert 'aria-controls="topnav"' in menu
    assert 'aria-expanded="false"' in menu
    assert "data-auth-only" in menu
    for item in (
        "dash-tab-overview",
        "dash-tab-jobs",
        "dash-tab-vpn",
        "dash-tab-alerts",
        "settings-tab-account",
        "settings-tab-users",
        "settings-tab-subscriptions",
        "settings-tab-sources",
        "settings-tab-notifications",
        "settings-tab-experimental",
    ):
        assert f'id="{item}"' in HTML
    assert '.nav-sub-item[aria-current="page"]' in CSS
    assert ".topnav.open" in CSS, "phones show the same tree as a panel"
    assert "prefers-reduced-motion" in CSS


def test_the_settings_section_has_six_tabs_and_account_is_for_everyone():
    for tab in ("account", "users", "subscriptions", "sources", "notifications", "experimental"):
        assert f'data-settings-tab="{tab}"' in HTML
        assert f'data-settings-view="{tab}"' in HTML
    account = re.search(r'<a id="settings-tab-account"[^>]*>', HTML).group(0)
    assert "data-admin-only" not in account
    for tab in ("users", "subscriptions", "sources", "notifications", "experimental"):
        tag = re.search(rf'<a id="settings-tab-{tab}"[^>]*>', HTML).group(0)
        assert "data-admin-only" in tag, tab


def test_the_interval_inputs_use_the_shared_input_style():
    """#103 owner note: the number/time inputs are not small and dark beside the text inputs."""
    rule = re.search(r'input\[type="text"\][^{]*\{[^}]*\}', CSS).group(0)
    for selector in ('input[type="number"]', 'input[type="time"]'):
        assert selector in rule
    assert "min-height: 44px" in rule
    assert "background: rgba(233, 228, 216, 0.04)" in rule


def test_the_navigation_has_a_search_entry():
    nav = re.search(r'<nav id="topnav".*?</nav>', HTML, re.S).group(0)
    tag = re.search(r'<a id="nav-search"[^>]*>.*?</a>', nav, re.S)
    assert tag, "no search entry in the navigation"
    assert 'href="/"' in tag.group(0), "the search is the start page (#160)"
    assert 'data-i18n="nav.search"' in tag.group(0)
    assert nav.index('id="nav-search"') < nav.index('id="nav-input"'), "Search first, Input second"
    assert 'id="nav-input" class="nav-item" href="/input"' in nav


def test_the_search_section_is_a_view_with_the_required_parts():
    start = HTML.index('<section id="search"')
    section = HTML[start : HTML.index("</section>", start)]
    assert 'data-view="search"' in section
    assert "data-auth-only" in section
    field = re.search(r'<input id="search-query"[^>]*>', section)
    assert field, "no search field"
    assert 'minlength="2"' in field.group(0)
    assert 'maxlength="120"' in field.group(0)
    assert 'id="search-status"' in section
    assert 'aria-live="polite"' in section
    line = re.search(r'<div class="actions search-submit-line">(.*?)</div>', section, re.S)
    assert line, "the hit count has its line (#139)"
    assert 'id="search-status"' in line.group(1)
    # The Search button is inside the field, at its right end (#160): an icon with an accessible name.
    box = re.search(r'<div class="field-box">(.*?)</div>', section, re.S)
    assert box, "the field and its button share a .field-box (#160)"
    assert 'id="search-query"' in box.group(1)
    assert re.search(
        r'<button type="submit" class="field-button" id="search-submit" data-i18n-label="search.submit">',
        box.group(1),
    )
    assert re.search(r'<div id="search-results"[^>]*aria-busy="false"', section), "results list"
    assert 'id="search-warnings"' not in section, "a source's warning is shown in its group (#102)"
    assert 'id="search-sources"' in section


def test_the_licence_is_gone_from_the_page_its_texts_and_its_styles():
    """#102: the app is private; the "Lizenz: ..." line and its texts and CSS are removed. The
    API field stays (documentation of the source), the page just does not show it."""
    t = translations(HTML)
    for lang in ("de", "en"):
        assert not [key for key in t[lang] if "licence" in key], lang
    assert "search-licence" not in CSS
    assert "licence" not in re.sub(r"/\*.*?\*/", "", SEARCH_JS, flags=re.S).lower()


def test_the_group_texts_exist_in_both_languages_with_the_same_placeholders():
    t = translations(HTML)
    keys = [key for key in t["de"] if key.startswith("search.group_")]
    assert len(keys) == 13, keys  # #104: the counter replaced "{n} Treffer" by two texts
    assert "search.group_count" not in keys
    for key in keys:
        assert key in t["en"], key
        assert sorted(re.findall(r"\{(\w+)\}", t["de"][key])) == sorted(
            re.findall(r"\{(\w+)\}", t["en"][key])
        ), key
    assert t["de"]["search.group_select"] == "Alle dieser Quelle auswählen"
    assert t["de"]["search.group_more"] == "Weitere Treffer laden"
    assert t["de"]["search.group_all"] == "Alle laden"


def test_the_group_buttons_keep_the_touch_targets_and_the_group_has_its_styles():
    for rule in (
        ".search-group {",
        ".search-group-head {",
        ".search-group-hits {",
        ".search-group-foot {",
    ):
        assert rule in CSS, rule
    # Every button is 44 px high (#85); only the compact hit row's Download button is smaller, and
    # it reaches 44 px with a larger hit area (see the row test).
    assert re.search(r"^button \{[^}]*min-height: 44px", CSS, re.M)
    for selector in (
        ".search-group-head button",
        ".search-group-foot button",
        ".search-group-actions",
    ):
        rule = re.search(re.escape(selector) + r"[^{]*\{[^}]*\}", CSS)
        assert rule is None or "min-height" not in rule.group(0), selector


def test_a_group_is_a_section_with_its_own_heading_and_hits_are_one_level_below():
    assert 'el("section", "search-group")' in SEARCH_JS
    assert 'el("h2", "search-group-title"' in SEARCH_JS
    assert 'el("h3", "search-hit-title"' in SEARCH_JS


def test_the_search_script_is_served_and_follows_the_same_rules(client):
    assert client.get("/static/search.js").status_code == 200
    assert 'src="/static/search.js"' in HTML
    assert HTML.index("collapse.js") < HTML.index("dashboard.js")
    assert HTML.index("search.js") < HTML.index("/static/app.js")
    assert HTML.index("dashboard.js") < HTML.index("search.js")
    assert "innerHTML" not in SEARCH_JS, "server text is always set with textContent"
    assert "eval(" not in SEARCH_JS
    assert not re.search(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//""", SEARCH_JS)
    assert not re.search(r"fetch\(\s*[\"']https?:", SEARCH_JS)


def test_the_ids_the_search_script_uses_exist_in_the_page():
    used = set(re.findall(r'\$\("([\w-]+)"\)', SEARCH_JS + SEARCH_DIALOG_JS))
    present = set(re.findall(r'\bid="([\w-]+)"', HTML))
    assert used <= present, sorted(used - present)


def test_every_key_the_search_uses_exists_in_both_languages():
    t = translations(HTML)
    used = {k for k in re.findall(r'\bt\("([\w.]+)"', SEARCH_JS) if not k.endswith(".")}
    used |= {k for k in re.findall(r'\bt\("([\w.]+)"', SEARCH_DIALOG_JS) if not k.endswith(".")}
    # The fields of the metadata editor and the target choices come from explicit tables.
    used |= {
        "search.kind_torrent", "search.kind_torrent_one", "search.kind_direct",
        "search.kind_direct_one", "search.kind_youtube", "search.kind_youtube_one",
        "field.title", "field.year", "field.show", "field.season", "field.episode",
        "search.group_counter", "search.group_counter_more", "search.sources",
        "search.group_select", "search.group_more", "search.group_all",
        "search.group_cancel", "search.group_loading", "search.group_progress",
        "search.group_loaded", "search.group_done", "search.group_stopped",
        "search.group_capped", "search.group_failed",
        "field.episode_number", "search.episode_number", "search.number_bad_start",
        "search.number_bad_season", "search.number_range", "search.bulk_missing_episode",
        "field.author", "field.book", "field.artist", "field.album", "yt.channel", "yt.title",
        "type.movies", "type.series", "type.audiobooks", "type.music", "yt.target_video",
    }  # fmt: skip
    for lang in ("de", "en"):
        assert not {key for key in used if key not in t[lang]}, lang


@needs_node
@pytest.mark.parametrize(
    ("url", "hosts", "expected"),
    [
        ("https://archive.example/item/1", ["archive.example"],
         "https://archive.example/item/1"),
        ("https://cdn.archive.example/x", ["archive.example"], "https://cdn.archive.example/x"),
        ("https://ARCHIVE.EXAMPLE/x", ["Archive.Example"], "https://ARCHIVE.EXAMPLE/x"),
        ("https://archive.example:8443/x", ["archive.example"], "https://archive.example:8443/x"),
        ("http://archive.example/x", ["archive.example"], None),
        ("https://evil.example/x", ["archive.example"], None),
        ("https://archive.example.evil.example/x", ["archive.example"], None),
        ("https://user:pw@archive.example/x", ["archive.example"], None),
        ("javascript:alert(1)", ["archive.example"], None),
        ("", ["archive.example"], None),
        ("https://archive.example/x", [], None),
    ],
)  # fmt: skip
def test_a_result_link_only_on_https_and_an_allowed_host(url, hosts, expected):
    assert run_node(f"L.searchLink({json.dumps(url)}, {json.dumps(hosts)})") == expected


@needs_node
def test_the_search_payload_carries_the_source_and_item_id_never_a_url():
    hit = {
        "source": "archive",
        "item_id": "m1",
        "title": "Big Buck Bunny",
        "page_url": "https://archive.example/m1",
        "suggested_metadata": {"title": "Big Buck Bunny", "year": 2008},
    }
    payload = run_node(
        f"L.searchPayload({json.dumps(hit)}, 'movies', {json.dumps({'title': 'X', 'year': '1999'})})"
    )
    assert payload == {
        "source": "archive",
        "item_id": "m1",
        "target": "movies",
        "metadata": {"title": "X", "year": 1999},
    }
    assert "url" not in payload
    assert "page_url" not in payload


@needs_node
@pytest.mark.parametrize(
    ("hit", "target", "values", "expected"),
    [
        ({"kind": "torrent"}, "movies", {"title": "X"}, {"title": "X"}),
        ({"kind": "torrent"}, "series", {"title": "Show", "season": "1-3", "episode": ""},
         {"title": "Show", "season": "1-3"}),
        ({"kind": "direct"}, "series", {"title": "Show", "season": "2", "episode": "4"},
         {"title": "Show", "season": 2, "episode": 4}),
        ({"kind": "torrent"}, "audiobooks", {"author": "A", "title": "B"},
         {"author": "A", "title": "B"}),
        ({"kind": "direct"}, "music", {"artist": "A", "album": "B"},
         {"artist": "A", "album": "B"}),
        ({"kind": "youtube"}, "music", {"channel": "A", "title": "Track", "album": "B"},
         {"channel": "A", "title": "Track", "album": "B"}),
        ({"kind": "direct"}, "video", {"channel": "C", "title": "T"},
         {"channel": "C", "title": "T"}),
        ({"kind": "direct"}, "video", {"channel": "", "title": "T"}, {"title": "T"}),
    ],
)  # fmt: skip
def test_the_search_metadata_fits_the_target(hit, target, values, expected):
    assert (
        run_node(f"L.searchMetadata({json.dumps(hit)}, {json.dumps(target)}, {json.dumps(values)})")
        == expected
    )


@needs_node
def test_the_search_required_fields_and_targets_follow_the_plan_kind():
    assert run_node("L.searchRequired({kind:'torrent'}, 'movies')") == ["title", "year"]
    assert run_node("L.searchRequired({kind:'torrent'}, 'series')") == ["title", "season"]
    assert run_node("L.searchRequired({kind:'direct'}, 'series')") == [
        "title",
        "season",
        "episode",
    ]
    assert run_node("L.searchRequired({kind:'torrent'}, 'audiobooks')") == ["author", "title"]
    assert run_node("L.searchRequired({kind:'direct'}, 'music')") == ["artist", "album"]
    assert run_node("L.searchRequired({kind:'youtube'}, 'music')") == ["channel", "title"]
    assert run_node("L.searchRequired({kind:'direct'}, 'video')") == ["channel", "title"]
    assert run_node("L.searchTargets('torrent')") == [
        "movies",
        "series",
        "audiobooks",
        "music",
    ]
    assert run_node("L.searchTargets('youtube')") == ["video", "music"]
    assert run_node("L.searchTargets('direct')") == [
        "movies",
        "series",
        "audiobooks",
        "music",
        "video",
    ]
    assert run_node("L.SEARCH_TARGETS") == [
        "movies",
        "series",
        "audiobooks",
        "music",
        "video",
    ]


@needs_node
def test_a_direct_series_needs_exactly_one_numeric_season_and_an_episode():
    ok = {"title": "Show", "season": "2", "episode": "4"}
    assert run_node(f"L.searchProblem({{kind:'direct'}}, 'series', {json.dumps(ok)})") is None
    for bad in (
        {"title": "Show", "season": "1-3", "episode": "4"},
        {"title": "Show", "season": "2", "episode": "0"},
        {"title": "Show", "season": "", "episode": "4"},
    ):
        assert (
            run_node(f"L.searchProblem({{kind:'direct'}}, 'series', {json.dumps(bad)})") is not None
        )


@needs_node
def test_a_direct_series_labels_its_episode_as_a_number_and_a_torrent_series_does_not():
    """#101: a direct download is one episode, so the field never says "empty = whole season"."""
    labels = run_node("L.searchFields({kind:'direct'}, 'series').map(f => f[1])")
    assert labels == ["field.show", "field.season", "field.episode_number"]
    torrent = run_node("L.searchFields({kind:'torrent'}, 'series').map(f => f[1])")
    assert torrent == ["field.show", "field.season", "field.episode"]
    t = translations(HTML)
    assert t["de"]["field.episode_number"] == "Folge (Nummer)"
    assert t["en"]["field.episode_number"] == "Episode (number)"
    assert t["de"]["field.episode"] == "Folge (leer bei ganzer Staffel)", "the torrent label stays"
    assert t["en"]["field.episode"] == "Episode (empty for a whole season)"
    for lang in ("de", "en"):
        assert "Mediathek" in t[lang]["search.episode_number"]
        assert "Mediathek" in t[lang]["search.bulk_missing_episode"]
        assert "{title}" in t[lang]["search.bulk_missing_episode"]


def numbering(entries, start="1", season="1"):
    return run_node(
        f"L.searchNumbering({json.dumps(entries)}, {json.dumps(start)}, {json.dumps(season)})"
    )


def entry(key, published=None, season="", episode=""):
    return {"key": key, "published": published, "season": season, "episode": episode}


@needs_node
def test_the_missing_episodes_are_numbered_in_broadcast_order_from_the_start_number():
    entries = [entry("c", 300), entry("a", 100), entry("b", 200)]
    result = numbering(entries)
    assert result["problem"] is None
    assert result["numbers"] == {
        "a": {"season": "1", "episode": "1"},
        "b": {"season": "1", "episode": "2"},
        "c": {"season": "1", "episode": "3"},
    }
    shifted = numbering(entries, start="5", season="2")["numbers"]
    assert {key: (v["season"], v["episode"]) for key, v in shifted.items()} == {
        "a": ("2", "5"),
        "b": ("2", "6"),
        "c": ("2", "7"),
    }


@needs_node
def test_an_episode_that_is_already_there_is_never_changed_and_its_number_is_skipped():
    entries = [
        entry("old", 100),
        entry("known", 150, season="1", episode="2"),
        entry("typed", 175, season="4", episode="9"),
        entry("new", 200),
    ]
    numbers = numbering(entries)["numbers"]
    assert set(numbers) == {"old", "new"}, "only the hits without an episode are numbered"
    # 2 is taken by "known" (season 1): the numbering goes 1, 3. "typed" is in season 4: no clash.
    assert numbers["old"]["episode"] == "1"
    assert numbers["new"]["episode"] == "3"


@needs_node
def test_a_season_that_is_already_there_is_kept_and_an_empty_or_odd_one_gets_the_shared_season():
    entries = [entry("a", 1, season="3"), entry("b", 2), entry("c", 3, season="1-3")]
    numbers = numbering(entries, season="7")["numbers"]
    assert numbers["a"]["season"] == "3"
    assert numbers["b"]["season"] == "7"
    assert numbers["c"]["season"] == "7"
    # The same number in two seasons is no clash.
    other = numbering([entry("x", 1, season="1", episode="1"), entry("y", 2, season="2")])
    assert other["numbers"]["y"] == {"season": "2", "episode": "1"}


@needs_node
def test_hits_without_a_broadcast_time_come_last_and_equal_times_keep_their_order():
    entries = [
        entry("undated1"),
        entry("late", 500),
        entry("tie1", 100),
        entry("tie2", 100),
        entry("undated2"),
    ]
    numbers = numbering(entries)["numbers"]
    order = sorted(numbers, key=lambda key: int(numbers[key]["episode"]))
    assert order == ["tie1", "tie2", "late", "undated1", "undated2"]


@needs_node
@pytest.mark.parametrize(
    ("start", "season", "problem"),
    [
        ("", "1", "search.number_bad_start"),
        ("0", "1", "search.number_bad_start"),
        ("-1", "1", "search.number_bad_start"),
        ("x", "1", "search.number_bad_start"),
        ("1.5", "1", "search.number_bad_start"),
        ("10000", "1", "search.number_bad_start"),
        ("1", "", "search.number_bad_season"),
        ("1", "x", "search.number_bad_season"),
        ("1", "10000", "search.number_bad_season"),
        ("9999", "1", "search.number_range"),  # two hits need 9999 and 10000
    ],
)
def test_a_bad_start_number_or_season_numbers_nothing(start, season, problem):
    result = numbering([entry("a", 1), entry("b", 2)], start=start, season=season)
    assert result == {"numbers": {}, "problem": problem}


@needs_node
def test_nothing_to_number_is_an_empty_answer_and_a_season_of_zero_is_allowed():
    assert numbering([entry("a", 1, episode="1")]) == {"numbers": {}, "problem": None}
    assert numbering([]) == {"numbers": {}, "problem": None}
    zero = numbering([entry("a", 1)], season="0")["numbers"]
    assert zero == {"a": {"season": "0", "episode": "1"}}


@needs_node
@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(635, "10:35"), (5, "0:05"), (3600, "1:00:00"), (3661, "1:01:01"),
     (-1, None), (None, None), ("60", None)],
)  # fmt: skip
def test_a_duration_is_shown_as_hours_minutes_and_seconds(seconds, expected):
    assert run_node(f"L.searchDuration({json.dumps(seconds)})") == expected


def test_the_search_section_offers_bulk_selection():
    start = HTML.index('<section id="search"')
    section = HTML[start : HTML.index("</section>", start)]
    assert 'id="search-bulk"' in section
    assert 'id="search-select-all"' in section
    assert 'id="search-select-none"' in section
    assert 'id="search-selection-count"' in section
    assert 'aria-live="polite"' in re.search(
        r'<p id="search-selection-count"[^>]*>', section
    ).group(0)
    assert 'id="search-bulk-result"' in section
    # the options of a selection are in the download dialog (#140); the page keeps one floating button
    assert 'id="search-float-download"' in section
    for gone in (
        "search-bulk-target",
        "search-bulk-fields",
        "search-bulk-download",
        "search-bulk-number",
    ):
        assert f'id="{gone}"' not in HTML, gone
    assert 'id="dl-search"' in HTML


def test_the_bulk_selection_keeps_the_touch_targets():
    """#104: the row is compact, the touch target is not. On a computer the label is the 24 px
    checkbox and its ::before reaches 10 px around it (24 + 2 * 10 = 44); on a phone or a touch
    screen the label itself is 44 px."""
    rule = css_rule(".search-hit-select")
    box = int(re.search(r"width: (\d+)px", rule).group(1))
    assert box == int(re.search(r"height: (\d+)px", rule).group(1))
    reach = int(re.search(r"inset: -(\d+)px", css_rule(".search-hit-select::before")).group(1))
    assert box + 2 * reach >= 44, (box, reach)
    touch = touch_css()
    assert "width: 44px; height: 44px" in re.search(r"\.search-hit-select \{[^}]*\}", touch).group(
        0
    )
    assert "content: none" in re.search(r"\.search-hit-select::before \{[^}]*\}", touch).group(0)
    # Neither the checkbox's hit area nor the Download button's may be shrunk by overflow clipping.
    assert "overflow" not in rule


@needs_node
def test_the_common_targets_of_a_selection_are_the_ones_every_hit_can_take():
    hits = [
        {"kind": "direct", "source": "a", "item_id": "1"},
        {"kind": "torrent", "source": "a", "item_id": "2"},
        {"kind": "youtube", "source": "b", "item_id": "3"},
    ]
    assert run_node(f"L.searchCommonTargets({json.dumps(hits)})") == ["music"]
    assert run_node("L.searchCommonTargets([])") == []
    assert run_node("L.searchCommonTargets([{kind:'youtube'}])") == ["video", "music"]


@needs_node
def test_the_shared_fields_leave_the_per_hit_fields_alone():
    torrent_and_direct = [{"kind": "torrent"}, {"kind": "direct"}]
    assert run_node(f"L.searchSharedFields({json.dumps(torrent_and_direct)}, 'series')") == [
        "title"
    ]
    assert run_node(f"L.searchSharedFields({json.dumps(torrent_and_direct)}, 'music')") == [
        "artist",
        "album",
    ]
    mixed_music = [{"kind": "youtube"}, {"kind": "direct"}]
    assert run_node(f"L.searchSharedFields({json.dumps(mixed_music)}, 'music')") == ["album"]


@needs_node
def test_a_selection_key_is_the_source_and_the_item_id():
    assert run_node("L.searchSelectionKey({source:'a', item_id:'1'})") == "a\u00001"
    first = run_node("L.searchSelectionKey({source:'a', item_id:'1'})")
    second = run_node("L.searchSelectionKey({source:'b', item_id:'1'})")
    assert first != second


@needs_node
def test_the_selection_summary_counts_what_happened_and_names_the_reason():
    expression = (
        "L.searchSummary({queued: 2, duplicate: 0, failed: 1, reason: 'gone'}, "
        "(key, vars) => key + ':' + (vars ? vars.n : ''))"
    )
    assert run_node(expression) == "search.bulk_queued:2, search.bulk_failed:1 (gone)"
    expression = (
        "L.searchSummary({queued: 0, duplicate: 2, failed: 0}, (key, vars) => key + ':' + vars.n)"
    )
    assert run_node(expression) == "search.bulk_duplicate:2"
    expression = (
        "L.searchSummary({queued: 0, duplicate: 1, failed: 0}, (key, vars) => key + ':' + vars.n)"
    )
    assert run_node(expression) == "search.bulk_duplicate_one:1"
    assert run_node("L.searchSummary({}, () => 'x')") == ""


@needs_node
@pytest.mark.parametrize(
    ("hash_", "expected"),
    [("#alert-12", 12), ("#alert-0", 0), ("#alert-", None), ("#alert-1x", None), ("#alerts", None),
     ("alert-3", None), ("#alert-1234567890", None), ("", None)],
)  # fmt: skip
def test_the_alert_named_by_the_address_is_found_or_none(hash_, expected):
    assert run_node(f"L.alertIdFromHash({json.dumps(hash_)})") == expected


@needs_node
def test_an_alert_of_an_unknown_kind_falls_back_to_the_servers_english_text():
    result = run_node("L.alertTexts({kind: 'brand_new', params: {a: 1}}, () => false)")
    assert result["fallback"] is True
    result = run_node(
        "L.alertTexts({kind: 'disk_low', params: {free_percent: 4}}, (k) => k.startsWith('alert.disk_low.'))"
    )
    assert result["fallback"] is False
    assert result["title"] == "alert.disk_low.title"
    assert result["params"] == {"free_percent": 4}


@needs_node
def test_the_strip_shows_only_unread_alerts_newest_first_and_at_most_three():
    alerts = [{"id": i, "acknowledged": i % 2 == 0} for i in range(10, 0, -1)]
    shown = run_node(f"L.stripAlerts({json.dumps(alerts)}, 3)")
    assert [a["id"] for a in shown] == [9, 7, 5]
    assert run_node("L.stripAlerts(null, 3)") == []


def smoke(path, hash_, answers, click=None, polls=0, key=None):
    ids = sorted(set(re.findall(r'\bid="([\w-]+)"', HTML)) - {"i18n"})
    scenario = {
        "ids": ids,
        "viewNodes": ["input", "dashboard"],
        "dictionary": translations(HTML)["en"],
        "answers": answers,
        "click": click,
        "polls": polls,
        "key": key,
    }
    result = subprocess.run(
        [require_node(), str(STATIC_DIR.parents[2] / "tests/helpers/dashboard_smoke.js"), str(STATIC_DIR),
         path, hash_, json.dumps(scenario)],
        capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


ALERTS = {
    "alerts": [
        {"id": 7, "time": "2026-11-02T10:00:00Z", "kind": "job_failed", "severity": "error",
         "title": "A download failed: X", "detail": "d", "acknowledged": False,
         "params": {"label": "Film <b>X</b>", "reason": "no sources for 7 days", "job_id": 3, "type": "magnet"}},
        {"id": 6, "time": "2026-11-02T09:00:00Z", "kind": "brand_new", "severity": "warning",
         "title": "English fallback title", "detail": "English fallback detail", "acknowledged": False, "params": {}},
        {"id": 5, "time": "2026-11-01T09:00:00Z", "kind": "disk_low", "severity": "warning",
         "title": "t", "detail": "d", "acknowledged": True, "params": {"free_percent": 4, "free_gb": 20}},
    ],
    "unread": 2,
}  # fmt: skip
DASHBOARD = {
    "active": [
        {"id": 1, "type": "magnet", "kind": "movies", "label": "Big Film", "status": "downloading",
         "progress": 42, "done_bytes": 1536, "total_bytes": 3 * 1024**3, "speed": 2048, "eta": 3700,
         "created_at": "x", "updated_at": "x"},
        {"id": 2, "type": "youtube", "kind": "youtube", "label": "Clip", "status": "queued",
         "queue_position": 1, "progress": None, "done_bytes": None, "total_bytes": None,
         "speed": None, "eta": None, "created_at": "x", "updated_at": "x"},
    ],
    "recent": [
        {"id": 3, "type": "magnet", "kind": "movies", "label": "Old", "status": "failed",
         "error": "no sources for 7 days", "can_retry": True, "created_at": "x", "updated_at": "x"},
        {"id": 4, "type": "magnet", "kind": "movies", "label": "Fine", "status": "done",
         "error": None, "can_retry": False, "created_at": "x", "updated_at": "x"},
    ],
    "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"},
            "history": [{"time": "2026-11-02T08:00:00Z", "condition": "ok", "paused": False, "reason": ""},
                        {"time": "2026-11-02T07:00:00Z", "condition": "down", "paused": True, "reason": "x"}]},
    "disk": {"free_percent": 25, "free_gb": 500, "total_gb": 2000,
             "total_bytes": 2 * 1024**4, "free_bytes": 512 * 1024**3,
             "categories": {"movies": 3 * 1024**3, "series": 0, "audiobooks": 0,
                            "music": 0, "podcasts": 0, "youtube": 0},
             "downloads": 1024**3, "other": 2 * 1024**3,
             "at": "2026-11-02T09:55:00Z"},
}  # fmt: skip
VPN_STATUS = {
    "state": "ok", "egress": "ok", "egress_country": "Switzerland",
    "last_poll": "2026-11-02T10:00:00Z", "since": "2026-11-02T08:00:00Z", "paused": False,
    "internet": {"state": "ok", "checked_at": "2026-11-02T10:00:00Z"},
    "watchdog": {"state": "ok", "last_poll": "2026-11-02T10:00:00Z"},
}  # fmt: skip
JOBS = {
    "jobs": [
        {"id": 3, "type": "magnet", "kind": "movies", "label": "Old", "status": "failed",
         "error": "no sources for 7 days", "can_retry": True, "dismissed": False,
         "created_at": "x", "updated_at": "x"},
        {"id": 4, "type": "magnet", "kind": "movies", "label": "Fine", "status": "done",
         "error": None, "can_retry": False, "dismissed": False,
         "created_at": "x", "updated_at": "x"},
    ],
    "counts": {"dismissed": 0},
}  # fmt: skip
ANSWERS = {
    "/api/alerts": ALERTS,
    "/api/dashboard": DASHBOARD,
    "/api/vpn": VPN_STATUS,
    "/api/jobs": JOBS,
}


@needs_node
def test_the_strip_lists_unread_alerts_with_links_to_their_detail_on_the_dashboard():
    out = smoke("/input", "", ANSWERS)
    assert dict(out["views"]) == {"input": False, "dashboard": True}
    chips = out["strip"]
    assert len(chips) == 2, "the acknowledged one is not in the strip"
    assert chips[0]["text"].startswith("Download failed: Film <b>X</b>"), "server text stays text"
    assert chips[0]["href"] == "/dashboard#alert-7"
    assert chips[1]["text"].startswith("English fallback title")
    assert out["nodes"]["alert-strip"]["hidden"] is False
    assert out["nodes"]["alert-strip-ack"]["hidden"] is False, "two unread: the 'all' button shows"
    assert out["nodes"]["nav-input"]["attrs"].get("aria-current") == "page"
    assert "aria-current" not in out["nodes"]["nav-dashboard"]["attrs"]
    assert ["GET", "/api/dashboard"] not in out["calls"], (
        "the input page does not load the dashboard"
    )


@needs_node
def test_the_strip_is_hidden_without_unread_alerts_or_when_the_server_does_not_answer():
    quiet = {"alerts": [], "unread": 0}
    assert smoke("/", "", {"/api/alerts": quiet})["nodes"]["alert-strip"]["hidden"] is True
    assert smoke("/", "", {})["nodes"]["alert-strip"]["hidden"] is True


@needs_node
def test_the_dashboard_view_shows_progress_history_and_the_alert_log():
    out = smoke("/dashboard", "#alert-7", ANSWERS)
    assert dict(out["views"]) == {"input": True, "dashboard": False}
    active = out["nodes"]["dash-active-list"]["children"]
    assert len(active) == 2
    assert "42%" in active[0]["text"] or "42 %" in active[0]["text"]
    assert "1.5 KB of 3.0 GB" in active[0]["text"]
    assert "2.0 KB/s" in active[0]["text"]
    assert "1 h 2 min left" in active[0]["text"]
    assert "waiting" in active[1]["text"]
    assert "Position 1" in active[1]["text"], "a queued job shows its place in the queue (#85)"
    assert "☰" in active[1]["text"], "the queued row has a drag/keyboard handle"
    recent = out["nodes"]["dash-recent-list"]["children"]
    assert "no sources for 7 days" in recent[0]["text"]
    assert "Try again" in recent[0]["text"]
    assert "Try again" not in recent[1]["text"]
    assert "VPN running" in out["nodes"]["dash-vpn-now"]["text"]
    history = [c["text"] for c in out["nodes"]["dash-vpn-list"]["children"]]
    assert len(history) == 2
    assert "torrents paused" in history[1]
    assert out["nodes"]["dash-storage-pending"]["hidden"] is True
    assert out["nodes"]["dash-storage-unknown"]["hidden"] is True
    segments = out["nodes"]["dash-storage-bar"]["children"]
    assert len(segments) == 8, "six categories plus downloads and other"
    widths = [segment["style"].get("width") for segment in segments]
    assert sum(1 for width in widths if width not in (None, "0%")) == 3, widths
    assert "as of 5 min ago" in out["nodes"]["dash-storage-at"]["text"]
    legend = out["nodes"]["dash-storage-legend"]["text"]
    for text in (
        "Movie",
        "Series",
        "Audiobook",
        "Music",
        "Podcast",
        "YouTube",
        "Downloads",
        "Other",
        "Free: 512 GB of 2.0 TB (25 %)",
    ):
        assert text in legend
    log = out["nodes"]["dash-alerts-list"]["children"]
    assert [c["id"] for c in log] == ["alert-7", "alert-6", "alert-5"]
    assert "alert-unread" in log[0]["cls"]
    assert "alert-target" in log[0]["cls"], "the alert named by the address is marked"
    assert "alert-unread" not in log[2]["cls"]
    assert "What happened:" in log[0]["text"]
    assert "no sources for 7 days" in log[0]["text"]
    assert "What you can do:" in log[0]["text"]
    assert "English fallback detail" in log[1]["text"], "an unknown kind shows the server's text"
    assert "nav-group-current" in out["nodes"]["nav-dashboard"]["cls"]
    assert "aria-current" not in out["nodes"]["nav-dashboard"]["attrs"]
    assert "aria-current" not in out["nodes"]["nav-input"]["attrs"]
    assert out["nodes"]["dash-alerts-ack"]["hidden"] is False
    assert out["nodes"]["dash-tab-alerts"]["attrs"].get("aria-current") == "page"
    assert out["nodes"]["status-internet-state"]["text"] == "Online"
    assert "state-ok" in out["nodes"]["status-internet"]["cls"]
    assert out["nodes"]["status-vpn-state"]["text"] == "VPN running"
    assert "state-ok" in out["nodes"]["status-vpn"]["cls"]
    assert out["nodes"]["status-watchdog-state"]["text"] == "Watching"
    assert "state-ok" in out["nodes"]["status-watchdog"]["cls"]
    assert "Big Film" in out["nodes"]["dash-next-job"]["text"]
    assert "1 h 2 min" in out["nodes"]["dash-next-job"]["text"]
    assert out["nodes"]["dash-job-count"]["text"] == "2 jobs"
    assert out["nodes"]["dash-total-eta"]["text"] == "1 h 2 min"
    assert "2.0 KB/s" in out["nodes"]["dash-total-speed"]["text"]
    assert "2 unread" in out["nodes"]["dash-alert-counts"]["text"]
    assert "1Errors" in out["nodes"]["dash-alert-counts"]["text"]


@needs_node
def test_the_queue_handle_moves_a_waiting_download_with_the_arrow_keys():
    """#85 B: the keyboard alternative to dragging sends the same PATCH and announces the place."""
    dashboard = json.loads(json.dumps(DASHBOARD))
    dashboard["active"].append(
        {
            "id": 9, "type": "youtube", "kind": "youtube", "label": "Other Clip",
            "status": "queued", "queue_position": 2, "progress": None, "done_bytes": None,
            "total_bytes": None, "speed": None, "eta": None, "created_at": "x", "updated_at": "x",
        }
    )  # fmt: skip
    answers = {**ANSWERS, "/api/dashboard": dashboard}

    out = smoke("/dashboard", "#jobs", answers, key={"row": "Other Clip", "key": "ArrowUp"})

    moved = [call for call in out["calls"] if call[0] == "PATCH"]
    assert moved == [["PATCH", "/api/jobs/9/position", {"position": 1}]]
    assert out["nodes"]["queue-announcer"]["text"] == "Now at position 1 of 2."


def test_the_storage_bar_lives_on_the_overview_not_the_vpn_tab():
    """#82: the free space used to sit in the VPN tab; the bar is the overview's business."""
    assert 'id="dash-disk"' not in HTML
    overview = HTML.index('id="dash-overview"')
    storage_at = HTML.index('id="dash-storage"')
    vpn_view = HTML.index('id="dash-vpn-view"')
    assert overview < storage_at < vpn_view


@needs_node
def test_the_storage_bar_waits_for_the_first_size_calculation():
    pending = dict(DASHBOARD)
    pending["disk"] = {
        **DASHBOARD["disk"],
        "categories": None,
        "downloads": None,
        "other": None,
        "at": None,
    }
    out = smoke("/dashboard", "", {**ANSWERS, "/api/dashboard": pending})
    assert out["nodes"]["dash-storage-pending"]["hidden"] is False
    assert out["nodes"]["dash-storage-bar"]["hidden"] is False
    assert out["nodes"]["dash-storage-bar"]["children"] == [], "no segments without sizes"
    legend = out["nodes"]["dash-storage-legend"]["text"]
    assert "Free: 512 GB of 2.0 TB (25 %)" in legend
    assert "Movie" not in legend
    assert out["nodes"]["dash-storage-at"]["text"] == ""


@needs_node
def test_without_a_readable_disk_the_storage_bar_says_so():
    out = smoke("/dashboard", "", {**ANSWERS, "/api/dashboard": {**DASHBOARD, "disk": None}})
    assert out["nodes"]["dash-storage-bar"]["hidden"] is True
    assert out["nodes"]["dash-storage-pending"]["hidden"] is True
    assert out["nodes"]["dash-storage-unknown"]["hidden"] is False


@needs_node
@pytest.mark.parametrize("hash_", ["", "#jobs", "#vpn", "#alerts"])
def test_a_periodic_refresh_never_scrolls_the_page(hash_):
    out = smoke("/dashboard", hash_, ANSWERS, polls=3)
    assert out["scrolls"] == []
    assert "alert-target" not in out["nodes"]["dash-vpn"]["cls"]


@needs_node
def test_an_alert_address_brings_that_alert_into_view_once_and_not_on_every_refresh():
    out = smoke("/dashboard", "#alert-7", ANSWERS, polls=3)
    assert out["scrolls"] == ["alert-7"]
    assert "alert-target" in out["nodes"]["dash-alerts-list"]["children"][0]["cls"]


@needs_node
@pytest.mark.parametrize(
    ("hash_", "shown", "tab"),
    [
        ("", "dash-overview", "dash-tab-overview"),
        ("#jobs", "dash-jobs-view", "dash-tab-jobs"),
        ("#vpn", "dash-vpn-view", "dash-tab-vpn"),
        ("#alerts", "dash-alerts-view", "dash-tab-alerts"),
    ],
)
def test_the_dashboard_tabs_show_one_view(hash_, shown, tab):
    out = smoke("/dashboard", hash_, ANSWERS)
    for node in ("dash-overview", "dash-jobs-view", "dash-vpn-view", "dash-alerts-view"):
        assert out["nodes"][node]["hidden"] is (node != shown)
    assert out["nodes"][tab]["attrs"].get("aria-current") == "page"


@needs_node
def test_the_status_cards_distinguish_internet_vpn_and_watchdog():
    vpn = {
        "state": "ok",
        "egress": "mismatch",
        "internet": {"state": "ok", "checked_at": "2026-11-02T10:00:00Z"},
        "watchdog": {"state": "unreachable", "last_poll": None},
    }
    out = smoke("/dashboard", "", {**ANSWERS, "/api/vpn": vpn})
    assert out["nodes"]["status-internet-state"]["text"] == "Online", (
        "the internet card is the independent check, not the egress result"
    )
    assert "state-ok" in out["nodes"]["status-internet"]["cls"]
    assert "not going through the VPN" in out["nodes"]["status-vpn-state"]["text"]
    assert "state-bad" in out["nodes"]["status-vpn"]["cls"]
    assert out["nodes"]["status-watchdog-state"]["text"] == "Not answering"
    assert "state-bad" in out["nodes"]["status-watchdog"]["cls"]


@needs_node
@pytest.mark.parametrize(
    ("state", "text", "tone"),
    [("ok", "Online", "state-ok"), ("offline", "Offline", "state-bad"),
     ("unknown", "Unknown", "state-warn"), ("garbage", "Unknown", "state-warn")],
)  # fmt: skip
def test_the_internet_card_uses_the_independent_state(state, text, tone):
    vpn = {**VPN_STATUS, "egress": "mismatch", "internet": {"state": state, "checked_at": "x"}}
    out = smoke("/dashboard", "", {**ANSWERS, "/api/vpn": vpn})
    assert out["nodes"]["status-internet-state"]["text"] == text
    assert tone in out["nodes"]["status-internet"]["cls"]


@needs_node
def test_a_switched_off_internet_check_says_so_and_is_never_online():
    internet = {"state": "unknown", "checked_at": None, "reason": "disabled"}
    vpn = {**VPN_STATUS, "internet": internet}
    out = smoke("/dashboard", "", {**ANSWERS, "/api/vpn": vpn})
    assert out["nodes"]["status-internet-state"]["text"] == "Unknown"
    assert "state-warn" in out["nodes"]["status-internet"]["cls"]
    assert "INTERNET_CHECK_HOST is empty" in out["nodes"]["status-internet-detail"]["text"]


@needs_node
def test_an_unknown_internet_check_without_that_reason_shows_no_switched_off_note():
    internet = {"state": "unknown", "checked_at": None, "reason": "error"}
    out = smoke("/dashboard", "", {**ANSWERS, "/api/vpn": {**VPN_STATUS, "internet": internet}})
    assert "switched off" not in out["nodes"]["status-internet-detail"]["text"]


@needs_node
@pytest.mark.parametrize(
    ("state", "text", "tone"),
    [("ok", "Watching", "state-ok"), ("blind", "Blind", "state-bad"),
     ("stale", "Stale", "state-bad"), ("unreachable", "Not answering", "state-bad"),
     ("starting", "Starting", "state-warn"), ("garbage", "Not answering", "state-bad")],
)  # fmt: skip
def test_the_watchdog_card_uses_the_independent_state(state, text, tone):
    vpn = {**VPN_STATUS, "state": "down", "watchdog": {"state": state, "last_poll": "x"}}
    out = smoke("/dashboard", "", {**ANSWERS, "/api/vpn": vpn})
    assert out["nodes"]["status-watchdog-state"]["text"] == text
    assert tone in out["nodes"]["status-watchdog"]["cls"]
    assert "state-bad" in out["nodes"]["status-vpn"]["cls"], "the VPN card stays down"


@needs_node
def test_offline_internet_does_not_make_the_vpn_or_watchdog_unknown():
    vpn = {
        **VPN_STATUS,
        "state": "down",
        "paused": True,
        "internet": {"state": "offline", "checked_at": "2026-11-02T10:00:00Z"},
        "watchdog": {"state": "ok", "last_poll": "2026-11-02T10:00:00Z"},
    }
    out = smoke("/dashboard", "", {**ANSWERS, "/api/vpn": vpn})
    assert out["nodes"]["status-internet-state"]["text"] == "Offline"
    assert "state-bad" in out["nodes"]["status-internet"]["cls"]
    assert "VPN down" in out["nodes"]["status-vpn-state"]["text"]
    assert "state-bad" in out["nodes"]["status-vpn"]["cls"]
    assert out["nodes"]["status-watchdog-state"]["text"] == "Watching"
    assert "state-ok" in out["nodes"]["status-watchdog"]["cls"]


@needs_node
def test_the_alert_summary_counts_unread_alerts_by_severity():
    out = smoke("/dashboard", "", ANSWERS)
    chips = out["nodes"]["dash-alert-counts"]["children"]
    assert ["alert-count error" in chip["cls"] for chip in chips].count(True) == 1
    assert ["alert-count warning" in chip["cls"] for chip in chips].count(True) == 1
    text = out["nodes"]["dash-alert-counts"]["text"]
    assert "1Errors" in text
    assert "1Warnings" in text
    assert "0Notices" in text
    assert "2 unread" in text


@needs_node
def test_dismissing_a_chip_acknowledges_that_alert_and_reloads_the_list():
    out = smoke("/", "", ANSWERS, click="dismiss")
    assert ["POST", "/api/alerts/7/ack"] in out["calls"]
    assert out["calls"].count(["GET", "/api/alerts?limit=50"]) == 2


@needs_node
def test_mark_all_read_posts_once():
    out = smoke("/", "", ANSWERS, click="ack-all")
    assert out["calls"].count(["POST", "/api/alerts/ack-all"]) == 1


@needs_node
def test_retry_on_the_dashboard_uses_the_existing_retry_endpoint_and_reloads():
    out = smoke("/dashboard", "", ANSWERS, click="retry")
    assert ["RETRY", 3] in out["calls"]
    assert out["calls"].count(["GET", "/api/dashboard"]) == 2


@needs_node
def test_the_dashboard_line_for_automatic_updates_is_shown_only_when_there_is_a_status():
    shown = dict(
        DASHBOARD,
        deploy={"deployed": "abc123def456", "result": "deployed", "paused": False, "halted": False},
    )
    out = smoke("/dashboard", "", {**ANSWERS, "/api/dashboard": shown})
    line = out["nodes"]["dash-deploy"]
    assert line["hidden"] is False
    assert line["text"] == "Automatic updates: version abc123def456 \u00b7 last run: updated"
    paused = dict(
        DASHBOARD, deploy={"deployed": "abc", "result": "paused", "paused": True, "halted": False}
    )
    assert (
        "paused"
        in smoke("/dashboard", "", {**ANSWERS, "/api/dashboard": paused})["nodes"]["dash-deploy"][
            "text"
        ]
    )
    halted = dict(
        DASHBOARD, deploy={"deployed": "abc", "result": "halted", "paused": False, "halted": True}
    )
    assert (
        "STOPPED"
        in smoke("/dashboard", "", {**ANSWERS, "/api/dashboard": halted})["nodes"]["dash-deploy"][
            "text"
        ]
    )
    none = dict(DASHBOARD, deploy=None)
    assert (
        smoke("/dashboard", "", {**ANSWERS, "/api/dashboard": none})["nodes"]["dash-deploy"][
            "hidden"
        ]
        is True
    )


# --- the compact search page (#104) -------------------------------------------------------------


def css_rule(selector: str) -> str:
    """The first top-level CSS rule of exactly this selector, braces included."""
    found = re.search(r"^" + re.escape(selector) + r" \{[^}]*\}", CSS, re.M)
    assert found, selector
    return found.group(0)


def touch_css() -> str:
    """The body of the phone / touch-screen media query of the search page."""
    found = re.search(
        r"@media \(max-width: 640px\), \(pointer: coarse\) \{\n(.*?)\n\}\n", CSS, re.S
    )
    assert found, "the touch media query of the search page"
    return found.group(1)


def search_section() -> str:
    return re.search(r'<section id="search".*?</section>', HTML, re.S).group(0)


def test_the_sources_sit_in_a_closed_collapsible_panel_with_a_labelled_button():
    section = search_section()
    button = re.search(r'<button[^>]*id="search-options-toggle"[^>]*>', section, re.S).group(0)
    assert 'type="button"' in button
    assert 'aria-expanded="false"' in button, "closed by default"
    assert 'aria-controls="search-options-panel"' in button
    panel = re.search(r'<fieldset[^>]*id="search-options-panel"[^>]*>', section).group(0)
    assert re.search(r"\bhidden\b", panel), "the panel starts hidden"
    inside = section[section.index(panel) :]
    assert 'id="search-sources"' in inside.split("</fieldset>")[0], "the checkboxes are in it"
    assert 'data-i18n="search.sources"' in section, "the button says only 'Sources' (#157)"
    assert "search-options-summary" not in section, "no count or hint next to it (#157)"
    assert 'class="search-group-toggle ' in button, "plain text with a chevron, not a framed button"
    assert "<legend" not in section, "no divider line over the panel (#157)"


def test_the_source_error_stays_visible_while_the_panel_is_closed():
    """A source list that failed to load must not hide behind the closed panel."""
    section = search_section()
    assert section.index('id="search-sources-error"') < section.index('id="search-options-panel"')


def test_the_options_texts_exist_in_both_languages():
    t = translations(HTML)
    keys = ("search.sources", "search.group_counter", "search.group_counter_more")
    for key in keys:
        assert key in t["de"], key
        assert key in t["en"], key
        assert sorted(re.findall(r"\{(\w+)\}", t["de"][key])) == sorted(
            re.findall(r"\{(\w+)\}", t["en"][key])
        ), key
    assert t["de"]["search.sources"] == "Quellen"
    assert t["en"]["search.sources"] == "Sources"
    assert not [k for k in t["de"] if k.startswith("search.options")], (
        "the count and its texts are gone (#157)"
    )
    assert t["de"]["search.group_counter"] == "{n} von {total}"
    assert t["en"]["search.group_counter"] == "{n} of {total}"
    assert t["de"]["search.group_counter_more"] == "{n} · weitere verfügbar"
    assert t["en"]["search.group_counter_more"] == "{n} · more available"


def test_the_options_arrow_turns_when_the_panel_is_open_and_the_sources_wrap_in_a_row():
    assert re.search(
        r'\.search-options-toggle\[aria-expanded="true"\] \.search-options-arrow::before'
        r" \{[^}]*rotate\(45deg\)",
        CSS,
    )
    sources = css_rule(".search-sources")
    assert "display: flex" in sources, "a row, not one per line"
    assert "flex-wrap: wrap" in sources
    # The animation only runs for people who have not asked for less motion.
    motion = re.search(r"@media \(prefers-reduced-motion: no-preference\) \{[^}]*transition", CSS)
    assert motion


def test_a_hit_row_is_one_compact_line_and_keeps_its_touch_targets():
    row = css_rule(".search-hit-row")
    assert "display: flex" in row
    assert "flex-wrap" not in row, "one line"
    # As high as the ordinary 32 px button it carries (#129).
    assert int(re.search(r"min-height: (\d+)px", row).group(1)) <= 32
    title = css_rule(".search-hit-title")
    for part in ("white-space: nowrap", "overflow: hidden", "text-overflow: ellipsis"):
        assert part in title, part
    download = re.search(r"\.search-hit-row \.search-download \{[^}]*\}", CSS).group(0)
    # Download is the ordinary primary button: no size, padding, font or corner of its own (#129).
    for own in ("min-height", "padding", "font-size", "border-radius"):
        assert own not in download, own
    height = 32
    reach = int(re.search(r"\.search-download-hit::before \{[^}]*inset: -(\d+)px", CSS).group(1))
    assert height + 2 * reach >= 44, (height, reach)
    # The reaches of neighbouring rows overlap, so the real controls sit above them.
    assert "z-index: 2" in download
    assert "z-index: 2" in css_rule(".search-hit-select input")
    assert "z-index: 0" in re.search(r"\.search-download-hit::before \{[^}]*\}", CSS).group(0)
    assert "z-index: 0" in css_rule(".search-hit-select::before")
    assert ".search-hit-row .search-download" not in touch_css(), (
        "the phone size comes from the primary button, not from the row"
    )
    assert "flex-direction: column" in re.search(r"\.search-hit-main \{[^}]*\}", touch_css()).group(
        0
    ), "the meta goes under the title on a phone"


def test_a_source_is_a_plain_section_with_its_load_buttons_at_the_end():
    group = css_rule(".search-group")
    assert "border-top: 1px solid var(--line)" in group
    assert "border: " not in group, "no surrounding frame"
    assert "border-radius" not in group
    assert "background" not in group, "no card fill"
    # #139: no line inside a source, neither above the last row nor between the hits; the header
    # sticks to the top edge on an opaque page background.
    assert "border-top" not in css_rule(".search-group-foot")
    assert "border-bottom" not in css_rule(".search-hit")
    assert "gap: 6px" in css_rule(".search-group-hits"), "hits are separated by spacing"
    head = css_rule(".search-group-head")
    assert "position: sticky" in head
    assert "top: 0" in head
    assert "background: var(--bg)" in head, "the sticky header is opaque"
    assert "border-bottom" not in head
    toggle = css_rule(".search-group-toggle")
    for part in ("border: 0", "background: transparent", "padding: 0"):
        assert part in toggle, part
    build = SEARCH_JS[
        SEARCH_JS.index("function buildGroup") : SEARCH_JS.index("function selectGroup")
    ]
    assert build.index("search-group-hits") < build.index("search-group-foot")
    assert build.index('"search-group-more"') > build.index("search-group-foot")
    assert build.index('"search-group-all"') > build.index("search-group-foot")
    assert "search.group_cancel" in build
    assert 'createElement("progress")' in SEARCH_JS or 'el("progress"' in build

    bulk = css_rule(".search-bulk")
    assert "border-top: 1px solid var(--line)" in bulk
    assert "border: " not in bulk, "no box around the bulk bar"
    assert "border-radius" not in bulk
    assert "background" not in bulk


def test_no_search_frame_has_a_rounded_border_or_a_shadow():
    for selector in (
        ".search-group",
        ".search-bulk",
        ".search-dialog-section",
        ".search-options",
        ".search-sources-panel",
    ):
        rule = css_rule(selector)
        assert "box-shadow" not in rule, selector
        radius = re.search(r"border-radius:\s*(\d+)px", rule)
        if radius is not None:
            assert int(radius.group(1)) <= 4, selector  # at most the focus ring


def test_the_target_and_the_fields_are_not_built_with_the_row():
    """#104, #140: the target list is created by the download dialog, which a click on Download opens."""
    start = SEARCH_JS.index("function buildHit(hit)")
    row = SEARCH_JS[
        start : SEARCH_JS.index(
            "/* ------------------------------------------------------------ the results */"
        )
    ]
    assert 'el("select"' not in row, "no <select> is built with the row"
    assert "openDownload([hit], button)" in row
    assert 'button.setAttribute("aria-haspopup", "dialog")' in row
    assert "buildEditor" not in SEARCH_JS, "the inline editor is gone"
    assert 'el("select", "search-dialog-target")' in SEARCH_DIALOG_JS


# --- the mode switch is as high as a normal button (#129) ---------------------------------------


def test_the_mode_switch_is_as_high_as_a_button_on_a_phone_and_on_a_computer():
    # The 1 px frame counts: the labels are 2 px lower than the 44 px / 32 px buttons.
    label = css_rule(".segmented label")
    assert "min-height: 42px" in label
    computer = re.search(r"@media \(min-width: 521px\) \{\n(.*?)\n\}\n", CSS, re.S).group(1)
    assert re.search(r"\.segmented label \{ min-height: 30px; \}", computer)
    assert re.search(r"button \{ font-size: 14px; min-height: 32px; \}", computer)
    # The chosen segment is the "selected" look of the navigation, not yellow.
    chosen = css_rule(".segmented input:checked + label")
    assert "var(--button)" in chosen
    assert "var(--gold" not in chosen


# --- no focus ring on a status line the script focuses (#129) ------------------------------------


def test_a_status_line_the_script_focuses_shows_no_ring_but_controls_keep_theirs():
    # One rule for every tabindex="-1" target that is no control ...
    found = re.search(r'\[tabindex="-1"\]:not\(button\)[^{]*\{([^}]*)\}', CSS)
    assert found, "the rule for focus targets that are no control"
    assert "outline: none" in found.group(1)
    assert "box-shadow: none" in found.group(1)
    # ... and no ring of their own on the search's status lines.
    assert ".search-status:focus" not in CSS
    assert ".search-bulk-result:focus" not in CSS
    # The controls keep the gold keyboard ring.
    assert "button:focus-visible" in CSS
    assert 'tabindex="-1"' in HTML


# --- the form limits are the server's limits (#125) --------------------------------------------


@needs_node
def test_the_form_limits_are_the_servers_limits():
    """Both sides validate; this is the test that keeps the two sets of numbers the same."""
    from ytp.metadata import MAX_NUMBER, MAX_SEASON_SPEC_LENGTH, MAX_SEASONS, MIN_YEAR
    from ytp.podcast_subscriptions import MAX_BACKFILL as MAX_PODCAST_BACKFILL
    from ytp.subscriptions import MAX_BACKFILL as MAX_CHANNEL_BACKFILL

    for name, expected in [
        ("MIN_YEAR", MIN_YEAR),
        ("MAX_NUMBER", MAX_NUMBER),
        ("MAX_SEASONS", MAX_SEASONS),
        ("MAX_SEASON_SPEC_LENGTH", MAX_SEASON_SPEC_LENGTH),
        ("MAX_CHANNEL_BACKFILL", MAX_CHANNEL_BACKFILL),
        ("MAX_PODCAST_BACKFILL", MAX_PODCAST_BACKFILL),
    ]:
        assert run_node(f"L.{name}") == expected, name


# --- a search result with a thumbnail (#135) -----------------------------------------------------


def test_a_thumbnail_is_16_by_9_a_little_smaller_on_a_phone_and_keeps_its_box_when_it_fails():
    thumb = css_rule(".search-thumb")
    assert "aspect-ratio: 16 / 9" in thumb
    assert "width: 220px" in thumb  # 200 to 240 on a computer
    assert "overflow: hidden" in thumb
    assert "var(--panel)" in thumb, "a picture that fails or is still loading is a neutral box"
    assert "object-fit: cover" in css_rule(".search-thumb img")
    phone = re.search(
        r"@media \(max-width: 520px\) \{\n  \.search-thumb \{ width: (\d+)px; \}", CSS
    )
    assert phone, "the phone's own width"
    assert 120 <= int(phone.group(1)) <= 140
    assert "visibility: hidden" in css_rule(".search-thumb-missing img")


def test_a_poster_is_2_by_3_a_little_smaller_on_a_phone():
    poster = css_rule(".search-thumb.search-thumb-poster")
    assert "aspect-ratio: 2 / 3" in poster
    assert "width: 140px" in poster
    phone = re.search(
        r"@media \(max-width: 520px\) \{\n(?:.*\n)*?  \.search-thumb\.search-thumb-poster \{ width: (\d+)px; \}",
        CSS,
    )
    assert phone, "the poster's own phone width"
    assert int(phone.group(1)) == 96
    assert "object-fit: cover" in css_rule(".search-thumb img")


def test_the_tmdb_attribution_is_a_local_logo_and_a_note_without_a_foreign_request():
    section = search_section()
    assert 'id="search-attribution"' in section
    assert 'src="/static/tmdb-logo.svg"' in section
    assert "themoviedb.org" not in section
    assert "search.attribution_tmdb" in section
    assert '"search.attribution_tmdb"' in HTML


def test_the_download_icon_is_transparent_until_hover_or_focus_and_always_there_on_touch():
    icon = re.search(r"\.search-thumb \.search-thumb-download \{[^}]*\}", CSS).group(0)
    assert "opacity: 0" in icon, "hidden on a computer until the pointer or the focus is there"
    assert "display: none" not in icon, "it stays in the tab order"
    assert "visibility" not in icon
    shown = re.search(
        r"\.search-thumb:hover \.search-thumb-download, \.search-thumb-download:focus-visible,\n"
        r"\.search-thumb-download\[aria-expanded=\"true\"\] \{ opacity: 1; \}",
        CSS,
    )
    assert shown, "hover, keyboard focus and an open editor show it"
    # #139: clearly bigger and centred on the picture.
    assert "width: 48px; height: 48px; min-height: 48px; min-width: 48px" in icon
    assert "top: 50%; left: 50%" in icon
    assert "translate(-50%, -50%)" in icon
    touch = re.search(
        r"@media \(max-width: 520px\), \(pointer: coarse\) \{\n(.*?)\n\}\n", CSS, re.S
    )
    assert touch, "the phone and touch rule of the icon"
    assert "opacity: 1" in touch.group(1)
    assert "min-height: 54px" in touch.group(1)
    assert "left: 50%" not in touch.group(1)
    assert "top: 50%" not in touch.group(1)
    assert "outline: none" not in CSS[CSS.index(".search-thumb .search-thumb-download") :][:600], (
        "the normal focus ring stays"
    )


def test_the_thumbnail_row_uses_the_apps_route_and_never_an_address_of_the_source():
    build = SEARCH_JS[
        SEARCH_JS.index("function buildThumb") : SEARCH_JS.index("function downloadIcon")
    ]
    assert '"/api/search/thumb?source="' in build
    assert 'setAttribute("loading", "lazy")' in build
    assert 'setAttribute("alt", "")' in build
    for foreign in ("http://", "https://", "ytimg", "archive.org", "wikimedia"):
        assert foreign not in build, foreign
    assert "innerHTML" not in SEARCH_JS, "a description and a title are text, never markup"
    assert "hit.thumbnail_url" not in SEARCH_JS, "the page never gets the address"


def test_the_csp_still_allows_only_the_apps_own_pictures(client):
    policy = client.get("/").headers["content-security-policy"]
    assert "img-src 'self';" in policy
    assert "img-src 'self' " not in policy


# --- podcasts in the search (#136) ---------------------------------------------------------------


def test_the_podcast_actions_are_existing_row_buttons_and_no_new_size_or_frame():
    for classes in (
        '"ghost small search-subscribe-button"',
        '"search-group-toggle search-episodes-toggle"',
        '"ghost small search-episodes-more"',
    ):
        assert classes in SEARCH_JS, classes
    # the subscribe buttons open the one download dialog; there is no inline editor any more (#140)
    assert "ctx.openSubscribe(" in SEARCH_JS
    assert "search-confirm" not in SEARCH_JS
    for rule in (
        ".search-subscribe-button",
        ".search-episodes-toggle",
        ".search-episodes-more",
    ):
        for own in ("min-height", "padding", "font-size", "border-radius"):
            body = "".join(re.findall(re.escape(rule) + r" \{[^}]*\}", CSS))
            assert own not in body, (rule, own)


def test_the_episode_list_is_indented_without_a_frame_or_separator_lines():
    episodes = css_rule(".search-episodes")
    assert "border-top" not in episodes, "the list is separated by indentation, not a line (#139)"
    assert "border: " not in episodes
    assert "border-radius" not in episodes
    assert "background" not in episodes
    assert "border-bottom" not in css_rule(".search-episode")
    assert "gap: 6px" in css_rule(".search-episode-list")
    assert 'aria-expanded="true"' in CSS[CSS.index(".search-episodes-toggle[") :][:200]


def test_a_followed_show_says_subscribed_as_high_as_the_button_it_replaces():
    assert "min-height: 32px" in css_rule(".search-subscribed")


def test_the_page_never_builds_a_feed_or_channel_address_for_the_server():
    section = SEARCH_JS[
        SEARCH_JS.index("function attachSubscribe") : SEARCH_JS.index("function buildShow")
    ]
    assert "feed_url" not in section
    assert "channel_id" not in section
    assert '"/api/search/episodes"' in SEARCH_JS
    # the subscription is sent by app.js (the same dialog as the input page), the episode by the dialog
    submit = APP_JS[APP_JS.index("function submitSearchSubscribe") :][:2500]
    assert '"/api/search/subscribe"' in submit
    assert "feed_url" not in submit
    assert "channel_id" not in submit
    assert '"/api/search/episode-download"' in SEARCH_DIALOG_JS
    assert "innerHTML" not in SEARCH_JS
    assert "innerHTML" not in SEARCH_DIALOG_JS
