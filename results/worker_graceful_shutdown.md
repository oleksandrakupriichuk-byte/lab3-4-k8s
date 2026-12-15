# Task 13: graceful SIGTERM live verification (rollout restart under load)

R=4 workers, 0.7·X(R)=35 tasks/s creation running for 60s; `kubectl rollout restart deployment/worker`
issued 5s into the run (old pods: `worker-6cfc8558c4-{6qjwx,dz5sf,hrt2k,swcqp}`).

## Found a real gap while verifying this live

`worker/loop.py`'s `run_worker` only ever checked `shutdown_event` before claiming a *new* task; once a
task was claimed it always ran to completion, with no notion of `terminationGracePeriodSeconds` at all.
The spec requires the worker to give the task back to the queue and exit once that period elapses,
rather than risk Kubernetes SIGKILLing it mid-task. Fixed: `WorkerConfig.termination_grace_period_s`
(env `TERMINATION_GRACE_PERIOD_S`, wired to `20` in `k8s/worker-deployment.yaml` — deliberately *below*
the pod's own `terminationGracePeriodSeconds: 30`, not equal to it: the in-process timer starts only
once `shutdown_event` fires just after SIGTERM, and the requeue still has to open a fresh DB connection
and run an UPDATE, so a value equal to the pod's own grace period would race the kubelet's SIGKILL and
could lose), plus `_process_with_grace_timeout` in `worker/loop.py`, which races the in-flight task
against `shutdown_event`, and once shutdown fires, gives it up to `termination_grace_period_s` more
before explicitly requeuing (`UPDATE tasks SET status='queued' WHERE id=$1 AND token=$2`) and returning.
Covered by
`tests/test_worker_shutdown.py::test_sigterm_requeues_an_in_flight_task_that_outlasts_the_grace_period`
(RED→GREEN against a real Postgres + a slowed fake web server).

At this variant's `S=256`, a task takes ~40ms end-to-end — far below the grace period — so this
path isn't naturally exercised by a live run at realistic load; it's verified by the unit test above
instead (the same reasoning as Task 6's own shutdown test, which needed an artificial fetch delay for
the same reason).

## Live rollout-restart result (clean handoff, no duplication)

- **Exit codes:** all 4 old pods exited with code 0 (`containerStatuses[0].state.terminated.exitCode`),
  confirmed via `kubectl get pod <name> -o json` polled through their termination.
- **Tasks created in the run's window:** 2100, all ended `status='done'`.
- **`attempts > 1`:** 0 — no task needed an atomic re-claim (i.e., no task was ever abandoned and later
  picked back up), consistent with each in-flight task finishing well inside the grace period.
- **Tasks with >1 `task_results` row:** 0 — no duplicate writes across the restart.
- **Clean handoff across the restart:** both the 4 old pods and the 4 new pods completed tasks within
  this window (210 by the old generation, 1890 by the new), confirming the old workers kept finishing
  their already-claimed tasks after SIGTERM while simply not claiming new ones, and the new pods picked
  up the rest without any gap or duplicate processing.
