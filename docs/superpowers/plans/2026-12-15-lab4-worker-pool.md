# Lab 4 — Worker Pool Synchronization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a PostgreSQL-backed task queue and a worker-pool Deployment to the Lab 3 service, demonstrating naive-claim duplication, its fix via `FOR UPDATE SKIP LOCKED`, lease/heartbeat/fencing-token crash protection, idempotent result writes, pool throughput X(W) with a USL fit, Little's Law for the queue, graceful SIGTERM shutdown, variant 13's failure scenario Ф3, and additional requirement Д2 (`run_after`).

**Architecture:** A new `worker/` top-level package (separate process, separate Docker image) polls the `tasks` table, claims one row at a time via an atomic `UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED)`, fetches the source record from the existing `web` service over HTTP, runs a pure-Python LCG-slice + histogram-stretch transform (no numpy/numba, per spec), and writes `task_results` + completes the task in one transaction via `ON CONFLICT DO NOTHING`. `web` owns the `tasks`/`task_results` schema, the task-creation/listing endpoints, and the expired-lease reaper (run there, not duplicated in every worker, to avoid two reapers racing on the same rows). The existing `loadgen` generator gains a task-creation mode. Live-cluster experiments (duplication rate, throughput series, Little's Law, SIGTERM, Ф3, Д2) reuse Lab 3's kind cluster, Prometheus, and `analysis/scalability.py`.

**Tech Stack:** Python 3.12, FastAPI + SQLAlchemy(async)/asyncpg (existing `web`), a plain `asyncpg`-based worker (no ORM, for exact control over the locking SQL), `prometheus_client`, Alembic, `requests` (worker's HTTP fetch + generator's task-creation calls), pytest.

**Spec:** Lab 4 assignment text ("Лабораторна робота 4. Синхронізація пула воркерів", `умова-classroom (2).docx`), quoted in full in this plan's task bodies where it pins exact SQL/formulas/field names. Variant 13: `q_lo/q_hi = 0.02/0.98`, `T_poll = 100ms`, `L (lease) = 10s`, failure scenario **Ф3**, additional requirement **Д2**, `R = 4` (inherited from Lab 3), `S = 256`. Entity/resource: `emergency_calls` (Lab 1, already in this repo).

## Global Constraints

- `max_attempts = 3` (spec-fixed, not variant-dependent).
- `token` starts at `0`, incremented on every successful claim; every worker write to a task (heartbeat, completion, release) carries `AND token = $token` and must check its own rowcount to detect staleness.
- The expired-lease reaper runs **only in `web`, every 5 seconds** (the spec allows either `web` or "each worker before claiming"; running it in both would let two reapers requeue the same row concurrently — not a correctness bug given `token`, but duplicate work and double-counted log lines, so it is only in `web`).
- A caught processing exception (including the deliberate seed=0 poison hook for Ф3) is **not** the same event as a worker process crash (`os._exit`): the worker catches it, releases the task immediately via the same token-guarded release path used for SIGTERM (`queued` if `attempts < max_attempts`, else `failed`) — it does not wait out the lease. A process crash (`os._exit`, or `FAIL_RATE`) leaves the row in `running` until the `lease_until` reaper in `web` requeues it — the worker is dead and cannot release anything itself.
- `S = 256`, `q_lo = 0.02`, `q_hi = 0.98` are this variant's fixed constants, read from the worker's own config (`q_lo`/`q_hi` are per-variant per spec, not per-task).
- Every analysis/derivation (D measurement, Little's Law check, USL fit, Ф3 comparison, Д2 p50/p99) is a committed script under `scripts/`, never ad hoc inline Python (Lab 3 final-review lesson).
- Every live-cluster run captures an explicit wall-clock start timestamp at launch (e.g. `date +%s` into the result file's own header, or a `--start` CLI flag threaded through to the output), not a file-mtime reconstruction (Lab 3's acknowledged precision gap).
- Any Prometheus-metric-based measurement is sanity-checked against what the metric actually represents before being reported (Lab 3's CFS-periods lesson) — in particular, `worker_task_duration_seconds{step="claim"}` must be checked to actually measure the claim SQL round-trip alone, not the whole claim-to-store span.

## Review Focus

1. **A task whose `run_after` is in the future, with no other claimable task queued** — the claim query must return "empty" (same as a genuinely empty queue), not raise or incorrectly claim it anyway. Task 10's claim-query test covers this directly.
2. **A worker's result-write/completion transaction fails partway (process killed between `INSERT task_results` and `UPDATE tasks SET status='done'`)** — on restart, the task must still be `running` with no result row (not a result row with no completed status, or vice versa), since both writes are one transaction. Task 5's idempotency test covers this with a forced rollback.
3. **Two independent paths both try to transition the same task at the same moment** (the `web` reaper's requeue-on-expired-lease racing a worker's own completion/heartbeat for that same row) — the token guard must mean exactly one of them succeeds (nonzero rowcount) and the other updates zero rows. Task 6's lease/fencing test covers this with a real concurrent trial, not a mock.
4. **A processing exception on every single attempt of the same task (Ф3's seed=0 poison)** — the worker must not crash itself or leak its DB/HTTP connections; the task must reach `failed` in bounded time (at `max_attempts` retries, not stuck in `running` waiting for a lease that never needed to expire). Task 4's poison-seed test covers the slice-processing layer; Task 13's live run confirms the end-to-end timing.
5. **`FOR UPDATE SKIP LOCKED` under truly concurrent claimers** — a test against SQLite or a single asyncio event loop cannot exercise real row-locking; Task 9's and Task 10's claim-race tests run multiple real OS processes against a real Postgres instance pulled up for the test, and assert the duplication/no-duplication outcome by querying the database afterward, not by inspecting in-process state.

---

### Task 1: `tasks`/`task_results` schema + web endpoints + queue gauges

**Files:**
- Create: `migrations/versions/0002_create_tasks.py`
- Create: `app/models.py` (modify) — add `Task`, `TaskResult` ORM classes
- Create: `app/schemas.py` (modify) — add `TaskCreate` (empty body), `TaskOut`, `TaskList`
- Create: `app/task_crud.py` — task-table DB access, separate from `crud.py` (different table family)
- Create: `app/routers/tasks.py` — the three endpoints
- Modify: `app/main.py` — include the new router
- Modify: `app/metrics.py` — add `tasks_queued`/`tasks_running` gauges, a background updater
- Test: `tests/test_task_endpoints.py`, `tests/test_task_crud.py`

**Interfaces:**
- Produces: `Task` ORM model (`id: UUID`, `record_id: UUID` FK to `emergency_calls.id`, `status: str` — one of `queued/running/done/failed/cancelled`, `seed: int`, `attempts: int = 0`, `max_attempts: int = 3`, `token: int = 0`, `lease_until: datetime | None`, `worker_id: str | None`, `run_after: datetime | None`, `created_at`, `started_at: datetime | None`, `finished_at: datetime | None`), index on `(status, created_at)`. `TaskResult` (`task_id: UUID` PK + FK, `token: int`, `worker_id: str`, `result: dict` as JSONB, `created_at`). `task_crud.create_task(db, record_id, seed, run_after=None) -> Task`, `task_crud.get_task(db, task_id) -> Task | None` (joined with its `TaskResult` if present), `task_crud.list_tasks(db, status, limit, offset) -> tuple[list[Task], int]`.
- Consumes: Lab 3's existing `EmergencyCall` model (for the FK and the 404-on-missing-record check), `app/db.py`'s `get_db`, `app/metrics.py`'s existing Prometheus registry pattern.

**Note on `run_after`:** the column is added here, in this migration, even though it is only exercised starting at Task 11 (Д2) — this avoids a second migration touching the same table and keeps the schema in one place. Defaults to `NULL` (claimable immediately); Task 10's claim query is the first consumer of a non-null value.

- [ ] **Step 1: Write the failing migration-shape test**

```python
# tests/test_task_crud.py
async def test_create_task_defaults_status_queued_and_seed_from_arg(db_session):
    call = await make_emergency_call(db_session)
    task = await task_crud.create_task(db_session, record_id=call.id, seed=42)
    assert task.status == "queued"
    assert task.seed == 42
    assert task.attempts == 0
    assert task.max_attempts == 3
    assert task.token == 0
    assert task.run_after is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_task_crud.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.task_crud'` (or `AttributeError`)

- [ ] **Step 3: Implement `Task`/`TaskResult` models, the migration, and `task_crud.create_task`/`get_task`/`list_tasks`**

Migration mirrors `0001_create_emergency_calls.py`'s style (`op.create_table`, `op.create_index`); `TaskResult.result` is `sa.JSON()` (SQLAlchemy's cross-dialect JSON type, which emits `jsonb` on Postgres — confirm with `\d task_results` once applied live). `task_crud.create_task` raises nothing on a missing `record_id`; the 404 check belongs in the router (Step 5), which needs to return 404 before ever calling this.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_task_crud.py -v`
Expected: PASS

- [ ] **Step 5: Write the failing endpoint tests**

```python
# tests/test_task_endpoints.py
def test_post_tasks_returns_202_with_task_body(client):
    call_id = create_a_call(client)
    resp = client.post(f"/emergency-calls/{call_id}/tasks")
    assert resp.status_code == 202
    assert resp.json()["status"] == "queued"

def test_post_tasks_404_when_record_missing(client):
    resp = client.post(f"/emergency-calls/{uuid.uuid4()}/tasks")
    assert resp.status_code == 404

def test_get_task_by_id_includes_result_when_present(client):
    ...  # create task, manually insert a TaskResult row, assert GET /tasks/{id} embeds it

def test_get_tasks_filters_by_status_and_paginates(client):
    ...
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_task_endpoints.py -v`
Expected: FAIL — 404 (router not registered)

- [ ] **Step 7: Implement `app/routers/tasks.py`'s three endpoints and register the router in `app/main.py`**

`POST /emergency-calls/{id}/tasks` — 404 if `crud.get_call` returns `None`; otherwise generates `seed` (`random.randint(0, 2**31 - 1)`, since the spec says "seed задачі генерує сервіс" without pinning a distribution) and returns 202 + `TaskOut`. `GET /tasks/{id}` — 404 if missing, else 200 with the task and its result (if any). `GET /tasks` — `status` filter, `limit`/`offset` matching `list_emergency_calls`'s existing pagination convention (`app/config.py`'s `pagination_default_limit`/`pagination_max_limit`).

- [ ] **Step 8: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_task_endpoints.py tests/test_task_crud.py -v`
Expected: PASS

- [ ] **Step 9: Write the failing gauge-updater test**

```python
# tests/test_metrics.py (extend)
async def test_tasks_queued_and_running_gauges_reflect_db_counts(db_session):
    await make_tasks(db_session, queued=3, running=2)
    await update_task_gauges(db_session)
    assert get_gauge_value("tasks_queued") == 3
    assert get_gauge_value("tasks_running") == 2
```

- [ ] **Step 10: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_metrics.py -v -k gauges`
Expected: FAIL — `update_task_gauges` undefined

- [ ] **Step 11: Implement `tasks_queued`/`tasks_running` Gauges and `update_task_gauges(db) -> None` in `app/metrics.py`, wired to a 5-second background task started in `app/main.py`'s startup event (same pattern as the existing `_startup_delay`)**

Also implement the expired-lease reaper here per the Global Constraints decision (`web`-only, every 5s, same loop cadence): `UPDATE tasks SET status = 'queued', worker_id = NULL WHERE status = 'running' AND lease_until < now() AND attempts < max_attempts` plus a second statement for `attempts >= max_attempts → failed`. This reaper only exists meaningfully once `lease_until` is populated by Task 6 — committing it now means Task 6 only has to add the column's use, not a new background task.

- [ ] **Step 12: Run test to verify it passes, then the whole suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 13: Commit**

```bash
git add migrations/versions/0002_create_tasks.py app/models.py app/schemas.py app/task_crud.py app/routers/tasks.py app/main.py app/metrics.py tests/test_task_crud.py tests/test_task_endpoints.py tests/test_metrics.py
git commit -m "feat: add tasks/task_results schema, task endpoints, queue gauges"
```

---

### Task 2: Synthetic slice generator + histogram-stretch processing (pure unit, no DB)

**Files:**
- Create: `worker/__init__.py`, `worker/slice_processing.py`
- Test: `tests/test_slice_processing.py`

**Interfaces:**
- Produces: `generate_slice(seed: int, size: int) -> list[int]` (row-major, `size*size` values, LCG per spec). `class StretchResult: p_lo: int; p_hi: int; clipped_count: int; mean: float; stddev: float`. `histogram_stretch(values: list[int], q_lo: float, q_hi: float) -> StretchResult`. `class PoisonSeedError(Exception)` — raised by `generate_slice` (not `histogram_stretch`) when `seed == 0`, since the spec's poison hook is about "the worker's processing step" as a whole and `generate_slice` is the first thing that runs per task.
- Consumes: nothing (pure functions).

- [ ] **Step 1: Write the failing LCG test with the spec's own worked values**

```python
def test_generate_slice_matches_the_spec_lcg_formula():
    # x(0)=seed, x(i+1) = (1103515245*x(i) + 12345) mod 2**31, p(i) = x(i+1) >> 19
    values = generate_slice(seed=42, size=2)  # 4 pixels
    x1 = (1103515245 * 42 + 12345) % (2**31)
    assert values[0] == x1 >> 19
    x2 = (1103515245 * x1 + 12345) % (2**31)
    assert values[1] == x2 >> 19

def test_generate_slice_is_deterministic():
    assert generate_slice(seed=7, size=16) == generate_slice(seed=7, size=16)

def test_generate_slice_seed_zero_raises_poison_error():
    with pytest.raises(PoisonSeedError):
        generate_slice(seed=0, size=256)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_slice_processing.py -v`
Expected: FAIL — module not found

- [ ] **Step 3: Implement `generate_slice`**

Plain Python loop (no numpy, per spec); `size*size` iterations of the LCG, each iteration's output is one pixel.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_slice_processing.py -v`
Expected: PASS

- [ ] **Step 5: Write the failing histogram-stretch tests**

```python
def test_histogram_stretch_clips_outside_window_to_zero_and_stretches_inside():
    values = [0, 100, 2000, 4095]  # min/max span the full 0..4095 range
    result = histogram_stretch(values, q_lo=0.02, q_hi=0.98)
    assert result.clipped_count >= 1  # the extreme values fall outside a 2%/98% window
    assert 0 <= result.p_lo <= result.p_hi <= 4095

def test_histogram_stretch_formula_on_a_known_small_histogram():
    # Construct values whose 0.0/1.0 quantiles are exactly known, so p_lo/p_hi
    # are pinned, then check one interior pixel against the spec's rounding formula:
    # p' = round(4095 * (p - p_lo) / (p_hi - p_lo))
    ...

def test_histogram_stretch_mean_and_stddev_exclude_clipped_pixels():
    ...
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_slice_processing.py -v -k stretch`
Expected: FAIL

- [ ] **Step 7: Implement `histogram_stretch`**

Build a 4096-bucket histogram by counting occurrences; find `p_lo`/`p_hi` as the pixel values at the `q_lo`/`q_hi` quantiles of the *cumulative* histogram (nearest-rank, since pixel values are discrete integers — document this choice in a one-line comment, since the spec doesn't pin a quantile-interpolation method and Lab 2/3's own `analysis/quantile.py` already has a nearest-rank-style estimator usable as a model if convenient). Apply the stretch formula per-pixel; accumulate mean/stddev only over non-clipped pixels (two-pass: first pass for p_lo/p_hi and clipped flags, second for mean/stddev, or one pass with Welford's — implementer's choice, no test distinguishes the algorithm).

- [ ] **Step 8: Run tests to verify they pass, then the whole suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 9: Commit**

```bash
git add worker/__init__.py worker/slice_processing.py tests/test_slice_processing.py
git commit -m "feat: add the LCG slice generator and histogram-stretch processing step"
```

---

### Task 3: Real-Postgres pytest fixture + naive two-command claim (proves duplication is possible)

**Files:**
- Create: `tests/pg_fixtures.py` — a module-scoped fixture starting a throwaway Postgres container
- Create: `worker/claim.py`
- Test: `tests/test_claim_race.py`

**Interfaces:**
- Produces: `tests/pg_fixtures.py`'s `real_postgres` pytest fixture (module scope) — yields an `asyncpg`-ready DSN string for a running, empty-but-migrated Postgres instance; tears the container down after the module. `claim_naive(conn: asyncpg.Connection) -> dict | None` — `SELECT` oldest `queued` task, then a separate `UPDATE ... SET status='running'` by id, no transaction, no lock; returns the row dict or `None` if nothing was queued at `SELECT` time.
- Consumes: Task 1's `tasks` table shape (same columns, raw SQL here instead of the ORM — the worker never imports `app.models`, to keep the worker process independent of the web service's ORM layer per the spec's "окремим процесом з власним образом").

**`real_postgres` fixture implementation note:** use `docker run --rm -d -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test -p 0:5432 postgres:16-alpine` via `subprocess.run`, parse the host port `docker port <container>`, poll with a plain TCP connect until it accepts, run the `tasks`/`task_results` DDL directly (a trimmed copy of migration 0002's `CREATE TABLE` statements, since Alembic itself isn't needed for a throwaway test DB), then `docker stop` in a fixture finalizer. Mark every test using it `@pytest.mark.skipif(shutil.which("docker") is None, reason="docker not available")` — this keeps the rest of the suite runnable without Docker, consistent with the existing SQLite-only unit-test suite.

- [ ] **Step 1: Write the failing concurrent-claim test (real processes, real Postgres)**

```python
# tests/test_claim_race.py
@pytest.mark.skipif(shutil.which("docker") is None, reason="docker not available")
def test_naive_claim_produces_duplicates_under_concurrency(real_postgres):
    insert_n_queued_tasks(real_postgres, n=50)
    # Spawn several real OS processes (multiprocessing, not asyncio tasks --
    # asyncio tasks on one event loop can't interleave a SELECT and an UPDATE
    # from two "workers" the way two real connections racing on the wire can)
    # each repeatedly calling claim_naive in a tight loop against real_postgres
    # until the queue is empty, recording which task ids each one claimed.
    claims_by_process = run_concurrent_claimers(real_postgres, claim_fn="naive", num_workers=4)
    all_claimed = [task_id for claims in claims_by_process for task_id in claims]
    assert len(set(all_claimed)) < len(all_claimed)  # at least one duplicate claim happened
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_claim_race.py -v`
Expected: FAIL — `claim.py`/fixture/helpers don't exist yet

- [ ] **Step 3: Implement `tests/pg_fixtures.py`, `worker/claim.py`'s `claim_naive`, and the `run_concurrent_claimers` test helper (in `tests/test_claim_race.py` or a `tests/_concurrency_helpers.py`)**

`run_concurrent_claimers` uses `multiprocessing.Process` (real OS processes, real separate DB connections) rather than threads/asyncio, specifically so the SELECT-then-UPDATE gap is a real race, not an artifact of cooperative scheduling.

- [ ] **Step 4: Run test to verify it passes (i.e. duplication IS observed with the naive claim — this is a positive control, proving the test harness can detect the bug before Task 4 fixes it)**

Run: `.venv/bin/python -m pytest tests/test_claim_race.py -v`
Expected: PASS (the assertion is that duplicates occur)

- [ ] **Step 5: Commit**

```bash
git add tests/pg_fixtures.py worker/claim.py tests/test_claim_race.py
git commit -m "test: prove naive two-command task claiming duplicates under real concurrency"
```

---

### Task 4: Atomic `FOR UPDATE SKIP LOCKED` claim (fixes duplication) + idempotent result write

**Files:**
- Modify: `worker/claim.py` — add `claim_atomic`
- Create: `worker/results.py`
- Test: `tests/test_claim_race.py` (extend), `tests/test_results_idempotency.py`

**Interfaces:**
- Produces: `claim_atomic(conn, worker_id: str, lease_seconds: float, skip_locked: bool = True) -> dict | None` — the spec's exact `UPDATE ... WHERE id = (SELECT ... FOR UPDATE [SKIP LOCKED]) RETURNING *` (parameterized by `skip_locked` so Task 9's live comparison can flip it without a second code path). `store_result_and_complete(conn, task_id, token: int, worker_id: str, result: dict) -> bool` — one transaction: `INSERT INTO task_results ... ON CONFLICT (task_id) DO NOTHING` then `UPDATE tasks SET status='done', finished_at=now() WHERE id=$1 AND token=$2`; returns whether the token still matched (i.e. this worker still owned the task).
- Consumes: Task 3's `claim_naive` (kept, for Task 9's comparison runs), the `real_postgres` fixture.

- [ ] **Step 1: Write the failing no-duplication test**

```python
def test_atomic_skip_locked_claim_produces_no_duplicates_under_concurrency(real_postgres):
    insert_n_queued_tasks(real_postgres, n=50)
    claims_by_process = run_concurrent_claimers(real_postgres, claim_fn="atomic_skip_locked", num_workers=4)
    all_claimed = [task_id for claims in claims_by_process for task_id in claims]
    assert len(set(all_claimed)) == len(all_claimed)  # zero duplicates
    assert len(all_claimed) == 50  # every task claimed exactly once
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_claim_race.py -v -k skip_locked`
Expected: FAIL — `claim_atomic` undefined

- [ ] **Step 3: Implement `claim_atomic`**

```sql
UPDATE tasks SET status = 'running', worker_id = $1, token = token + 1,
       lease_until = now() + $2::interval, attempts = attempts + 1, started_at = now()
WHERE id = (SELECT id FROM tasks WHERE status = 'queued' AND (run_after IS NULL OR run_after <= now())
            ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
RETURNING *;
```
(the `run_after` clause is added here, ahead of Task 11, since it's one line of the same query and leaving it out would mean rewriting this query twice — Task 11 only adds the live-run verification, not new SQL.) When `skip_locked=False`, the same query without `SKIP LOCKED` (for Task 9's lock-contention comparison).

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_claim_race.py -v`
Expected: PASS (both the Task 3 duplication test and this one)

- [ ] **Step 5: Write the failing idempotency tests**

```python
def test_store_result_and_complete_is_a_no_op_on_stale_token(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    bump_token_externally(real_postgres, task["id"])  # simulate another worker re-claiming it
    ok = store_result_and_complete(real_postgres, task["id"], token=1, worker_id="w1", result={"p_lo": 1})
    assert ok is False
    assert count_task_results(real_postgres, task["id"]) == 0

def test_store_result_and_complete_is_idempotent_under_ON_CONFLICT(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    store_result_and_complete(real_postgres, task["id"], token=1, worker_id="w1", result={"p_lo": 1})
    # A second call with the same (now-stale) token must not add a second result row
    # even if somehow re-invoked (simulates a retried write after an ambiguous network error)
    store_result_and_complete(real_postgres, task["id"], token=1, worker_id="w1", result={"p_lo": 1})
    assert count_task_results(real_postgres, task["id"]) == 1

def test_a_transaction_killed_between_insert_and_update_leaves_neither_applied(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    kill_connection_mid_transaction(real_postgres, task["id"])  # force a rollback after the INSERT, before the UPDATE
    assert get_task_status(real_postgres, task["id"]) == "running"
    assert count_task_results(real_postgres, task["id"]) == 0
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_results_idempotency.py -v`
Expected: FAIL — `worker/results.py` doesn't exist

- [ ] **Step 7: Implement `store_result_and_complete`**

Single `asyncpg` transaction (`async with conn.transaction():`); the stale-token case is detected by checking the `UPDATE`'s own command-tag rowcount (`conn.execute` returns e.g. `"UPDATE 0"`), not by a pre-check SELECT (pre-check-then-act would reintroduce the same race class Task 3/4 just fixed).

- [ ] **Step 8: Run tests to verify they pass, then the whole suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 9: Commit**

```bash
git add worker/claim.py worker/results.py tests/test_claim_race.py tests/test_results_idempotency.py
git commit -m "feat: atomic SKIP LOCKED claim and idempotent, transactional result writes"
```

---

### Task 5: Lease, heartbeat, fencing-token release path, and the main worker loop

**Files:**
- Create: `worker/lease.py` — heartbeat + release helpers
- Create: `worker/loop.py` — the run loop tying claim → fetch → process → store together
- Create: `worker/config.py`
- Test: `tests/test_lease.py`, `tests/test_worker_loop.py`

**Interfaces:**
- Produces: `heartbeat(conn, task_id, token, lease_seconds) -> bool` (`UPDATE tasks SET lease_until = now() + $1 WHERE id = $2 AND token = $3`, returns whether it still owned the lease). `release_task(conn, task_id, token, attempts: int, max_attempts: int) -> bool` — token-guarded, sets `status='queued', worker_id=NULL` if `attempts < max_attempts` else `status='failed'`. `class WorkerConfig(pydantic_settings.BaseSettings)`: `database_url`, `web_base_url`, `lease_seconds: float`, `poll_interval_ms: float`, `fail_rate: float = 0.0`, `worker_id: str`, `q_lo: float`, `q_hi: float`, `slice_size: int = 256`. `async def run_worker(cfg: WorkerConfig, shutdown_event: asyncio.Event) -> None` — the poll/claim/process loop; on a caught processing exception (including `PoisonSeedError`), calls `release_task` immediately per the Global Constraints rule, rather than letting the lease expire.
- Consumes: Task 2's `generate_slice`/`histogram_stretch`/`PoisonSeedError`, Task 4's `claim_atomic`/`store_result_and_complete`, `requests` for the record fetch (`GET {web_base_url}/emergency-calls/{record_id}`).

- [ ] **Step 1: Write the failing heartbeat/release tests**

```python
def test_heartbeat_extends_lease_until_when_token_matches(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    before = get_lease_until(real_postgres, task["id"])
    assert heartbeat(real_postgres, task["id"], token=1, lease_seconds=10) is True
    assert get_lease_until(real_postgres, task["id"]) > before

def test_heartbeat_is_a_no_op_once_the_token_is_stale(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    bump_token_externally(real_postgres, task["id"])
    assert heartbeat(real_postgres, task["id"], token=1, lease_seconds=10) is False

def test_release_task_requeues_below_max_attempts_and_fails_at_max(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1, attempts=1)
    assert release_task(real_postgres, task["id"], token=1, attempts=1, max_attempts=3) is True
    assert get_task_status(real_postgres, task["id"]) == "queued"

    task2 = insert_and_claim_one_task(real_postgres, token=1, attempts=3)
    release_task(real_postgres, task2["id"], token=1, attempts=3, max_attempts=3)
    assert get_task_status(real_postgres, task2["id"]) == "failed"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_lease.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `worker/lease.py`**

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_lease.py -v`
Expected: PASS

- [ ] **Step 5: Write the failing worker-loop tests**

```python
def test_run_worker_processes_one_claimed_task_end_to_end(real_postgres, fake_web_server):
    insert_n_queued_tasks(real_postgres, n=1, seed=42)
    run_worker_until_queue_empty(real_postgres, fake_web_server, cfg=...)
    assert get_task_status(real_postgres, ...) == "done"
    assert count_task_results(real_postgres, ...) == 1

def test_run_worker_releases_a_poisoned_task_immediately_not_after_lease_expiry(real_postgres, fake_web_server):
    insert_n_queued_tasks(real_postgres, n=1, seed=0)  # poison
    start = time.monotonic()
    run_worker_until_task_terminal(real_postgres, fake_web_server, cfg=WorkerConfig(lease_seconds=10, ...))
    elapsed = time.monotonic() - start
    assert elapsed < 5  # well under the 10s lease -- proves immediate release, not lease-expiry wait
    assert get_task_status(real_postgres, ...) == "failed"  # after max_attempts=3 immediate retries
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_worker_loop.py -v`
Expected: FAIL

- [ ] **Step 7: Implement `worker/loop.py`'s `run_worker`**

A background `asyncio.Task` per claimed task handles the `L/3`-interval heartbeat (cancelled once the task completes/releases); the main loop polls every `poll_interval_ms` when `claim_atomic` returns `None`. `fake_web_server` for the test is a trivial `http.server` stub serving a fixed JSON body for any `GET /emergency-calls/{id}` (mirrors Lab 3's `loadgen/noop_server.py` pattern).

- [ ] **Step 8: Run tests to verify they pass, then the whole suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 9: Commit**

```bash
git add worker/lease.py worker/loop.py worker/config.py tests/test_lease.py tests/test_worker_loop.py
git commit -m "feat: lease/heartbeat/fencing-token release path and the main worker loop"
```

---

### Task 6: Worker `/metrics`, SIGTERM handling, entrypoint, Dockerfile

**Files:**
- Create: `worker/metrics.py`, `worker/main.py`, `worker/Dockerfile`
- Modify: `worker/loop.py` — wire in metrics + graceful shutdown
- Test: `tests/test_worker_metrics.py`, `tests/test_worker_shutdown.py`

**Interfaces:**
- Produces: `worker_tasks_total{result=done|failed|lost}` Counter, `worker_claims_total{result=task|empty}` Counter, `worker_task_duration_seconds{step=claim|fetch|process|store}` Histogram, `worker_tasks_in_flight` Gauge (all module-level in `worker/metrics.py`, `start_http_server(port)` called from `main.py`). `main.py` installs a `SIGTERM` handler that sets the `shutdown_event` Task 5's `run_worker` already accepts; `run_worker` must, on shutdown, let any task already claimed finish (bounded — see Task 7's `terminationGracePeriodSeconds` test) before returning, and must not call `claim_atomic` again once the event is set.
- Consumes: Task 5's `run_worker(cfg, shutdown_event)`.

- [ ] **Step 1: Write the failing metrics tests**

```python
def test_worker_claims_total_increments_task_and_empty_labels(real_postgres):
    ...  # one claim with a task present, one with the queue empty; assert both label values moved

def test_worker_task_duration_seconds_claim_bucket_measures_only_the_claim_query(...):
    # Sanity-checks the metric actually times claim_atomic's own round-trip,
    # not the whole claim-to-store span (Lab 3's CFS-periods lesson) --
    # assert the recorded duration is of the same order as a direct
    # claim_atomic() call timed in the test, not inflated by process() time.
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_worker_metrics.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `worker/metrics.py` and wire its calls into `worker/loop.py`'s claim/fetch/process/store steps**

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_worker_metrics.py -v`
Expected: PASS

- [ ] **Step 5: Write the failing graceful-shutdown test**

```python
def test_sigterm_stops_new_claims_but_finishes_in_flight_task(real_postgres, fake_web_server):
    # Start run_worker in a background thread/process against a task whose
    # fake_web_server response is delayed a little; set shutdown_event shortly
    # after the claim; assert the in-flight task still reaches 'done', and
    # that no *new* claim happens after the event is set (queue has 2 tasks,
    # only 1 is ever claimed).
    ...
```

- [ ] **Step 6: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_worker_shutdown.py -v`
Expected: FAIL

- [ ] **Step 7: Implement the shutdown check in `worker/loop.py`'s poll loop and `worker/main.py`'s `signal.signal(signal.SIGTERM, ...)` handler**

- [ ] **Step 8: Run test to verify it passes, then the whole suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 9: Write `worker/Dockerfile`** (same two-stage Alpine pattern as the root `Dockerfile`, `CMD ["python", "-m", "worker.main"]`, `COPY worker ./worker`, its own trimmed `requirements-worker.txt` — asyncpg + requests + prometheus_client + pydantic-settings, no fastapi/uvicorn/sqlalchemy/alembic)

- [ ] **Step 10: Commit**

```bash
git add worker/metrics.py worker/main.py worker/Dockerfile requirements-worker.txt tests/test_worker_metrics.py tests/test_worker_shutdown.py
git commit -m "feat: worker /metrics, graceful SIGTERM shutdown, standalone Docker image"
```

---

### Task 7: Deploy the worker pool + generator task-creation mode

**Files:**
- Create: `k8s/worker-deployment.yaml`, `k8s/worker-podmonitor.yaml` (or extend an existing PodMonitor's selector if Lab 3's is generic enough — check `k8s/*podmonitor*` / `monitoring/` first)
- Modify: `scripts/deploy.sh` — build/load the worker image, apply its manifests
- Modify: `loadgen/stepped.py` or a new `loadgen/tasks.py` — task-creation mode
- Test: `tests/test_loadgen_tasks.py`

**Interfaces:**
- Produces: `k8s/worker-deployment.yaml` — `Deployment worker`, no `replicas` field (spec: "без поля replicas", i.e. scaled only by explicit `kubectl scale`, no HPA/default), `requests.cpu: 250m`, `limits.cpu: 500m`, `limits.memory: 512Mi`, `terminationGracePeriodSeconds: 30`, `WORKER_ID` from Downward API (`fieldRef: metadata.name`), `FAIL_RATE` defaulting to `"0"`. A new generator function `create_tasks(web_base_url, record_ids, rate, duration_s) -> list[uuid]` — POSTs `/{resource}/{id}/tasks` at the given rate against a pool of pre-seeded record ids, returns the created task ids (for later D/Little's-Law querying by id).
- Consumes: Task 6's worker image/entrypoint, Lab 3's `deploy.sh` structure and `loadgen/stepped.py`'s `ConnectionPool`/ patterns (reuse the connection model for the task-creation HTTP calls rather than inventing a second one).

- [ ] **Step 1: Write the failing generator task-creation test**

```python
def test_create_tasks_posts_at_the_given_rate_and_returns_created_ids(fake_web_server):
    ids = create_tasks(fake_web_server.base_url, record_ids=[...]*10, rate=50.0, duration_s=1.0)
    assert len(ids) == 50  # approx rate*duration, exact per the existing stepped.py scheduling convention
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_loadgen_tasks.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `create_tasks`**, reusing `loadgen/stepped.py`'s connection/scheduling helpers where they fit (e.g. a fixed-rate send loop analogous to `_phase_worker`'s per-connection scheduling, but POSTing to the tasks endpoint instead of GETting a record).

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_loadgen_tasks.py -v`
Expected: PASS

- [ ] **Step 5: Write the k8s manifests, extend `deploy.sh`**

- [ ] **Step 6: Apply live and verify**

Run: `bash scripts/deploy.sh && kubectl get deployment worker && kubectl scale deployment/worker --replicas=1 && kubectl wait --for=condition=ready pod -l app=worker --timeout=60s`
Expected: one `worker` pod `Running`/`Ready`

- [ ] **Step 7: Live-run 20 tasks on the one worker and record `t_io`/`t_cpu`**

Create 20 tasks via `create_tasks` against real seeded records; read `worker_task_duration_seconds` from Prometheus (`claim`+`fetch`+`store` summed = `t_io`, `process` = `t_cpu`); write `results/worker_t_io_t_cpu.md`.

- [ ] **Step 8: Commit**

```bash
git add k8s/worker-deployment.yaml k8s/worker-podmonitor.yaml scripts/deploy.sh loadgen/tasks.py tests/test_loadgen_tasks.py results/worker_t_io_t_cpu.md
git commit -m "feat: deploy the worker pool, add generator task-creation mode, measure t_io/t_cpu"
```

---

### Task 8: Live duplication-rate measurement (naive claim, R workers, two poll intervals)

**Files:**
- Create: `scripts/measure_duplication.py`
- Create: `results/duplication_naive.md`

**Interfaces:**
- Produces: `scripts/measure_duplication.py --claim-mode naive --poll-ms <N> --count 300 --rate 100` — creates 300 tasks at 100/s against `R` running workers **configured to use `claim_naive`** (a `CLAIM_MODE=naive` env var read by `worker/main.py`, added in this task, defaulting to `atomic` so every later task's deployment is unaffected), waits for the queue to empty, then computes `D = n_dup/n` from `task_results` row counts per `task_id` (and cross-checks against worker log lines — `worker/loop.py` must log a line tagged e.g. `"task %s already completed, skipping"` whenever `claim_naive`'s separate-command gap lets a worker process a task another worker already finished, which Task 8 also needs to add to `worker/loop.py` as a one-line logging addition).
- Consumes: Task 3's `claim_naive`, Task 7's `create_tasks`.

**Note:** this task requires a small addition to `worker/loop.py` (a `claim_mode` config switch between `claim_naive` and `claim_atomic`, plus the duplicate-detection log line) — listed here rather than in Task 5/6 because it is only ever used for this measurement and Task 9's lock-contention comparison, never in the "real" deployment.

- [ ] **Step 1: Add `claim_mode: str = "atomic"` (env `CLAIM_MODE`) and `skip_locked: bool = True` (env `SKIP_LOCKED`) to `WorkerConfig`, and the dispatch in `worker/loop.py` (`claim_mode="naive"` → `claim_naive`; `claim_mode="atomic"` → `claim_atomic(..., skip_locked=cfg.skip_locked)`); write a unit test for the dispatch itself**

```python
def test_worker_config_claim_mode_and_skip_locked_default(monkeypatch_env):
    cfg = WorkerConfig()
    assert cfg.claim_mode == "atomic"
    assert cfg.skip_locked is True
```

Run: `.venv/bin/python -m pytest tests/test_worker_loop.py -v -k claim_mode` — RED then GREEN as usual. `SKIP_LOCKED` is read here (Task 8) rather than Task 4, even though `claim_atomic` itself already accepts the parameter, because only this task's live comparison needs it exposed as worker config — Task 4's own tests call `claim_atomic` directly.

- [ ] **Step 2: Deploy R=4 workers with `CLAIM_MODE=naive`, run the series at `T_poll=100ms` (variant value) and `T_poll=1ms`, record D for both**

```bash
kubectl set env deployment/worker CLAIM_MODE=naive POLL_INTERVAL_MS=100
kubectl scale deployment/worker --replicas=4
.venv/bin/python scripts/measure_duplication.py --claim-mode naive --poll-ms 100 --count 300 --rate 100 --out results/duplication_naive_100ms.csv
kubectl set env deployment/worker POLL_INTERVAL_MS=1
.venv/bin/python scripts/measure_duplication.py --claim-mode naive --poll-ms 1 --count 300 --rate 100 --out results/duplication_naive_1ms.csv
```

- [ ] **Step 3: Write `results/duplication_naive.md`** with both D values and the log-based cross-check count.

- [ ] **Step 4: Commit**

```bash
git add worker/loop.py worker/config.py tests/test_worker_loop.py scripts/measure_duplication.py results/duplication_naive_100ms.csv results/duplication_naive_1ms.csv results/duplication_naive.md
git commit -m "feat: measure naive-claim duplication rate at T_poll=1ms and the variant's 100ms"
```

---

### Task 9: Live duplication-rate measurement (SKIP LOCKED, then plain FOR UPDATE) + lock-contention metrics

**Files:**
- Modify: `results/duplication_naive.md` → split into `results/duplication_comparison.md` (naive vs skip-locked vs for-update, all three in one table)
- Create: `scripts/measure_lock_contention.py`

**Interfaces:**
- Produces: `scripts/measure_lock_contention.py` — same 300-task/100-per-second series, `CLAIM_MODE=atomic` with `SKIP_LOCKED=true` then `SKIP_LOCKED=false`; for the `false` run, additionally polls `pg_stat_activity`/`pg_locks` once per second for the run's duration and records the maximum `wait_event_type='Lock'` row count, plus reads `worker_claims_total{result="empty"}`'s rate and `worker_task_duration_seconds{step="claim"}`'s p99 from Prometheus.

- [ ] **Step 1: Run the SKIP LOCKED series at `T_poll=1ms`, record D (expect 0)**

```bash
kubectl set env deployment/worker CLAIM_MODE=atomic SKIP_LOCKED=true POLL_INTERVAL_MS=1
.venv/bin/python scripts/measure_duplication.py --claim-mode atomic --poll-ms 1 --count 300 --rate 100 --out results/duplication_skiplocked_1ms.csv
```

- [ ] **Step 2: Run the plain FOR UPDATE series at `T_poll=1ms`, record D, p99 claim time, empty-claim count, max lock-wait rows**

```bash
kubectl set env deployment/worker SKIP_LOCKED=false
.venv/bin/python scripts/measure_lock_contention.py --count 300 --rate 100 --out-csv results/duplication_forupdate_1ms.csv --out-lockstats results/lock_contention.csv
```

- [ ] **Step 3: Restore variant settings for all later tasks**

```bash
kubectl set env deployment/worker CLAIM_MODE=atomic SKIP_LOCKED=true POLL_INTERVAL_MS=100
```

- [ ] **Step 4: Write `results/duplication_comparison.md`** (naive-100ms / naive-1ms / skiplocked-1ms / forupdate-1ms, D for each; the two 1ms SKIP LOCKED vs FOR UPDATE rows also get p99 claim time, empty-claim count, max lock-wait rows).

- [ ] **Step 5: Commit**

```bash
git add scripts/measure_lock_contention.py results/duplication_comparison.md results/duplication_skiplocked_1ms.csv results/duplication_forupdate_1ms.csv results/lock_contention.csv
git rm --cached results/duplication_naive.md 2>/dev/null || true
git commit -m "feat: measure SKIP LOCKED vs plain FOR UPDATE duplication, latency, and lock contention"
```

---

### Task 10: Lease/heartbeat/fencing live verification (SIGSTOP a worker mid-task)

**Files:**
- Create: `results/lease_fencing_verification.md`

**Interfaces:**
- Consumes: Task 5's lease/heartbeat/fencing (already unit-verified against `real_postgres`); this task is the live, two-real-worker-pods confirmation the spec's Step 5 asks for.

- [ ] **Step 1: Scale to 2 workers, create 100 tasks at a moderate rate, identify the task in `running` on worker pod A, `kubectl exec <pod-A> -- kill -STOP 1` for `2*L=20s`, then `kill -CONT 1`**

- [ ] **Step 2: Query and record**: the stopped task's id, its `attempts`/`token` before and after, which worker (`worker_id` in `task_results`) finished it, pod A's log line about updating zero rows (from the stale-token heartbeat or completion attempt once it resumes), and `task_results` row count for that task (must be 1).

- [ ] **Step 3: Write `results/lease_fencing_verification.md`, commit**

```bash
git add results/lease_fencing_verification.md
git commit -m "docs: record the live lease/fencing-token verification (SIGSTOP/SIGCONT)"
```

---

### Task 11: Throughput series X(W) for W=1,2,R + USL fit

**Files:**
- Create: `scripts/measure_worker_throughput.py`
- Create: `results/worker_throughput.md`, `results/worker_usl_fit.png`

**Interfaces:**
- Produces: `scripts/measure_worker_throughput.py --workers W --out <csv>` — pre-loads 400 queued tasks, scales `deployment/worker` to `W`, measures `X(W)` as completed-tasks-per-second over the last 30 seconds before the queue empties (reading `tasks_running`/`tasks_queued` from `web`'s own gauges or `task_results` row timestamps — pick whichever gives a cleaner per-second series; state the choice in the script's docstring), its stddev, p99 claim time, `pg_stat_activity` transactions/sec, and db pod CPU usage (`container_cpu_usage_seconds_total`, **the Task 7/Lab-3-corrected metric, not the CFS-periods proxy**).
- Consumes: `analysis/scalability.py`'s `fit_usl`/`optimal_n`/`usl_throughput` (unchanged, `N`→`W` relabeling is purely presentational), Lab 3's committed charting approach as a model (`scripts/usl_fit_k8s_vs_compose.py`).

- [ ] **Step 1: Run the W=1, 2, R=4 series live**

```bash
for W in 1 2 4; do
  kubectl scale deployment/worker --replicas=$W
  kubectl wait --for=condition=ready pod -l app=worker --timeout=60s
  .venv/bin/python scripts/measure_worker_throughput.py --workers $W --out results/worker_throughput_${W}.csv
done
```

- [ ] **Step 2: Fit the USL curve, compare X(1) to `1/(t_io + t_cpu + T_poll/2)` (Task 7's measured `t_io`/`t_cpu`, this variant's `T_poll=0.1s`), build the chart**

```bash
.venv/bin/python scripts/fit_worker_usl.py  # writes results/worker_usl_fit.png, prints sigma/kappa/W*
```

(a small new script, same shape as `scripts/usl_fit_k8s_vs_compose.py` but single-series)

- [ ] **Step 3: Write `results/worker_throughput.md`, commit**

```bash
git add scripts/measure_worker_throughput.py scripts/fit_worker_usl.py results/worker_throughput_1.csv results/worker_throughput_2.csv results/worker_throughput_4.csv results/worker_throughput.md results/worker_usl_fit.png
git commit -m "feat: measure X(W) at W=1,2,R and fit the universal scalability law"
```

---

### Task 12: Little's Law verification

**Files:**
- Create: `scripts/measure_littles_law.py`
- Create: `results/littles_law.md`

**Interfaces:**
- Produces: `scripts/measure_littles_law.py --intensity-factor 0.7 --duration-s 180 --window-s 120` and `--intensity-factor 1.3 --duration-s 120` — generator creates tasks at `factor * X(R)` (Task 11's measured `X(4)`); over the trailing window computes `λ` (created/sec), `L_q` (mean of `tasks_queued` gauge samples), `W_q` (mean `started_at - created_at` over tasks created in that window), and `λ*W_q` vs measured `L_q` with percent discrepancy. The 1.3× run additionally records final queue length and `W_q` for the first vs. last 100 tasks created (to show it's growing, i.e. not in steady state — expected and correct per the spec, not a bug to fix).

- [ ] **Step 1: Run the 0.7·X(R) series over 180s, compute over the last 120s**

- [ ] **Step 2: Run the 1.3·X(R) series over 120s, compute final queue length + first/last-100 W_q**

- [ ] **Step 3: Write `results/littles_law.md`, commit**

```bash
git add scripts/measure_littles_law.py results/littles_law_070.csv results/littles_law_130.csv results/littles_law.md
git commit -m "feat: verify Little's Law at 0.7*X(R) (steady state) and 1.3*X(R) (growing queue)"
```

---

### Task 13: Graceful SIGTERM live verification (rollout restart under load)

**Files:**
- Create: `results/worker_graceful_shutdown.md`

**Interfaces:**
- Consumes: Task 6's shutdown handling (unit-verified); this is the live confirmation under `kubectl rollout restart`.

- [ ] **Step 1: Start a 0.7·X(R) task-creation run on R workers; mid-run, `kubectl rollout restart deployment/worker`**

- [ ] **Step 2: Record container exit codes (`kubectl get pods -o jsonpath` for the old pods' last-termination info), count of tasks the departing workers explicitly requeued (log-line count), count of `failed` tasks, count of tasks with >1 `task_results` row (expected 0), count of tasks with `attempts > 1`**

- [ ] **Step 3: Write `results/worker_graceful_shutdown.md`, commit**

```bash
git add results/worker_graceful_shutdown.md
git commit -m "docs: record the live graceful-shutdown verification under rollout restart"
```

---

### Task 14: Failure scenario Ф3 (variant 13) — poisoned-seed tasks under FAIL_RATE=0.15

**Files:**
- Create: `scripts/run_failure_scenario.py`
- Create: `results/failure_scenario_f3.md`, `results/failure_scenario_f3_chart.png`

**Interfaces:**
- Produces: a live run with `FAIL_RATE="0.15"` on R workers, `0.7*X(R)` background task-creation for 300s, with 10 `seed=0` tasks created partway through; `scripts/run_failure_scenario.py` records container `RESTARTS` (via `kubectl get pods`), the `attempts` distribution (comparing the `attempts>1` share against `f=0.15`'s expected `1-(1-f)`-ish retry share — the spec gives the exact comparison target as "порівняти частку задач з attempts>1 з величиною f=0.15" and "частку failed з f³", so the script computes both directly rather than deriving a different formula), count of tasks with >1 result row, the run's own `X` vs Task 11's no-failure `X(R)`, and — Ф3-specific — the 10 poisoned tasks' final status/attempts/created-to-failed duration plus the **other** (non-poisoned) tasks' p99 queue-wait, run once in this same `FAIL_RATE=0.15` session and once more in an otherwise-identical `FAIL_RATE=0.15` run with no poisoned tasks, for the comparison the spec asks for.

- [ ] **Step 1: Run the clean-comparison baseline first** (FAIL_RATE=0.15, no poisoned tasks, 300s, 0.7·X(R)) — record the non-poisoned-task p99 queue-wait as the baseline.

- [ ] **Step 2: Run the Ф3 scenario** (same FAIL_RATE=0.15 run, with the 10 seed=0 tasks injected partway through) — record everything listed above, including the delta against Step 1's baseline p99.

- [ ] **Step 3: Build the `tasks_queued`/`tasks_running`/completions-per-second chart with the Ф3 injection moment marked**

- [ ] **Step 4: Write `results/failure_scenario_f3.md`, commit**

```bash
git add scripts/run_failure_scenario.py results/failure_scenario_f3_baseline.csv results/failure_scenario_f3.csv results/failure_scenario_f3.md results/failure_scenario_f3_chart.png
git commit -m "feat: run failure scenario Ф3 (poisoned-seed tasks) and the FAIL_RATE comparison analytics"
```

---

### Task 15: Additional requirement Д2 (`run_after`) live verification

**Files:**
- Create: `scripts/measure_run_after.py`
- Create: `results/run_after_d2.md`

**Interfaces:**
- Consumes: Task 4's `run_after` clause in `claim_atomic` (already unit-verified per Review Focus item 1 — this task is the live timing confirmation plus the 100-task sample the spec asks for). `TaskCreate`'s schema/endpoint needs a `run_after: datetime | None` body field added here (Task 1 only added the column; the endpoint accepting a caller-supplied `run_after` is this task's own addition, since the spec doesn't ask for it until Д2).

- [ ] **Step 1: Write the failing endpoint test for the new optional field**

```python
def test_post_tasks_accepts_an_optional_run_after(client):
    call_id = create_a_call(client)
    future = (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()
    resp = client.post(f"/emergency-calls/{call_id}/tasks", json={"run_after": future})
    assert resp.status_code == 202
    assert resp.json()["run_after"] is not None
```

- [ ] **Step 2: Run test to verify it fails, then implement the field + schema change, then verify it passes**

Run: `.venv/bin/python -m pytest tests/test_task_endpoints.py -v -k run_after` — RED then GREEN.

- [ ] **Step 3: Create 100 tasks with `run_after` 10-60s in the future (uniformly, per the spec's range), let R workers run normally, record `started_at - run_after` p50/p99**

- [ ] **Step 4: Write `results/run_after_d2.md`, commit**

```bash
git add app/schemas.py app/routers/tasks.py tests/test_task_endpoints.py scripts/measure_run_after.py results/run_after_d2.csv results/run_after_d2.md
git commit -m "feat: accept run_after on task creation; verify Д2's claim-deferral timing live"
```

---

### Task 16: Report (README Lab 4 section)

**Files:**
- Modify: `README.md` — add a Lab 4 section (mirroring the Lab 3 `## Stage N` convention), plus `## Rejected approaches (Lab 4)` and `## Use of generative models (Lab 4)`.

**Interfaces:**
- Consumes: every prior task's `results/*.md`/`*.png` — this task only writes prose and tables summarizing them, no new measurements.

- [ ] **Step 1: Write the Lab 4 stages** (schema+endpoints, slice processing, naive-claim duplication, SKIP LOCKED fix + lock contention, lease/fencing live check, worker deployment + t_io/t_cpu, X(W)+USL fit, Little's Law, graceful shutdown, Ф3, Д2), each citing its `results/` file.

- [ ] **Step 2: Add "Rejected approaches (Lab 4)" and "Use of generative models (Lab 4)"** sections following the Lab 3 ones' structure and honesty standard (real issues found during this lab's own execution go here, not hidden).

- [ ] **Step 3: Run the whole suite one last time before the final review**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 4: Commit**

```bash
git add README.md
git commit -m "docs: write the Lab 4 report"
```
