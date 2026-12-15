"""Additional requirement Д2 live verification: 100 tasks with run_after
10-60s in the future (uniform), R workers running normally. Records
started_at - run_after p50/p99 to confirm claim_atomic's deferral clause."""

import csv
import os
import random
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.measure_duplication import _db_env  # noqa: E402

WEB_BASE_URL = "http://localhost:8080"


def _psql(sql: str) -> str:
    env = _db_env()
    result = subprocess.run(
        [
            "kubectl", "exec", "db-0", "--",
            "psql", "-U", env["POSTGRES_USER"], "-d", env["POSTGRES_DB"], "-t", "-A", "-c", sql,
        ],
        check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


def main() -> None:
    with open("results/lab4_seed_ids_100.txt") as fh:
        record_ids = [line.strip() for line in fh if line.strip()]

    now = datetime.now(timezone.utc)
    task_ids = []
    run_afters = []
    for _ in range(100):
        record_id = random.choice(record_ids)
        run_after = now + timedelta(seconds=random.uniform(10, 60))
        resp = requests.post(
            f"{WEB_BASE_URL}/emergency-calls/{record_id}/tasks",
            json={"run_after": run_after.isoformat()},
            timeout=5,
        )
        resp.raise_for_status()
        task_ids.append(resp.json()["id"])
        run_afters.append(run_after)

    print(f"created {len(task_ids)} tasks with run_after 10-60s in the future", flush=True)

    deadline = time.time() + 120
    while time.time() < deadline:
        id_list = ",".join(f"'{t}'" for t in task_ids)
        n_pending = int(_psql(
            f"SELECT count(*) FROM tasks WHERE id::text IN ({id_list}) AND started_at IS NULL;"
        ))
        if n_pending == 0:
            break
        time.sleep(2)

    id_list = ",".join(f"'{t}'" for t in task_ids)
    out = _psql(
        f"SELECT run_after, started_at FROM tasks WHERE id::text IN ({id_list}) ORDER BY run_after;"
    )
    deltas = []
    for line in out.splitlines():
        if not line.strip():
            continue
        ra_s, _, sa_s = line.partition("|")
        if not sa_s.strip():
            continue
        ra = datetime.fromisoformat(ra_s.strip())
        sa = datetime.fromisoformat(sa_s.strip())
        deltas.append((sa - ra).total_seconds())

    deltas.sort()
    p50 = deltas[int(len(deltas) * 0.50)]
    p99_idx = max(0, int(len(deltas) * 0.99) - 1)
    p99 = deltas[p99_idx]

    with open("results/run_after_d2.csv", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["n_tasks", "n_resolved", "p50_s", "p99_s"])
        writer.writerow([len(task_ids), len(deltas), p50, p99])

    print(f"n_resolved={len(deltas)}/100 p50={p50:.3f}s p99={p99:.3f}s", flush=True)


if __name__ == "__main__":
    main()
