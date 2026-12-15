from datetime import timedelta

import asyncpg


async def heartbeat(conn: asyncpg.Connection, task_id, token: int, lease_seconds: float) -> bool:
    tag = await conn.execute(
        "UPDATE tasks SET lease_until = now() + $1::interval WHERE id = $2 AND token = $3",
        timedelta(seconds=lease_seconds), task_id, token,
    )
    return tag == "UPDATE 1"


async def release_task(
    conn: asyncpg.Connection, task_id, token: int, attempts: int, max_attempts: int
) -> bool:
    if attempts < max_attempts:
        tag = await conn.execute(
            "UPDATE tasks SET status = 'queued', worker_id = NULL WHERE id = $1 AND token = $2",
            task_id, token,
        )
    else:
        tag = await conn.execute(
            "UPDATE tasks SET status = 'failed', worker_id = NULL, finished_at = now() "
            "WHERE id = $1 AND token = $2",
            task_id, token,
        )
    return tag == "UPDATE 1"
