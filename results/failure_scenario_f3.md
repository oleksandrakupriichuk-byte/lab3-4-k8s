# Task 14: failure scenario Ф3 (variant 13) — FAIL_RATE=0.15 + poisoned seed=0 tasks

R=4 workers, `FAIL_RATE="0.15"` on `deployment/worker`. Each run: queue drained first,
`scripts/run_failure_scenario.py` creates tasks at a given rate, optionally injecting 10 `seed=0`
("poisoned") tasks partway through — `worker/slice_processing.py`'s `generate_slice` raises
`PoisonSeedError` for `seed=0`, which `_process_one_claimed_task` catches and releases immediately
(no container crash involved).

## A real gap found while measuring this: `release_task`'s `failed` path never set `finished_at`

The spec asks to record "тривалість від створення до failed" (created-to-failed duration) for the
poisoned tasks, but `worker/lease.py`'s `release_task` only ever set `status='failed'` on the
max-attempts path, never `finished_at` — so that duration was unmeasurable. Fixed: the `failed` branch
now also sets `finished_at = now()`, covered by
`tests/test_lease.py::test_release_task_sets_finished_at_when_it_fails` (RED→GREEN).

## Found while measuring this (not a bug, a real K8s interaction): CrashLoopBackOff dominates throughput loss

A first attempt at the spec's literal `0.7·X(R) = 35 tasks/s` for 300s produced a 10,000+ task backlog
and **all 4 worker pods in `CrashLoopBackOff`** — `FAIL_RATE=0.15`'s `os._exit(1)` crash happens roughly
once every ~6-7 claimed tasks per worker; at 35 tasks/s that's several crashes per worker per minute,
and Kubernetes' exponential restart backoff (10s, 20s, 40s, ...) means a worker spends far more time
*waiting to be allowed to restart* than it ever spends processing. Measured at that intensity:
`X ≈ 0.28-0.35 tasks/s` against the no-failure `X(4)=50.00` — about **140x** lower, driven by backoff
wait time, not by the raw `1/(1-f)` retry-count overhead the spec's own formula implies. This is itself
the headline result for "X у цьому прогоні порівняно з X(R) без падінь."

Ruling: 35 tasks/s is not a sustainable creation rate once `FAIL_RATE=0.15` is active on this cluster
(real CrashLoopBackOff behavior, not a measurement artifact) — the poisoned-task and "others' p99"
sub-measurements need the queue to actually drain to be meaningful, so those were measured at a much
lower, sustainable rate (1 task/s, 40s) instead, where the pool can mostly keep up. Both runs below used
this same, directly-comparable rate.

| | baseline (no poison) | Ф3 (10 poisoned tasks injected at t=15s) |
|---|---|---|
| tasks created | 40 | 50 (incl. 10 poisoned) |
| attempts>1 share (vs f=0.15) | 0.225 | 0.220 |
| failed share, non-poisoned (vs f³=0.003375) | 0.0 | 0.0 |
| container restarts | 7 | 1 |
| X, tasks/s (vs X(4)=50.00 without failures) | 0.80 | 0.73 |
| p99 queue wait, non-poisoned tasks | 14.675s | 0.079s |

At this sample size (≤50 tasks, ≤7 restarts), the restart count itself is the dominant source of
variance in "others' p99 queue wait" (compare the two 240s full-intensity runs earlier, which saw
20-24 restarts each) — the gap between 14.675s and 0.079s here reflects that restart-count randomness,
not a detectable effect of the poisoned tasks themselves: the poisoned tasks fail via an in-process
exception, never triggering the `FAIL_RATE` crash check, so they don't touch container restarts at all.

## Poisoned (seed=0) tasks: all 10 reached `failed`

| status | attempts | created → failed duration |
|---|---|---|
| failed | 3 | 0.094s |
| failed | 3 | 0.098s |
| failed | 3 | 0.145s |
| failed | 3 | 0.163s |
| failed | 3 | 0.164s |
| failed | 3 | 0.182s |
| failed | 3 | 0.193s |
| failed | 3 | 0.194s |
| failed | 3 | 0.241s |
| failed | 3 | 0.250s |

All 10 hit `max_attempts=3` and transitioned to `failed`, each within a quarter of a second — the
poison path (processing-step exception → immediate release, no lease-expiry wait) is fast by design.
`task_results` had 0 duplicate rows across every run in this task.

See [failure_scenario_f3_chart.png](failure_scenario_f3_chart.png) for `tasks_queued`/`tasks_running`/
completions-per-second across the final run, with the injection moment marked.
