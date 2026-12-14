import asyncio

from pg_fixtures import real_postgres, requires_docker  # noqa: F401

from _task_db_helpers import (
    bump_token_externally,
    count_task_results,
    get_task_status,
    insert_and_claim_one_task,
    kill_connection_mid_transaction,
)

from worker.results import store_result_and_complete


@requires_docker
def test_store_result_and_complete_is_a_no_op_on_stale_token(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    bump_token_externally(real_postgres, task["id"])

    async def _run():
        import asyncpg

        conn = await asyncpg.connect(real_postgres)
        try:
            return await store_result_and_complete(
                conn, task["id"], token=1, worker_id="w1", result={"p_lo": 1}
            )
        finally:
            await conn.close()

    ok = asyncio.run(_run())
    assert ok is False
    assert count_task_results(real_postgres, task["id"]) == 0


@requires_docker
def test_store_result_and_complete_is_idempotent_under_on_conflict(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)

    async def _run():
        import asyncpg

        conn = await asyncpg.connect(real_postgres)
        try:
            await store_result_and_complete(conn, task["id"], token=1, worker_id="w1", result={"p_lo": 1})
            # A second call with the same token must not add a second result
            # row, simulating a retried write after an ambiguous network error.
            await store_result_and_complete(conn, task["id"], token=1, worker_id="w1", result={"p_lo": 1})
        finally:
            await conn.close()

    asyncio.run(_run())
    assert count_task_results(real_postgres, task["id"]) == 1


@requires_docker
def test_a_transaction_killed_between_insert_and_update_leaves_neither_applied(real_postgres):
    task = insert_and_claim_one_task(real_postgres, token=1)
    kill_connection_mid_transaction(real_postgres, task["id"], token=1)
    assert get_task_status(real_postgres, task["id"]) == "running"
    assert count_task_results(real_postgres, task["id"]) == 0
