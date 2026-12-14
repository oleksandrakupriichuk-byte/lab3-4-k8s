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
