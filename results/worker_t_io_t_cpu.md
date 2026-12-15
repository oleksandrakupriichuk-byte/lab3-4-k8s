# Task 7: worker t_io / t_cpu on one worker, 20 tasks

20 emergency-call records were seeded (`loadgen/seed.py`, `results/lab4_seed_ids.txt`), then 20 tasks were
created against them with `loadgen.tasks.create_tasks` (rate 5/s) while exactly one `worker` replica was
running (`kubectl scale deployment/worker --replicas=1`). All 20 reached `status: done`.

`worker_task_duration_seconds{step}` was read from the worker's own `/metrics` (`kubectl exec <pod> --
wget -qO- http://127.0.0.1:9100/metrics`) immediately before and after the run; each step's mean is the
delta of its Prometheus histogram `_sum` over the delta of its `_count`.

| step | Δcount | Δsum (s) | mean (ms) |
|---|---|---|---|
| claim | 318 | 0.358919 | 1.129 |
| fetch | 20 | 0.342907 | 17.145 |
| process | 20 | 0.442701 | 22.135 |
| store | 20 | 0.023066 | 1.153 |

`fetch`/`process`/`store` deltas land on exactly 20 (one per task, as expected for a single worker
processing them serially). `claim`'s delta count (318) is far larger than 20: `_claim_and_record` times
every poll attempt, not just the ones that find a task, and the worker kept polling at `T_poll = 100ms`
for the ~4s the task-creation request stream took to land plus however long task 20 took to be created.
Sanity check before trusting this for `t_io`: the claimed-row SQL (`UPDATE ... WHERE id = (SELECT ...
FOR UPDATE SKIP LOCKED) RETURNING *`) and the empty-queue SQL (same statement, subquery returns no row)
are the same query shape and go through the same index scan either way, so the per-call cost is not
expected to differ meaningfully between an empty poll and a successful claim — using the all-claims mean
as the per-task claim cost is a reasonable approximation, not a measurement of a different thing (unlike
Lab 3's CFS-periods CPU% metric, which measured something the task didn't intend).

```
t_io  = mean(claim) + mean(fetch) + mean(store) = 1.129 + 17.145 + 1.153 = 19.427 ms
t_cpu = mean(process)                           = 22.135 ms
```

These numbers (`t_io ≈ 19.4 ms`, `t_cpu ≈ 22.1 ms`) are the per-task step costs used later for the
`X(1)` sanity check against `1 / (t_io + t_cpu + T_poll/2)` in the throughput-series task.
