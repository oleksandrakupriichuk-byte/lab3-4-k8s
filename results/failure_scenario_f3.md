# Task 14: failure scenario Ф3 (variant 13) — FAIL_RATE=0.15 + poisoned seed=0 tasks

R=4 workers, `FAIL_RATE="0.15"` on `deployment/worker`. Each run: queue drained first,
`scripts/run_failure_scenario.py` creates tasks at a given rate, optionally injecting 10 `seed=0`
("poisoned") tasks partway through — `worker/slice_processing.py`'s `generate_slice` raises
`PoisonSeedError` for `seed=0`, which `_process_one_claimed_task` catches and releases immediately
(no container crash involved).

## Two real gaps found while measuring this

**The expired-lease reaper never moved a task to `failed` at `max_attempts`.** `app/task_crud.py`'s
`reap_expired_leases` only ever requeued an expired-lease task back to `queued`, with no bound at
all — a task whose worker keeps crashing via `FAIL_RATE` (`os._exit(1)`, no release) would be
requeued forever, never reaching `failed`, which made the spec's `f³` comparison zero by
construction rather than a measurement. Fixed: the reaper now moves a task to `failed` (with
`finished_at` set) when its `attempts` has already reached `max_attempts`, mirroring
`worker/lease.py`'s own `release_task`, and bumps the fencing `token` on every requeue so a worker
that resumes after its own lease expired has every later command of its rejected as stale (this
second part also closes a gap against Review Focus item 3: a reaper requeue and a late write from
the same stale worker could previously both "succeed", harmlessly in practice but not as the spec's
"exactly one wins" guarantee describes). Covered by
`tests/test_task_crud.py::test_reap_expired_leases_fails_a_task_that_already_hit_max_attempts` and
`::test_reap_expired_leases_bumps_the_token_when_requeuing` (RED→GREEN).

Separately: `release_task`'s own `failed` branch never set `finished_at`, making "тривалість від
створення до failed" (created-to-failed duration) unmeasurable for the poisoned tasks. Fixed, TDD'd
(`tests/test_lease.py::test_release_task_sets_finished_at_when_it_fails`).

## Found while measuring this (not a bug, a real K8s interaction): CrashLoopBackOff dominates throughput loss

A first attempt at the spec's literal `0.7·X(R) ≈ 44 tasks/s` for 300s produced a 10,000+ task
backlog and **all 4 worker pods in `CrashLoopBackOff`** — `FAIL_RATE=0.15`'s `os._exit(1)` crash
happens roughly once every ~6-7 claimed tasks per worker; at that creation rate that's several
crashes per worker per minute, and Kubernetes' exponential restart backoff (10s, 20s, 40s, ...)
means a worker spends far more time *waiting to be allowed to restart* than it ever spends
processing. Measured at that intensity: `X ≈ 0.28-0.35 tasks/s` against the no-failure `X(4)=63.07`
— roughly **180-220x** lower, driven by backoff wait time, not by the raw `1/(1-f)` retry-count
overhead the spec's own formula implies. This is itself the headline result for "X у цьому прогоні
порівняно з X(R) без падінь."

Ruling: that rate is not sustainable once `FAIL_RATE=0.15` is active on this cluster (real
CrashLoopBackOff behavior, not a measurement artifact) — the poisoned-task and "others' p99"
sub-measurements need the queue to actually drain to be meaningful, so those were measured at a much
lower, sustainable rate (1 task/s, 40s) instead, where the pool can mostly keep up. Both runs below
used this same, directly-comparable rate and queue-drain precondition.

| | baseline (no poison) | Ф3 (10 poisoned tasks injected at t=15s) |
|---|---|---|
| tasks created | 40 | 50 (incl. 10 poisoned) |
| attempts>1 share, non-poisoned (vs f=0.15) | 0.075 | 0.150 |
| failed share, non-poisoned (vs f³=0.003375) | 0.0 | 0.0 |
| container restarts | 4 | 3 |
| X, tasks/s (vs X(4)=63.07 without failures) | 0.90 | 0.90 |
| p99 queue wait, non-poisoned tasks | 22.711s | 14.244s |

At `n=40` non-poisoned tasks per run, `f³·n ≈ 0.14` — observing 0 `failed` tasks in either run is
consistent with that small expected count, not evidence the mechanism is broken (it provably isn't:
the poisoned tasks below do reach `failed`, and the reaper fix above makes the crash-path `failed`
transition reachable in principle; this sample is simply too small to expect to see one). The two
runs' restart counts (4 vs 3) are close but not identical — both `p99` values above should be read
as noisy single-run estimates (FAIL_RATE crashes land at random moments regardless of the poison
injection) rather than a clean causal before/after signal; a materially larger sample (many repeated
runs, or one far longer run) would be needed to separate the poison's own effect on "others" from
ordinary FAIL_RATE-driven variance, which this lab's time budget does not allow for.

## Poisoned (seed=0) tasks: all 10 reached `failed`

| status | attempts | created → failed duration |
|---|---|---|
| failed | 3 | 0.356s |
| failed | 3 | 0.360s |
| failed | 3 | 0.369s |
| failed | 3 | 0.374s |
| failed | 3 | 0.381s |
| failed | 3 | 0.387s |
| failed | 3 | 0.441s |
| failed | 3 | 0.445s |
| failed | 3 | 0.454s |
| failed | 3 | 0.460s |

All 10 hit `max_attempts=3` and transitioned to `failed`, each within half a second — the poison path
(processing-step exception → immediate release, no lease-expiry wait) is fast by design. `n_dup=0`
(no duplicate `task_results` rows) across every run in this task.

See [failure_scenario_f3_chart.png](failure_scenario_f3_chart.png) for `tasks_queued`/`tasks_running`/
completions-per-second across the final run, with the injection moment marked.
