import json
from datetime import datetime, timezone

import asyncpg


class _StaleToken(Exception):
    pass


async def store_result_and_complete(
    conn: asyncpg.Connection, task_id, token: int, worker_id: str, result: dict
) -> bool:
    # A stale token must undo the INSERT too, not just skip the UPDATE: both
    # writes are one transaction, so raising inside it (instead of just
    # checking the UPDATE's rowcount afterwards) rolls both back together.
    try:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO task_results (task_id, token, worker_id, result, created_at) "
                "VALUES ($1, $2, $3, $4::jsonb, $5) ON CONFLICT (task_id) DO NOTHING",
                task_id, token, worker_id, json.dumps(result), datetime.now(timezone.utc),
            )
            tag = await conn.execute(
                "UPDATE tasks SET status = 'done', finished_at = now() WHERE id = $1 AND token = $2",
                task_id, token,
            )
            if tag != "UPDATE 1":
                raise _StaleToken()
    except _StaleToken:
        return False
    return True


async def store_result_naive(conn: asyncpg.Connection, task_id, worker_id: str, result: dict) -> None:
    """Plain INSERT (no ON CONFLICT) and an unconditional status UPDATE (no
    fencing token -- claim_naive never issues one). Used only for Task 8's
    live duplication measurement, against a task_results table whose
    primary key has been temporarily dropped for that measurement: without
    the drop, a genuine naive-claim race would raise a unique-violation
    instead of producing the duplicate row the measurement counts."""
    await conn.execute(
        "INSERT INTO task_results (task_id, token, worker_id, result, created_at) "
        "VALUES ($1, 0, $2, $3::jsonb, $4)",
        task_id, worker_id, json.dumps(result), datetime.now(timezone.utc),
    )
    await conn.execute(
        "UPDATE tasks SET status = 'done', finished_at = now() WHERE id = $1",
        task_id,
    )
