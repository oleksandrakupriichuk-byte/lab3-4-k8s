# Task 12: Little's Law verification (L_q = λ·W_q)

R=4 workers running throughout. Task 11's measured `X(4) = 50.00 tasks/s` is the throughput `X(R)`
the spec's two intensities are scaled from. `λ` = created tasks/s over the window, `L_q` = mean of the
`tasks_queued` Prometheus gauge over the window, `W_q` = mean `started_at − created_at` over tasks
created in the window (`scripts/measure_littles_law.py`).

## 0.7·X(R) = 35.0 tasks/s, 180s run, last 120s window (steady state)

| λ (tasks/s) | W_q (s) | L_q measured | L_q = λ·W_q | discrepancy |
|---|---|---|---|---|
| 35.01 | 0.0186 | 0.64 | 0.65 | **2.0%** |

Little's Law holds closely: the created rate (35.0/s) stays below `X(4)=50.0/s`, so the queue stays
short (mean 0.64 tasks) and nearly empty at the end (`final_queue_len = 0`) — the steady-state
precondition the spec requires for the equality to apply.

## 1.3·X(R) = 65.0 tasks/s, 120s run (overload, not steady state)

| λ (tasks/s) | W_q (s) | L_q measured | L_q = λ·W_q | discrepancy |
|---|---|---|---|---|
| 64.96 | 8.604 | 518.88 | 558.92 | 7.7% |

`final_queue_len = 1122` at the end of the run — the queue is growing throughout, as expected once the
creation rate (65.0/s) exceeds the pool's throughput (50.0/s); this is the spec's own intended
"not steady state" case, not a bug. `W_q` over the **first** 100 tasks created was 0.234s (queue still
short near the start), while the **last** 100 tasks created had not even been *started* yet by the time
the run's own window ended (`W_q_last_100 = nan` — `started_at` is still `NULL` for all of them) —
direct evidence the queue is backing up rather than draining, exactly the growing-queue signature the
spec asks this run to show.
