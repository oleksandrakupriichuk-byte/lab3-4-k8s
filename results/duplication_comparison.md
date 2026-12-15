# Task 8/9: naive vs SKIP LOCKED vs plain FOR UPDATE

R=4 workers, 300 tasks per series against the 100 pre-seeded records (`results/lab4_seed_ids_100.txt`),
waiting for the queue to drain between series. `claim_naive`'s two series are from Task 8
(`results/duplication_naive_100ms.csv`, `..._1ms.csv`); the atomic-claim series are this task's
(`scripts/measure_duplication.py`, `scripts/measure_lock_contention.py`).

| claim mode | T_poll | n | n_dup | D | p99 claim time | empty claims | max rows waiting on a lock |
|---|---|---|---|---|---|---|---|
| naive | 100 ms (variant) | 300 | 13 | **0.0433** | — | — | — |
| naive | 1 ms | 300 | 6 | **0.0200** | — | — | — |
| atomic, SKIP LOCKED | 1 ms | 300 | 0 | **0.0000** | — | — | — |
| atomic, plain FOR UPDATE | 1 ms | 300 | 0 | **0.0000** | 5.0 ms | 2679 | 0 |

**Both atomic variants measure D = 0**, as the spec predicts: `UPDATE ... WHERE id = (SELECT ... FOR
UPDATE [SKIP LOCKED]) RETURNING *` is one statement, so there is no gap between reading a row's status and
claiming it for a second worker to land in, whether or not `SKIP LOCKED` is present. The difference between
the two is not duplication — it's how a worker that loses the race to the lock behaves.

**`max rows waiting on a lock` measured as 0**, even under plain `FOR UPDATE` at the same 1ms poll interval
that drove naive-claim duplication at Task 8. This needs a caveat before it's read as "no contention
happened": the lock this query targets (`SELECT count(*) FROM pg_locks WHERE granted = false`) is held only
for the duration of one `UPDATE ... RETURNING *` statement — a few milliseconds, consistent with this run's
own 5.0ms p99 claim time — while each poll sample here is itself a `kubectl exec db-0 -- psql` subprocess
call, whose own round-trip overhead (spawning a process, going through the kubelet exec API) is comparable
to or larger than the window it's trying to catch. A few-millisecond lock is real but this polling method's
own resolution is too coarse to reliably sample inside it; a 0 here is a limitation of the measurement, not
evidence the lock never happens. The **p99 claim time (5.0ms) is the more reliable signal of what plain
`FOR UPDATE` costs**: workers that lose the race to the lock block until the winner's transaction commits,
and 5.0ms vs the ~1.1ms mean claim time `SKIP LOCKED` measured under similar load (Task 7's
`results/worker_t_io_t_cpu.md`) is consistent with that added waiting, even though this run's own p99/mean
aren't a perfectly matched pair.

**`empty claims` (2679 over the whole run, across 4 workers) is large relative to 300 real claims** because
the run's task-creation rate (300 tasks in ~1s, per this run's burst `--rate 300`) is well within what 4
workers can drain: most of each worker's `T_poll = 1ms` poll loop iterations find the queue already empty
again, well before the queue had any chance to build up contention across multiple simultaneously-blocked
workers — a second, independent reason `max rows waiting on a lock` came back low: there is rarely more
than one worker actually present at the lock at the same instant in the first place, on top of the polling
resolution issue above.

After this task, the worker Deployment was restored to the variant's settings (`CLAIM_MODE=atomic
SKIP_LOCKED=true POLL_INTERVAL_MS=100`) for every later task, as the plan requires.
