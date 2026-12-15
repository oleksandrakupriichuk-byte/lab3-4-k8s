import asyncio
import uuid
from datetime import datetime, timezone

from pg_fixtures import real_postgres, requires_docker  # noqa: F401
from fake_web_server import fake_web_server, set_fake_web_server_delay  # noqa: F401

from worker.config import WorkerConfig
from worker.loop import run_worker


async def _insert_queued(dsn, n, seed=1):
    import asyncpg

    conn = await asyncpg.connect(dsn)
    try:
        record_id = uuid.uuid4()
        ids = []
        for _ in range(n):
            task_id = uuid.uuid4()
            ids.append(task_id)
            await conn.execute(
                "INSERT INTO tasks (id, record_id, status, seed, created_at) "
                "VALUES ($1, $2, 'queued', $3, $4)",
                task_id, record_id, seed, datetime.now(timezone.utc),
            )
        return ids
    finally:
        await conn.close()


async def _status(dsn, task_id):
    import asyncpg

    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval("SELECT status FROM tasks WHERE id = $1", task_id)
    finally:
        await conn.close()


@requires_docker
def test_sigterm_stops_new_claims_but_finishes_in_flight_task(real_postgres, fake_web_server):
    async def _run():
        task_a, task_b = await _insert_queued(real_postgres, n=2, seed=42)
        set_fake_web_server_delay(0.3)

        cfg = WorkerConfig(
            database_url=real_postgres,
            web_base_url=fake_web_server,
            lease_seconds=10.0,
            poll_interval_ms=20.0,
            worker_id="w-test",
            q_lo=0.02,
            q_hi=0.98,
        )
        shutdown_event = asyncio.Event()
        worker_task = asyncio.create_task(run_worker(cfg, shutdown_event))

        # Give the worker a moment to claim task_a, then signal shutdown
        # immediately -- before it would ever get to task_b.
        await asyncio.sleep(0.1)
        shutdown_event.set()

        await asyncio.wait_for(worker_task, timeout=10)

        assert await _status(real_postgres, task_a) == "done"
        # task_b must never have been claimed: no new claims after shutdown.
        assert await _status(real_postgres, task_b) == "queued"

    asyncio.run(_run())


@requires_docker
def test_sigterm_requeues_an_in_flight_task_that_outlasts_the_grace_period(
    real_postgres, fake_web_server
):
    async def _run():
        [task_a] = await _insert_queued(real_postgres, n=1, seed=42)
        set_fake_web_server_delay(2.0)

        cfg = WorkerConfig(
            database_url=real_postgres,
            web_base_url=fake_web_server,
            lease_seconds=10.0,
            poll_interval_ms=20.0,
            worker_id="w-test",
            q_lo=0.02,
            q_hi=0.98,
            termination_grace_period_s=0.2,
        )
        shutdown_event = asyncio.Event()
        worker_task = asyncio.create_task(run_worker(cfg, shutdown_event))

        await asyncio.sleep(0.1)
        shutdown_event.set()

        # The grace period (0.2s) is far shorter than the fetch delay (2.0s);
        # run_worker must give up and return well before the fetch finishes.
        await asyncio.wait_for(worker_task, timeout=1.0)

        assert await _status(real_postgres, task_a) == "queued"

    asyncio.run(_run())
