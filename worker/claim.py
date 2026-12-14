from datetime import timedelta

import asyncpg


async def claim_naive(conn: asyncpg.Connection) -> dict | None:
    """Two-command claim, no transaction, no row lock: a correctness
    demonstration of the race described in Lab 4's spec, not a claim mode
    ever used in the real worker deployment (see claim_atomic)."""
    row = await conn.fetchrow(
        "SELECT id FROM tasks WHERE status = 'queued' ORDER BY created_at LIMIT 1"
    )
    if row is None:
        return None
    updated = await conn.fetchrow(
        "UPDATE tasks SET status = 'running' WHERE id = $1 RETURNING *",
        row["id"],
    )
    return dict(updated) if updated is not None else None


_CLAIM_ATOMIC_SQL = """
UPDATE tasks SET status = 'running', worker_id = $1, token = token + 1,
       lease_until = now() + $2::interval, attempts = attempts + 1, started_at = now()
WHERE id = (
    SELECT id FROM tasks
    WHERE status = 'queued' AND (run_after IS NULL OR run_after <= now())
    ORDER BY created_at LIMIT 1
    FOR UPDATE {skip_locked}
)
RETURNING *;
"""


async def claim_atomic(
    conn: asyncpg.Connection, worker_id: str, lease_seconds: float, skip_locked: bool = True
) -> dict | None:
    sql = _CLAIM_ATOMIC_SQL.format(skip_locked="SKIP LOCKED" if skip_locked else "")
    row = await conn.fetchrow(sql, worker_id, timedelta(seconds=lease_seconds))
    return dict(row) if row is not None else None
