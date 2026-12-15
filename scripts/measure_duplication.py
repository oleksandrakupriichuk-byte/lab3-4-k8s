"""Live duplication-rate measurement (Lab 4, Step 3/4 of the spec).

Creates `--count` tasks against pre-seeded records at `--rate` tasks/s,
waits for the queue to drain, then computes D = n_dup / n from the live
cluster's task_results row counts (queried over `kubectl exec db-0 --
psql`, since this script runs on the host, outside the cluster network).
`--claim-mode`/`--poll-ms` are recorded in the output for the report; the
caller is responsible for actually configuring the worker Deployment to
match (`kubectl set env deployment/worker CLAIM_MODE=... POLL_INTERVAL_MS=...`)
before running this script.
"""

import argparse
import csv
import os
import subprocess
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from loadgen.tasks import create_tasks  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_env() -> dict:
    env = {}
    with open(os.path.join(ROOT, ".env")) as fh:
        for line in fh:
            line = line.strip()
            if line and "=" in line:
                key, _, value = line.partition("=")
                env[key] = value
    return env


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


def _wait_for_queue_empty(web_base_url: str, timeout_s: float = 120.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        queued = requests.get(f"{web_base_url}/tasks", params={"status": "queued", "limit": 1}, timeout=10).json()
        running = requests.get(f"{web_base_url}/tasks", params={"status": "running", "limit": 1}, timeout=10).json()
        if queued["total"] == 0 and running["total"] == 0:
            return
        time.sleep(1.0)
    raise TimeoutError("queue did not drain within timeout")


def measure(
    web_base_url: str, record_ids: list[str], count: int, rate: float, claim_mode: str, poll_ms: float
) -> dict:
    duration_s = count / rate
    task_ids = create_tasks(web_base_url, record_ids, rate=rate, duration_s=duration_s)
    _wait_for_queue_empty(web_base_url)

    task_id_list = ",".join(f"'{tid}'" for tid in task_ids)
    dup_count = int(_psql(
        f"SELECT count(*) FROM (SELECT task_id FROM task_results "
        f"WHERE task_id::text IN ({task_id_list}) GROUP BY task_id HAVING count(*) > 1) t;"
    ))
    n = len(task_ids)
    d = dup_count / n if n else 0.0

    return {
        "claim_mode": claim_mode,
        "poll_ms": poll_ms,
        "n": n,
        "n_dup": dup_count,
        "D": d,
        "task_ids": task_ids,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web-base-url", default="http://localhost:8080")
    parser.add_argument("--claim-mode", required=True)
    parser.add_argument("--poll-ms", type=float, required=True)
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--rate", type=float, default=100.0)
    parser.add_argument("--ids-file", default="results/lab4_seed_ids.txt")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    with open(args.ids_file) as fh:
        record_ids = [line.strip() for line in fh if line.strip()]

    result = measure(
        args.web_base_url, record_ids, args.count, args.rate, args.claim_mode, args.poll_ms
    )

    with open(args.out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["claim_mode", "poll_ms", "n", "n_dup", "D"])
        writer.writerow([result["claim_mode"], result["poll_ms"], result["n"], result["n_dup"], result["D"]])

    print(f"claim_mode={result['claim_mode']} poll_ms={result['poll_ms']} "
          f"n={result['n']} n_dup={result['n_dup']} D={result['D']:.4f}")


if __name__ == "__main__":
    main()
