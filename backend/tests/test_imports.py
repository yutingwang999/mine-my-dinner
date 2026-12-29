"""The main agent's tools, the evaluation runners and the planner's tools import no private
name from another module of the app.

Checked: every file under `agent/main/` and `evaluation/`, and `planning/tools.py`. Private
imports in `api/`, and in `planning/` outside `planning/tools.py`, are not checked."""

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "minemydinner"
CHECKED = [
    *sorted((PACKAGE / "agent" / "main").rglob("*.py")),
    *sorted((PACKAGE / "evaluation").rglob("*.py")),
    PACKAGE / "planning" / "tools.py",
]

def _private_imports() -> set[tuple[str, str, str]]:
    found = set()
    for path in CHECKED:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom):
                continue
            module = "." * node.level + (node.module or "")
            if not (node.level or module.split(".")[0] == "minemydinner"):
                continue
            for alias in node.names:
                if alias.name.startswith("_") and not alias.name.startswith("__"):
                    found.add((path.relative_to(PACKAGE).as_posix(), module, alias.name))
    return found


def test_no_private_cross_module_imports():
    assert sorted(_private_imports()) == [], "private names imported across modules"
