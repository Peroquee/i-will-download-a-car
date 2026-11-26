"""Every key that `db.set_state` may write (#123).

`app_state` is a string key/value store, and until #123 no single place listed what lived in it.
This module is that place: the modules import their key from here, and
`tests/unit/test_state_keys.py` resolves every `set_state` call in `app/ytp/` against this list,
so a new key must be declared (and a typo is noticed).

`SEARCH_SOURCE_ENABLED` is a template: one key per registered search source.
"""

from __future__ import annotations

import re

ALERTS_VPN = "alerts.vpn"
ALERTS_JOBS_CURSOR = "alerts.jobs_cursor"
ALERTS_FEED_ERRORS = "alerts.feed_errors"
ALERTS_DISK = "alerts.disk"
AUTH_ADMIN_HASH_APPLIED = "auth.admin_hash_applied"
CHANNEL_IMAGES_DISCOVERED = "channel_images.discovered"
NOTIFY_CURSOR = "notify.cursor"
NOTIFY_EVENTS = "notify.events"
PRIORITY_MAGNET_TRANSFERRING = "priority.magnet_transferring"
RECONCILER_LAST_OK = "reconciler.last_ok"
SCHEDULER_LAST_HEARTBEAT = "scheduler.last_heartbeat"
SCHEDULER_STARTED_AT = "scheduler.started_at"
SEARCH_SOURCE_ENABLED = "search.{name}.enabled"
STORAGE_SIZES = "storage.sizes"

STATE_KEYS = frozenset(
    {
        ALERTS_VPN,
        ALERTS_JOBS_CURSOR,
        ALERTS_FEED_ERRORS,
        ALERTS_DISK,
        AUTH_ADMIN_HASH_APPLIED,
        CHANNEL_IMAGES_DISCOVERED,
        NOTIFY_CURSOR,
        NOTIFY_EVENTS,
        PRIORITY_MAGNET_TRANSFERRING,
        RECONCILER_LAST_OK,
        SCHEDULER_LAST_HEARTBEAT,
        SCHEDULER_STARTED_AT,
        STORAGE_SIZES,
    }
)
STATE_KEY_PATTERNS = (re.compile(r"search\.[a-z0-9_]+\.enabled"),)


def is_state_key(key: str) -> bool:
    """Is `key` declared here (a literal key or the search-source template)?"""
    return key in STATE_KEYS or any(pattern.fullmatch(key) for pattern in STATE_KEY_PATTERNS)
