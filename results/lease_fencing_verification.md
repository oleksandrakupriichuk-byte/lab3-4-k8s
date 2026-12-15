# Task 10: live lease/heartbeat/fencing verification (SIGSTOP a worker mid-task)

2 workers (`kubectl scale deployment/worker --replicas=2`), lease `L = 10s` (variant), a task created
and caught in `running` state on worker pod A, frozen with `SIGSTOP` for `2*L = 20s`, then resumed with
`SIGCONT`.

## A real SIGSTOP bug found first

The spec's own `kubectl exec <pod> -- kill -STOP 1` doesn't work against this (or any) bare
`CMD ["python", ...]` image: Linux only delivers a signal whose default action is stop/terminate to a
PID namespace's PID 1 if that exact signal has an explicit handler installed, and `SIGSTOP` can never
have one — not even for an ordinary process. The first two attempts confirmed this directly
(`/proc/1/status`'s `State` stayed `S (sleeping)` through `STOP` and `CONT`, and the "frozen" task finished
on schedule as if nothing had happened). Fixed by adding `tini` as the image's `ENTRYPOINT` (`worker/Dockerfile`)
so `python -m worker.main` runs as `tini`'s child, not PID 1 — ordinary signal semantics apply to it, and
`/proc/<pid>/status` confirmed `S -> T -> S` around a manual `STOP`/`CONT` test. This is a permanent fix to
the worker image, not reverted after this task. The live script below discovers the python child's pid with
`kubectl exec <pod> -- pgrep -f worker.main` instead of assuming pid 1.

`SLICE_SIZE` was also temporarily raised from the variant's 256 to 2048 (with the worker's memory limit
bumped from 512Mi to 2Gi to match) purely to make the processing step take long enough (~1.4s instead of
~22ms) that an external poll-then-`kubectl exec` round trip could reliably catch a task while it is still
`running`, rather than after it has already finished. Both were reverted to the variant's values (256,
512Mi) immediately after this task; this doesn't affect any other task's results, since this one is a
mechanism check, not a throughput measurement.

## What was recorded

| | before SIGSTOP | after SIGCONT |
|---|---|---|
| task status | `running` | `done` |
| `attempts` | 1 | 2 |
| `token` | 1 | 2 |
| `worker_id` (task) | `worker-559d697567-2dr29` (pod A) | `worker-559d697567-qlq9q` (pod B) |

- `created_at` 10:04:09.434, `started_at` (pod A's claim) 10:04:09.453, `lease_until` 10:04:19.453 (10s
  lease, matching `L`).
- Pod A frozen at ~10:04:09.5 (confirmed `State: T (stopped)` via `/proc/<pid>/status`), resumed at
  ~10:04:29.5 (20s later).
- Once its lease passed (10:04:19.453), the web service's 5-second reaper loop
  (`app/task_crud.py:reap_expired_leases`) requeued the task; pod B claimed it at `token=2`,
  `started_at` 10:04:22.409, and finished it (`status='done'`) at 10:04:24.901.
- When pod A resumed and reached its own store attempt (still holding its stale `token=1`), pod A's log
  shows: `store for task f02f42c4-0e8a-466f-ab78-3f124245f4e9 updated 0 rows (stale token 1), result
  discarded` — `worker/loop.py`'s token-guarded `UPDATE ... WHERE id = $1 AND token = $2` updated 0 rows,
  exactly as the spec's fencing-token design predicts. (Pod A's processing step, already mid-flight when
  frozen, resumed and finished fast enough after `SIGCONT` that it reached the store attempt before its own
  heartbeat timer ever fired again — so only the store-side stale-token log line appears here, not the
  heartbeat one; the spec's own wording treats either as sufficient evidence.)
- `task_results` has **exactly one row** for this task, `token=2`, `worker_id=worker-559d697567-qlq9q` —
  pod A's late, stale-token write was correctly discarded (`ON CONFLICT (task_id) DO NOTHING` plus the
  token-guarded `UPDATE` rolling back together inside `store_result_and_complete`'s transaction), not a
  second result row.
