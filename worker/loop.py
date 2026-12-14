import asyncio
import os
import random

import asyncpg
import requests

from worker.claim import claim_atomic
from worker.config import WorkerConfig
from worker.lease import heartbeat, release_task
from worker.results import store_result_and_complete
from worker.slice_processing import histogram_stretch, generate_slice


async def _heartbeat_loop(database_url: str, task_id, token: int, lease_seconds: float) -> None:
    conn = await asyncpg.connect(database_url)
    try:
        while True:
            await asyncio.sleep(lease_seconds / 3)
            if not await heartbeat(conn, task_id, token, lease_seconds):
                return
    finally:
        await conn.close()


async def _process_one_claimed_task(conn: asyncpg.Connection, cfg: WorkerConfig, row: dict) -> None:
    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(cfg.database_url, row["id"], row["token"], cfg.lease_seconds)
    )
    try:
        try:
            await asyncio.to_thread(
                requests.get, f"{cfg.web_base_url}/emergency-calls/{row['record_id']}", timeout=10
            )
            values = generate_slice(row["seed"], cfg.slice_size)
            stretch = histogram_stretch(values, cfg.q_lo, cfg.q_hi)
        except Exception:
            # A processing exception (including the Ф3 seed=0 poison hook) is
            # released immediately rather than left for the lease to expire:
            # the worker is still alive and can give the task back right away.
            await release_task(conn, row["id"], row["token"], row["attempts"], row["max_attempts"])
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
        await store_result_and_complete(conn, row["id"], row["token"], cfg.worker_id, result)
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass


async def run_worker(cfg: WorkerConfig, shutdown_event: asyncio.Event) -> None:
    conn = await asyncpg.connect(cfg.database_url)
    try:
        while not shutdown_event.is_set():
            row = await claim_atomic(conn, cfg.worker_id, cfg.lease_seconds)
            if row is None:
                await asyncio.sleep(cfg.poll_interval_ms / 1000)
                continue
            await _process_one_claimed_task(conn, cfg, row)
    finally:
        await conn.close()
