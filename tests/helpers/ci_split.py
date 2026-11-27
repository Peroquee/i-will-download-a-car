"""Splitting the unit tests over the nodes of a GitLab `parallel:` job (memory limit of the runner).

The runner's job container may use 1.2 GB; one process that runs every unit test grows to about
1.5 GB (every test that builds the whole app leaves a few ten MB behind). So the unit job runs on N
nodes (`parallel: N`), each node in ONE process with about 1/N of the test FILES. A whole
file always stays together (its tests share module state and fixtures), which also makes the
split safe without xdist's `--dist loadfile`.

The assignment is deterministic and needs nothing but the list of files: they are placed heaviest
first on the node that is lightest so far (ties: the lower node). The weight of a file is the growth
of the process while its tests ran, in MB, measured once (`ci_split_weights.json`; a file
that is not in it counts as `DEFAULT_WEIGHT`). A stale table only makes the split a little
uneven, it can never lose or repeat a test: `tests/unit/test_ci_split.py` proves that every file
lands on exactly one node.

Without `CI_NODE_TOTAL` (a local run, the other jobs) nothing is split.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

WEIGHTS_FILE = Path(__file__).with_name("ci_split_weights.json")
DEFAULT_WEIGHT = 8  # MB: about the median of the measured files


def load_weights(path: Path = WEIGHTS_FILE) -> dict[str, int]:
    return {
        str(name): int(value)
        for name, value in json.loads(path.read_text(encoding="utf-8")).items()
    }


def assign(
    files: Iterable[str], total: int, weights: Mapping[str, int] | None = None
) -> dict[str, int]:
    """File -> node (0-based). Same files and weights always give the same answer."""
    if total < 1:
        raise ValueError("total must be at least 1")
    table = load_weights() if weights is None else weights
    unique = sorted(set(files))
    loads = [0] * total
    placed: dict[str, int] = {}
    for name in sorted(unique, key=lambda f: (-table.get(f, DEFAULT_WEIGHT), f)):
        node = min(range(total), key=lambda i: (loads[i], i))
        loads[node] += table.get(name, DEFAULT_WEIGHT)
        placed[name] = node
    return placed


def node_from_env(env: Mapping[str, str]) -> tuple[int, int]:
    """(index 0-based, total) from GitLab's CI_NODE_INDEX (1-based) and CI_NODE_TOTAL.

    (0, 1) means no split (no total, or a total of 1). For more than one node a missing or
    nonsensical index (or a total that is not a number) is an error, not a silent "run everything":
    a node that ran everything would hide a broken split behind a green job."""
    raw_total = env.get("CI_NODE_TOTAL", "").strip()
    raw_index = env.get("CI_NODE_INDEX", "").strip()
    # A job that is not parallel gets CI_NODE_TOTAL=1 and an EMPTY CI_NODE_INDEX from GitLab (the
    # other jobs of the pipeline: ui, integration, ...): with no total, or a total of 1, there is no
    # split, whatever the index says.
    if raw_total in ("", "1"):
        return 0, 1
    try:
        total, index = int(raw_total), int(raw_index)
    except ValueError:
        raise ValueError(
            f"CI_NODE_INDEX={raw_index!r} CI_NODE_TOTAL={raw_total!r} are not whole numbers"
        ) from None
    if total < 1 or not 1 <= index <= total:
        raise ValueError(f"CI_NODE_INDEX={index} is not a node of CI_NODE_TOTAL={total}")
    return index - 1, total


def file_of(item: Any) -> str:
    """The test file of a collected item, as the repository path (`tests/unit/test_x.py`)."""
    return str(item.nodeid).split("::", 1)[0]


def select(items: Sequence[Any], index: int, total: int, weights: Mapping[str, int] | None = None):
    """(selected, deselected) items for node `index` of `total`; one node selects everything."""
    if total <= 1:
        return list(items), []
    placed = assign((file_of(item) for item in items), total, weights)
    selected = [item for item in items if placed[file_of(item)] == index]
    deselected = [item for item in items if placed[file_of(item)] != index]
    return selected, deselected
