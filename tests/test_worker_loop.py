import asyncio
import time
import uuid

from pg_fixtures import real_postgres, requires_docker  # noqa: F401
from fake_web_server import fake_web_server  # noqa: F401

from _task_db_helpers import count_task_results, get_task_status

from worker.config import WorkerConfig
from worker.loop import run_worker


def test_worker_config_claim_mode_and_skip_locked_default():
    cfg = WorkerConfig(
        database_url="postgresql://x",
        web_base_url="http://x",
        lease_seconds=10.0,
        poll_interval_ms=100.0,
        worker_id="w-test",
        q_lo=0.02,
        q_hi=0.98,
    )
    assert cfg.claim_mode == "atomic"
    assert cfg.skip_locked is True


def test_worker_config_claim_mode_and_skip_locked_overridable():
    cfg = WorkerConfig(
        database_url="postgresql://x",
        web_base_url="http://x",
        lease_seconds=10.0,
        poll_interval_ms=100.0,
        worker_id="w-test",
        q_lo=0.02,
        q_hi=0.98,
        claim_mode="naive",
        skip_locked=False,
    )
    assert cfg.claim_mode == "naive"
    assert cfg.skip_locked is False


async def _async_get_task_status(dsn, task_id):
    import asyncpg

    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval("SELECT status FROM tasks WHERE id = $1", task_id)
    finally:
        await conn.close()


def _insert_n_queued_tasks(dsn, n, seed):
    async def _run():
        import asyncpg
        from datetime import datetime, timezone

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

    return asyncio.run(_run())


async def _run_worker_until(cfg, condition_fn, timeout=10.0):
    shutdown_event = asyncio.Event()
    task = asyncio.create_task(run_worker(cfg, shutdown_event))
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if await condition_fn():
                return
            await asyncio.sleep(0.05)
        raise TimeoutError("condition never became true within the timeout")
    finally:
        shutdown_event.set()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


@requires_docker
def test_run_worker_processes_one_claimed_task_end_to_end(real_postgres, fake_web_server):
    [task_id] = _insert_n_queued_tasks(real_postgres, n=1, seed=42)
    cfg = WorkerConfig(
        database_url=real_postgres,
        web_base_url=fake_web_server,
        lease_seconds=10.0,
        poll_interval_ms=50.0,
        worker_id="w-test",
        q_lo=0.02,
        q_hi=0.98,
    )

    async def _done():
        return await _async_get_task_status(real_postgres, task_id) == "done"

    asyncio.run(_run_worker_until(cfg, _done))
    assert get_task_status(real_postgres, task_id) == "done"
    assert count_task_results(real_postgres, task_id) == 1


@requires_docker
def test_run_worker_in_naive_claim_mode_processes_one_task_end_to_end(real_postgres, fake_web_server):
    [task_id] = _insert_n_queued_tasks(real_postgres, n=1, seed=42)
    cfg = WorkerConfig(
        database_url=real_postgres,
        web_base_url=fake_web_server,
        lease_seconds=10.0,
        poll_interval_ms=50.0,
        worker_id="w-test",
        q_lo=0.02,
        q_hi=0.98,
        claim_mode="naive",
    )

    async def _done():
        return await _async_get_task_status(real_postgres, task_id) == "done"

    asyncio.run(_run_worker_until(cfg, _done))
    assert get_task_status(real_postgres, task_id) == "done"
    assert count_task_results(real_postgres, task_id) == 1


@requires_docker
def test_run_worker_releases_a_poisoned_task_immediately_not_after_lease_expiry(
    real_postgres, fake_web_server
):
    [task_id] = _insert_n_queued_tasks(real_postgres, n=1, seed=0)
    cfg = WorkerConfig(
        database_url=real_postgres,
        web_base_url=fake_web_server,
        lease_seconds=10.0,
        poll_interval_ms=50.0,
        worker_id="w-test",
        q_lo=0.02,
        q_hi=0.98,
    )

    async def _failed():
        return await _async_get_task_status(real_postgres, task_id) == "failed"

    start = time.monotonic()
    asyncio.run(_run_worker_until(cfg, _failed))
    elapsed = time.monotonic() - start
    assert elapsed < 5
    assert get_task_status(real_postgres, task_id) == "failed"
