"""Plain FOR UPDATE lock-contention measurement (Lab 4 Step 4 of the spec).

Same 300-task/100-per-second series as measure_duplication.py, but also:
- polls pg_locks once/second for the run's duration, recording the max
  number of rows with granted = false (workers waiting on the row lock);
- reads worker_task_duration_seconds{step="claim"} and
  worker_claims_total{result="empty"} from every worker pod's /metrics
  before and after, to get this run's p99 claim latency and empty-claim
  count (worker_claims_total deltas, not a Prometheus rate() query, since
  this is a one-off bounded run, not a continuous rate).
"""

import argparse
import csv
import os
import re
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.measure_duplication import _db_env, measure  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _worker_pod_names() -> list[str]:
    result = subprocess.run(
        ["kubectl", "get", "pods", "-l", "app=worker", "-o", "jsonpath={.items[*].metadata.name}"],
        check=True, capture_output=True, text=True,
    )
    return result.stdout.split()


def _fetch_worker_metrics(pod: str) -> str:
    result = subprocess.run(
        ["kubectl", "exec", pod, "--", "wget", "-qO-", "http://127.0.0.1:9100/metrics"],
        check=True, capture_output=True, text=True,
    )
    return result.stdout


def _parse_claim_histogram(text: str) -> tuple[dict[str, float], float, float]:
    """Returns (bucket_le -> count, total count, total sum) for step="claim"."""
    buckets = {}
    count = 0.0
    total_sum = 0.0
    for line in text.splitlines():
        m = re.match(r'worker_task_duration_seconds_bucket\{le="([^"]+)",step="claim"\} ([\d.e+-]+)', line)
        if m:
            buckets[m.group(1)] = float(m.group(2))
            continue
        m = re.match(r'worker_task_duration_seconds_count\{step="claim"\} ([\d.e+-]+)', line)
        if m:
            count = float(m.group(1))
            continue
        m = re.match(r'worker_task_duration_seconds_sum\{step="claim"\} ([\d.e+-]+)', line)
        if m:
            total_sum = float(m.group(1))
    return buckets, count, total_sum


def _parse_empty_claims(text: str) -> float:
    for line in text.splitlines():
        m = re.match(r'worker_claims_total\{result="empty"\} ([\d.e+-]+)', line)
        if m:
            return float(m.group(1))
    return 0.0


def _snapshot_all_pods() -> dict:
    pods = _worker_pod_names()
    bucket_totals: dict[str, float] = {}
    count_total = 0.0
    empty_total = 0.0
    for pod in pods:
        text = _fetch_worker_metrics(pod)
        buckets, count, _ = _parse_claim_histogram(text)
        for le, c in buckets.items():
            bucket_totals[le] = bucket_totals.get(le, 0.0) + c
        count_total += count
        empty_total += _parse_empty_claims(text)
    return {"buckets": bucket_totals, "count": count_total, "empty": empty_total}


def _p99_from_bucket_deltas(before: dict, after: dict) -> float:
    delta_count = after["count"] - before["count"]
    if delta_count <= 0:
        return 0.0
    delta_buckets = {
        le: after["buckets"].get(le, 0.0) - before["buckets"].get(le, 0.0)
        for le in after["buckets"]
    }
    target = 0.99 * delta_count
    for le in sorted(delta_buckets, key=lambda x: float("inf") if x == "+Inf" else float(x)):
        if delta_buckets[le] >= target:
            return float("inf") if le == "+Inf" else float(le)
    return float("inf")


def _psql_count_waiting_locks() -> int:
    env = _db_env()
    result = subprocess.run(
        [
            "kubectl", "exec", "db-0", "--",
            "psql", "-U", env["POSTGRES_USER"], "-d", env["POSTGRES_DB"], "-t", "-A",
            "-c", "SELECT count(*) FROM pg_locks WHERE granted = false;",
        ],
        check=True, capture_output=True, text=True,
    )
    return int(result.stdout.strip() or 0)


def _poll_lock_waits(stop_event: threading.Event, samples: list[int]) -> None:
    while not stop_event.is_set():
        try:
            samples.append(_psql_count_waiting_locks())
        except Exception:
            pass
        time.sleep(0.2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web-base-url", default="http://localhost:8080")
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--rate", type=float, default=100.0)
    parser.add_argument("--ids-file", default="results/lab4_seed_ids_100.txt")
    parser.add_argument("--out-csv", required=True)
    parser.add_argument("--out-lockstats", required=True)
    args = parser.parse_args()

    with open(args.ids_file) as fh:
        record_ids = [line.strip() for line in fh if line.strip()]

    before = _snapshot_all_pods()
    lock_samples: list[int] = []
    stop_event = threading.Event()
    poll_thread = threading.Thread(target=_poll_lock_waits, args=(stop_event, lock_samples))
    poll_thread.start()
    try:
        result = measure(args.web_base_url, record_ids, args.count, args.rate, "atomic_forupdate", 1.0)
    finally:
        stop_event.set()
        poll_thread.join()
    after = _snapshot_all_pods()

    p99_claim_s = _p99_from_bucket_deltas(before, after)
    empty_claims = after["empty"] - before["empty"]
    max_lock_waits = max(lock_samples) if lock_samples else 0

    with open(args.out_csv, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["claim_mode", "poll_ms", "n", "n_dup", "D"])
        writer.writerow(["atomic_forupdate", 1.0, result["n"], result["n_dup"], result["D"]])

    with open(args.out_lockstats, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["p99_claim_s", "empty_claims", "max_lock_waits", "lock_samples"])
        writer.writerow([p99_claim_s, empty_claims, max_lock_waits, len(lock_samples)])

    print(f"D={result['D']:.4f} p99_claim={p99_claim_s*1000:.1f}ms "
          f"empty_claims={empty_claims:.0f} max_lock_waits={max_lock_waits}")


if __name__ == "__main__":
    main()
