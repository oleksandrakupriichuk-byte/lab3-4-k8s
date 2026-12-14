import asyncio
import multiprocessing
import uuid
from datetime import datetime, timezone

import asyncpg

CLAIM_FUNCTIONS = {
    "naive": lambda conn, worker_id: _claim_naive(conn),
    "atomic_skip_locked": lambda conn, worker_id: _claim_atomic(conn, worker_id, skip_locked=True),
    "atomic_for_update": lambda conn, worker_id: _claim_atomic(conn, worker_id, skip_locked=False),
}


async def _claim_naive(conn: asyncpg.Connection) -> dict | None:
    from worker.claim import claim_naive

    return await claim_naive(conn)


async def _claim_atomic(conn: asyncpg.Connection, worker_id: str, skip_locked: bool) -> dict | None:
    from worker.claim import claim_atomic

    return await claim_atomic(conn, worker_id, lease_seconds=10.0, skip_locked=skip_locked)


async def _insert_tasks(dsn: str, n: int, seed: int, record_id: uuid.UUID) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        now = datetime.now(timezone.utc)
        rows = [(uuid.uuid4(), record_id, "queued", seed, now) for _ in range(n)]
        await conn.executemany(
            "INSERT INTO tasks (id, record_id, status, seed, created_at) "
            "VALUES ($1, $2, $3, $4, $5)",
            rows,
        )
    finally:
        await conn.close()


def insert_n_queued_tasks(dsn: str, n: int, seed: int = 1) -> None:
    asyncio.run(_insert_tasks(dsn, n, seed, uuid.uuid4()))


def _claimer_process(
    dsn: str, claim_fn: str, worker_id: str, result_queue, barrier, empty_streak_limit: int
) -> None:
    async def _run() -> list[str]:
        claim = CLAIM_FUNCTIONS[claim_fn]
        conn = await asyncpg.connect(dsn)
        claimed: list[str] = []
        try:
            barrier.wait()
            empty_streak = 0
            while empty_streak < empty_streak_limit:
                row = await claim(conn, worker_id)
                if row is None:
                    empty_streak += 1
                    await asyncio.sleep(0.01)
                    continue
                empty_streak = 0
                claimed.append(str(row["id"]))
        finally:
            await conn.close()
        return claimed

    result_queue.put(asyncio.run(_run()))


def run_concurrent_claimers(
    dsn: str, claim_fn: str = "naive", num_workers: int = 8, empty_streak_limit: int = 20
) -> list[list[str]]:
    ctx = multiprocessing.get_context("spawn")
    result_queue = ctx.Queue()
    barrier = ctx.Barrier(num_workers)
    processes = []
    for i in range(num_workers):
        p = ctx.Process(
            target=_claimer_process,
            args=(dsn, claim_fn, f"w{i}", result_queue, barrier, empty_streak_limit),
        )
        p.start()
        processes.append(p)

    results = [result_queue.get(timeout=60) for _ in processes]
    for p in processes:
        p.join(timeout=10)
    return results
