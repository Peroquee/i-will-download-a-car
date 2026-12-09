"""Robot keywords for what the UI checks need beyond SeleniumLibrary (#106).

The checks that used to live in a Playwright script (the "c43" checks, removed in #106) are Robot
cases now. Most of what they do is plain SeleniumLibrary. This library adds the few low-level
things:

* starting Chrome, locally or on a remote Selenium (the CI job: a pinned
  `selenium/standalone-chrome` service), with the browser console switched on so a case can ask
  for script errors;
* the details of a cookie (HttpOnly, SameSite) that `Get Cookie` does not report;
* what a page asked the app for (the browser's resource timing list);
* what a case needs to *arrange* in the browser: a script that must not load (`Block Requests`)
  and an answer of the app that arrives staged or late (`Stage Answer`, `Release Held Answers`).
  They use the browser's DevTools commands, which a remote Selenium (the CI job) passes on too;
* "another device": a plain HTTP client with its own session, to sign in somewhere else, to replay a
  copied cookie, or to send a request with a foreign `Origin` header (CSRF). It uses only the
  standard library, so no browser is involved and the answer is the server's own.

Nothing here knows the app: it is all keyword plumbing, so a case reads as what it checks.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

LIB = Path(__file__).resolve().parent
DESIGN_AUDIT = LIB / "design_audit.js"
DESIGN_RULES = LIB / "design_rules.json"

_RGB = re.compile(r"rgba?\(([^)]+)\)")


def _rgb(text: str) -> tuple[float, float, float, float] | None:
    """The channels of a computed `rgb(...)`/`rgba(...)` colour, or None."""
    match = _RGB.search(text or "")
    if match is None:
        return None
    parts = [float(value) for value in match.group(1).split(",")]
    if len(parts) < 3:
        return None
    return parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else 1.0


def _luminance(colour: str, over: str = "") -> float | None:
    """WCAG relative luminance of a computed colour, composited over `over` when translucent."""
    found = _rgb(colour)
    if found is None:
        return None
    red, green, blue, alpha = found
    if alpha < 1:
        base = _rgb(over) or (0.0, 0.0, 0.0, 1.0)
        red = red * alpha + base[0] * (1 - alpha)
        green = green * alpha + base[1] * (1 - alpha)
        blue = blue * alpha + base[2] * (1 - alpha)

    def linear(value: float) -> float:
        value = value / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue)


STAGE_SCRIPT = """
(function () {
  var rules = %RULES%;
  var held = [];
  var seen = [];
  var original = window.fetch;
  window.fetch = function (input, init) {
    var url = typeof input === "string" ? input : input.url;
    var method = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
    var sent = init && typeof init.body === "string" ? init.body : "";
    for (var i = 0; i < rules.length; i += 1) {
      var rule = rules[i];
      if (url.indexOf(rule.match) === -1 || (rule.method && rule.method !== method)) continue;
      if (rule.bodyHas && sent.indexOf(rule.bodyHas) === -1) continue;
      if (rule.bodyLacks && sent.indexOf(rule.bodyLacks) !== -1) continue;
      seen.push({method: method, url: url, body: sent});
      var make = function () {
        return new Response(rule.body, {
          status: rule.status, headers: {"Content-Type": "application/json"}
        });
      };
      if (!rule.hold) return Promise.resolve(make());
      return new Promise(function (resolve) { held.push(function () { resolve(make()); }); });
    }
    return original.apply(this, arguments);
  };
  window.__ytpRestage = function (match, status, body) {
    rules.forEach(function (rule) {
      if (rule.match === match) { rule.status = status; rule.body = body; }
    });
  };
  window.__ytpHeld = function () { return held.length; };
  window.__ytpSeen = function () { return seen; };
  window.__ytpRelease = function () {
    var now = held.splice(0);
    now.forEach(function (release) { release(); });
    return now.length;
  };
})();
"""


# What runs past the right edge of the screen. An element inside a scroll container (the phone's top
# navigation is `overflow-x: auto`) or a clipping one that itself fits on the screen is not listed:
# it cannot make the page scroll sideways, the user reaches it by scrolling that container.
# `scrollWidth` is the real answer to "does the page scroll sideways"; the list names culprits.
OVERFLOW_PROBE = """
var width = arguments[0] || window.innerWidth;
var wide = [];
var clipped = function (el) {
  for (var up = el.parentElement; up && up !== document.documentElement; up = up.parentElement) {
    var x = getComputedStyle(up).overflowX;
    var fits = up.getBoundingClientRect().right <= width + 1;
    if (['auto', 'scroll', 'hidden', 'clip'].indexOf(x) !== -1 && fits) return true;
  }
  return false;
};
document.querySelectorAll('body *').forEach(function (el) {
  var box = el.getBoundingClientRect();
  if (box.width > 0 && box.right > width + 1 && !clipped(el)) {
    var cls = typeof el.className === 'string' ? el.className.replace(/ /g, '.') : '';
    var name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (cls ? '.' + cls : '');
    wide.push(name + ' right=' + Math.round(box.right) + ' width=' + Math.round(box.width));
  }
});
return {
  inner: window.innerWidth, width: width,
  scrollWidth: document.documentElement.scrollWidth, wide: wide.slice(0, 12)
};
"""


def devtools(driver: Any, command: str, params: dict[str, Any] | None = None) -> Any:
    """Run a Chrome DevTools command, on a local driver and on a remote Selenium (CI)."""
    params = params or {}
    if hasattr(driver, "execute_cdp_cmd"):
        return driver.execute_cdp_cmd(command, params)
    driver.command_executor._commands["executeCdpCommand"] = (
        "POST",
        "/session/$sessionId/goog/cdp/execute",
    )
    return driver.execute("executeCdpCommand", {"cmd": command, "params": params})["value"]


def browser_log(driver: Any) -> list[dict[str, Any]]:
    """The browser console entries since the last call; a remote driver lacks `get_log`."""
    if hasattr(driver, "get_log"):
        return driver.get_log("browser")
    driver.command_executor._commands["getLog"] = ("POST", "/session/$sessionId/se/log")
    return driver.execute("getLog", {"type": "browser"})["value"]


class ApiClient:
    """One HTTP client with one session cookie jar of its own (a second "device")."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.cookies: dict[str, str] = {}

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if self.cookies:
            request.add_header("Cookie", "; ".join(f"{k}={v}" for k, v in self.cookies.items()))
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            response = urllib.request.urlopen(request, timeout=30)
            status = response.status
            raw = response.read()
            set_cookies = response.headers.get_all("Set-Cookie") or []
        except urllib.error.HTTPError as error:
            status = error.code
            raw = error.read()
            set_cookies = error.headers.get_all("Set-Cookie") or []
        for line in set_cookies:
            name, _, rest = line.partition("=")
            value = rest.split(";", 1)[0]
            if value:
                self.cookies[name.strip()] = value
            else:
                self.cookies.pop(name.strip(), None)
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw.decode("utf-8", "replace")
        return status, parsed


@library(scope="GLOBAL", auto_keywords=False)
class YtpBrowser:
    """Keywords for the UI checks (see the module docstring)."""

    def __init__(self) -> None:
        self._sl: Any = None
        self._rules: list[dict[str, Any]] = []
        self._stage_id: str | None = None
        self._heights: dict[tuple[str, str], tuple[int, str, str]] = {}

    @property
    def sl(self) -> Any:
        if self._sl is None:
            self._sl = BuiltIn().get_library_instance("SeleniumLibrary")
        return self._sl

    # ------------------------------------------------------------------ the browser

    @keyword("Open Chrome")
    def open_chrome(
        self,
        chrome_binary: str = "",
        chromedriver: str = "",
        selenium_url: str = "",
        width: int = 1280,
        height: int = 900,
        mobile: bool = False,
        alias: str = "",
    ) -> None:
        """Start Chrome (headless), local or on the remote Selenium at `selenium_url`.

        `alias` names the browser for `Switch Browser` (a case can hold a desktop and a phone).
        `mobile` gives a phone: the given width, touch, a phone's user agent and pixel ratio. The
        browser console is on, so `Browser Console Errors` can report script errors and failed
        loads.
        """
        self._rules, self._stage_id = [], None  # a new browser has nothing staged
        options = Options()
        for argument in (
            "--headless=new",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--lang=en-US",
            f"--window-size={width},{height}",
        ):
            options.add_argument(argument)
        options.set_capability("goog:loggingPrefs", {"browser": "ALL"})
        if mobile:
            options.add_experimental_option(
                "mobileEmulation",
                {
                    "deviceMetrics": {"width": width, "height": height, "pixelRatio": 2.0},
                    "userAgent": (
                        "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
                    ),
                },
            )
        if selenium_url:
            self.sl.create_webdriver(
                "Remote", command_executor=selenium_url, options=options, alias=alias or None
            )
        else:
            if chrome_binary:
                options.binary_location = chrome_binary
            kwargs: dict[str, Any] = {"options": options}
            if chromedriver:
                kwargs["service"] = Service(executable_path=chromedriver)
            self.sl.create_webdriver("Chrome", alias=alias or None, **kwargs)

    @keyword("Session Cookie Value")
    def session_cookie_value(self, name: str = "ytp_session") -> str:
        """The value of the sign-in cookie of the CURRENT browser, or "" when it has none (it is
        HttpOnly: only the driver can read it)."""
        cookie = self.sl.driver.get_cookie(name)
        return str(cookie["value"]) if cookie else ""

    @keyword("Give This Browser The Session")
    def give_this_browser_the_session(
        self, base_url: str, value: str, name: str = "ytp_session"
    ) -> None:
        """Put a sign-in cookie that another browser of the same test run holds into THIS browser
        before it loads anything, with the flags the app sets (HttpOnly, SameSite=Strict). A phone
        that needs to be signed in uses this instead of the sign-in form (the form costs about
        six seconds on a phone, in every phone case); the sign-in itself is what the cases of
        01_auth and 11_auth_security check. #143"""
        devtools(
            self.sl.driver,
            "Network.setCookie",
            {
                "name": name,
                "value": value,
                "url": base_url,
                "path": "/",
                "httpOnly": True,
                "sameSite": "Strict",
            },
        )

    # ------------------------------------------------------------------ what the browser holds

    @keyword("Cookie Details")
    def cookie_details(self, name: str) -> dict[str, Any] | None:
        """The cookie `name` as the browser holds it (value, httpOnly, sameSite, ...), or None."""
        return self.sl.driver.get_cookie(name)

    @keyword("Script Cookie String")
    def script_cookie_string(self) -> str:
        """`document.cookie`: what a script on the page can read."""
        return self.sl.driver.execute_script("return document.cookie")

    @keyword("Api Requests Of The Page")
    def api_requests_of_page(self) -> list[str]:
        """The addresses under /api/ that the current page loaded (browser resource timing)."""
        names = self.sl.driver.execute_script(
            "return performance.getEntriesByType('resource').map(function (e) { return e.name; })"
        )
        return [name for name in names if "/api/" in name]

    @keyword("Script Sources Of The Page")
    def script_sources_of_page(self) -> list[str]:
        """The `src` of every <script src> on the page, as the browser resolved it."""
        return self.sl.driver.execute_script(
            "return Array.from(document.querySelectorAll('script[src]')).map(function (e) "
            "{ return e.src; })"
        )

    @keyword("Browser Console Errors")
    def browser_console_errors(self, ignore: str = "") -> list[str]:
        """The browser's error-level console lines since the last call (script errors, failed
        loads), without the lines that contain a comma-separated part of `ignore`."""
        skip = [part.strip() for part in ignore.split(",") if part.strip()]
        lines = []
        for entry in browser_log(self.sl.driver):
            if entry.get("level") != "SEVERE":
                continue
            message = entry.get("message", "")
            if any(part in message for part in skip):
                continue
            lines.append(message)
        return lines

    @keyword("Scroll Element Into The Middle")
    def scroll_element_into_the_middle(self, locator: str) -> None:
        """Bring an element to the middle of the screen before a click.

        A sticky source header covers whatever scrolls under it (#139). Selenium's ordinary click
        does not scroll an element that is already "visible" but partly under that header, so a
        click there lands on the header. The middle of the screen is always clear of it."""
        element = self.sl.find_element(locator)
        self.sl.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)

    @keyword("Bounding Box")
    def bounding_box(self, locator: str) -> dict[str, float]:
        """The element's box in the viewport (x, y, width, height), like getBoundingClientRect()."""
        element = self.sl.find_element(locator)
        return self.sl.driver.execute_script(
            "var r = arguments[0].getBoundingClientRect();"
            "return {x: r.x, y: r.y, width: r.width, height: r.height};",
            element,
        )

    @keyword("Texts Of Visible Elements")
    def texts_of_visible_elements(self, locator: str) -> list[str]:
        """The text of every element that `locator` finds and that is displayed, in page order."""
        texts = []
        for element in self.sl.find_elements(locator):
            if element.is_displayed():
                texts.append(element.text.strip())
        return texts

    @keyword("Boxes Of Visible Elements")
    def boxes_of_visible_elements(self, locator: str) -> list[dict[str, Any]]:
        """{text, width, height} of every displayed element that `locator` finds, in page order."""
        boxes = []
        for element in self.sl.find_elements(locator):
            if element.is_displayed():
                size = element.size
                boxes.append(
                    {"text": element.text.strip(), "width": size["width"], "height": size["height"]}
                )
        return boxes

    @keyword("Set Field Value")
    def set_field_value(self, locator: str, value: str) -> None:
        """Set an input's value at once and tell the page (`input` and `change` events), like a
        person who has typed it. For fields that keys do not reach well, such as a time field."""
        element = self.sl.find_element(locator)
        self.sl.driver.execute_script(
            "var field = arguments[0];"
            "var setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
            "setter.call(field, arguments[1]);"
            "field.dispatchEvent(new Event('input', {bubbles: true}));"
            "field.dispatchEvent(new Event('change', {bubbles: true}));",
            element,
            value,
        )

    @keyword("Overflow Report")
    def overflow_report(self, width: int = 0) -> dict[str, Any]:
        """Does the page scroll sideways? {inner, width, scrollWidth, wide}: the window's width, the
        screen width that counts, the page's width, and the elements that run past the right
        edge without a scroll container of their own to reach them (named for the failure message).

        Give the screen's `width` for a phone: when the page is wider than the screen, a phone
        browser widens its window (and `inner`) to fit it, so `inner` alone would never object.
        """
        return self.sl.driver.execute_script(OVERFLOW_PROBE, int(width))

    @keyword("Border Width")
    def border_width(self, locator: str, side: str = "top") -> float:
        """The computed border width of an element in px (0 if it has none)."""
        element = self.sl.find_element(locator)
        prop = "borderTopWidth" if side == "top" else "borderBottomWidth"
        return float(
            self.sl.driver.execute_script(
                f"return parseFloat(getComputedStyle(arguments[0]).{prop}) || 0", element
            )
        )

    @keyword("Element Is In Viewport")
    def element_is_in_viewport(self, locator: str) -> bool:
        """Whether any part of the element is inside the visible window."""
        element = self.sl.find_element(locator)
        return bool(
            self.sl.driver.execute_script(
                "var r = arguments[0].getBoundingClientRect();"
                "return r.bottom > 0 && r.right > 0 && r.top < window.innerHeight"
                " && r.left < window.innerWidth;",
                element,
            )
        )

    # ------------------------------------------------------------------ arranging the browser

    @keyword("Block Requests")
    def block_requests(self, *url_patterns: str) -> None:
        """Make the browser refuse to load these addresses (`*` is a wildcard), like a script that
        did not arrive. It holds for every page of this browser until `Unblock Requests`."""
        driver = self.sl.driver
        devtools(driver, "Network.enable")
        devtools(driver, "Network.setBlockedURLs", {"urls": list(url_patterns)})

    @keyword("Unblock Requests")
    def unblock_requests(self) -> None:
        devtools(self.sl.driver, "Network.setBlockedURLs", {"urls": []})

    @keyword("Stage Answer")
    def stage_answer(
        self,
        url_part: str,
        status: int,
        body: Any,
        method: str = "",
        hold: bool = False,
        body_has: str = "",
        body_lacks: str = "",
    ) -> None:
        """From the next page load on, answer the app's own requests whose address contains
        `url_part` (and, if given, that use `method`) with this status and body (a JSON text or
        a structure) instead of asking the server. With `hold` the answer is not given until
        `Release Held Answers`: a slow server. `body_has` / `body_lacks` narrow a rule to requests
        whose sent text contains (does not contain) that text: the first and the second submit of
        the same address can be answered differently (#138). The page sees an ordinary `fetch`
        answer."""
        text = body if isinstance(body, str) else json.dumps(body)
        self._rules.append(
            {
                "match": url_part,
                "status": int(status),
                "body": text,
                "method": method.upper(),
                "hold": bool(hold),
                "bodyHas": body_has,
                "bodyLacks": body_lacks,
            }
        )
        self._install_stage()

    @keyword("Forget Staged Answers")
    def forget_staged_answers(self) -> None:
        """Back to the real server for every page loaded from now on."""
        self._rules = []
        if self._stage_id is not None:
            devtools(
                self.sl.driver,
                "Page.removeScriptToEvaluateOnNewDocument",
                {"identifier": self._stage_id},
            )
            self._stage_id = None

    @keyword("Held Answers Count")
    def held_answers_count(self) -> int:
        """How many staged answers the page is waiting for (held ones it has asked for)."""
        script = "return window.__ytpHeld ? window.__ytpHeld() : 0"
        return int(self.sl.driver.execute_script(script))

    @keyword("Staged Requests Seen")
    def staged_requests_seen(self, url_part: str = "") -> list[str]:
        """The requests a staged rule answered since the page loaded, as `METHOD url body` lines
        (only those whose address contains `url_part`): what the page really sent."""
        seen = self.sl.driver.execute_script("return window.__ytpSeen ? window.__ytpSeen() : []")
        return [
            f"{item['method']} {item['url']} {item['body']}"
            for item in seen
            if url_part in item["url"]
        ]

    @keyword("Change Staged Answer")
    def change_staged_answer(self, url_part: str, body: Any, status: int = 200) -> None:
        """Give the rule staged for `url_part` another answer on the page that is open now (the
        next polls get it): a download that moves from queued to running to done (#158)."""
        text = body if isinstance(body, str) else json.dumps(body)
        for rule in self._rules:
            if rule["match"] == url_part:
                rule["body"], rule["status"] = text, int(status)
        script = "window.__ytpRestage(arguments[0], arguments[1], arguments[2]);"
        self.sl.driver.execute_script(script, url_part, int(status), text)

    @keyword("Prefer Reduced Motion")
    def prefer_reduced_motion(self, reduce: bool = True) -> None:
        """Make the browser report `prefers-reduced-motion: reduce` (or no preference)."""
        value = "reduce" if reduce else "no-preference"
        feature = {"name": "prefers-reduced-motion", "value": value}
        devtools(self.sl.driver, "Emulation.setEmulatedMedia", {"features": [feature]})

    @keyword("Release Held Answers")
    def release_held_answers(self) -> int:
        """Give the page every held answer now; returns how many there were."""
        return int(
            self.sl.driver.execute_script("return window.__ytpRelease ? window.__ytpRelease() : 0")
        )

    def _install_stage(self) -> None:
        driver = self.sl.driver
        if self._stage_id is not None:
            devtools(
                driver, "Page.removeScriptToEvaluateOnNewDocument", {"identifier": self._stage_id}
            )
        source = STAGE_SCRIPT.replace("%RULES%", json.dumps(self._rules))
        added = devtools(driver, "Page.addScriptToEvaluateOnNewDocument", {"source": source})
        self._stage_id = added["identifier"]

    # ------------------------------------------------------------------ the design rules (#129)

    @keyword("Menu Is Lighter Than The Page")
    def menu_is_lighter_than_the_page(self) -> dict[str, Any]:
        """The phone menu's computed background against the page's (#134), with WCAG luminance.

        The calculation happens here, not in a Robot `Execute Javascript` cell: Robot unescapes
        backslashes in cells, and the regex of an inline version silently arrived in the browser
        without them. Returns `menu`, `page` and the two luminances, so a case can say what it saw.
        """
        menu, page = self.sl.driver.execute_script(
            "return [getComputedStyle(document.getElementById('topnav')).backgroundColor,"
            " getComputedStyle(document.body).backgroundColor];"
        )
        return {
            "menu": menu,
            "page": page,
            "menu_luminance": _luminance(menu, page),
            "page_luminance": _luminance(page),
        }

    @keyword("Forget Design Heights")
    def forget_design_heights(self) -> None:
        """Start the `sameheight` memory of `Design Violations` afresh."""
        self._heights = {}

    @keyword("Design Violations")
    def design_violations(self, kind: str, screen: str, rules_file: str = "") -> list[str]:
        """What the page on the screen breaks of docs/design.md (see design_audit.js): frames,
        button looks that are no variant, a download row whose actions wrap, a navigation surface
        that is not lighter than the page, and a variant that is not as high as the same variant
        on a screen seen before. `kind` is `desktop` or `phone` (the variants differ in size);
        `screen` names the page for the messages. Empty means the screen follows the rules."""
        rules = json.loads(Path(rules_file or DESIGN_RULES).read_text(encoding="utf-8"))
        allowed = {
            "framed": rules["framed"],
            "oneLine": rules["oneLine"],
            "selection": rules["selection"],
            "heightLike": rules.get("heightLike", []),
            "surfaces": rules.get("surfaces"),
            "stickyHeaders": rules.get("stickyHeaders", []),
            "noSeparators": rules.get("noSeparators", []),
            "dialogs": rules.get("dialogs"),
            "thumbs": rules.get("thumbs"),
            "plain": rules.get("plain"),
            "corners": rules.get("corners"),
            "selects": rules.get("selects"),
            "variants": rules["variants"][kind],
        }
        script = (
            "var audit = "
            + DESIGN_AUDIT.read_text(encoding="utf-8")
            + "; return audit(arguments[0]);"
        )
        result = self.sl.driver.execute_script(script, allowed)
        found = list(result["found"])
        for button in result["seen"]:
            # The first screen that shows a variant sets its drawn height; later ones must match.
            key = (kind, button["variant"])
            height, first_screen, first_what = self._heights.setdefault(
                key, (button["height"], screen, button["what"])
            )
            if abs(height - button["height"]) > 1:
                found.append(
                    f"sameheight: {button['what']} is a '{button['variant']}' and"
                    f" {button['height']} px high on {screen}, but {first_what} is {height} px high"
                    f" on {first_screen}"
                )
        return found

    # ------------------------------------------------------------------ another device

    @keyword("New Device")
    def new_device(self, base_url: str) -> ApiClient:
        """A plain HTTP client with a cookie jar of its own: another device, not signed in."""
        return ApiClient(base_url)

    @keyword("Device Signs In")
    def device_signs_in(self, device: ApiClient, username: str, password: str) -> int:
        """Sign the device in through the API; returns the status of the answer."""
        status, _ = device.request(
            "POST", "/api/auth/login", {"username": username, "password": password}
        )
        return status

    @keyword("Device Takes This Cookie")
    def device_takes_cookie(self, device: ApiClient, name: str, value: str) -> None:
        """Give the device a copy of a cookie (what a stolen session cookie would be)."""
        device.cookies[name] = value

    @keyword("Device Asks")
    def device_asks(
        self, device: ApiClient, method: str, path: str, body: Any = None, origin: str = ""
    ) -> tuple[int, Any]:
        """Send a request as the device; `origin` adds an Origin header (a page on another site).
        Returns (status, body)."""
        headers = {"Origin": origin} if origin else None
        return device.request(method.upper(), path, body, headers)

    @keyword("Device Status")
    def device_status(
        self, device: ApiClient, method: str, path: str, body: Any = None, origin: str = ""
    ) -> int:
        """Like `Device Asks`, but only the status code."""
        return self.device_asks(device, method, path, body, origin)[0]
