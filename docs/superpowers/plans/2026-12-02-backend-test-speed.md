# Backend Test Speed-up Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bring the full backend test run from about 21.5 minutes to under 5 (about 4 expected) without deleting or weakening a test.

**Architecture:** Two test-only changes. (1) Every test read of `planning_runs` and `llm_calls` goes through shared helpers that see only rows written after the test began (marks taken when the `session` fixture opens), and a source-scanning guard test keeps whole-table reads out. (2) The `seeded` fixture restores a per-session snapshot of what the real `seed_all` writes, with bulk inserts, instead of running `seed_all` for every test.

**Tech Stack:** Python 3.13, pytest 9, SQLAlchemy 2 (Core and ORM), psycopg 3, PostgreSQL (test database `minemydinner_test`).

**Spec:** `docs/superpowers/specs/2026-12-02-backend-test-speed-design.md`

## Global Constraints

- Only files under `backend/tests/` change, plus `docs/phase-1-carryover.md`. Any product-code change (`backend/minemydinner/`, `backend/seed/`, migrations) needs the user's approval first: stop and ask.
- No test is deleted, skipped or weakened; every assertion keeps its meaning. The test count after the plan is at least 1,981 plus the tests this plan adds.
- The evaluation scenario sets (`backend/eval_data/`) are not touched. Subagents never open `scenarios_*heldout*.yaml` or `docs/private/heldout-requests.md`, and never grep or glob `backend/eval_data` broadly.
- Tests use only the test database. Nothing the suite does may leave committed rows in it.
- Python: the interpreter at `python.defaultInterpreterPath` in `.vscode/settings.json` (read it each time). No new packages; if one seems needed, stop and ask.
- Run pytest from `backend/`: `<python> -m pytest ...`.
- Git: the user does every git command that changes the repository. A subagent never runs `git add` or `git commit`; at a commit step the controller gives the user the exact commands and waits for "已提交". Commit messages are one short subject line. Read-only git commands are fine.
- Repository files are in English.
- Every finding a task review defers goes into `docs/phase-1-carryover.md` with a status tag, in a new section "Deferred from the backend test speed-up".

## Review Focus

1. **A helper that returns nothing hides a failing test.** If a test writes no run record, `latest_run` returns `None`, where the old read returned some old evaluation row. Callers that used the record must fail on `None`, not pass. Pinned in Task 1 (`test_latest_run_is_none_when_the_test_wrote_none`).
2. **Marks taken too late.** If the marks were taken after a fixture already wrote rows (for example a fixture that runs the graph), those rows would be hidden. Marks are taken when `session` opens, before any fixture that uses it writes. Pinned in Task 1 (`test_rows_written_by_a_fixture_count_as_this_tests`).
3. **Rows committed by another connection.** Tests that commit through their own factory (`test_llm_client.py`, `test_planning_eval.py`) keep their own watermarks. The guard must not force them onto the session marks. Covered by the guard's allow-list in Task 1.
4. **Restored seed differs from `seed_all`.** A column missed, a parent link lost, or a table `seed_all` writes that the snapshot does not copy. Pinned in Task 2 (`test_restored_seed_equals_seed_all`, `test_seed_all_writes_only_the_snapshot_tables`).
5. **A reseed after restore.** Tests that call `seed_all` again on a restored session (`test_personal_alias_survives_reseed`) must behave as before: the restored rows are `source == "seed"`, and the self diner exists, so `seed_all` updates and does not duplicate. Covered by the existing tests, which run unchanged in Task 2.

---

### Task 1: Run-record reads scoped to the test's own rows

**Files:**
- Modify: `backend/tests/conftest.py` (the `session` fixture)
- Create: `backend/tests/recorded.py`
- Create: `backend/tests/test_test_tools.py` (helper tests and the guard)
- Modify: `backend/tests/test_agent_graph.py` (lines near 163, 446, 612, 674, 1273-1279, 1302, 2363)
- Modify: `backend/tests/test_change_text.py` (near 106)
- Modify: `backend/tests/test_chat_api.py` (near 313, 364, 370)
- Modify: `backend/tests/test_agent_middleware.py` (near 61)
- Modify: `backend/tests/test_plan_edits_api.py` (near 337-345)

**Interfaces:**
- Produces, in `tests/recorded.py`:
  - `MARKS_KEY = "test_marks"`: the `session.info` key.
  - `mark_start(session: Session) -> None`: stores `{"planning_runs": int, "llm_calls": int}` (each `coalesce(max(id), 0)`) in `session.info[MARKS_KEY]`.
  - `latest_run(session: Session) -> PlanningRun | None`: the newest `PlanningRun` with id above the mark (`ORDER BY id DESC LIMIT 1`).
  - `runs_in_test(session: Session) -> list[PlanningRun]`: run records above the mark, in id order.
  - `run_count_in_test(session: Session) -> int`: `count(*)` above the mark.
  - `calls_in_test(session: Session) -> list[LlmCall]`: `llm_calls` rows above the mark, in id order.
  - Each helper raises `RuntimeError("session has no test marks")` when `session.info` has no marks, so a helper used on another session fails loudly.
- The `session` fixture in `conftest.py` calls `mark_start(test_session)` right after the session opens, before yielding.

- [ ] **Step 1: Write the failing helper tests in `tests/test_test_tools.py`**

```python
def test_latest_run_sees_only_this_tests_rows(session):
    assert latest_run(session) is None
    first = PlanningRecorder(rollback_session_factory(session)).start("t", {}, [], "p", "t", False)
    second = PlanningRecorder(rollback_session_factory(session)).start("t", {}, [], "p", "t", False)
    assert latest_run(session).id == second
    assert [r.id for r in runs_in_test(session)] == [first, second]
    assert run_count_in_test(session) == 2

def test_latest_run_is_none_when_the_test_wrote_none(session):
    assert latest_run(session) is None and runs_in_test(session) == []
    assert run_count_in_test(session) == 0

def test_calls_in_test_sees_only_this_tests_rows(session):
    # Add two LlmCall rows with the minimum required columns; assert calls_in_test returns
    # exactly those two, in id order.

def test_rows_written_by_a_fixture_count_as_this_tests(session, recorded_run):
    # `recorded_run` is a local fixture that depends on `session` and starts one run.
    assert latest_run(session).id == recorded_run

def test_helpers_refuse_a_session_without_marks(engine):
    with Session(engine) as other:
        with pytest.raises(RuntimeError, match="no test marks"):
            latest_run(other)
```

Use `PlanningRecorder.start`'s real signature (see `minemydinner/agent/records.py`; `test_agent_middleware.py`'s `run_planner` calls it) and `LlmCall`'s real required columns (see `minemydinner/models/agent.py`).

- [ ] **Step 2: Run them to see them fail**

Run: `<python> -m pytest tests/test_test_tools.py -q`
Expected: FAIL at import (`tests.recorded` does not exist).

- [ ] **Step 3: Implement `tests/recorded.py` and call `mark_start` in the `session` fixture**

- [ ] **Step 4: Run the helper tests**

Run: `<python> -m pytest tests/test_test_tools.py -q`
Expected: 5 passed.

- [ ] **Step 5: Write the guard test in `tests/test_test_tools.py`**

```python
ALLOWED = {"recorded.py", "test_llm_client.py", "test_planning_eval.py"}
# test_llm_client.py and test_planning_eval.py commit through their own factories and keep
# their own id watermarks; recorded.py holds the helpers.
WHOLE_TABLE = re.compile(r"select\((PlanningRun|LlmCall)\)|select_from\((PlanningRun|LlmCall)\)")

def test_no_test_reads_a_whole_record_table():
    found = [
        f"{path.name}:{number}"
        for path in sorted(Path(__file__).parent.glob("*.py")) if path.name not in ALLOWED
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if WHOLE_TABLE.search(line)
    ]
    assert found == [], "read run records through tests/recorded.py: " + ", ".join(found)
```

The guard ignores `delete(LlmCall)` (several tests hide kept rows that product code would read; those stay) and column selects such as `select(LlmCall.task)`. The guard file itself must not contain a matching literal outside the regex.

- [ ] **Step 6: Run the guard to see it fail**

Run: `<python> -m pytest tests/test_test_tools.py::test_no_test_reads_a_whole_record_table -q`
Expected: FAIL listing `test_agent_graph.py`, `test_change_text.py`, `test_chat_api.py`, `test_agent_middleware.py` and `test_plan_edits_api.py` lines.

- [ ] **Step 7: Move every listed read onto the helpers**

- `run_record`, `latest_record` (`test_agent_graph.py`) and the copy in `test_change_text.py` keep their names and their `expire_all()`; their body becomes `latest_run(env.session)`.
- The inline `...order_by(PlanningRun.id.desc())).first()` reads (`test_agent_graph.py` near 446, 674, 1302; `test_chat_api.py` near 313, 364, 370) become `latest_run(session)` on the same session.
- `test_non_planning_message_records_nothing` (near 1273-1279) uses `run_count_in_test` before and after.
- `test_task_name_is_configurable` (near 612) reads `calls_in_test(session)`. Keep its `delete(LlmCall)` line.
- `calls` in `test_agent_middleware.py` returns `calls_in_test(session)`. Keep the `delete(LlmCall)` in `make_env`.
- `test_plan_edits_api.py` near 337-345 uses `run_count_in_test`.

No assertion changes. If a test then fails, the old read was hiding something: stop and report it to the controller rather than loosening the assertion.

- [ ] **Step 8: Run the guard and the changed files**

Run: `<python> -m pytest tests/test_test_tools.py tests/test_agent_graph.py tests/test_change_text.py tests/test_chat_api.py tests/test_agent_middleware.py tests/test_plan_edits_api.py tests/test_plan_card.py -q --durations=10`
Expected: all pass; no test in the durations list over 2 s. (`test_plan_card.py` imports fixtures from `test_agent_graph.py`.)

- [ ] **Step 9: Run the full suite**

Run: `<python> -m pytest -q --durations=20`
Expected: all pass, 1,981 + 6 tests; total time noted in the report (expected about 8 minutes).

- [ ] **Step 10: Commit (the user runs it)**

```bash
git add backend/tests/
git commit -m "test: read run records from the test's own rows"
```

---

### Task 2: Seed from a per-session snapshot

**Files:**
- Modify: `backend/tests/conftest.py` (add the snapshot fixture)
- Modify: `backend/tests/recipefakes.py` (`seeded`)
- Modify: `backend/tests/test_imports_api.py` (its local `seeded`, near 75)
- Modify: `backend/tests/test_normalize.py` (its `session_seeded`, near 9)
- Test: `backend/tests/test_test_tools.py`

**Interfaces:**
- Consumes: the `engine` fixture (`conftest.py`); `minemydinner.seed.seed_all`.
- Produces:
  - `SEED_TABLES = ("ingredients", "cookware", "always_in_stock", "diners")` in `conftest.py`: the tables `seed_all` writes, in insert order.
  - Session-scoped fixture `seed_snapshot(engine) -> dict[str, list[dict]]`: maps each table in `SEED_TABLES` to its rows (every column, ids included) as the real `seed_all` writes them. It runs `seed_all` in a transaction on its own connection, reads the rows ordered by primary key, and rolls back.
  - `restore_seed(session: Session, snapshot: dict[str, list[dict]]) -> None` in `tests/recipefakes.py`: bulk-inserts the snapshot rows (Core `insert(table)` with a list of dicts) in `SEED_TABLES` order. Ingredients with no `parent_id` go in before those with one. Then it flushes.
  - `seeded(session, seed_snapshot)` in `tests/recipefakes.py`: calls `restore_seed` and returns the session, as before.

- [ ] **Step 1: Write the failing tests in `tests/test_test_tools.py`**

```python
def table_rows(connection, names):  # rows of each table, ordered by primary key, as dicts

def test_seed_all_writes_only_the_snapshot_tables(engine):
    # In a transaction on its own connection (rolled back): count rows of every table,
    # run seed_all, count again; the set of tables whose count changed == set(SEED_TABLES).

def test_restored_seed_equals_seed_all(engine, seed_snapshot):
    # Connection A, rolled back: restore_seed into a Session on it, read SEED_TABLES.
    # Assert the rows equal seed_snapshot exactly (ids and every column).
    # Connection B, rolled back: run the real seed_all, read SEED_TABLES.
    # Assert A's rows equal B's once ids are replaced by names: ingredients and cookware
    # keyed by name_zh, parent_id as the parent's name_zh, always_in_stock as ingredient
    # name_zh, diners as (display_name, is_self).
```

- [ ] **Step 2: Run them to see them fail**

Run: `<python> -m pytest tests/test_test_tools.py -q -k seed`
Expected: FAIL (`seed_snapshot` / `restore_seed` not defined).

- [ ] **Step 3: Implement `SEED_TABLES`, `seed_snapshot`, `restore_seed` and the new `seeded`**

- [ ] **Step 4: Run the seed tests**

Run: `<python> -m pytest tests/test_test_tools.py -q -k seed`
Expected: 2 passed.

- [ ] **Step 5: Point the two local copies at the shared fixture**

`test_imports_api.py`'s `seeded` and `test_normalize.py`'s `session_seeded` restore the snapshot the same way (import `seeded` from `tests.recipefakes`, as other modules do, or have `session_seeded` depend on it). `test_seed.py` keeps its own `seeded`, which calls the real `seed_all`: it tests the seeder. In-test `seed_all` calls (`test_planning_eval.py`, `test_personal_aliases.py`'s reseed test) stay.

- [ ] **Step 6: Run the full suite**

Run: `<python> -m pytest -q --durations=20`
Expected: all pass, 1,981 + 8 tests, total under 5 minutes; the setup of a `seeded` test well under 0.1 s.

- [ ] **Step 7: Commit (the user runs it)**

```bash
git add backend/tests/
git commit -m "test: seed from a per-session snapshot"
```

---

### Task 3: Record the result

**Files:**
- Modify: `docs/phase-1-carryover.md`

- [ ] **Step 1: Run the full suite once more and note the time and count**

Run: `<python> -m pytest -q`
Expected: all pass, under 5 minutes.

- [ ] **Step 2: Update the carryover item "Speed up and tidy the backend test suite"**

Change its tag to `Done` and fold it under that section's "Closed items". Add a status line: the date, before and after (1,295 s for 1,981 tests → measured time and count), what changed (record reads scoped to the test's rows with a guard; seed restored from a per-session snapshot), and that merging duplicate tests was dropped by the user. Add the section "Deferred from the backend test speed-up" with any deferred review findings (status-tagged), or none if there are none.

- [ ] **Step 3: Commit (the user runs it)**

```bash
git add docs/phase-1-carryover.md
git commit -m "docs: carryover, backend test speed-up done"
```
