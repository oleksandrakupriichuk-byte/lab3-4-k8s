# Task 8: naive-claim duplication rate (R=4 workers, two poll intervals)

`claim_naive` (`worker/claim.py`): a separate `SELECT ... WHERE status = 'queued' ORDER BY created_at
LIMIT 1` followed by an unconditional `UPDATE tasks SET status = 'running' WHERE id = $1`, no transaction,
no row lock. R=4 workers (`kubectl scale deployment/worker --replicas=4`), `CLAIM_MODE=naive`, measured
twice against a fresh batch of 300 tasks each time (`scripts/measure_duplication.py --count 300 --rate
100`, against the 100 pre-seeded records in `results/lab4_seed_ids_100.txt`), waiting for the queue to
fully drain between runs.

For this measurement only, `task_results.task_id`'s primary key was temporarily replaced with a plain
index (per spec Крок 3: "первинний ключ task_results на цьому кроці тимчасово замінити звичайним
індексом"), and the worker write path switched (via `cfg.claim_mode == "naive"`) to
`worker/results.py:store_result_naive` — a plain `INSERT`, no `ON CONFLICT` — so that two workers racing
on the same task actually produce two separate `task_results` rows instead of the production path's
idempotent write silently absorbing the second one. The PK was restored immediately afterward.

| T_poll | n | n_dup (row count) | D | cross-check (log lines) |
|---|---|---|---|---|
| 100 ms (variant value) | 300 | 13 | **0.0433** | 11 |
| 1 ms | 300 | 6 | **0.0200** | 5 |

D is `n_dup / n` from `SELECT task_id FROM task_results GROUP BY task_id HAVING count(*) > 1` restricted
to that run's task ids. The cross-check counts `worker/loop.py`'s `"task %s already completed, skipping"`
log line (`worker/loop.py:_process_one_claimed_task`, emitted when a naive-mode worker's pre-store status
check finds the task already `done`) across all 4 worker pods for that run. The two signals are close but
not identical by construction: the log line only fires when the *second* worker's status check happens to
land after the first worker's `store` has already completed; two workers can also both pass their status
check before either one stores (both see `running`, not yet `done`), which still produces a `task_results`
duplicate but no log line. The row count is therefore the more complete signal; the log line is a weaker,
independent confirmation that the same phenomenon is real.

**D is lower at the faster 1ms poll interval, not higher** — the opposite of a naive "polling more often
means more collisions" guess. The race window `claim_naive` exposes is the gap between its own SELECT and
UPDATE on a *single* claim attempt, not the polling cadence itself; what actually drives D is how many
workers' claim attempts land on the *same* queued row at *the same instant*. At `T_poll = 100ms`, idle
workers tend to wake up together in step with the shared 100ms cadence, so a burst of newly-created tasks
is more likely to be raced over by several simultaneously-woken workers at once. At `T_poll = 1ms`, workers
are rarely all idle at the same moment — one of them is usually already mid-claim or mid-process at any
given instant — so fewer of the 300 tasks had multiple workers actually contending for them when they
first became visible as `queued`.
