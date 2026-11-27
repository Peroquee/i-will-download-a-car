"""The split of the unit tests over the nodes of the unit job (tests/helpers/ci_split.py).

The proof that no test is lost or run twice: over the REAL collection of this run (every item,
before a node took its share: `tests/conftest.py` keeps it), every file lands on exactly one node
for 2 to 6 nodes, so the union of the nodes is the full collection and no test is in two of them."""

from __future__ import annotations

import json

import pytest

from tests.conftest import FULL_COLLECTION
from tests.helpers import ci_split
from tests.helpers.ci_split import assign, file_of, load_weights, node_from_env, select

pytestmark = pytest.mark.unit


@pytest.fixture
def every_item(request):
    return request.config.stash[FULL_COLLECTION]


@pytest.mark.parametrize("total", [1, 2, 3, 4, 6])
def test_every_test_runs_on_exactly_one_node_over_the_real_collection(every_item, total):
    all_ids = [item.nodeid for item in every_item]
    assert len(all_ids) == len(set(all_ids)), "test ids are unique"
    selected = []
    for index in range(total):
        mine, rest = select(every_item, index, total)
        assert len(mine) + len(rest) == len(every_item)
        assert {item.nodeid for item in mine}.isdisjoint(item.nodeid for item in rest)
        selected.append([item.nodeid for item in mine])
    flat = [nodeid for node in selected for nodeid in node]
    assert sorted(flat) == sorted(all_ids), "the union of the nodes is the full collection"
    assert len(flat) == len(set(flat)), "no test is on two nodes"
    if total > 1 and len({file_of(item) for item in every_item}) >= total:
        assert all(selected), "every node has tests"


def test_a_file_is_never_cut_in_two(every_item):
    for total in (2, 3):
        homes: dict[str, int] = {}
        for index in range(total):
            for item in select(every_item, index, total)[0]:
                assert homes.setdefault(file_of(item), index) == index, file_of(item)


def test_the_split_is_deterministic_and_does_not_depend_on_the_order_of_the_files():
    files = [f"tests/unit/test_{name}.py" for name in "abcdefghijklmnopqrstuvwxyz"]
    first = assign(files, 3)
    assert assign(files, 3) == first
    assert assign(list(reversed(files)), 3) == first
    assert assign(files + files, 3) == first, "a file listed twice is placed once"


def test_the_nodes_are_balanced_by_weight():
    weights = load_weights()
    files = sorted(weights)
    for total in (2, 3):
        placed = assign(files, total, weights)
        loads = [sum(weights[f] for f in files if placed[f] == node) for node in range(total)]
        # heaviest first onto the lightest node: the difference is at most the heaviest single file
        assert max(loads) - min(loads) <= max(weights.values()), loads


def test_a_file_without_a_weight_still_gets_a_node():
    placed = assign(["tests/unit/test_new_one.py", "tests/unit/test_new_two.py"], 2, {})
    assert sorted(placed.values()) == [0, 1]


def test_the_table_is_valid_and_names_files_of_the_unit_tests():
    table = json.loads(ci_split.WEIGHTS_FILE.read_text(encoding="utf-8"))
    assert table
    assert all(name.startswith("tests/unit/test_") and name.endswith(".py") for name in table)
    assert all(isinstance(value, int) and value >= 1 for value in table.values())


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, (0, 1)),
        ({"CI_NODE_INDEX": "", "CI_NODE_TOTAL": ""}, (0, 1)),
        ({"CI_NODE_INDEX": "1", "CI_NODE_TOTAL": "1"}, (0, 1)),
        # what GitLab really sets in a job that is not parallel (the ui and integration jobs):
        ({"CI_NODE_INDEX": "", "CI_NODE_TOTAL": "1"}, (0, 1)),
        ({"CI_NODE_TOTAL": "1"}, (0, 1)),
        ({"CI_NODE_INDEX": "7", "CI_NODE_TOTAL": "1"}, (0, 1)),  # no split, whatever the index says
        ({"CI_NODE_INDEX": "1"}, (0, 1)),  # no total: no split
        ({"CI_NODE_INDEX": "1", "CI_NODE_TOTAL": "2"}, (0, 2)),
        ({"CI_NODE_INDEX": "2", "CI_NODE_TOTAL": "2"}, (1, 2)),
        ({"CI_NODE_INDEX": " 3 ", "CI_NODE_TOTAL": "4"}, (2, 4)),
    ],
)
def test_the_node_comes_from_the_gitlab_variables_and_a_local_run_has_none(env, expected):
    assert node_from_env(env) == expected


@pytest.mark.parametrize(
    "env",
    [
        {"CI_NODE_TOTAL": "2"},  # no index: a node that ran everything would hide a broken split
        {"CI_NODE_INDEX": "", "CI_NODE_TOTAL": "2"},
        {"CI_NODE_INDEX": "0", "CI_NODE_TOTAL": "2"},
        {"CI_NODE_INDEX": "3", "CI_NODE_TOTAL": "2"},
        {"CI_NODE_INDEX": "x", "CI_NODE_TOTAL": "2"},
        {"CI_NODE_INDEX": "1", "CI_NODE_TOTAL": "0"},
        {"CI_NODE_INDEX": "1", "CI_NODE_TOTAL": "two"},
    ],
)
def test_a_broken_pair_of_variables_is_an_error_not_everything(env):
    with pytest.raises(ValueError, match="CI_NODE"):
        node_from_env(env)


def test_without_the_variables_everything_is_selected(every_item):
    selected, rest = select(every_item, 0, 1)
    assert selected == list(every_item)
    assert rest == []
