"""Throughput X(W) measurement (Lab 4 Step 6 of the spec).

Pre-loads 400 queued tasks (workers scaled to 0 first, so none of them
start draining the queue before the measurement begins), then scales
`deployment/worker` to W and lets it drain the backlog. X(W) is read from
task_results row timestamps (`created_at`), bucketed per second, rather
than from web's tasks_queued/tasks_running gauges: those gauges only
update every 5s (app/main.py's _update_task_gauges_loop), far coarser
than the per-second series the spec's averaging window needs.
"""

import argparse
import csv
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from loadgen.tasks import create_tasks  # noqa: E402
from scripts.measure_duplication import _db_env  # noqa: E402
from scripts.measure_lock_contention import (  # noqa: E402
    _fetch_worker_metrics,
    _p99_from_bucket_deltas,
    _parse_claim_histogram,
    _worker_pod_names,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMETHEUS_URL = "http://localhost:9090"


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


def _xact_commit() -> int:
    return int(_psql(
        "SELECT sum(xact_commit) FROM pg_stat_database WHERE datname = current_database();"
    ))


def _queue_state() -> tuple[int, int]:
    queued = int(_psql("SELECT count(*) FROM tasks WHERE status = 'queued';"))
    running = int(_psql("SELECT count(*) FROM tasks WHERE status = 'running';"))
    return queued, running


def _wait_for_queue_empty(timeout_s: float = 300.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        queued, running = _queue_state()
        if queued == 0 and running == 0:
            return
        time.sleep(1.0)
    raise TimeoutError("queue did not drain within timeout")


def _completion_seconds(task_ids: list[str]) -> list[datetime]:
    id_list = ",".join(f"'{tid}'" for tid in task_ids)
    out = _psql(
        f"SELECT created_at FROM task_results WHERE task_id::text IN ({id_list}) ORDER BY created_at;"
    )
    return [datetime.fromisoformat(line.strip()) for line in out.splitlines() if line.strip()]


def _per_second_counts(timestamps: list[datetime]) -> list[tuple[int, int]]:
    counts: Counter[int] = Counter()
    for ts in timestamps:
        counts[int(ts.timestamp())] += 1
    return sorted(counts.items())


def _snapshot_claim_histogram() -> dict:
    bucket_totals: dict[str, float] = {}
    count_total = 0.0
    for pod in _worker_pod_names():
        text = _fetch_worker_metrics(pod)
        buckets, count, _ = _parse_claim_histogram(text)
        for le, c in buckets.items():
            bucket_totals[le] = bucket_totals.get(le, 0.0) + c
        count_total += count
    return {"buckets": bucket_totals, "count": count_total}


def _db_cpu_rate() -> float | None:
    import requests

    query = 'rate(container_cpu_usage_seconds_total{pod="db-0",container="db"}[1m])'
    try:
        r = requests.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": query}, timeout=10)
        r.raise_for_status()
        result = r.json()["data"]["result"]
        return float(result[0]["value"][1]) if result else None
    except Exception:
        return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web-base-url", default="http://localhost:8080")
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--count", type=int, default=400)
    parser.add_argument("--ids-file", default="results/lab4_seed_ids_100.txt")
    parser.add_argument("--window-s", type=float, default=30.0)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    with open(args.ids_file) as fh:
        record_ids = [line.strip() for line in fh if line.strip()]

    subprocess.run(["kubectl", "scale", "deployment/worker", "--replicas=0"], check=True)
    subprocess.run(
        ["kubectl", "wait", "--for=delete", "pod", "-l", "app=worker", "--timeout=60s"],
        check=False, capture_output=True,
    )

    task_ids = create_tasks(
        args.web_base_url, record_ids, rate=400.0, duration_s=args.count / 400.0, num_connections=16
    )
    assert len(task_ids) == args.count, f"expected {args.count} tasks created, got {len(task_ids)}"

    subprocess.run(["kubectl", "scale", f"--replicas={args.workers}", "deployment/worker"], check=True)
    subprocess.run(
        ["kubectl", "wait", "--for=condition=ready", "pod", "-l", "app=worker", "--timeout=90s"],
        check=True,
    )
    time.sleep(2.0)  # let the metrics server finish binding inside each pod

    before_claim = _snapshot_claim_histogram()
    before_xact = _xact_commit()
    before_ts = time.time()

    _wait_for_queue_empty()

    after_xact = _xact_commit()
    after_ts = time.time()
    after_claim = _snapshot_claim_histogram()
    db_cpu = _db_cpu_rate()

    timestamps = _completion_seconds(task_ids)
    per_second = _per_second_counts(timestamps)

    last_second = per_second[-1][0]
    window_start = last_second - int(args.window_s) + 1
    window_counts = [c for sec, c in per_second if sec >= window_start]

    import statistics

    x_w = statistics.mean(window_counts) if window_counts else 0.0
    x_w_stddev = statistics.pstdev(window_counts) if len(window_counts) > 1 else 0.0
    p99_claim_s = _p99_from_bucket_deltas(before_claim, after_claim)
    elapsed_s = after_ts - before_ts
    xact_per_s = (after_xact - before_xact) / elapsed_s if elapsed_s > 0 else 0.0

    with open(args.out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "workers", "X_W", "X_W_stddev", "p99_claim_s", "xact_per_s", "db_cpu_cores",
            "window_seconds", "n_window_samples",
        ])
        writer.writerow([
            args.workers, x_w, x_w_stddev, p99_claim_s, xact_per_s, db_cpu,
            args.window_s, len(window_counts),
        ])

    print(
        f"W={args.workers} X(W)={x_w:.2f} stddev={x_w_stddev:.2f} "
        f"p99_claim={p99_claim_s*1000:.1f}ms xact/s={xact_per_s:.1f} db_cpu={db_cpu}"
    )


if __name__ == "__main__":
    main()
