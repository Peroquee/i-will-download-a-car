"""Every `app_state` key the app writes is declared in `ytp.state_keys` (#123).

The test resolves each `set_state(...)` call in `app/ytp/` to its key: a string literal, a
module constant (also an imported alias such as `KEY_LAST_HEARTBEAT`), or
`STATE_KEY.format(name=...)`. The one indirection is `monitor._store(db, key, ...)`, whose
callers pass declared constants; that function checks the key itself at runtime.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from ytp import state_keys

APP = Path(__file__).resolve().parents[2] / "app" / "ytp"


def calls(path: Path) -> list[ast.Call]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name == "set_state":
            found.append(node)
    return found


def module_name(path: Path) -> str:
    relative = path.relative_to(APP).with_suffix("")
    parts = ["ytp", *relative.parts]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def resolve(key: ast.expr, module) -> str | None:
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return key.value
    if isinstance(key, ast.Name):
        value = getattr(module, key.id, None)
        return value if isinstance(value, str) else None
    if (
        isinstance(key, ast.Call)
        and isinstance(key.func, ast.Attribute)
        and key.func.attr == "format"
        and isinstance(key.func.value, ast.Name)
    ):
        template = getattr(module, key.func.value.id, None)
        return template.format(name="test") if isinstance(template, str) else None
    return None


def test_every_state_key_written_is_declared():
    unresolved: list[tuple[str, int]] = []
    seen: set[str] = set()
    for path in sorted(APP.rglob("*.py")):
        module = importlib.import_module(module_name(path))
        for call in calls(path):
            if len(call.args) < 2:
                continue
            key = resolve(call.args[1], module)
            if key is None:
                unresolved.append((path.name, call.lineno))
                continue
            seen.add(key)
            assert state_keys.is_state_key(key), (
                f"{path.name}:{call.lineno} writes undeclared {key!r}"
            )
    # monitor._store's caller hands it one of the declared ALERTS_* keys; the function checks it.
    assert [name for name, _line in unresolved] == ["monitor.py"], unresolved
    assert {"scheduler.last_heartbeat", "storage.sizes", "search.test.enabled"} <= seen


@pytest.mark.parametrize("key", sorted(state_keys.STATE_KEYS))
def test_the_declared_keys_are_valid_and_unique(key):
    assert state_keys.is_state_key(key)
    assert not key.endswith(".tmp")
    assert key.count(".") >= 1


def test_an_undeclared_key_is_refused():
    assert not state_keys.is_state_key("not.declared")
    assert not state_keys.is_state_key("search..enabled")
