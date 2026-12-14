import asyncio
import json
import uuid
from datetime import datetime, timezone

import asyncpg


async def _insert_and_claim(dsn: str) -> dict:
    from worker.claim import claim_atomic

    conn = await asyncpg.connect(dsn)
    try:
        record_id = uuid.uuid4()
        task_id = uuid.uuid4()
        await conn.execute(
            "INSERT INTO tasks (id, record_id, status, seed, created_at) "
            "VALUES ($1, $2, 'queued', 1, $3)",
            task_id, record_id, datetime.now(timezone.utc),
        )
        # claim_atomic always claims the oldest queued row, not necessarily
        # the one just inserted: a module-scoped real_postgres container is
        # shared across tests in the same file, and an earlier test's task
        # requeued back to 'queued' would otherwise be claimed instead. Drain
        # any such leftovers (never belonging to this call) before returning.
        while True:
            claimed = await claim_atomic(conn, worker_id="test-worker", lease_seconds=10.0)
            if claimed is None or claimed["id"] == task_id:
                return claimed
    finally:
        await conn.close()


def insert_and_claim_one_task(dsn: str, token: int = 1, attempts: int | None = None) -> dict:
    """Inserts one queued task and claims it via claim_atomic. The caller's
    `token` argument is only a sanity check: claim_atomic always produces
    token=1 on a task's first claim, so this asserts that rather than
    accepting an arbitrary value."""
    claimed = asyncio.run(_insert_and_claim(dsn))
    assert claimed["token"] == token, f"expected first claim to produce token={token}, got {claimed['token']}"
    if attempts is not None and claimed["attempts"] != attempts:
        asyncio.run(_set_attempts(dsn, claimed["id"], attempts))
        claimed = dict(claimed)
        claimed["attempts"] = attempts
    return claimed


async def _set_attempts(dsn: str, task_id, attempts: int) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("UPDATE tasks SET attempts = $1 WHERE id = $2", attempts, task_id)
    finally:
        await conn.close()


async def _bump_token(dsn: str, task_id) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("UPDATE tasks SET token = token + 1 WHERE id = $1", task_id)
    finally:
        await conn.close()


def bump_token_externally(dsn: str, task_id) -> None:
    asyncio.run(_bump_token(dsn, task_id))


async def _count_task_results(dsn: str, task_id) -> int:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval(
            "SELECT count(*) FROM task_results WHERE task_id = $1", task_id
        )
    finally:
        await conn.close()


def count_task_results(dsn: str, task_id) -> int:
    return asyncio.run(_count_task_results(dsn, task_id))


async def _get_task_status(dsn: str, task_id) -> str:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval("SELECT status FROM tasks WHERE id = $1", task_id)
    finally:
        await conn.close()


def get_task_status(dsn: str, task_id) -> str:
    return asyncio.run(_get_task_status(dsn, task_id))


async def _get_lease_until(dsn: str, task_id):
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval("SELECT lease_until FROM tasks WHERE id = $1", task_id)
    finally:
        await conn.close()


def get_lease_until(dsn: str, task_id):
    return asyncio.run(_get_lease_until(dsn, task_id))


async def _kill_mid_transaction(dsn: str, task_id, token: int, worker_id: str, result: dict) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        tr = conn.transaction()
        await tr.start()
        await conn.execute(
            "INSERT INTO task_results (task_id, token, worker_id, result, created_at) "
            "VALUES ($1, $2, $3, $4::jsonb, $5)",
            task_id, token, worker_id, json.dumps(result), datetime.now(timezone.utc),
        )
        # Deliberately never commits/updates tasks.status: closing the
        # connection with an open transaction forces Postgres to roll it
        # back, simulating a crash between the INSERT and the UPDATE.
    finally:
        await conn.close()


def kill_connection_mid_transaction(dsn: str, task_id, token: int = 1, worker_id: str = "test-worker", result: dict | None = None) -> None:
    asyncio.run(_kill_mid_transaction(dsn, task_id, token, worker_id, result or {"p_lo": 0}))
