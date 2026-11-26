"""The real ntfy server after the owner's setup (issue #153, docs/ntfy.md): closed, and it delivers.

    YTP_NETWORK_TESTS=1 YTP_NTFY_URL=http://192.168.178.50:2586 \
      YTP_NTFY_APP_TOKEN=... YTP_NTFY_PHONE_USER=phone YTP_NTFY_PHONE_PASSWORD=... \
      pytest tests/system/test_c153_ntfy.py

`YTP_NTFY_URL` is the server as the PHONE reaches it (the LAN address and NTFY_PORT). The app token
is the write-only one of `ytp-app` (the app's NOTIFY_TOKEN); the phone user is the read-only one.
The test proves what the design promises:

* with no login nobody can read or publish (auth-default-access deny-all);
* the app's token publishes to `ytp-jobs`, and the phone user reads the message back;
* the app's token cannot read, and the phone user cannot publish.

It sends ONE test message to `ytp-jobs` (it will show on the phone once). No secret is printed or
put in an assertion message.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import time
import uuid
from urllib.parse import urlsplit

import pytest

from ytp.alerts import Alert, Alerter

URL = os.environ.get("YTP_NTFY_URL", "").rstrip("/")
APP_TOKEN = os.environ.get("YTP_NTFY_APP_TOKEN", "")
PHONE_USER = os.environ.get("YTP_NTFY_PHONE_USER", "")
PHONE_PASSWORD = os.environ.get("YTP_NTFY_PHONE_PASSWORD", "")
TOPIC = os.environ.get("YTP_NTFY_TOPIC", "ytp-jobs")

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs the real ntfy server)",
    ),
    pytest.mark.skipif(
        not (URL and APP_TOKEN and PHONE_USER and PHONE_PASSWORD),
        reason="set YTP_NTFY_URL, YTP_NTFY_APP_TOKEN, YTP_NTFY_PHONE_USER, YTP_NTFY_PHONE_PASSWORD",
    ),
]


def phone_auth() -> dict[str, str]:
    raw = base64.b64encode(f"{PHONE_USER}:{PHONE_PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {raw}"}


def call(method: str, path: str, headers: dict[str, str] | None = None, body: bytes = b""):
    parts = urlsplit(URL)
    conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=15)
    try:
        conn.request(method, path, body=body or None, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def test_the_server_answers_its_health_check_without_a_login():
    status, body = call("GET", "/v1/health")
    assert status == 200
    assert json.loads(body)["healthy"] is True


def test_without_a_login_nobody_can_publish_or_read():
    assert call("POST", f"/{TOPIC}", body=b"x")[0] in (401, 403)
    assert call("GET", f"/{TOPIC}/json?poll=1")[0] in (401, 403)


def test_the_web_app_and_signup_are_off():
    assert call("GET", "/")[0] in (401, 403, 404)
    status, _ = call("POST", "/v1/account", body=b'{"username":"x","password":"y"}')
    assert status in (400, 401, 403, 404, 405)


def test_the_phone_user_cannot_publish_and_the_app_token_cannot_read():
    assert call("POST", f"/{TOPIC}", phone_auth(), b"x")[0] == 403
    status, _ = call("GET", f"/{TOPIC}/json?poll=1", {"Authorization": f"Bearer {APP_TOKEN}"})
    assert status == 403


def test_a_message_from_the_app_reaches_the_phone_users_topic():
    marker = f"ytp-153 system test {uuid.uuid4().hex[:8]}"
    alerter = Alerter(
        f"{URL}/{TOPIC}", APP_TOKEN, "ntfy", user_agent="youtube-premium-app", retry_pauses=()
    )
    error = alerter.send_now(Alert("test", "System test", marker, "t", priority="min"))
    assert error is None, f"the server did not take the message ({error})"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        status, body = call("GET", f"/{TOPIC}/json?poll=1&since=2m", phone_auth())
        assert status == 200
        messages = [json.loads(line) for line in body.decode().splitlines() if line.strip()]
        if any(m.get("message") == marker for m in messages):
            return
        time.sleep(1)
    pytest.fail("the message did not arrive for the phone user")
