import asyncio
from datetime import datetime, timedelta, timezone

from conftest import db_session, make_emergency_call

from app import task_crud


def test_reap_expired_leases_requeues_a_running_task_past_its_lease():
    async def _run():
        async with db_session() as db:
            call = await make_emergency_call(db)
            task = await task_crud.create_task(db, record_id=call.id, seed=1)
            task.status = "running"
            task.worker_id = "w1"
            task.token = 1
            task.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
            await db.commit()

            reaped = await task_crud.reap_expired_leases(db)

            refreshed = await task_crud.get_task(db, task.id)
            assert reaped == 1
            assert refreshed.status == "queued"
            assert refreshed.worker_id is None

    asyncio.run(_run())


def test_reap_expired_leases_leaves_a_task_still_within_its_lease():
    async def _run():
        async with db_session() as db:
            call = await make_emergency_call(db)
            task = await task_crud.create_task(db, record_id=call.id, seed=1)
            task.status = "running"
            task.worker_id = "w1"
            task.token = 1
            task.lease_until = datetime.now(timezone.utc) + timedelta(seconds=30)
            await db.commit()

            reaped = await task_crud.reap_expired_leases(db)

            refreshed = await task_crud.get_task(db, task.id)
            assert reaped == 0
            assert refreshed.status == "running"

    asyncio.run(_run())


def test_reap_expired_leases_fails_a_task_that_already_hit_max_attempts():
    async def _run():
        async with db_session() as db:
            call = await make_emergency_call(db)
            task = await task_crud.create_task(db, record_id=call.id, seed=1)
            task.status = "running"
            task.worker_id = "w1"
            task.token = 1
            task.attempts = task.max_attempts
            task.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
            await db.commit()

            reaped = await task_crud.reap_expired_leases(db)

            refreshed = await task_crud.get_task(db, task.id)
            assert reaped == 1
            assert refreshed.status == "failed"
            assert refreshed.worker_id is None
            assert refreshed.finished_at is not None

    asyncio.run(_run())


def test_reap_expired_leases_bumps_the_token_when_requeuing():
    async def _run():
        async with db_session() as db:
            call = await make_emergency_call(db)
            task = await task_crud.create_task(db, record_id=call.id, seed=1)
            task.status = "running"
            task.worker_id = "w1"
            task.token = 1
            task.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
            await db.commit()

            await task_crud.reap_expired_leases(db)

            refreshed = await task_crud.get_task(db, task.id)
            assert refreshed.token == 2

    asyncio.run(_run())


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
