# Backend test speed-up: design

Branch: `chore/backend-test-speed`. Carryover item: "Speed up and tidy the backend test suite" (`docs/phase-1-carryover.md`, section "Deferred from Phase 1 plan 3b-3a").

## Why

Every plan task runs the full backend suite, and one run takes about 21.5 minutes. The goal is a full run under 5 minutes (about 4 expected) with the same protection: no test deleted or weakened.

## What the profiling found (2026-12-02, no code changed)

`pytest --durations=0`: 1,981 tests passed in 1,295 s.

| Where the time goes | Time | Share |
|---|---|---|
| Tests that read the whole `planning_runs` table (126 tests: 120 in `test_agent_graph.py`, 4 in `test_change_text.py`, 2 in `test_chat_api.py`) | ~780 s | 60% |
| Setup before each test, mostly the `seeded` fixture | ~380 s | 29% |
| Other test bodies and pytest overhead | ~130 s | 11% |

1. **Whole-table reads.** The test helpers that fetch the latest run record (`run_record`, `latest_record` and the helpers built on them in `test_agent_graph.py`, and similar reads in `test_change_text.py`, `test_chat_api.py`, `test_agent_middleware.py`) use `select(PlanningRun).order_by(PlanningRun.id.desc())...first()` or `select(LlmCall)` with no limit. The test database keeps `planning_runs` (10,483 rows, 185 MB) and `llm_calls` (43,196 rows) from evaluation runs on purpose (`KEPT_TABLES` in `evaluation/planning.py`), so each such read fetches every row and decodes about 150,000 JSON values (about 4.7 s). Every `test_agent_graph.py` test over 2 s does this; the median graph test takes 0.37 s. The cost grows with every evaluation round.
2. **Seeding per test.** `seeded` calls the real `seed_all` before each test: one lookup per dictionary entry (222 ingredients) plus inserts, about 0.35 s per test, for about 1,000 tests. The rows are rolled back after each test.
3. Merging duplicate tests would save little; it is out of scope (user, 2026-12-02).

A side finding: `test_agent_graph.py` near line 612 asserts that every `llm_calls` row has task `planning_eval`, but it reads the whole table, including evaluation rows. It passes only because those rows happen to have the same task. Limiting the read to the test's own rows makes the test check what it means to.

## Goals

- A full backend run under 5 minutes on the user's machine (about 4 expected).
- The same tests, all passing, with the same assertions; the test count does not drop.
- The speed does not depend on how many rows evaluation runs leave in the test database.

## Non-goals

- Merging or deleting duplicate tests (user decision).
- Changing product code, including `seed_all` and the evaluation runner's kept tables.
- Clearing the old `planning_runs` / `llm_calls` rows from the test database.
- Running tests in parallel (would need a new package).

## Anti-goals

- A test that reads less than before and so stops catching a bug it caught.
- Seeded data in a test that differs from what `seed_all` produces (values or ids).
- Anything committed to the test database by the test suite.

## Constraints

- Only files under `backend/tests/` change, plus docs. Product code changes need the user's approval first.
- No test that guards a past bug or a stated rule is deleted; the evaluation scenario sets are not touched.
- Only the test database (`minemydinner_test`); the interpreter from `.vscode/settings.json`; no new packages.
- Subagents never open `scenarios_*heldout*.yaml` or `docs/private/heldout-requests.md`, and never grep or glob `backend/eval_data` broadly.

## Approaches

### Run-record reads

- **A. Add a limit or filter at each read.** About 15 places, each fixed on its own; nothing stops a new test from reading the whole table again.
- **B. Shared helpers scoped to the test's own rows, plus a guard test (chosen).** One place defines the reads; the guard keeps new tests from going back to whole-table reads.

### Seeding

- **A. Snapshot and bulk restore (chosen).** Run the real `seed_all` once per test session in a rolled-back transaction, keep its rows (with ids) in memory, and insert them again per test in a few bulk statements.
- **B. One outer transaction for the whole session, a savepoint per test.** Fastest, but tests that open their own connections (checkpointer, evaluation, chat API) would not see the seeded rows, and tests could affect each other. Rejected.
- **C. Commit the dictionary to the test database once.** The evaluation runner refuses a test database whose non-kept tables are not empty, and a killed run would leave the rows behind. Rejected.
- Making `seed_all` itself faster is product code, so it is out of scope.

The user chose run-record B and seeding A (2026-12-02).

## Design

### 1. Reads scoped to the test's rows

- When the `session` fixture opens, it records the highest `planning_runs.id` and `llm_calls.id` (0 when empty) as the test's starting marks. Only database tests pay for this, and it is two indexed queries.
- Shared helpers in the test tools return only rows above those marks:
  - the latest run record of this test (`LIMIT 1`, newest id first);
  - this test's run records and this test's `llm_calls` rows, in id order;
  - counts where a test checks that nothing was recorded.
- Every existing whole-table read of `PlanningRun` or `LlmCall` in `backend/tests/` uses these helpers. Each assertion keeps its meaning: "the latest record" stays the latest record, and "nothing recorded" compares this test's count before and after.
- A guard test reads the source of `backend/tests/*.py` (no database) and fails, naming the file and line, when `select(PlanningRun)` or `select(LlmCall)` appears outside the helpers' module. Reads that filter by run id or thread id may be allowed by name in the guard if any remain; the builder decides the exact rule and keeps it simple.

### 2. Seeding from a snapshot

- A session-scoped fixture opens a connection and a transaction, calls the real `seed_all`, reads every row it wrote in `ingredients`, `cookware`, `always_in_stock` and `diners` (all columns, ids included), and rolls back.
- The shared `seeded` fixture (`tests/recipefakes.py`) inserts those rows with bulk inserts in the test's session instead of calling `seed_all`. Parents go in before children, or `parent_id` is set after the insert. The fixture still flushes and returns the session, so callers do not change.
- The copy of `seeded` in `test_imports_api.py` uses the shared one. `test_seed.py` keeps calling the real `seed_all`: it tests the seeder.
- Ids cannot collide: sequences do not roll back, so ids handed out after the snapshot are higher.
- A test checks that the restored rows equal what `seed_all` writes (same tables, ids and values), so the snapshot cannot drift from the seeder. If `seed_all` starts writing another table, that test must fail.

### 3. Verification

- A full run before the change (done: 1,295 s, 1,981 passed) and after each task; the final run is under 5 minutes with the same number of tests, all passing.
- `--durations=20` after the change to confirm no test still reads a whole table.

## Left to the builder

- Helper names and which test-tools module holds them.
- How the marks are stored (for example `session.info`).
- The bulk-insert form (Core `insert` with a list of dicts, or `executemany`).
- The guard's exact matching rule.
- Task order and size, as long as each task leaves the suite green.

## Docs

- The carryover item gets a status line when the plan ends (`Done` with the before and after times, or what remains), and any finding a task review defers goes into `docs/phase-1-carryover.md` with a status tag.
- If a doc under `docs/` that has a Chinese copy in `docs/private/` changes, the copy changes with it.
