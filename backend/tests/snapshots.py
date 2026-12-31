"""Snapshots of what models see: the tool specs, the pinned versions and key tool results.

`python -m tests.snapshots --write-specs` (run from `backend/`) rewrites `specs.json` in the
app's import order. Run the result snapshot tests with `MMD_WRITE_SNAPSHOTS=1` to rewrite the
result files. Rewrite a snapshot only when a change to what models see was accepted.
"""

import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# tests/snapshots/ must never get an __init__.py: it would shadow this module.
SNAPSHOT_DIR = Path(__file__).resolve().parent / "snapshots"
SPECS_PATH = SNAPSHOT_DIR / "specs.json"
RESULTS_DIR = SNAPSHOT_DIR / "results"
WRITE_VARIABLE = "MMD_WRITE_SNAPSHOTS"

# The versions the app records today (its import order). A change to any of them is a failure.
VERSIONS: dict[str, str] = {
    "main": "04101ed4a296",
    "planner": "879ee251b6eb",
    "picker": "8af3a84018f5",
    "parse": "d6b748c00cfe",
    "reader": "cf0dd64dba2a",
}


def _main_tools() -> Any:
    from minemydinner.agent.main.tools import ALL_TOOLS
    from minemydinner.planning.tools import tools_spec

    return tools_spec(ALL_TOOLS, [])


def _planner_tools() -> Any:
    from minemydinner.agent.planner import PlanProposal
    from minemydinner.planning.tools import PLANNER_TOOLS, tools_spec

    return tools_spec(PLANNER_TOOLS, [PlanProposal])


def _pick_tools() -> Any:
    from minemydinner.agent.picker import PickerAnswer
    from minemydinner.agent.planner import PICK_TOOLS
    from minemydinner.planning.tools import tools_spec

    return tools_spec(PICK_TOOLS, [PickerAnswer])


def _parsed_request() -> Any:
    from minemydinner.agent.request import ParsedRequest

    return ParsedRequest.model_json_schema()


def _follow_up_reading() -> Any:
    from minemydinner.agent.follow_up import FollowUpReading

    return FollowUpReading.model_json_schema()


def _intent() -> Any:
    from minemydinner.agent.graph import Intent

    return Intent.model_json_schema()


# Each model-facing surface, built when called (so the caller's import order applies).
SPEC_SURFACES: dict[str, Callable[[], Any]] = {
    "main_tools": _main_tools,
    "planner_tools": _planner_tools,
    "pick_tools": _pick_tools,
    "parsed_request": _parsed_request,
    "follow_up_reading": _follow_up_reading,
    "intent": _intent,
}


def current_versions() -> dict[str, str]:
    """The versions as this process's modules computed them on import."""
    from minemydinner.agent.follow_up import READER_SCHEMA_VERSION
    from minemydinner.agent.main.tools import MAIN_TOOLS_VERSION
    from minemydinner.agent.planner import PICK_TOOLS_VERSION, TOOLS_VERSION
    from minemydinner.agent.request import PARSE_SCHEMA_VERSION

    return {
        "main": MAIN_TOOLS_VERSION,
        "planner": TOOLS_VERSION,
        "picker": PICK_TOOLS_VERSION,
        "parse": PARSE_SCHEMA_VERSION,
        "reader": READER_SCHEMA_VERSION,
    }


def dump_specs() -> str:
    """Every spec surface and the current versions, as the text `specs.json` holds."""
    data = {
        "specs": {name: build() for name, build in SPEC_SURFACES.items()},
        "versions": current_versions(),
    }
    return json.dumps(data, sort_keys=False, ensure_ascii=False, indent=2)


def read_text(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as file:
        return file.read()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as file:
        file.write(text)


def assert_snapshot(name: str, text: str) -> None:
    """Compare `text` with `results/<name>.txt` byte for byte; with MMD_WRITE_SNAPSHOTS=1,
    write the file instead and fail the test."""
    import pytest

    path = RESULTS_DIR / f"{name}.txt"
    if os.environ.get(WRITE_VARIABLE) == "1":
        write_text(path, text)
        pytest.fail(f"snapshot written: {path.name}")
    if not path.exists():
        pytest.fail(f"no snapshot {path.name}; run with {WRITE_VARIABLE}=1 to write it")
    expected = read_text(path)
    if text != expected:
        pytest.fail(f"snapshot {path.name} differs: {first_difference(expected, text)}")


def first_difference(expected: str, actual: str) -> str:
    """The first line that differs, as `line N: expected ... got ...`."""
    want, got = expected.split("\n"), actual.split("\n")
    for number, (left, right) in enumerate(zip(want, got, strict=False), start=1):
        if left != right:
            return f"line {number}: expected {left!r}, got {right!r}"
    number = min(len(want), len(got)) + 1
    return f"line {number}: expected {len(want)} lines, got {len(got)}"


# Where a text names a database id: a JSON `"id"`, `"recipe_id"` or `"plan_id"` value (with
# or without a space), or the number that starts a `- <id> title` listing line. Only these
# places are swapped, so on a fresh database a small id (1, 2) never swaps a count or a
# headcount that happens to equal it.
_ID_PLACES = (r'(?<="id":)', r'(?<="id": )', r'(?<="recipe_id":)', r'(?<="recipe_id": )',
              r'(?<="plan_id":)', r'(?<="plan_id": )', r"(?m)(?<=^- )")
# An id this large left anywhere after the swap is an id in a place `_ID_PLACES` misses
# (smaller values may be any other number). A number next to a digit or a dash is part of a
# date or a longer number (2026 in 2026-12-24), so it never counts.
_LEFT_ID_MIN = 100


def stable(text: str, ids: dict[int, str]) -> str:
    """`text` with each id in `ids` (a recipe or plan id a reused database can change) swapped
    for `<id:title>`. Store keys and created times are fixed by the test, so they stay."""
    for value, title in ids.items():
        for place in _ID_PLACES:
            text = re.sub(rf"{place}{value}(?!\d)", f"<id:{title}>", text)
        if value >= _LEFT_ID_MIN and re.search(rf"(?<![\d-]){value}(?![\d-])", text):
            raise AssertionError(f"id {value} ({title}) is left in the text: add its place")
    return text


def main(argv: list[str]) -> int:
    if argv != ["--write-specs"]:
        print("usage: python -m tests.snapshots --write-specs", file=sys.stderr)
        return 2
    import minemydinner.main  # noqa: F401  (the app's import order)

    write_text(SPECS_PATH, dump_specs())
    print(f"wrote {SPECS_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
