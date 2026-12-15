# Task 11: throughput X(W) at W = 1, 2, R(=4)

Each run: queue scaled to 0, 400 tasks pre-loaded, then `deployment/worker` scaled to W; X(W) is the
mean completed-tasks-per-second over the last 30 seconds before the queue drained
(`scripts/measure_worker_throughput.py`, `results/worker_throughput_{1,2,4}.csv`).

| W | X(W), tasks/s | stddev | p99 claim time | xact/s (db) | db CPU (cores) |
|---|---|---|---|---|---|
| 1 | 16.67 | 2.23 | 5.0 ms | 56.2 | 0.052 |
| 2 | 30.77 | 5.38 | 50.0 ms | 95.0 | 0.038 |
| 4 | 50.00 | 23.04 | 25.0 ms | 176.2 | 0.050 |

(`db CPU` is `rate(container_cpu_usage_seconds_total{pod="db-0",container="db"}[1m])` — the Task
7/Lab-3-corrected metric, cores used, not the CFS-periods proxy.)

## X(1) vs. the naive estimate

Task 7's `t_io=19.427ms`, `t_cpu=22.135ms`; this variant's `T_poll=100ms`:

```
1 / (t_io + t_cpu + T_poll/2) = 1 / (0.019427 + 0.022135 + 0.050) = 10.92 tasks/s
```

Measured `X(1) = 16.67 tasks/s`, about 1.5x the naive estimate. The naive formula's `T_poll/2` term
models the average wait for a *newly created* task to be noticed by polling in an otherwise-idle
queue — but this measurement keeps the queue continuously backlogged (400 tasks pre-loaded, scaled
down to 0 workers first): the single worker, having just finished a task, loops straight back into its
claim query and finds another task already queued, with no polling delay at all. The gap between
16.67 and 10.92 is consistent with that: `t_io + t_cpu` alone gives `1/0.041562 ≈ 24.06/s`, so the
measured value sits between the two, roughly matching some fraction of iterations still landing an
empty claim (`worker_claims_total{result="empty"}`) interspersed with productive ones.

## USL fit

`analysis.scalability.fit_usl`, λ = X(1) = 16.67, fit over (2, 30.77) and (4, 50.00)
(`scripts/fit_worker_usl.py`):

```
σ = 0.0556, κ = 0.0139, W* ≈ 8.2
```

C(2) = X(2)/X(1) = 1.85, C(4) = X(4)/X(1) = 3.00 — close to linear scaling over this range (ideal
would be C(2)=2, C(4)=4); the small σ/κ and W* well beyond R=4 say the pool isn't near its
contention-bound optimum within the tested range. See [worker_usl_fit.png](worker_usl_fit.png).
