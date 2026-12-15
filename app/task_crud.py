import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Task, TaskResult


async def create_task(
    db: AsyncSession,
    record_id: uuid.UUID,
    seed: int,
    run_after: datetime | None = None,
) -> Task:
    task = Task(
        record_id=record_id,
        seed=seed,
        status="queued",
        run_after=run_after,
        created_at=datetime.now(timezone.utc),
    )
    db.add(task)
    await db.commit()
    # Re-fetch with `result` eagerly loaded (selectinload), same as get_task:
    # a bare refresh() leaves the relationship unloaded, and accessing it
    # later during Pydantic serialization would trigger an async lazy-load
    # outside of a valid greenlet context.
    return await get_task(db, task.id)


async def get_task(db: AsyncSession, task_id: uuid.UUID) -> Task | None:
    stmt = select(Task).options(selectinload(Task.result)).where(Task.id == task_id)
    return (await db.execute(stmt)).scalar_one_or_none()


async def list_tasks(
    db: AsyncSession, status: str | None, limit: int, offset: int
) -> tuple[list[Task], int]:
    stmt = select(Task).options(selectinload(Task.result)).order_by(Task.created_at)
    count_stmt = select(func.count()).select_from(Task)
    if status is not None:
        stmt = stmt.where(Task.status == status)
        count_stmt = count_stmt.where(Task.status == status)

    total = (await db.execute(count_stmt)).scalar_one()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return list(rows), total


async def reap_expired_leases(db: AsyncSession) -> int:
    """Returns a 'running' task whose lease_until has passed back to
    'queued' -- the worker that held it has vanished (crashed, SIGSTOPped,
    or killed) without releasing it itself. The cutoff is computed here in
    Python rather than via a SQL now() so this runs identically against
    SQLite in tests and Postgres in production."""
    stmt = (
        update(Task)
        .where(Task.status == "running", Task.lease_until < datetime.now(timezone.utc))
        .values(status="queued", worker_id=None)
    )
    result = await db.execute(stmt)
    await db.commit()
    return result.rowcount
