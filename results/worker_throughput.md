# Task 11: throughput X(W) at W = 1, 2, R(=4)

Each run: queue scaled to 0, 2000 tasks pre-loaded (enough that the queue stays backlogged for the
whole 30s window at every W tested — an earlier attempt with only 400 tasks drained in 8-24s at the
higher W values, so "the last 30 seconds" ended up covering the entire run including ramp-up; this
run's `n_window_samples=30` for every W confirms a full, steady-state window), then `deployment/worker`
scaled to W; X(W) is the mean completed-tasks-per-second over the last 30 seconds before the queue
drains (`scripts/measure_worker_throughput.py`, `results/worker_throughput_{1,2,4}.csv`).

| W | X(W), tasks/s | stddev | p99 claim time | xact/s (db) | db CPU (cores) |
|---|---|---|---|---|---|
| 1 | 16.20 | 1.01 | ≤5.0 ms | 54.7 | 0.061 |
| 2 | 34.60 | 5.40 | ≤25.0 ms | 108.4 | 0.095 |
| 4 | 63.07 | 9.56 | ≤10.0 ms | 198.1 | 0.141 |

(`db CPU` is `rate(container_cpu_usage_seconds_total{pod="db-0",container="db"}[1m])` — the Task
7/Lab-3-corrected metric, cores used, not the CFS-periods proxy. `p99 claim time` comes from a
Prometheus histogram with Python's default bucket boundaries, so each value is really "p99 ≤ this
bucket's upper edge," not the exact p99 — e.g. `≤5.0ms` means the true p99 sits somewhere at or below
5ms, not that it's exactly 5ms.)

## X(1) vs. the naive estimate

Task 7's `t_io=19.427ms`, `t_cpu=22.135ms`; this variant's `T_poll=100ms`:

```
1 / (t_io + t_cpu + T_poll/2) = 1 / (0.019427 + 0.022135 + 0.050) = 10.92 tasks/s
```

Measured `X(1) = 16.20 tasks/s`, about 1.5x the naive estimate. The naive formula's `T_poll/2` term
models the average wait for a *newly created* task to be noticed by polling in an otherwise-idle
queue — but this measurement keeps the queue continuously backlogged: the single worker, having just
finished a task, loops straight back into its claim query and finds another task already queued, with
no polling delay at all. The gap between 16.20 and 10.92 is consistent with that: `t_io + t_cpu` alone
gives `1/0.041562 ≈ 24.06/s`, so the measured value sits between the two, roughly matching some
fraction of iterations still landing an empty claim (`worker_claims_total{result="empty"}`)
interspersed with productive ones.

## USL fit

`analysis.scalability.fit_usl`, λ = X(1) = 16.20, fit over (2, 34.60) and (4, 63.07)
(`scripts/fit_worker_usl.py`):

```
σ = 0.0000, κ = 0.0014, W* ≈ 27.0
```

C(2) = X(2)/X(1) = 2.14, C(4) = X(4)/X(1) = 3.89 — essentially linear scaling (ideal would be C(2)=2,
C(4)=4; C(2) slightly over 2 is measurement noise, not superlinear speedup). The fit itself has zero
degrees of freedom — two unknowns (σ, κ) against exactly two measured points (W=2 and W=4) — which is
inherent to the assignment's own design (only X(1), X(2), X(R) are specified), not a methodology
choice made here; it means σ/κ/W* describe the measured points exactly rather than being a
statistically independent confirmation of the USL model. With that caveat: the small σ/κ and W* far
beyond R=4 are consistent with the pool not being near its contention-bound optimum within the tested
range. See [worker_usl_fit.png](worker_usl_fit.png).
