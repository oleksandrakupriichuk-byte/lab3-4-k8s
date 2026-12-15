import asyncio

from pg_fixtures import real_postgres, requires_docker  # noqa: F401

from _task_db_helpers import (
    bump_token_externally,
    get_lease_until,
    get_task_status,
    insert_and_claim_one_task,
)

from worker.lease import heartbeat, release_task


def _run_with_conn(dsn, fn):
    async def _run():
        import asyncpg

        conn = await asyncpg.connect(dsn)
        try:
            return await fn(conn)
        finally:
            await conn.close()

    return asyncio.run(_run())


@requires_docker
def test_heartbeat_extends_lease_until_when_token_matches(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    before = get_lease_until(real_postgres, task["id"])

    ok = _run_with_conn(
        real_postgres, lambda conn: heartbeat(conn, task["id"], token=1, lease_seconds=10)
    )
    assert ok is True
    assert get_lease_until(real_postgres, task["id"]) > before


@requires_docker
def test_heartbeat_is_a_no_op_once_the_token_is_stale(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    bump_token_externally(real_postgres, task["id"])

    ok = _run_with_conn(
        real_postgres, lambda conn: heartbeat(conn, task["id"], token=1, lease_seconds=10)
    )
    assert ok is False


@requires_docker
def test_release_task_requeues_below_max_attempts(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1, attempts=1)

    ok = _run_with_conn(
        real_postgres,
        lambda conn: release_task(conn, task["id"], token=1, attempts=1, max_attempts=3),
    )
    assert ok is True
    assert get_task_status(real_postgres, task["id"]) == "queued"


@requires_docker
def test_release_task_fails_at_max_attempts(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1, attempts=3)

    _run_with_conn(
        real_postgres,
        lambda conn: release_task(conn, task["id"], token=1, attempts=3, max_attempts=3),
    )
    assert get_task_status(real_postgres, task["id"]) == "failed"


@requires_docker
def test_release_task_sets_finished_at_when_it_fails(real_postgres):
    import asyncpg

    task = insert_and_claim_one_task(real_postgres, token=1, attempts=3)

    _run_with_conn(
        real_postgres,
        lambda conn: release_task(conn, task["id"], token=1, attempts=3, max_attempts=3),
    )

    async def _finished_at():
        conn = await asyncpg.connect(real_postgres)
        try:
            return await conn.fetchval("SELECT finished_at FROM tasks WHERE id = $1", task["id"])
        finally:
            await conn.close()

    assert asyncio.run(_finished_at()) is not None
