import asyncio

from conftest import db_session, make_emergency_call

from app import task_crud


def test_create_task_defaults_status_queued_and_seed_from_arg():
    async def _run():
        async with db_session() as db:
            call = await make_emergency_call(db)
            task = await task_crud.create_task(db, record_id=call.id, seed=42)
            assert task.status == "queued"
            assert task.seed == 42
            assert task.attempts == 0
            assert task.max_attempts == 3
            assert task.token == 0
            assert task.run_after is None

    asyncio.run(_run())
