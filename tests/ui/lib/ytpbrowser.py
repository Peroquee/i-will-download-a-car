"""Robot keywords for what the UI checks need beyond SeleniumLibrary (#106).

The checks that used to live in `tests/system/browser/ui_checks.py` (Playwright) are Robot cases
now. Most of what they do is plain SeleniumLibrary. This library adds the few low-level things:

* starting Chrome, locally or on a remote Selenium (the CI job: a pinned
  `selenium/standalone-chrome` service), with the browser console switched on so a case can ask
  for script errors;
* the details of a cookie (HttpOnly, SameSite) that `Get Cookie` does not report;
* what a page asked the app for (the browser's resource timing list);
* "another device": a plain HTTP client with its own session, to sign in somewhere else, to replay a
  copied cookie, or to send a request with a foreign `Origin` header (CSRF). It uses only the
  standard library, so no browser is involved and the answer is the server's own.

Nothing here knows the app: it is all keyword plumbing, so a case reads as what it checks.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service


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
    ) -> None:
        """Start Chrome (headless), local or on the remote Selenium at `selenium_url`.

        `mobile` gives a phone: the given width, touch, a phone's user agent and pixel ratio. The
        browser console is on, so `Browser Console Errors` can report script errors and failed
        loads.
        """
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
            self.sl.create_webdriver("Remote", command_executor=selenium_url, options=options)
        else:
            if chrome_binary:
                options.binary_location = chrome_binary
            kwargs: dict[str, Any] = {"options": options}
            if chromedriver:
                kwargs["service"] = Service(executable_path=chromedriver)
            self.sl.create_webdriver("Chrome", **kwargs)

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
        for entry in self.sl.driver.get_log("browser"):
            if entry.get("level") != "SEVERE":
                continue
            message = entry.get("message", "")
            if any(part in message for part in skip):
                continue
            lines.append(message)
        return lines

    @keyword("Bounding Box")
    def bounding_box(self, locator: str) -> dict[str, float]:
        """The element's box in the viewport (x, y, width, height), like getBoundingClientRect()."""
        element = self.sl.find_element(locator)
        return self.sl.driver.execute_script(
            "var r = arguments[0].getBoundingClientRect();"
            "return {x: r.x, y: r.y, width: r.width, height: r.height};",
            element,
        )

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
