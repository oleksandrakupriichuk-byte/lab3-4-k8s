# Task 15: additional requirement Д2 (`run_after`) live verification

`claim_atomic`'s `WHERE status = 'queued' AND (run_after IS NULL OR run_after <= now())` clause (Task 4)
was already unit-verified; this is the live timing confirmation the spec's own Д2 asks for.

## A real gap found: the endpoint never accepted `run_after`

Only Task 1's migration added the `run_after` column — nothing let a caller actually set it. Added
`TaskCreateRequest` (`app/schemas.py`) with an optional `run_after: datetime | None`, and
`POST /{resource}/{id}/tasks` now accepts it as an optional JSON body
(`tests/test_task_endpoints.py::test_post_tasks_accepts_an_optional_run_after`, RED→GREEN; the existing
empty-body test still passes unchanged). The live cluster's `web` image also had to be rebuilt and
redeployed for this to take effect — the worker image had been rebuilt several times already this
session, but the `web` service hadn't, so the first live attempt silently stored `run_after` as `NULL`
on every task (confirmed directly in Postgres) until the image was rebuilt.

## 100 tasks, `run_after` 10-60s in the future (uniform)

| | value |
|---|---|
| n created / n resolved | 100 / 100 |
| p50 (`started_at − run_after`) | 0.024s |
| p99 (`started_at − run_after`) | 0.084s |

All 100 tasks were claimed only after their `run_after` passed, and within one poll interval
(`T_poll=100ms` for this variant) of it — both p50 and p99 sit comfortably under `T_poll`, exactly as
expected for a deferred task picked up by the next poll cycle once it becomes eligible.
