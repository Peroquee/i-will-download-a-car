"""The ntfy service and its settings file (issue #153): LAN only, closed until the owner adds users.

docker-compose.yml and ntfy/server.yml are read as text and YAML here; tests/integration/
test_compose_config.py checks the same with the real `docker compose` CLI.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tests.helpers.compose import environment_as_dict, load_compose, services

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = ROOT / "docker-compose.yml"
COMPOSE = load_compose(COMPOSE_FILE)
NTFY = services(COMPOSE)["ntfy"]
SERVER = yaml.safe_load((ROOT / "ntfy" / "server.yml").read_text(encoding="utf-8"))
DATA_TARGET = "/var/lib/ntfy"

pytestmark = pytest.mark.security


def test_the_image_is_pinned_by_tag_and_digest():
    """Both: Renovate (#155) updates the pair in one merge request, and a tag alone can move."""
    match = re.fullmatch(
        r"binwiederhier/ntfy:v(\d+\.\d+\.\d+)@sha256:([0-9a-f]{64})", NTFY["image"]
    )
    assert match, NTFY["image"]


def test_it_is_published_on_the_lan_address_only_never_on_every_interface():
    (port,) = NTFY["ports"]
    assert port == "${PROXY_BIND:?PROXY_BIND must be set in .env}:${NTFY_PORT:-2586}:8080"
    text = json.dumps(NTFY)
    assert "0.0.0.0" not in text, "a literal 0.0.0.0 would listen on every interface"
    assert "PROXY_BIND:-" not in text, "no fallback address: unset must stop compose"
    assert not NTFY.get("expose") or NTFY["expose"] == ["8080"]


def test_the_container_listens_on_the_port_compose_publishes():
    assert SERVER["listen-http"] == ":8080"


def test_the_service_cannot_reach_beyond_its_own_folders():
    assert NTFY["user"] == "${PUID:?PUID must be set in .env}:${PGID:?PGID must be set in .env}"
    assert NTFY["read_only"] is True
    assert NTFY["cap_drop"] == ["ALL"]
    assert "cap_add" not in NTFY
    assert "no-new-privileges:true" in NTFY["security_opt"]
    assert NTFY["tmpfs"] == ["/tmp"]
    for forbidden in ("privileged", "network_mode", "pid", "devices", "extra_hosts", "dns"):
        assert forbidden not in NTFY, forbidden
    assert "docker.sock" not in json.dumps(NTFY)


def test_the_settings_are_read_only_and_the_data_folder_must_exist():
    settings, data = NTFY["volumes"]
    assert settings == "./ntfy:/etc/ntfy:ro"
    assert data == {
        "type": "bind",
        "source": "./config/ntfy",
        "target": DATA_TARGET,
        "bind": {"create_host_path": False},
    }


def test_it_has_a_health_check_that_needs_no_login():
    test = NTFY["healthcheck"]["test"]
    assert test[0] == "CMD"
    assert test[-1] == "http://127.0.0.1:8080/v1/health"


def test_nothing_is_allowed_without_a_user():
    """deny-all: the owner makes the users (docs/ntfy.md); a fresh install is closed."""
    assert SERVER["auth-default-access"] == "deny-all"
    assert SERVER["enable-signup"] is False
    assert SERVER.get("enable-reservations") is False


def test_no_web_app_no_attachments_no_mail_no_third_party():
    assert SERVER["web-root"] == "disable"
    for key in SERVER:
        assert not key.startswith(("smtp", "attachment", "upstream", "twilio", "web-push")), key
    assert "base-url" not in SERVER  # nothing in it needs a public address


def test_the_databases_live_in_the_mounted_data_folder_and_nowhere_else():
    assert SERVER["auth-file"] == f"{DATA_TARGET}/user.db"
    assert SERVER["cache-file"] == f"{DATA_TARGET}/cache.db"
    assert SERVER["behind-proxy"] is False


def test_the_app_gets_the_notification_settings_from_env_with_empty_defaults():
    env = environment_as_dict(services(COMPOSE)["app"])
    assert env["NOTIFY_URL"] == "${NOTIFY_URL:-}"
    assert env["NOTIFY_TOKEN"] == "${NOTIFY_TOKEN:-}"
    assert env["NOTIFY_LINK_BASE"] == "${NOTIFY_LINK_BASE:-}"
    assert env["NOTIFY_LANGUAGE"] == "${NOTIFY_LANGUAGE:-de}"


def test_the_watchdog_container_does_not_get_the_apps_notification_token():
    env = environment_as_dict(services(COMPOSE)["watchdog"])
    assert not [name for name in env if name.startswith("NOTIFY_")]


def test_the_proxy_does_not_route_to_ntfy_and_no_tunnel_names_it():
    """LAN only: no route through the proxy, and nothing in the repo points a tunnel at it."""
    caddyfile = (ROOT / "proxy" / "Caddyfile").read_text(encoding="utf-8")
    assert "ntfy" not in caddyfile.lower()
    for path in ROOT.glob("docs/*.md"):
        for line in path.read_text(encoding="utf-8").splitlines():
            lowered = line.lower()
            if "ntfy" in lowered and "cloudflare" in lowered:
                assert re.search(r"\b(never|not|no|kein|nicht)\b", lowered), (path.name, line)
