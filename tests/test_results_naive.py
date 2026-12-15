import asyncio
import uuid

from pg_fixtures import real_postgres, requires_docker  # noqa: F401

from worker.results import store_result_naive


async def _drop_task_results_pk(dsn: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("ALTER TABLE task_results DROP CONSTRAINT task_results_pkey")
        await conn.execute("CREATE INDEX IF NOT EXISTS ix_task_results_task_id ON task_results (task_id)")
    finally:
        await conn.close()


async def _insert_queued_task(dsn: str) -> uuid.UUID:
    import asyncpg
    from datetime import datetime, timezone

    conn = await asyncpg.connect(dsn)
    try:
        task_id = uuid.uuid4()
        await conn.execute(
            "INSERT INTO tasks (id, record_id, status, seed, created_at) "
            "VALUES ($1, $2, 'queued', $3, $4)",
            task_id, uuid.uuid4(), 42, datetime.now(timezone.utc),
        )
        return task_id
    finally:
        await conn.close()


async def _count_results(dsn: str, task_id) -> int:
    import asyncpg

    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval("SELECT count(*) FROM task_results WHERE task_id = $1", task_id)
    finally:
        await conn.close()


@requires_docker
def test_store_result_naive_allows_a_second_row_for_the_same_task_id_once_the_pk_is_dropped(real_postgres):
    async def _run():
        await _drop_task_results_pk(real_postgres)
        task_id = await _insert_queued_task(real_postgres)

        import asyncpg

        conn = await asyncpg.connect(real_postgres)
        try:
            await store_result_naive(conn, task_id, worker_id="w1", result={"p_lo": 1})
            await store_result_naive(conn, task_id, worker_id="w2", result={"p_lo": 2})
        finally:
            await conn.close()

        return await _count_results(real_postgres, task_id)

    assert asyncio.run(_run()) == 2
