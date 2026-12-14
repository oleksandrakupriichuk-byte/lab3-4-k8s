import asyncio
import uuid
from datetime import datetime, timezone

from pg_fixtures import real_postgres, requires_docker  # noqa: F401

from worker.config import WorkerConfig
from worker.loop import _claim_and_record
from worker.metrics import worker_claims_total, worker_task_duration_seconds


def _cfg(dsn):
    return WorkerConfig(
        database_url=dsn,
        web_base_url="http://unused",
        lease_seconds=10.0,
        poll_interval_ms=50.0,
        worker_id="w-test",
        q_lo=0.02,
        q_hi=0.98,
    )


@requires_docker
def test_worker_claims_total_increments_task_and_empty_labels(real_postgres):
    before_task = worker_claims_total.labels(result="task")._value.get()
    before_empty = worker_claims_total.labels(result="empty")._value.get()
    cfg = _cfg(real_postgres)

    async def _run():
        import asyncpg

        conn = await asyncpg.connect(real_postgres)
        try:
            empty_row = await _claim_and_record(conn, cfg)
            assert empty_row is None

            record_id = uuid.uuid4()
            task_id = uuid.uuid4()
            await conn.execute(
                "INSERT INTO tasks (id, record_id, status, seed, created_at) "
                "VALUES ($1, $2, 'queued', 1, $3)",
                task_id, record_id, datetime.now(timezone.utc),
            )
            task_row = await _claim_and_record(conn, cfg)
            assert task_row is not None
        finally:
            await conn.close()

    asyncio.run(_run())
    assert worker_claims_total.labels(result="empty")._value.get() == before_empty + 1
    assert worker_claims_total.labels(result="task")._value.get() == before_task + 1


@requires_docker
def test_worker_task_duration_seconds_claim_bucket_measures_only_the_claim_query(real_postgres):
    cfg = _cfg(real_postgres)

    async def _run():
        import asyncpg

        conn = await asyncpg.connect(real_postgres)
        try:
            record_id = uuid.uuid4()
            task_id = uuid.uuid4()
            await conn.execute(
                "INSERT INTO tasks (id, record_id, status, seed, created_at) "
                "VALUES ($1, $2, 'queued', 1, $3)",
                task_id, record_id, datetime.now(timezone.utc),
            )
            before_sum = worker_task_duration_seconds.labels(step="claim")._sum.get()
            row = await _claim_and_record(conn, cfg)
            assert row is not None
            after_sum = worker_task_duration_seconds.labels(step="claim")._sum.get()
            return after_sum - before_sum
        finally:
            await conn.close()

    delta = asyncio.run(_run())
    # A bare claim_atomic round-trip is sub-millisecond locally; this bound
    # rules out the claim step accidentally also timing fetch/process/store.
    assert 0 <= delta < 0.5
