"""Runs INSIDE the Playwright container (see tests/system/test_c43_browser.py).

    python ui_checks.py http://127.0.0.1:PORT

A real headless Chromium against the real app: the sign-in (#44: a visitor sees only the form, a
wrong password is refused, the cookie is HttpOnly and SameSite=Strict, logout ends the session,
an admin and a user see different tabs), the form creates a job, the navigation and the VPN bar
lead where they say, and the failure modes of issue #43 (scripts that did not load, an update
while the page is open) end in a clear message instead of a silent native submit. Since #79 it
also opens a subscription's Settings window, changes the resolution and check interval, and saves
the server defaults; since #80 it switches the check mode there and saves the smart-mode numbers;
#109 has a slow /api/youtube/options answer arrive after typing and checks that nothing is lost.
Since #95/#96 it also checks the search page: a search shows the hits with a hostile title as
text, a failing source warns next to the others' hits, a hit on a disallowed host has no link,
and downloading a YouTube or a torrent hit makes a job. Since #100 it ticks all hits, downloads
them together through the shared target, and checks the summary next to the one failure. Since
#104 the sources sit in a collapsed options panel, a hit is one compact line (at most 1.3 times as
tall as its checkbox; the target list and the fields open only after "Download"), and every source
is a plain section with a counter and its "load more" buttons at the end. Each check prints its
name; the run goes on after a failure and exits 1 at the end.

The admin (YTP_ADMIN / YTP_ADMIN_PASSWORD) exists when the app starts; the user "alice" is made
by the accounts page in a check below.
"""

from __future__ import annotations

import json
import os
import re
import sys
import traceback

from playwright.sync_api import expect, sync_playwright

BASE = sys.argv[1].rstrip("/")
LINK = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
ADMIN = os.environ.get("YTP_ADMIN", "boss")
ADMIN_PASSWORD = os.environ.get("YTP_ADMIN_PASSWORD", "a long test password")  # a test value
USER = "alice"
USER_PASSWORD = "alice has a long password"  # a test value


def step(text: str) -> None:
    print(f"ok  {text}", flush=True)


def watch(page, label: str, problems: list[str]) -> None:
    """Print every script error, console error, failed request and bad /static/ answer of a page
    the moment it happens, from its very first navigation: a failing check then comes with the
    exact exception (and its line) that explains it."""

    def report(kind: str, text: str) -> None:
        line = f"{kind} [{label}]: {text}"
        problems.append(line)
        print(line, flush=True)

    page.on(
        "pageerror", lambda error: report("PAGE ERROR", f"{error} | {getattr(error, 'stack', '')}")
    )
    page.on(
        "console",
        lambda message: report("CONSOLE ERROR", f"{message.text} @ {message.location}")
        if message.type == "error"
        else None,
    )

    def request_failed(request) -> None:
        # A poll that is still running when the page navigates away is aborted by the browser:
        # that is not a failure of the page.
        if "ERR_ABORTED" not in str(request.failure):
            report("REQUEST FAILED", f"{request.url} {request.failure}")

    page.on("requestfailed", request_failed)
    page.on(
        "response",
        lambda response: report("BAD RESPONSE", f"{response.status} {response.url}")
        if response.status >= 400 and "/static/" in response.url
        else None,
    )


# What runs past the right edge of the screen. An element inside a scroll container (the phone's
# top navigation is `overflow-x: auto`) or a clipping one that itself fits on the screen is not
# listed: it cannot make the page scroll sideways, the user reaches it by scrolling that container.
# `scrollWidth` is the real answer to "does the page scroll sideways"; the list names culprits.
OVERFLOW_PROBE = """
() => {
  const width = window.innerWidth;
  const wide = [];
  const clipped = (el) => {
    for (let up = el.parentElement; up && up !== document.documentElement; up = up.parentElement) {
      const x = getComputedStyle(up).overflowX;
      const fits = up.getBoundingClientRect().right <= width + 1;
      if (['auto', 'scroll', 'hidden', 'clip'].includes(x) && fits) return true;
    }
    return false;
  };
  for (const el of document.querySelectorAll('body *')) {
    const box = el.getBoundingClientRect();
    if (box.width > 0 && box.right > width + 1 && !clipped(el)) {
      const cls = typeof el.className === 'string' ? el.className.replace(/ /g, '.') : '';
      const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (cls ? '.' + cls : '');
      wide.push(name + ' right=' + Math.round(box.right) + ' width=' + Math.round(box.width));
    }
  }
  return {inner: width, scrollWidth: document.documentElement.scrollWidth, wide: wide.slice(0, 12)};
}
"""

CHECKS = []


def fresh_page(ctx, **options):
    """A page in a new browser context (own cookies), not signed in. Not watched: a visitor's
    request for /api/auth/me answers 401, which the browser logs as a console error."""
    return ctx.browser.new_context(locale="en-US", **options).new_page()


def sign_in(page, name, password):
    page.goto(BASE + "/")
    page.fill("#login-user", name)
    page.fill("#login-password", password)
    page.click("#login-submit")
    expect(page.locator("#form")).to_be_visible(timeout=20000)


def signed_in(ctx, name=None, password=None, **options):
    page = fresh_page(ctx, **options)
    sign_in(page, name or ADMIN, password or ADMIN_PASSWORD)
    return page


def check(function):
    """Register a check. Each one prints its name BEFORE it runs, and on failure the exception's
    type and message (never an empty line); the run goes on with the next check."""
    CHECKS.append(function)
    return function


@check
def a_visitor_sees_only_the_sign_in_form_and_nothing_is_asked_of_the_app(ctx):
    page = fresh_page(ctx)
    asked = []
    page.on("request", lambda r: asked.append(r.url) if "/api/" in r.url else None)
    page.goto(BASE + "/")
    expect(page.locator("#login-form")).to_be_visible()
    for hidden in (
        "#form",
        "#topnav",
        "#jobs-mini",
        "#subs-list",
        "#vpn",
        "#vpn-indicator",
        "#account-open",
    ):
        expect(page.locator(hidden)).to_be_hidden()
    page.wait_for_timeout(1500)
    others = [u for u in asked if not u.endswith("/api/auth/me") and not u.endswith("/api/version")]
    assert not others, f"a visitor's page asked the app for: {others}"
    for path in ("/dashboard", "/settings", "/accounts", "/search"):
        page.goto(BASE + path)
        expect(page.locator("#login-form")).to_be_visible()
        expect(page.locator("#dashboard")).to_be_hidden()
        expect(page.locator("#settings")).to_be_hidden()
        expect(page.locator("#search")).to_be_hidden()


@check
def a_wrong_password_is_refused_with_a_message_and_no_cookie(ctx):
    page = fresh_page(ctx)
    page.goto(BASE + "/")
    page.fill("#login-user", ADMIN)
    page.fill("#login-password", "not the password!!")
    page.click("#login-submit")
    expect(page.locator("#login-error")).to_have_text("Wrong name or password.")
    expect(page.locator("#login-form")).to_be_visible()
    assert not [c for c in page.context.cookies() if c["name"] == "ytp_session"]


@check
def too_many_wrong_passwords_are_braked(ctx):
    page = fresh_page(ctx)
    page.goto(BASE + "/")
    for _ in range(5):
        page.fill("#login-user", "mallory")
        page.fill("#login-password", "guessing a password")
        page.click("#login-submit")
        expect(page.locator("#login-error")).to_have_text("Wrong name or password.")
        page.fill("#login-password", "")
    page.fill("#login-user", "mallory")
    page.fill("#login-password", "guessing a password")
    page.click("#login-submit")
    expect(page.locator("#login-error")).to_contain_text("Too many attempts. Please wait")


@check
def the_admin_signs_in_and_the_cookie_is_httponly_and_samesite_strict(ctx):
    page = fresh_page(ctx)
    sign_in(page, ADMIN, ADMIN_PASSWORD)
    expect(page.locator("#login-form")).to_be_hidden()
    expect(page.locator("#account-open")).to_have_text(ADMIN[0].upper())
    (cookie,) = [c for c in page.context.cookies() if c["name"] == "ytp_session"]
    assert cookie["httpOnly"] is True, cookie
    assert cookie["sameSite"] == "Strict", cookie
    assert "ytp_session" not in page.evaluate("document.cookie"), "a script can read the cookie"
    assert len(cookie["value"]) >= 40


@check
def logout_ends_the_session_on_the_server_so_a_copied_cookie_is_dead(ctx):
    page = signed_in(ctx)
    old = next(c["value"] for c in page.context.cookies() if c["name"] == "ytp_session")
    thief = fresh_page(ctx)
    thief.context.add_cookies([{"name": "ytp_session", "value": old, "url": BASE}])
    assert thief.request.get(BASE + "/api/auth/me").status == 200
    page.click("#account-open")
    expect(page.locator("#account-logout")).to_be_visible()
    page.click("#account-logout")
    expect(page.locator("#login-form")).to_be_visible()
    assert thief.request.get(BASE + "/api/auth/me").status == 401, "logout must end the session"
    assert not [c for c in page.context.cookies() if c["name"] == "ytp_session" and c["value"]]


@check
def scripts_start_and_urls_are_versioned(ctx):
    page = ctx.page
    page.goto(BASE + "/")
    expect(page.locator("#js-warning")).to_be_hidden()
    expect(page.locator("#form")).to_be_visible()
    sources = page.eval_on_selector_all("script[src]", "els => els.map(e => e.src)")
    assert sources, "no script on the page"
    assert all(re.search(r"\?v=[0-9a-f]{12}$", s) for s in sources), f"unversioned: {sources}"


@check
def navigation_reads_in_order(ctx):
    expect(
        ctx.page.locator(
            "#topnav > a:visible, #topnav > .nav-group > .nav-group-head > a:visible, "
            "#topnav > button:visible"
        )
    ).to_have_text(["Input", "Search", "Dashboard", "Subscriptions", "Settings", "How to"])
    expect(ctx.page.locator("#nav-input")).to_have_attribute("aria-current", "page")


@check
def the_navigation_groups_expand_and_collapse(ctx):
    page = ctx.page
    page.goto(BASE + "/")
    expect(page.locator("#nav-dashboard-sub")).to_be_hidden()
    expect(page.locator("#nav-dashboard-toggle")).to_have_attribute("aria-expanded", "false")
    page.click("#nav-dashboard-toggle")
    expect(page.locator("#nav-dashboard-sub")).to_be_visible()
    expect(page.locator("#nav-dashboard-toggle")).to_have_attribute("aria-expanded", "true")
    page.click("#nav-dashboard-toggle")
    expect(page.locator("#nav-dashboard-sub")).to_be_hidden()
    expect(page.locator("#nav-dashboard-toggle")).to_have_attribute("aria-expanded", "false")
    page.click("#nav-dashboard")
    expect(page).to_have_url(re.compile(r"/dashboard$"))
    expect(page.locator("#nav-dashboard-sub")).to_be_visible()
    expect(page.locator("#nav-dashboard-toggle")).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#dash-tab-overview")).to_have_attribute("aria-current", "page")
    page.goto(BASE + "/")  # leave the shared page on the form for the checks after this one


@check
def a_deep_link_expands_its_navigation_group_and_the_tab_rows_are_gone(ctx):
    page = ctx.page
    page.goto(BASE + "/dashboard#jobs")
    expect(page.locator("#nav-dashboard-sub")).to_be_visible()
    expect(page.locator("#nav-dashboard-toggle")).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#dash-tab-jobs")).to_have_attribute("aria-current", "page")
    page.goto(BASE + "/settings#experimental")
    expect(page.locator("#nav-settings-sub")).to_be_visible()
    expect(page.locator("#nav-settings-toggle")).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#settings-tab-experimental")).to_have_attribute("aria-current", "page")
    expect(page.locator("#dash-tabs")).to_have_count(0)
    expect(page.locator("#settings-tabs")).to_have_count(0)
    page.goto(BASE + "/")  # leave the shared page on the form for the checks after this one


@check
def a_youtube_link_becomes_a_job(ctx):
    page = ctx.page
    page.goto(BASE + "/")
    page.fill("#link", LINK)
    expect(page.locator("#f-yt-title")).not_to_have_value("", timeout=20000)
    page.click("#submit")
    expect(page.locator("#result")).to_contain_text("Job #", timeout=20000)
    assert len(page.request.get(BASE + "/api/jobs").json()["jobs"]) == 1
    # the input page has one line about the downloads, the jobs themselves are on the dashboard
    expect(page.locator("#jobs-mini-text")).not_to_have_text("", timeout=15000)
    assert "link=" not in page.url, f"the link went into the address: {page.url}"
    assert page.url.rstrip("/") == BASE, f"the address changed: {page.url}"


@check
def the_dashboard_tab_opens_the_dashboard(ctx):
    page = ctx.page
    page.goto(BASE + "/")
    page.click("#nav-dashboard")
    expect(page).to_have_url(re.compile(r"/dashboard$"))
    expect(page.locator("#dashboard")).to_be_visible()
    expect(page.locator("#nav-dashboard")).to_have_class(re.compile("nav-group-current"))
    expect(page.locator("#nav-dashboard-toggle")).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#dash-tab-overview")).to_have_attribute("aria-current", "page")
    expect(page.locator("#status-internet-state")).not_to_be_empty(timeout=15000)
    page.click("#dash-tab-jobs")
    expect(page).to_have_url(re.compile(r"/dashboard#jobs$"))
    expect(page.locator("#dash-jobs-view")).to_be_visible()
    expect(page.locator("#dash-recent-list li, #dash-active-list li").first).to_be_visible(
        timeout=15000
    )


@check
def the_vpn_bar_opens_the_vpn_part_from_the_dashboard(ctx):
    page = ctx.page
    page.click("#vpn-indicator")
    expect(page).to_have_url(re.compile(r"/dashboard#vpn$"))
    expect(page.locator("#dash-vpn")).to_be_in_viewport()
    expect(page.locator("#dash-vpn-now")).not_to_be_empty()
    expect(page.locator("#dash-tab-vpn")).to_have_attribute("aria-current", "page")


@check
def the_vpn_bar_works_from_the_input_page_too(ctx):
    ctx.page.goto(BASE + "/")
    ctx.page.click("#vpn-indicator")
    expect(ctx.page).to_have_url(re.compile(r"/dashboard#vpn$"))


@check
def subscriptions_scrolls_and_the_guide_opens_and_closes(ctx):
    page = ctx.page
    page.click("#nav-subs")
    expect(page).to_have_url(re.compile(r"/#subscriptions$"))
    expect(page.locator("#subscriptions")).to_be_in_viewport()
    # a view for managing them: no form, no downloads line, and the tab is the current one
    expect(page.locator("#form")).to_be_hidden()
    expect(page.locator("#jobs-mini")).to_be_hidden()
    expect(page.locator("#subscriptions input")).to_have_count(0)
    expect(page.locator("#nav-subs")).to_have_attribute("aria-current", "page")
    page.click("#nav-input")
    expect(page.locator("#form")).to_be_visible()
    expect(page.locator("#subscriptions")).to_be_hidden()
    page.click("#nav-subs")
    page.click("#howto-open")
    expect(page.locator("#howto")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#howto")).to_be_hidden()


@check
def the_subscription_settings_window_saves_resolution_and_check_interval(ctx):
    page = ctx.page
    page.goto(BASE + "/#subscriptions")
    row = page.locator("#subs-youtube-list li", has_text="Blender")
    expect(row).to_be_visible(timeout=15000)
    # the poll is switched off in this app (.env): that is what "server default" means here
    expect(row).to_contain_text("Server default (paused)")
    expect(row.locator("select")).to_have_count(0)  # the inline resolution row is gone
    button = row.get_by_role("button", name="Settings")
    button.click()
    dialog = page.locator("#sub-settings")
    expect(dialog).to_be_visible()
    expect(page.locator("#sub-settings-resolution")).to_be_focused()
    expect(page.locator("body")).to_have_class(re.compile(r"\bmodal-open\b"))
    # Esc closes it and the focus goes back to the button
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(button).to_be_focused()
    expect(page.locator("body")).not_to_have_class(re.compile(r"\bmodal-open\b"))
    # the Close button too
    button.click()
    expect(page.locator("#sub-settings-resolution")).to_be_focused()  # the window is built and open
    page.click("#sub-settings-close")
    expect(dialog).to_be_hidden()
    expect(button).to_be_focused()
    # change the resolution and the interval and save
    button.click()
    expect(page.locator("#sub-settings-resolution")).to_be_focused()
    page.select_option("#sub-settings-resolution", "480")
    page.select_option("#sub-settings-interval", "120")
    page.select_option("#sub-settings-at-mode", "time")
    page.fill("#sub-settings-at", "06:00")
    page.click("#sub-settings-save")
    expect(dialog).to_be_hidden()
    expect(row).to_contain_text("every 2 h")
    expect(row).to_contain_text("from 06:00")
    expect(row).to_contain_text("The settings were saved.")
    expect(button).to_be_focused()  # the list was rebuilt: the focus came back to the new button
    # a value the page refuses is shown inside the window, which stays open
    button.click()
    expect(page.locator("#sub-settings-resolution")).to_be_focused()
    page.select_option("#sub-settings-interval", "custom")
    expect(page.locator("#sub-settings-minutes")).to_be_visible()  # wait for the state, not a time
    page.fill("#sub-settings-minutes", "5")
    page.click("#sub-settings-save")
    expect(page.locator("#sub-settings-error")).to_contain_text("15 to 1440")
    expect(dialog).to_be_visible()
    page.click("#sub-settings-cancel")
    expect(dialog).to_be_hidden()


@check
def the_admin_saves_the_server_defaults_on_the_settings_page(ctx):
    page = ctx.page
    page.goto(BASE + "/settings#subscriptions")
    expect(page.locator("#server-defaults")).to_be_visible(timeout=15000)
    page.select_option("#sd-channel-interval", "60")
    page.select_option("#sd-podcast-interval", "360")
    page.click("#sd-save")
    expect(page.locator("#sd-result")).to_have_text("The server defaults were saved.")
    page.reload()
    expect(page.locator("#sd-channel-interval")).to_have_value("60")
    expect(page.locator("#sd-podcast-interval")).to_have_value("360")


@check
def the_subscription_settings_window_saves_the_check_mode(ctx):
    """#80: the Settings window offers smart/fixed, says what smart learned, and saves the mode;
    the row's summary follows it (smart vs the plain interval)."""
    page = ctx.page
    page.goto(BASE + "/#subscriptions")
    row = page.locator("#subs-youtube-list li", has_text="Blender")
    expect(row).to_be_visible(timeout=15000)
    # the server default is smart; nothing is learned yet, so it falls back to the interval
    expect(row).to_contain_text("Checks: smart, still learning: every 2 h")
    button = row.get_by_role("button", name="Settings")
    button.click()
    expect(page.locator("#sub-settings-mode")).to_be_visible()
    assert page.input_value("#sub-settings-mode") == "", "following the server default"
    expect(page.locator("#sub-settings-mode")).to_contain_text("Server default (smart)")
    expect(page.locator("#sub-settings-mode")).to_contain_text("Fixed: interval and check time")
    expect(page.locator("#sub-settings-learned")).to_contain_text("Not enough regular uploads yet")
    page.select_option("#sub-settings-mode", "fixed")
    page.click("#sub-settings-save")
    expect(page.locator("#sub-settings")).to_be_hidden()
    expect(row).to_contain_text("Checks: every 2 h")
    expect(row).not_to_contain_text("smart, still learning")
    # back to the server default (smart)
    button.click()
    expect(page.locator("#sub-settings-mode")).to_have_value("fixed")
    page.select_option("#sub-settings-mode", "")
    page.click("#sub-settings-save")
    expect(page.locator("#sub-settings")).to_be_hidden()
    expect(row).to_contain_text("Checks: smart, still learning: every 2 h")


@check
def the_admin_sets_the_smart_check_numbers(ctx):
    """#80: the four numbers are admin-adjustable; a value outside its range is refused in the
    page, a valid one is saved and survives a reload."""
    page = ctx.page
    page.goto(BASE + "/settings#experimental")
    expect(page.locator("#smart-settings")).to_be_visible(timeout=15000)
    expect(page.locator("#sd-mode")).to_have_value("smart")
    for name, value in (
        ("smart_before_minutes", "10"),
        ("smart_after_minutes", "60"),
        ("smart_step_minutes", "5"),
        ("smart_base_minutes", "360"),
    ):
        expect(page.locator(f"#sd-{name}")).to_have_value(value)
    page.fill("#sd-smart_before_minutes", "61")
    page.click("#sd-smart-save")
    expect(page.locator("#sd-smart-result")).to_contain_text("0 to 60")
    page.fill("#sd-smart_before_minutes", "10")
    page.fill("#sd-smart_after_minutes", "90")
    page.fill("#sd-smart_step_minutes", "10")
    page.fill("#sd-smart_base_minutes", "240")
    page.click("#sd-smart-save")
    expect(page.locator("#sd-smart-result")).to_have_text("Smart mode was saved.")
    page.reload()
    expect(page.locator("#sd-mode")).to_have_value("smart")
    for name, value in (
        ("smart_before_minutes", "10"),
        ("smart_after_minutes", "90"),
        ("smart_step_minutes", "10"),
        ("smart_base_minutes", "240"),
    ):
        expect(page.locator(f"#sd-{name}")).to_have_value(value)


LATE_OPTIONS = {
    "max_height": 1080,
    "choices": [0, 2160, 1440, 1080, 720, 480, 360],
    "can_choose": True,
}


def held_options(browser):
    """A fresh signed-in page whose /api/youtube/options answer is held back (route list).

    The caller releases it after typing, then checks that the answer did not wipe anything
    (#109 review: a slow answer used to re-render the panel and the Settings window)."""
    page = browser.new_context(locale="en-US").new_page()
    login = page.request.post(
        BASE + "/api/auth/login", data={"username": ADMIN, "password": ADMIN_PASSWORD}
    )
    assert login.status == 200, f"the admin could not sign in: {login.status}"
    held = []
    page.route("**/api/youtube/options*", lambda route: held.append(route))
    return page, held


def release_options(page, held):
    page.wait_for_timeout(200)  # let the browser dispatch the held request to its handler
    assert held, "the page did not ask for the resolution options"
    for route in held:
        route.fulfill(status=200, content_type="application/json", body=json.dumps(LATE_OPTIONS))


@check
def late_resolution_choices_keep_the_admin_panels_typed_values(ctx):
    """#109 review: the /api/youtube/options answer refills only the resolution selects.

    It used to re-render the admin panel; on a slow load that wiped the four smart numbers an
    admin had just typed (and this check failed on the VM). Deterministic: the answer is held
    until after the typing, then released."""
    page, held = held_options(ctx.browser)
    watch(page, "late-options-admin", ctx.problems)
    try:
        page.goto(BASE + "/settings#subscriptions")
        expect(page.locator("#sd-channel-interval")).to_be_visible(timeout=20000)
        page.select_option("#sd-channel-interval", "120")
        page.click("#settings-tab-experimental")
        expect(page.locator("#sd-smart_before_minutes")).to_be_visible()
        page.fill("#sd-smart_before_minutes", "61")  # typed before the answer arrives
        release_options(page, held)
        expect(page.locator("#sd-resolution option[value='480']")).to_have_count(1)
        expect(page.locator("#sd-channel-interval")).to_have_value("120")
        expect(page.locator("#sd-smart_before_minutes")).to_have_value("61")  # not wiped
        page.click("#settings-tab-subscriptions")
        page.select_option("#sd-resolution", "480")
        page.click("#sd-save")
        expect(page.locator("#sd-result")).to_have_text("The server defaults were saved.")
        page.click("#settings-tab-experimental")
        page.fill("#sd-smart_before_minutes", "15")
        page.fill("#sd-smart_after_minutes", "90")
        page.fill("#sd-smart_step_minutes", "10")
        page.fill("#sd-smart_base_minutes", "240")
        page.click("#sd-smart-save")
        expect(page.locator("#sd-smart-result")).to_have_text("Smart mode was saved.")
        page.unroute("**/api/youtube/options*")
        page.reload()
        for name, value in (
            ("smart_before_minutes", "15"),
            ("smart_after_minutes", "90"),
            ("smart_step_minutes", "10"),
            ("smart_base_minutes", "240"),
        ):
            expect(page.locator(f"#sd-{name}")).to_have_value(value)
        page.click("#settings-tab-subscriptions")
        expect(page.locator("#sd-channel-interval")).to_have_value("120")
        expect(page.locator("#sd-resolution")).to_have_value("480")
    finally:
        page.context.close()


@check
def late_resolution_choices_keep_the_settings_windows_typed_values(ctx):
    """#109 review: an open Settings window keeps its interval, start time and mode too."""
    page, held = held_options(ctx.browser)
    watch(page, "late-options-window", ctx.problems)
    try:
        page.goto(BASE + "/#subscriptions")
        row = page.locator("#subs-youtube-list li", has_text="Blender")
        expect(row).to_be_visible(timeout=20000)
        row.get_by_role("button", name="Settings").click()
        expect(page.locator("#sub-settings-mode")).to_be_visible(timeout=20000)
        page.select_option("#sub-settings-interval", "custom")
        page.fill("#sub-settings-minutes", "90")
        page.select_option("#sub-settings-at-mode", "time")
        page.fill("#sub-settings-at", "07:30")
        page.select_option("#sub-settings-mode", "fixed")
        release_options(page, held)
        expect(page.locator("#sub-settings-resolution option[value='480']")).to_have_count(1)
        expect(page.locator("#sub-settings-interval")).to_have_value("custom")
        expect(page.locator("#sub-settings-minutes")).to_have_value("90")
        expect(page.locator("#sub-settings-at-mode")).to_have_value("time")
        expect(page.locator("#sub-settings-at")).to_have_value("07:30")
        expect(page.locator("#sub-settings-mode")).to_have_value("fixed")
        page.click("#sub-settings-save")
        expect(page.locator("#sub-settings")).to_be_hidden()
        expect(row).to_contain_text("every 90 min")
        expect(row).to_contain_text("from 07:30")
    finally:
        page.context.close()


@check
def on_a_phone_the_navigation_is_touchable_and_the_page_does_not_scroll_sideways(ctx):
    options = {"viewport": {"width": 360, "height": 740}, "has_touch": True}
    visitor = fresh_page(ctx, **options)
    visitor.goto(BASE + "/")
    expect(visitor.locator("#login-form")).to_be_visible()
    probe = visitor.evaluate(OVERFLOW_PROBE)
    assert probe["scrollWidth"] <= probe["inner"] + 1, f"the sign-in scrolls sideways: {probe}"
    phone = signed_in(ctx, **options)
    watch(phone, "phone", ctx.problems)
    phone.goto(BASE + "/")
    expect(phone.locator("#topnav")).to_be_hidden()
    menu = phone.locator("#menu-open")
    expect(menu).to_be_visible()
    assert menu.bounding_box()["height"] >= 44, "the menu button is too small to touch"
    menu.tap()
    expect(phone.locator("#topnav")).to_be_visible()
    expect(menu).to_have_attribute("aria-expanded", "true")
    for item in phone.locator("#topnav a:visible, #topnav button:visible").all():
        box = item.bounding_box()
        assert box, "an item of the navigation has no box"
        assert box["height"] >= 44, f"too small to touch: {box}"
    phone.locator("#nav-dashboard").tap()
    expect(phone).to_have_url(re.compile(r"/dashboard$"))
    expect(phone.locator("#topnav")).to_be_hidden()
    expect(menu).to_have_attribute("aria-expanded", "false")
    for path in ("/", "/#subscriptions", "/search", "/dashboard", "/settings", "/accounts"):
        phone.goto(BASE + path)
        phone.wait_for_load_state()
        probe = phone.evaluate(OVERFLOW_PROBE)
        assert probe["scrollWidth"] <= probe["inner"] + 1, (
            f"{path} scrolls sideways on a phone: {probe}"
        )


@check
def without_its_scripts_the_form_warns_and_ends_on_the_reload_page(ctx):
    broken = fresh_page(ctx)
    broken.route("**/static/app.js*", lambda route: route.abort())
    broken.goto(BASE + "/")
    expect(broken.locator("#js-warning")).to_be_visible()
    # Without its scripts the page does not know who is signed in, so the form stays hidden; a
    # submit that gets through anyway (here: by script) must still end on the reload page.
    expect(broken.locator("#form")).to_be_hidden()
    broken.evaluate("document.getElementById('form').requestSubmit()")
    broken.wait_for_url("**/reload-needed", timeout=15000)
    assert "link=" not in broken.url, f"the link is in the address: {broken.url}"
    body = broken.content().lower()
    assert "reload" in body, f"the reload page does not say reload: {body[:300]}"
    jobs = ctx.page.request.get(BASE + "/api/jobs").json()["jobs"]
    assert len(jobs) == 1, f"the native submit made a job: {jobs}"


@check
def a_new_server_version_makes_the_open_page_offer_a_reload(ctx):
    stale = signed_in(ctx)
    watch(stale, "stale", ctx.problems)
    stale.route(
        "**/api/version",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"version": "000000000000"}'
        ),
    )
    stale.goto(BASE + "/")
    expect(stale.locator("#update-banner")).to_be_visible(timeout=15000)


@check
def a_failed_youtube_lookup_says_why_and_channel_and_title_can_be_typed(ctx):
    page = signed_in(ctx)
    # (not watched: the browser logs the 502 we stage here as a console error, on purpose)
    page.route(
        "**/api/youtube/probe",
        lambda route: route.fulfill(
            status=502,
            content_type="application/json",
            body='{"detail": "YouTube wants proof", "kind": "bot_check"}',
        ),
    )
    page.goto(BASE + "/")
    page.fill("#link", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    status = page.locator("#probe-status")
    expect(status).to_contain_text("not a bot", timeout=15000)
    expect(status).to_contain_text("You can enter channel and title yourself.")
    expect(page.locator("#f-channel")).to_be_editable()
    page.fill("#f-channel", "Rick")
    page.fill("#f-yt-title", "Never")
    page.click("#submit")
    expect(page.locator("#result")).to_contain_text("Job #", timeout=20000)
    assert len(page.request.get(BASE + "/api/jobs").json()["jobs"]) == 2


@check
def the_admin_makes_an_account_on_the_settings_page(ctx):
    page = ctx.page
    page.click("#nav-settings")
    expect(page).to_have_url(re.compile(r"/settings$"))
    expect(page.locator("#settings")).to_be_visible()
    expect(page.locator("#nav-settings")).to_have_class(re.compile("nav-group-current"))
    expect(page.locator("#nav-settings-toggle")).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#settings-tab-account")).to_have_attribute("aria-current", "page")
    page.click("#settings-tab-users")
    expect(page.locator("#settings-users")).to_be_visible()
    expect(page.locator("#accounts-list li")).to_have_count(1, timeout=15000)
    page.fill("#accounts-name", USER)
    page.fill("#accounts-password", USER_PASSWORD)
    page.select_option("#accounts-role", "user")
    page.click("#accounts-add")
    expect(page.locator("#accounts-result")).to_have_text(f'Account "{USER}" created.')
    expect(page.locator("#accounts-list li")).to_have_count(2, timeout=15000)
    expect(page.locator("#accounts-list")).to_contain_text(USER)


@check
def a_user_sees_other_tabs_than_the_admin_and_none_of_the_admins_jobs(ctx):
    page = signed_in(ctx, USER, USER_PASSWORD)
    expect(
        page.locator(
            "#topnav > a:visible, #topnav > .nav-group > .nav-group-head > a:visible, "
            "#topnav > button:visible"
        )
    ).to_have_text(["Input", "Search", "Dashboard", "Subscriptions", "Settings", "How to"])
    expect(page.locator("#nav-settings")).to_be_visible()
    expect(page.locator("#settings-tab-users")).to_be_hidden()
    expect(page.locator("#account-open")).to_have_text(USER[0].upper())
    expect(page.locator("#alert-strip")).to_be_hidden()
    expect(page.locator("#jobs-mini-text")).to_have_text("nothing running right now", timeout=15000)
    assert page.request.get(BASE + "/api/jobs").json()["jobs"] == []
    page.goto(BASE + "/dashboard")
    expect(page.locator("#dashboard")).to_be_visible()
    expect(page.locator("#dash-tab-alerts")).to_be_hidden()
    page.click("#dash-tab-vpn")
    expect(page.locator("#dash-vpn")).to_be_visible()
    expect(page.locator("#dash-storage")).to_be_hidden()
    expect(page.locator("#dash-vpn-list")).to_be_hidden()
    expect(page.locator("#dash-error")).to_have_text("")
    page.goto(BASE + "/accounts")
    expect(page).to_have_url(BASE + "/accounts")
    expect(page.locator("#settings-account")).to_be_visible()
    expect(page.locator("#settings-users")).to_be_hidden()
    assert page.request.get(BASE + "/api/accounts").status == 403
    assert page.request.get(BASE + "/api/alerts").status == 403
    expect(page.locator("#account-open")).to_have_text(USER[0].upper())


@check
def the_navigation_shows_search_and_the_page_sets_aria_current(ctx):
    """#96: the new entry reads "Search" and /search is the current tab."""
    page = ctx.page
    page.goto(BASE + "/")
    expect(page.locator("#nav-search")).to_have_text("Search")
    page.click("#nav-search")
    expect(page).to_have_url(re.compile(r"/search$"))
    expect(page.locator("#search")).to_be_visible()
    expect(page.locator("#nav-search")).to_have_attribute("aria-current", "page")
    expect(page.locator("#search-results")).to_have_attribute("aria-busy", "false")


SEARCH_QUERY = "bunny"


def open_search_options(page):
    """Open the collapsed "Search options" panel (the source checkboxes are inside it, #104)."""
    toggle = page.locator("#search-options-toggle")
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#search-options-panel")).to_be_visible()


def run_search(page):
    """Type the query, press Enter and wait for the three fake hits and the slow source."""
    expect(page.locator("#search-sources input[type=checkbox]")).to_have_count(5, timeout=20000)
    page.fill("#search-query", SEARCH_QUERY)
    page.press("#search-query", "Enter")
    expect(page.locator("#search-results li")).to_have_count(3, timeout=20000)
    expect(page.locator("#search-status")).to_be_focused()


@check
def a_search_shows_the_hits_escaped_with_the_failing_source_warned(ctx):
    """#96: a hostile title stays text, a disallowed host gets no link, a timeout is a warning."""
    page = ctx.page
    page.goto(BASE + "/search")
    expect(page.locator("#search-sources input[type=checkbox]")).to_have_count(5, timeout=20000)
    # The sources are in a panel that is closed at first; the summary says how many are on (#104).
    expect(page.locator("#search-options-toggle")).to_have_attribute("aria-expanded", "false")
    expect(page.locator("#search-options-panel")).to_be_hidden()
    expect(page.locator("#search-options-summary")).to_have_text("4 sources")
    open_search_options(page)
    # The disabled source is greyed out and the other four are offered.
    assert page.locator("#search-sources input:disabled").count() == 1
    assert page.locator("#search-sources input:checked").count() == 4
    run_search(page)
    expect(page.locator("#search-results")).to_contain_text("<img src=x onerror=alert(1)>")
    expect(page.locator("#search-results img")).to_have_count(0)
    expect(page.locator("#search-results")).not_to_contain_text("Licence")
    expect(page.locator("#search-group-archive-count")).to_have_text("3")
    expect(page.locator("#search-group-slow-warning")).to_be_visible()
    expect(page.locator("#search-group-slow-warning")).to_contain_text("Slow")
    # The hit on evil.example has no link; the one on archive.example has a safe one.
    refused = page.locator("#search-results li", has_text="Blender Open Movie")
    expect(refused.locator("a.search-hit-link")).to_have_count(0)
    allowed = page.locator("#search-results li", has_text="Big Buck Bunny")
    expect(allowed.locator("a.search-hit-link")).to_have_count(1)
    expect(allowed.locator("a.search-hit-link")).to_have_attribute("rel", "noopener noreferrer")
    expect(allowed.locator("a.search-hit-link")).to_have_attribute(
        "href", "https://archive.example/item/magnet1"
    )


def start_download(page, title: str):
    """Open a hit's prefilled metadata fields and send them (the two-step Download)."""
    row = page.locator("#search-results li", has_text=title)
    row.locator("button.search-download").click()
    expect(row.locator(".search-hit-editor")).to_be_visible()
    row.locator("button.search-confirm").click()
    expect(row.locator(".search-hit-result")).to_contain_text("job #", timeout=20000)
    return row


@check
def selected_hits_are_downloaded_together_with_a_summary(ctx):
    """#100: three hits ticked, one fails; two jobs and the summary."""
    page = ctx.page
    page.goto(BASE + "/search")
    run_search(page)
    page.click("#search-select-all")
    expect(page.locator("#search-selection-count")).to_have_text("3 selected")
    expect(page.locator("#search-bulk-download")).to_have_text("Download selected (3)")
    page.select_option("#search-bulk-target", "music")
    page.fill("#search-bulk-field-album", "Shared Album")
    page.click("#search-bulk-download")
    expect(page.locator("#search-bulk-result")).to_contain_text("2 queued", timeout=20000)
    expect(page.locator("#search-bulk-result")).to_contain_text("1 failed")
    assert page.locator("#search-results .search-hit-result", has_text="job #").count() == 2
    # The failing hit is the point of this check: its 502 is an expected console entry, not a
    # page error. Remove it before the final "no problems" check.
    ctx.problems[:] = [
        problem
        for problem in ctx.problems
        if not ("/api/search/download" in problem and "502" in problem)
    ]


@check
def unnumbered_mediathek_episodes_are_numbered_in_date_order_and_shown_before_sending(ctx):
    """#101: a season of Mediathek hits without numbers: the missing number is named, the
    numbering fills each hit's own fields (oldest episode first), and the jobs carry E01-E03."""
    page = ctx.page
    page.goto(BASE + "/search")
    expect(page.locator("#search-sources input[type=checkbox]")).to_have_count(5, timeout=20000)
    open_search_options(page)
    page.uncheck("#search-sources input[value=archive]")
    page.uncheck("#search-sources input[value=slow]")
    page.fill("#search-query", "mediathek")
    page.press("#search-query", "Enter")
    expect(page.locator("#search-results li")).to_have_count(3, timeout=20000)
    page.click("#search-select-all")
    page.select_option("#search-bulk-target", "series")
    expect(page.locator("#search-bulk-number")).to_be_visible()
    # Nothing numbered yet: sending names the hit and says why, and the buttons stay usable.
    page.click("#search-bulk-download")
    result = page.locator("#search-bulk-result")
    expect(result).to_contain_text("Every Mediathek episode needs a number")
    expect(result).to_contain_text("Der Anfang")
    page.click(".search-cancel")
    expect(page.locator("#search-bulk-download")).to_be_enabled()
    expect(page.locator("#search-bulk-number-apply")).to_be_enabled()
    page.click("#search-bulk-number-apply")
    expect(page.locator("#search-bulk-result")).to_contain_text("Numbered 3 episodes (1 to 3)")
    numbers = {}
    for title in ("Der Anfang", "Die Mitte", "Das Finale"):
        row = page.locator("#search-results li", has_text=title)
        expect(row.locator(".search-hit-editor")).to_be_visible()
        expect(row.locator(".search-hit-editor label").nth(2)).to_have_text("Episode (number)")
        numbers[title] = row.locator(".search-hit-editor input").nth(2).input_value()
    assert numbers == {"Der Anfang": "1", "Die Mitte": "2", "Das Finale": "3"}, numbers
    page.click("#search-bulk-download")
    expect(page.locator("#search-bulk-result")).to_contain_text("3 queued", timeout=20000)
    assert page.locator("#search-results .search-hit-result", has_text="job #").count() == 3
    jobs = page.request.get(BASE + "/api/jobs").json()["jobs"]
    labels = sorted(job["label"] for job in jobs if job["type"] == "direct")
    assert labels == [
        "Direct - Die Serie S01E01",
        "Direct - Die Serie S01E02",
        "Direct - Die Serie S01E03",
    ], labels


@check
def a_source_with_120_hits_loads_all_of_them_into_its_group_and_select_all_takes_them(ctx):
    """#102: 50 hits first, then "Load all" (page after page, paced by the source's rate limit);
    the group holds 120 and "Select all" says 120."""
    page = ctx.page
    page.goto(BASE + "/search")
    expect(page.locator("#search-sources input[type=checkbox]")).to_have_count(5, timeout=20000)
    open_search_options(page)
    expect(page.locator("#search-options-summary")).to_be_hidden()
    page.uncheck("#search-sources input[value=archive]")
    page.uncheck("#search-sources input[value=slow]")
    page.click("#search-options-toggle")
    expect(page.locator("#search-options-summary")).to_have_text("2 sources")
    page.fill("#search-query", "viele")
    page.press("#search-query", "Enter")
    hits = page.locator("#search-group-many-hits li")
    expect(hits).to_have_count(50, timeout=20000)
    expect(page.locator("#search-group-many-count")).to_have_text("50 of 120")
    # The load buttons are at the end of the source's section, below its hits (#104).
    more = page.locator("#search-group-many .search-group-foot #search-group-many-more")
    expect(more).to_be_visible()
    assert more.bounding_box()["y"] > hits.last.bounding_box()["y"], "load more sits below the hits"
    assert page.locator(".search-group-head #search-group-many-more").count() == 0
    page.click("#search-group-many-more")
    expect(hits).to_have_count(100, timeout=20000)
    expect(page.locator("#search-group-many-count")).to_have_text("100 of 120")
    progress = page.locator("#search-group-many .search-group-progress")
    expect(progress).to_have_attribute("value", "100")
    page.click("#search-group-many-all")
    expect(hits).to_have_count(120, timeout=30000)
    expect(page.locator("#search-group-many-count")).to_have_text("120 of 120")
    expect(page.locator("#search-group-many-status")).to_contain_text("All 120 hits loaded")
    expect(page.locator("#search-group-many-all")).to_be_hidden()
    page.click("#search-select-all")
    expect(page.locator("#search-selection-count")).to_have_text("120 selected")


@check
def the_options_panel_works_with_the_keyboard_and_lays_the_sources_out_in_a_row(ctx):
    """#104: the panel opens and closes with Enter and Space, `aria-expanded` follows, and on a
    computer the source checkboxes sit side by side (a wrapping row, not one per line)."""
    page = ctx.page
    page.goto(BASE + "/search")
    toggle = page.locator("#search-options-toggle")
    expect(page.locator("#search-sources input[type=checkbox]")).to_have_count(5, timeout=20000)
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.focus()
    page.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#search-options-panel")).to_be_visible()
    labels = page.locator("#search-sources label")
    first, second, third = (labels.nth(i).bounding_box() for i in range(3))
    assert abs(first["y"] - second["y"]) < 2, f"the sources are one per line: {first} {second}"
    assert abs(second["y"] - third["y"]) < 2, f"the sources are one per line: {second} {third}"
    assert first["x"] < second["x"] < third["x"]
    page.keyboard.press("Space")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(page.locator("#search-options-panel")).to_be_hidden()
    arrow = (
        "() => getComputedStyle(document.querySelector('.search-options-arrow'), '::before')"
        ".transform"
    )
    closed = page.evaluate(arrow)
    toggle.click()
    # The arrow turns with a short transition (unless the person asked for less motion), so the
    # first frame after the click still shows the old value: poll from here until it differs, for
    # up to 5 seconds. (page.wait_for_function would fall back to evaluating a string in the page,
    # which the app's CSP forbids.)
    turned = False
    for _ in range(50):
        if page.evaluate(arrow) != closed:
            turned = True
            break
        page.wait_for_timeout(100)
    assert turned, "the arrow turns when the panel is open"


@check
def a_hit_row_is_one_line_at_most_a_third_taller_than_its_checkbox(ctx):
    """#104: on a computer the row is at most 1.3 times as tall as its checkbox; the title is one
    line, Download stays visible, and the target list and the fields appear only after a click."""
    page = ctx.page
    page.goto(BASE + "/search")
    run_search(page)
    rows = page.locator("#search-results li.search-hit")
    assert rows.count() == 3
    for index in range(rows.count()):
        row = rows.nth(index)
        row_height = row.bounding_box()["height"]
        box_height = row.locator("input.search-select").bounding_box()["height"]
        title = row.locator(".search-hit-title").bounding_box()["height"]
        assert row_height <= box_height * 1.3, (
            f"row {index}: {row_height}px, checkbox {box_height}px"
        )
        assert title < 24, f"row {index}: the title wraps ({title}px)"
        expect(row.locator("button.search-download")).to_be_visible()
        expect(row.locator("select.search-target")).to_have_count(0)
        expect(row.locator(".search-hit-editor")).to_be_hidden()
    row = page.locator("#search-results li", has_text="Big Buck Bunny")
    row.locator("button.search-download").click()
    expect(row.locator("select.search-target")).to_be_visible()
    expect(row.locator(".search-hit-editor input").first).to_be_visible()
    expect(row.locator("button.search-download")).to_have_attribute("aria-expanded", "true")
    row.locator("button.search-cancel").click()
    expect(row.locator("select.search-target")).to_be_hidden()
    expect(row.locator("button.search-download")).to_have_attribute("aria-expanded", "false")
    closed = row.bounding_box()["height"]
    assert closed <= row.locator("input.search-select").bounding_box()["height"] * 1.3, closed
    # A source is a plain section: one separator line, no frame (#104, #109).
    group = page.locator("#search-group-archive")
    edges = group.evaluate(
        "e => { const s = getComputedStyle(e); return [s.borderTopWidth, s.borderLeftWidth, "
        "s.borderRightWidth, s.borderRadius, s.boxShadow]; }"
    )
    assert edges == ["1px", "0px", "0px", "0px", "none"], edges


@check
def on_a_phone_a_hit_row_keeps_44px_targets_and_does_not_scroll_sideways(ctx):
    """#104: the compact row is for a computer; on a phone the checkbox and Download are real
    44 px targets, the meta goes under the title and nothing runs past the screen."""
    page = signed_in(ctx, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    try:
        page.goto(BASE + "/search")
        run_search(page)
        rows = page.locator("#search-results li.search-hit")
        assert rows.count() == 3
        for index in range(rows.count()):
            row = rows.nth(index)
            select = row.locator(".search-hit-select").bounding_box()
            button = row.locator("button.search-download").bounding_box()
            assert select["width"] >= 44, f"checkbox target {select}"
            assert select["height"] >= 44, f"checkbox target {select}"
            assert button["height"] >= 44, f"Download is {button['height']}px high"
            assert button["x"] + button["width"] <= 390, f"Download runs past the screen: {button}"
            assert row.bounding_box()["height"] <= 44 * 1.3 + 4, row.bounding_box()
        probe = page.evaluate(OVERFLOW_PROBE)
        assert probe["scrollWidth"] <= probe["inner"] + 1, probe
        assert not probe["wide"], probe["wide"]
        row = page.locator("#search-results li", has_text="Big Buck Bunny")
        row.locator("button.search-download").click()
        expect(row.locator("select.search-target")).to_be_visible()
        assert row.locator("select.search-target").bounding_box()["height"] >= 44
        probe = page.evaluate(OVERFLOW_PROBE)
        assert probe["scrollWidth"] <= probe["inner"] + 1, probe
    finally:
        page.context.close()


@check
def downloading_a_youtube_hit_shows_the_job_and_a_torrent_hit_makes_a_magnet(ctx):
    """#96: the YouTube hit reaches #jobs-mini; the torrent hit becomes a magnet job."""
    page = ctx.page
    page.goto(BASE + "/search")
    run_search(page)
    youtube = page.locator("#search-results li", has_text="Blender Open Movie")
    youtube.locator("button.search-download").click()
    expect(youtube.locator(".search-hit-editor")).to_be_visible()
    assert youtube.locator(".search-hit-editor input").first.input_value() == "Blender"
    youtube.locator("button.search-confirm").click()
    expect(youtube.locator(".search-hit-result")).to_contain_text("job #", timeout=20000)
    start_download(page, "Big Buck Bunny")
    jobs = page.request.get(BASE + "/api/jobs").json()["jobs"]
    assert any(job["type"] == "magnet" for job in jobs), jobs
    page.goto(BASE + "/")
    expect(page.locator("#jobs-mini-text")).not_to_have_text("", timeout=15000)


@check
def an_account_without_admin_rights_can_search_and_download(ctx):
    """#96: searching and downloading do not need an admin (only the source switches do)."""
    page = signed_in(ctx, USER, USER_PASSWORD)
    watch(page, "search-user", ctx.problems)
    try:
        page.goto(BASE + "/search")
        expect(page.locator("#search")).to_be_visible(timeout=20000)
        expect(page.locator("#nav-settings")).to_be_visible()
        run_search(page)
        start_download(page, "Big Buck Bunny")
        jobs = page.request.get(BASE + "/api/jobs").json()["jobs"]
        assert any(job["type"] == "magnet" for job in jobs), jobs
    finally:
        page.context.close()


@check
def a_user_changes_the_own_password_and_the_other_devices_are_signed_out(ctx):
    here = signed_in(ctx, USER, USER_PASSWORD)
    elsewhere = signed_in(ctx, USER, USER_PASSWORD)
    new_password = USER_PASSWORD + " 2"
    here.click("#account-open")
    expect(here.locator("#account-form")).to_be_visible()
    here.fill("#account-current", USER_PASSWORD)
    here.fill("#account-new", new_password)
    here.fill("#account-repeat", new_password)
    here.click("#account-change")
    expect(here.locator("#account-result")).to_contain_text("The password was changed")
    assert here.request.get(BASE + "/api/auth/me").status == 200
    assert elsewhere.request.get(BASE + "/api/auth/me").status == 401
    old = fresh_page(ctx)
    old.goto(BASE + "/")
    old.fill("#login-user", USER)
    old.fill("#login-password", USER_PASSWORD)
    old.click("#login-submit")
    expect(old.locator("#login-error")).to_have_text("Wrong name or password.")
    sign_in(fresh_page(ctx), USER, new_password)


@check
def a_page_on_another_site_cannot_act_with_the_admins_cookie(ctx):
    for origin in ("null", "http://evil.example"):
        response = ctx.page.request.post(
            BASE + "/api/accounts",
            data={"username": "mallory", "password": "a long test password"},
            headers={"Origin": origin},
        )
        assert response.status == 403, (origin, response.status)
    listed = ctx.page.request.get(BASE + "/api/accounts").json()["accounts"]
    assert sorted(a["username"] for a in listed) == sorted([ADMIN, USER])


@check
def the_storage_bar_draws_its_segments_in_a_real_browser(ctx):
    """The CSP is `style-src 'self'`, which blocks inline style ATTRIBUTES.

    A width written with `setAttribute("style", ...)` would be ignored and every segment would
    stay empty (jsdom does not enforce CSP, so only a real browser sees it, #82 review). The
    width must be set through the CSSOM (`element.style.width`).
    """
    page = ctx.page
    fake = {
        "active": [],
        "recent": [],
        "dismissed": 0,
        "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []},
        "disk": {
            "free_percent": 25,
            "free_gb": 500,
            "total_gb": 2000,
            "total_bytes": 2 * 1024**4,
            "free_bytes": 512 * 1024**3,
            "categories": {
                "movies": 500 * 1024**3,
                "series": 0,
                "audiobooks": 0,
                "music": 0,
                "podcasts": 0,
                "youtube": 0,
            },
            "downloads": 100 * 1024**3,
            "other": 300 * 1024**3,
            "at": "2026-11-02T09:55:00Z",
        },
        "deploy": None,
        "backlogs": [],
    }
    page.route(
        "**/api/dashboard*",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(fake)
        ),
    )
    try:
        page.goto(BASE + "/dashboard")
        expect(page.locator("#dashboard")).to_be_visible()
        segments = page.locator("#dash-storage-bar .storage-seg")
        expect(segments.first).to_be_visible(timeout=15000)
        boxes = [segments.nth(index).bounding_box() for index in range(segments.count())]
        assert any(box is not None and box["width"] > 0 for box in boxes), boxes
        csp = [line for line in ctx.problems if "Content Security Policy" in line]
        assert not csp, csp
    finally:
        page.unroute("**/api/dashboard*")
        page.goto(BASE + "/dashboard")


def border_width(page, selector: str, side: str) -> float:
    """The computed border width of an element, in px (0 if it has no such border)."""
    prop = "borderTopWidth" if side == "top" else "borderBottomWidth"
    return page.eval_on_selector(selector, f"el => parseFloat(getComputedStyle(el).{prop}) || 0")


RUNNING_JOB = {
    "id": 9001,
    "label": "A running download",
    "status": "downloading",
    "kind": "youtube",
    "progress": 42,
    "done_bytes": 1000,
    "total_bytes": 2000,
    "speed": 100,
    "eta": 10,
    "high_priority": False,
}

FINISHED_JOBS = {
    "jobs": [{
        "id": 9000, "label": "An old download", "status": "done", "kind": "youtube",
        "updated_at": "2026-11-02T08:00:00Z", "dismissed": False, "note": None,
        "can_retry": False, "high_priority": False,
    }],
    "counts": {"queued": 0, "downloading": 0, "organizing": 0, "done": 1, "failed": 0,
               "dismissed": 0},
}  # fmt: skip


def dashboard_answer(active: list) -> dict:
    return {
        "active": active,
        "recent": [],
        "dismissed": 0,
        "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []},
        "disk": None,
        "deploy": None,
        "backlogs": [],
    }


@check
def separator_lines_only_sit_between_sections(ctx):
    """Issue #83: a line separates two sections. It never starts the input form or a dashboard
    tab, never ends a list, and never doubles next to an element that has its own border (the
    status rail). Measured as computed border widths, with a faked dashboard with and without a
    running job (as in the storage-bar check above)."""
    page = ctx.page
    state = {"active": [RUNNING_JOB]}
    page.route(
        "**/api/dashboard*",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(dashboard_answer(state["active"])),
        ),
    )
    page.route(
        "**/api/jobs*",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(FINISHED_JOBS)
        ),
    )
    try:
        # Jobs tab with a running job: exactly one line between Running and Finished, from the
        # Finished section; the last running and the last finished job carry none themselves.
        page.goto(BASE + "/dashboard#jobs")
        expect(page.locator("#dash-active-list li")).to_have_count(1, timeout=15000)
        expect(page.locator("#dash-recent-list li")).to_have_count(1, timeout=15000)
        assert border_width(page, "#dash-jobs-view > section:first-child", "top") == 0
        assert border_width(page, "#dash-active-list li:last-child", "bottom") == 0
        assert border_width(page, "#dash-jobs-view > section:last-of-type", "top") > 0
        assert border_width(page, "#dash-recent-list li:last-child", "bottom") == 0

        # Jobs tab without a running job: the same one line (the empty note adds none).
        state["active"] = []
        expect(page.locator("#dash-active-empty")).to_be_visible(timeout=15000)
        expect(page.locator("#dash-active-list li")).to_have_count(0)
        assert border_width(page, "#dash-active-empty", "bottom") == 0
        assert border_width(page, "#dash-jobs-view > section:last-of-type", "top") > 0

        # Overview: no line before the Alerts section; the rail keeps its own card border, and
        # the summaries after it keep their separating lines.
        page.goto(BASE + "/dashboard#overview")
        expect(page.locator("#dash-status")).to_be_visible(timeout=15000)
        assert border_width(page, "#dash-status", "top") > 0
        assert border_width(page, "#dash-alert-summary", "top") == 0
        assert border_width(page, "#dash-jobs-summary", "top") > 0
        assert border_width(page, "#dash-storage", "top") > 0

        # The first section of the VPN and Alerts tabs starts without a line too.
        for anchor, selector in (("#vpn", "#dash-vpn"), ("#alerts", "#alerts")):
            page.goto(BASE + "/dashboard" + anchor)
            expect(page.locator(selector)).to_be_visible(timeout=15000)
            assert border_width(page, selector, "top") == 0, selector

        # Input page: the visible field panel is the first section, so it starts without a line;
        # separators are borders only, never an <hr>.
        page.goto(BASE + "/")
        expect(page.locator("#youtube-fields")).to_be_visible(timeout=15000)
        assert border_width(page, "#youtube-fields", "top") == 0
        assert page.evaluate("document.querySelectorAll('hr').length") == 0
    finally:
        page.unroute("**/api/dashboard*")
        page.unroute("**/api/jobs*")
        page.goto(BASE + "/dashboard")


@check
def no_script_errors_failed_requests_or_bad_static_answers(ctx):
    assert not ctx.problems, "; ".join(ctx.problems)


class Context:
    def __init__(self, browser, page, problems):
        self.browser, self.page, self.problems = browser, page, problems


def main() -> None:
    failures: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(
            locale="en-US", viewport={"width": 1200, "height": 900}
        ).new_page()
        problems: list[str] = []
        watch(page, "main", problems)
        # the admin of the main page signs in through the API (the form is checked above)
        login = page.request.post(
            BASE + "/api/auth/login", data={"username": ADMIN, "password": ADMIN_PASSWORD}
        )
        assert login.status == 200, f"the admin could not sign in: {login.status}"
        ctx = Context(browser, page, problems)
        for number, function in enumerate(CHECKS, start=1):
            name = function.__name__.replace("_", " ")
            print(f"run {number}. {name}", flush=True)
            try:
                function(ctx)
            except BaseException as error:
                detail = f"{type(error).__name__}: {error}".strip()
                print(f"FAIL {number}. {name}\n     {detail[:1500]}", flush=True)
                if os.environ.get("YTP_TRACEBACK"):
                    traceback.print_exc()
                failures.append(name)
            else:
                step(name)
        browser.close()
    if failures:
        print(
            f"FAILED {len(failures)} of {len(CHECKS)}: {', '.join(failures)}",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)
    print(f"all {len(CHECKS)} checks passed", flush=True)


if __name__ == "__main__":
    main()
