import asyncio
import logging
import os
import random
import time

import asyncpg
import requests

from worker.claim import claim_atomic, claim_naive
from worker.config import WorkerConfig
from worker.lease import heartbeat, release_task
from worker.metrics import (
    worker_claims_total,
    worker_task_duration_seconds,
    worker_tasks_in_flight,
    worker_tasks_total,
)
from worker.results import store_result_and_complete, store_result_naive
from worker.slice_processing import histogram_stretch, generate_slice

logger = logging.getLogger(__name__)


async def _heartbeat_loop(database_url: str, task_id, token: int, lease_seconds: float) -> None:
    conn = await asyncpg.connect(database_url)
    try:
        while True:
            await asyncio.sleep(lease_seconds / 3)
            if not await heartbeat(conn, task_id, token, lease_seconds):
                logger.warning(
                    "heartbeat for task %s updated 0 rows (stale token %s), stopping heartbeat",
                    task_id, token,
                )
                return
    finally:
        await conn.close()


async def _claim_and_record(conn: asyncpg.Connection, cfg: WorkerConfig) -> dict | None:
    start = time.perf_counter()
    if cfg.claim_mode == "naive":
        row = await claim_naive(conn)
    else:
        row = await claim_atomic(conn, cfg.worker_id, cfg.lease_seconds, skip_locked=cfg.skip_locked)
    worker_task_duration_seconds.labels(step="claim").observe(time.perf_counter() - start)
    worker_claims_total.labels(result="task" if row is not None else "empty").inc()
    return row


async def _process_one_claimed_task(conn: asyncpg.Connection, cfg: WorkerConfig, row: dict) -> None:
    worker_tasks_in_flight.inc()
    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(cfg.database_url, row["id"], row["token"], cfg.lease_seconds)
    )
    try:
        try:
            fetch_start = time.perf_counter()
            await asyncio.to_thread(
                requests.get, f"{cfg.web_base_url}/emergency-calls/{row['record_id']}", timeout=10
            )
            worker_task_duration_seconds.labels(step="fetch").observe(
                time.perf_counter() - fetch_start
            )

            process_start = time.perf_counter()
            values = generate_slice(row["seed"], cfg.slice_size)
            stretch = histogram_stretch(values, cfg.q_lo, cfg.q_hi)
            worker_task_duration_seconds.labels(step="process").observe(
                time.perf_counter() - process_start
            )
        except Exception:
            # A processing exception (including the Ф3 seed=0 poison hook) is
            # released immediately rather than left for the lease to expire:
            # the worker is still alive and can give the task back right away.
            released_to_failed = row["attempts"] >= row["max_attempts"]
            await release_task(conn, row["id"], row["token"], row["attempts"], row["max_attempts"])
            if released_to_failed:
                worker_tasks_total.labels(result="failed").inc()
            return

        if random.random() < cfg.fail_rate:
            os._exit(1)

        result = {
            "p_lo": stretch.p_lo,
            "p_hi": stretch.p_hi,
            "clipped_count": stretch.clipped_count,
            "mean": stretch.mean,
            "stddev": stretch.stddev,
        }
        store_start = time.perf_counter()
        if cfg.claim_mode == "naive":
            # claim_naive's separate SELECT+UPDATE gap can let two workers
            # both claim the same row before either finishes it; this check
            # is a second, independent signal of that race (alongside the
            # task_results row count) for Task 8's live measurement.
            current_status = await conn.fetchval(
                "SELECT status FROM tasks WHERE id = $1", row["id"]
            )
            if current_status == "done":
                logger.warning("task %s already completed, skipping", row["id"])
            await store_result_naive(conn, row["id"], cfg.worker_id, result)
            worker_task_duration_seconds.labels(step="store").observe(time.perf_counter() - store_start)
            worker_tasks_total.labels(result="done").inc()
        else:
            completed = await store_result_and_complete(
                conn, row["id"], row["token"], cfg.worker_id, result
            )
            worker_task_duration_seconds.labels(step="store").observe(time.perf_counter() - store_start)
            if not completed:
                logger.warning(
                    "store for task %s updated 0 rows (stale token %s), result discarded",
                    row["id"], row["token"],
                )
            worker_tasks_total.labels(result="done" if completed else "lost").inc()
    finally:
        worker_tasks_in_flight.dec()
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass


async def _requeue_for_shutdown(database_url: str, task_id, token: int) -> None:
    conn = await asyncpg.connect(database_url)
    try:
        await conn.execute(
            "UPDATE tasks SET status = 'queued' WHERE id = $1 AND token = $2", task_id, token
        )
    finally:
        await conn.close()


async def _process_with_grace_timeout(
    conn: asyncpg.Connection, cfg: WorkerConfig, row: dict, shutdown_event: asyncio.Event
) -> None:
    process_task = asyncio.create_task(_process_one_claimed_task(conn, cfg, row))
    if shutdown_event.is_set():
        await process_task
        return

    shutdown_waiter = asyncio.create_task(shutdown_event.wait())
    try:
        done, _ = await asyncio.wait(
            {process_task, shutdown_waiter}, return_when=asyncio.FIRST_COMPLETED
        )
        if process_task in done:
            await process_task
            return
    finally:
        if not shutdown_waiter.done():
            shutdown_waiter.cancel()

    # Shutdown fired while this task was still in flight: give it up to
    # termination_grace_period_s more (matching the pod's own grace period)
    # before giving the task back to the queue and letting the caller exit,
    # rather than risk the process being SIGKILLed mid-task.
    try:
        await asyncio.wait_for(asyncio.shield(process_task), timeout=cfg.termination_grace_period_s)
    except asyncio.TimeoutError:
        logger.warning(
            "task %s did not finish within the %.1fs termination grace period, requeuing",
            row["id"], cfg.termination_grace_period_s,
        )
        await _requeue_for_shutdown(cfg.database_url, row["id"], row["token"])
        raise


async def run_worker(cfg: WorkerConfig, shutdown_event: asyncio.Event) -> None:
    conn = await asyncpg.connect(cfg.database_url)
    try:
        while not shutdown_event.is_set():
            row = await _claim_and_record(conn, cfg)
            if row is None:
                await asyncio.sleep(cfg.poll_interval_ms / 1000)
                continue
            try:
                await _process_with_grace_timeout(conn, cfg, row, shutdown_event)
            except asyncio.TimeoutError:
                return
    finally:
        await conn.close()
