"""Task-creation mode: POSTs /{resource}/{id}/tasks at a fixed rate against
a pool of pre-seeded record ids, reusing loadgen.stepped's ConnectionPool
rather than a second connection model."""

import random
import time

from loadgen.stepped import ConnectionPool

DEFAULT_NUM_CONNECTIONS = 8
DEFAULT_TIMEOUT_S = 5.0


def create_tasks(
    web_base_url: str,
    record_ids: list[str],
    rate: float,
    duration_s: float,
    resource: str = "emergency-calls",
    num_connections: int = DEFAULT_NUM_CONNECTIONS,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> list[str]:
    pool = ConnectionPool(num_connections)
    count = max(1, int(rate * duration_s))
    start_time = time.time()
    created_ids: list[str] = []
    try:
        for seq in range(count):
            target_time = start_time + seq / rate
            sleep_for = target_time - time.time()
            if sleep_for > 0:
                time.sleep(sleep_for)
            record_id = random.choice(record_ids)
            session = pool.acquire()
            try:
                response = session.post(
                    f"{web_base_url}/{resource}/{record_id}/tasks", timeout=timeout_s
                )
                if response.status_code == 202:
                    created_ids.append(response.json()["id"])
            except Exception:
                continue
    finally:
        pool.close()
    return created_ids
