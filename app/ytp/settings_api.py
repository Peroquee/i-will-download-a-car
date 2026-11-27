"""The server-wide defaults (#79): the resolution and how often subscriptions are looked at.

GET   /api/settings/defaults   any signed-in account (the Settings overlay of a subscription shows
                               what "server default" means right now)
PATCH /api/settings/defaults   admins only; send one or more fields, all or nothing

The answer (both routes):

    {"max_height": 1080,
     "subscription_poll_minutes": 60, "subscription_poll_at": null,
     "podcast_poll_minutes": 240,     "podcast_poll_at": null,
     "custom": {"max_height": false, ...},    # true where an admin set the value
     "timezone": "Europe/Berlin",             # the time zone of every "HH:MM" below
     "limits": {"choices": [0, 2160, ...], "min_minutes": {"channel": 15, "podcast": 30},
                "max_minutes": 1440}}

`custom` is false until an admin saves a field; the value then comes from the environment
(`YOUTUBE_MAX_HEIGHT`, `SUBSCRIPTION_POLL_MINUTES`, `PODCAST_POLL_MINUTES`), so an existing install
keeps working unchanged. A saved value takes effect at once, without a restart.

Fields (PATCH; `null` = back to the environment's value):

* `max_height`: 0 (best) or one of 2160, 1440, 1080, 720, 480, 360.
* `sponsorblock` (#152): "off", "mark" (the default: the sponsor segments of a YouTube video become
  chapters) or "remove" (they are cut out, as a stream copy: no re-encoding, so the cuts sit on
  keyframes). `sponsorblock_categories`: a list of "sponsor", "selfpromo", "interaction" (the
  default) and the optional "intro", "outro", "preview", "filler"; an empty list looks for nothing.
  The lookup goes through the VPN proxy with a hash prefix of the video id (docs/youtube.md).
* `subscription_poll_minutes` / `podcast_poll_minutes`: 0 = paused, or 15..1440 (channels) and
  30..1440 (podcasts) minutes: how often a feed is looked at.
* `poll_mode` (#80): `smart` (the default: check around the learned publishing times) or `fixed`.
* `smart_before_minutes` (0 to 60, default 10) and `smart_after_minutes` (5 to 240, default 60):
  the intensive window runs from this long before to this long after a slot's time;
  `smart_step_minutes` (5 to 60, default 5): a check this often inside it (never less than 5: the
  shortest gap between two checks of a feed); `smart_base_minutes` (60 to 1440, default 360):
  the slow interval outside the windows, so off-schedule uploads are still found.
* `subscription_poll_at` / `podcast_poll_at`: an optional start time of day, "HH:MM" in the server's
  time zone, which anchors the interval (`""` or `null` = none).

The start time works like this: every local day restarts at the start time and steps by the
interval until the next start time. "Every 6 h from 06:00" is 06:00, 12:00, 18:00 and 00:00;
"every 24 h from 18:00" is once a day at 18:00; "every 5 h from 06:00" is 06:00, 11:00, 16:00,
21:00, 02:00 and then 06:00 again. A subscription is due when such a time has passed since its
last check. Without a start time it is due once the interval has passed since the last check.
A paused subscription ignores the start time. A subscription's own values (in
`PATCH /api/subscriptions/{id}` and `PATCH /api/podcasts/{id}`) override these defaults.
See `ytp.poll_schedule`.
"""

from __future__ import annotations

import asyncio

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import notifier, server_defaults
from .apiutil import problem


async def get_defaults(request: Request) -> JSONResponse:
    if request.app.state.db is None:
        return problem(503, "The database is not available; see /health.")
    return JSONResponse(await asyncio.to_thread(request.app.state.defaults.snapshot))


async def patch_defaults(request: Request) -> JSONResponse:
    if request.app.state.db is None:
        return problem(503, "The database is not available; see /health.")
    try:
        data = await request.json()
    except ValueError:
        return problem(422, "the request is not JSON")
    if not isinstance(data, dict):
        return problem(422, "send an object")
    try:
        fresh = await asyncio.to_thread(request.app.state.defaults.update, data)
    except server_defaults.Invalid as error:
        return problem(400, str(error))
    return JSONResponse(fresh)


def _notifications_view(job_notifier: notifier.JobNotifier) -> dict[str, object]:
    return {
        "configured": job_notifier.configured,
        "host": job_notifier.host,  # the server's name only: the address is a secret
        "events": job_notifier.events(),
        "choices": list(notifier.EVENT_CHOICES),
        "language": job_notifier.language,
    }


async def get_notifications(request: Request) -> JSONResponse:
    if request.app.state.db is None or request.app.state.notifier is None:
        return problem(503, "The database is not available; see /health.")
    job_notifier = request.app.state.notifier
    return JSONResponse(await asyncio.to_thread(_notifications_view, job_notifier))


async def patch_notifications(request: Request) -> JSONResponse:
    if request.app.state.db is None or request.app.state.notifier is None:
        return problem(503, "The database is not available; see /health.")
    try:
        data = await request.json()
    except ValueError:
        return problem(422, "the request is not JSON")
    if not isinstance(data, dict) or set(data) != {"events"}:
        return problem(422, 'send {"events": "both" | "done" | "failed" | "off"}')
    job_notifier = request.app.state.notifier
    try:
        await asyncio.to_thread(job_notifier.set_events, data["events"])
    except (ValueError, TypeError):
        return problem(400, "events must be one of " + ", ".join(notifier.EVENT_CHOICES))
    return JSONResponse(await asyncio.to_thread(_notifications_view, job_notifier))


async def send_test_notification(request: Request) -> JSONResponse:
    """One test message through the real sender. The answer never holds the address or the token:
    on failure only the name of the problem (`HTTP 403`, `ConnectionRefusedError`, ...)."""
    job_notifier = request.app.state.notifier
    if request.app.state.db is None or job_notifier is None:
        return problem(503, "The database is not available; see /health.")
    if not job_notifier.configured:
        return problem(409, "NOTIFY_URL is not set; see docs/ntfy.md")
    wait = job_notifier.test_wait()
    if wait > 0:
        return problem(429, f"wait {int(wait) + 1} seconds before the next test message")
    error = await asyncio.to_thread(job_notifier.send_test)
    if error is not None:
        return problem(502, f"the notification server did not take the message ({error})")
    return JSONResponse({"ok": True})


def register(app: FastAPI) -> None:
    app.add_api_route("/api/settings/defaults", get_defaults, methods=["GET"])
    app.add_api_route("/api/settings/defaults", patch_defaults, methods=["PATCH"])
    app.add_api_route("/api/settings/notifications", get_notifications, methods=["GET"])
    app.add_api_route("/api/settings/notifications", patch_notifications, methods=["PATCH"])
    app.add_api_route("/api/settings/notifications/test", send_test_notification, methods=["POST"])
