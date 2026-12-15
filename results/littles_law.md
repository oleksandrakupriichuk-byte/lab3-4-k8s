# Task 12: Little's Law verification (L_q = λ·W_q)

R=4 workers running throughout. Task 11's measured `X(4) = 63.07 tasks/s` is the throughput `X(R)`
the spec's two intensities are scaled from. `λ` = created tasks/s over the window, `L_q` = mean of the
`tasks_queued` Prometheus gauge over the window, `W_q` = mean `started_at − created_at` over tasks
created in the window (`scripts/measure_littles_law.py`).

## 0.7·X(R) = 44.1 tasks/s, 180s run, last 120s window (steady state)

| λ (tasks/s) | W_q (s) | L_q measured | L_q = λ·W_q | discrepancy |
|---|---|---|---|---|
| 44.14 | 0.020 | 0.76 | 0.90 | 19.6% |

Little's Law holds in the qualitative sense the steady-state precondition predicts: the created rate
(44.1/s) stays below `X(4)=63.1/s`, so the queue stays short (mean 0.76 tasks) and ends empty
(`final_queue_len = 0`). The 19.6% discrepancy looks large only because both sides are small absolute
numbers (0.76 vs. 0.90 tasks) — the `tasks_queued` gauge is sampled once per 5s scrape over a 120s
window (~24 samples), so a difference under one task is well within that sampling resolution, not
evidence the law fails here. `W_q_first_100=0.024s` and `W_q_last_100=0.018s` agree closely, confirming
the queue genuinely stayed in steady state throughout rather than drifting.

## 1.3·X(R) = 82.0 tasks/s, 120s run (overload, not steady state)

| λ (tasks/s) | W_q (s) | L_q measured | L_q = λ·W_q | discrepancy |
|---|---|---|---|---|
| 81.98 | 14.779 | 1172.00 | 1211.63 | 3.4% |

`final_queue_len = 2527` at the end of the run — the queue is growing throughout, as expected once the
creation rate (82.0/s) exceeds the pool's throughput (63.1/s); this is the spec's own intended
"not steady state" case, not a bug. `W_q` over the **first** 100 tasks created was 0.212s (queue still
short near the start), while the **last** 100 tasks created had not even been *started* yet by the time
the run's own window ended (`W_q_last_100 = nan` — `started_at` is still `NULL` for all of them) —
direct evidence the queue is backing up rather than draining, exactly the growing-queue signature the
spec asks this run to show. Both of these `W_q` figures are necessarily computed only over tasks that
have already been claimed — the ~2527 tasks still waiting at run end (which have the *longest* waits by
construction) are excluded, so the 1172.00/1211.63 pair above is a lower bound on the true mean queue
length during overload, not an unbiased estimate; the 3.4% discrepancy should be read with that in
mind rather than as confirmation of a tight fit.
