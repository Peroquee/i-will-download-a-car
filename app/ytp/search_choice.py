"""The sources a user last searched with (#159), kept per account in `accounts.search_sources`.

Saved when a search is submitted (the page sends the ticked names with the search), read back with
the sources list. Only registry names are ever stored; what is no longer usable (removed, switched
off, unavailable) is dropped when it is read, and a source added later is simply not in the list,
so it starts unticked.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from .db import Database


def load(db: Database, account_id: int, usable: Iterable[str]) -> list[str]:
    """The stored names that are still in `usable`, in the order of `usable`; [] if none."""
    rows = db.query("SELECT search_sources FROM accounts WHERE id = ?", (account_id,))
    if not rows or not rows[0]["search_sources"]:
        return []
    try:
        stored = json.loads(rows[0]["search_sources"])
    except ValueError:
        return []
    if not isinstance(stored, list):
        return []
    wanted = {name for name in stored if isinstance(name, str)}
    return [name for name in usable if name in wanted]


def save(db: Database, account_id: int, names: Iterable[str]) -> None:
    """Remember `names` (already checked against the registry) as this account's choice.
    An empty choice is never stored (the search refuses it), so it cannot wipe one."""
    unique = list(dict.fromkeys(names))
    if not unique:
        return
    text = json.dumps(unique, separators=(",", ":"))
    rows = db.query("SELECT search_sources FROM accounts WHERE id = ?", (account_id,))
    if rows and rows[0]["search_sources"] == text:
        return  # the usual case: the same ticks as last time, no write
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET search_sources = ? WHERE id = ?", (text, account_id))
