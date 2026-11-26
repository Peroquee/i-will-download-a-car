"""The notification settings and the test button (issue #153): `/api/settings/notifications`."""

from __future__ import annotations

import logging

import pytest

from tests.helpers.accounts_app import ADMIN, add_account, client_for, running
from tests.helpers.fake_alert_target import FakeAlertTarget

pytestmark = [pytest.mark.real_auth, pytest.mark.security]

URL = "/api/settings/notifications"
TEST = "/api/settings/notifications/test"
TOKEN = "bearer-secret-value"


@pytest.fixture
def target():
    server = FakeAlertTarget().start()
    yield server
    server.stop()


@pytest.fixture
def client(tmp_path, target):
    with running(
        tmp_path,
        NOTIFY_URL=target.url,
        NOTIFY_TOKEN=TOKEN,
        NOTIFY_LINK_BASE="http://192.168.178.50:8088",
    ) as app_client:
        yield app_client


@pytest.fixture
def off(tmp_path):
    with running(tmp_path) as app_client:
        yield app_client


def boss(client):
    return client_for(client, ADMIN)


def allow_test_again(client) -> None:
    client.app.state.notifier._test_at = float("-inf")


def test_the_view_names_the_server_but_never_its_address_or_token(client):
    answer = boss(client).get(URL)
    assert answer.status_code == 200
    body = answer.json()
    assert body == {
        "configured": True,
        "host": "127.0.0.1",
        "events": "both",
        "choices": ["both", "done", "failed", "off"],
        "language": "de",
    }
    assert "vpn-alerts-secret-topic" not in answer.text
    assert TOKEN not in answer.text


def test_without_a_server_the_view_says_so_and_the_test_is_refused(off):
    body = boss(off).get(URL).json()
    assert body["configured"] is False
    assert body["host"] is None
    answer = boss(off).post(TEST, json={})
    assert answer.status_code == 409
    assert off.app.state.notifier.alerter is None


def test_the_choice_is_saved_and_survives_a_new_read(client):
    assert boss(client).patch(URL, json={"events": "failed"}).json()["events"] == "failed"
    assert boss(client).get(URL).json()["events"] == "failed"
    assert boss(client).patch(URL, json={"events": "off"}).json()["events"] == "off"


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"events": "everything"}, 400),
        ({"events": 3}, 400),
        ({"events": None}, 400),
        ({}, 422),
        ({"events": "both", "url": "http://elsewhere/"}, 422),
        ([], 422),
    ],
)
def test_a_bad_choice_is_refused_and_changes_nothing(client, payload, status):
    assert boss(client).patch(URL, json=payload).status_code == status
    assert boss(client).get(URL).json()["events"] == "both"


def test_the_address_and_token_cannot_be_set_through_the_api(client, target):
    """They live in .env only (the owner's host step): the API has no way to change them."""
    boss(client).patch(URL, json={"events": "both", "url": "http://elsewhere/x", "token": "t"})
    assert boss(client).get(URL).json()["host"] == "127.0.0.1"


def test_only_an_admin_may_read_change_or_test(client, target):
    alice = client_for(client, add_account(client, "alice"))
    nobody = client_for(client, None)
    for who, expected in ((alice, 403), (nobody, 401)):
        assert who.get(URL).status_code == expected
        assert who.patch(URL, json={"events": "off"}).status_code == expected
        assert who.post(TEST, json={}).status_code == expected
    assert target.attempts == 0
    assert boss(client).get(URL).json()["events"] == "both"


def test_the_test_message_reaches_the_server_with_the_token_and_a_link(client, target):
    answer = boss(client).post(TEST, json={})
    assert answer.status_code == 200
    assert answer.json() == {"ok": True}
    assert target.wait_for(1)
    got = target.received[0]
    assert got["headers"]["authorization"] == f"Bearer {TOKEN}"
    assert got["headers"]["title"] == "Test-Mitteilung"
    assert got["headers"]["click"] == "http://192.168.178.50:8088/dashboard"
    assert got["headers"]["user-agent"] == "youtube-premium-app"


def test_the_test_button_is_not_a_machine_gun(client, target):
    assert boss(client).post(TEST, json={}).status_code == 200
    again = boss(client).post(TEST, json={})
    assert again.status_code == 429
    assert target.attempts == 1


def test_a_server_that_says_no_is_a_502_naming_only_the_status(client, target, caplog):
    target.status = 403
    with caplog.at_level(logging.DEBUG):
        answer = boss(client).post(TEST, json={})
    assert answer.status_code == 502
    assert "HTTP 403" in answer.json()["detail"]
    everything = answer.text + caplog.text + " ".join(str(r.__dict__) for r in caplog.records)
    assert "vpn-alerts-secret-topic" not in everything
    assert TOKEN not in everything
    assert "127.0.0.1" not in answer.text
    allow_test_again(client)
    target.status = 200
    assert boss(client).post(TEST, json={}).status_code == 200


def test_a_bad_address_stops_the_start_and_does_not_show_the_value(tmp_path):
    from tests.helpers.accounts_app import ENV
    from ytp.config import ConfigError, Settings

    with pytest.raises(ConfigError) as caught:
        Settings.from_env({**ENV, "NOTIFY_URL": "ftp://secret-host/secret-topic"})
    assert "secret-topic" not in str(caught.value)
    assert "NOTIFY_URL" in str(caught.value)
    for name, value in (("NOTIFY_LANGUAGE", "fr"), ("NOTIFY_LINK_BASE", "http://h/path")):
        with pytest.raises(ConfigError):
            Settings.from_env({**ENV, name: value})


def test_the_secrets_are_not_in_the_settings_repr_or_summary():
    from tests.helpers.accounts_app import ENV
    from ytp.config import Settings

    settings = Settings.from_env(
        {**ENV, "NOTIFY_URL": "http://ntfy:8080/secret-topic", "NOTIFY_TOKEN": TOKEN}
    )
    shown = repr(settings) + str(settings.summary())
    assert "secret-topic" not in shown
    assert TOKEN not in shown
    assert settings.summary()["notify"] == "configured"
    assert settings.notify_configured
