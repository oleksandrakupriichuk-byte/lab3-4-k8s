"""Failure scenario Ф3 (variant 13): FAIL_RATE=0.15 on R workers, 0.7*X(R)
background load, with 10 seed=0 ("poisoned") tasks optionally injected partway
through. Run twice (--inject-poison off then on) for the spec's own
before/after p99-queue-wait comparison.
"""

import argparse
import csv
import math
import os
import subprocess
import statistics
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from loadgen.tasks import create_tasks  # noqa: E402
from scripts.measure_duplication import _db_env  # noqa: E402

X_R = 63.07  # Task 11, results/worker_throughput_4.csv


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


def _insert_poison_tasks(record_id: str, n: int = 10) -> list[str]:
    ids = [str(uuid.uuid4()) for _ in range(n)]
    values = ",".join(
        f"('{tid}', '{record_id}', 'queued', 0, now())" for tid in ids
    )
    _psql(f"INSERT INTO tasks (id, record_id, status, seed, created_at) VALUES {values};")
    return ids


def _restart_count() -> int:
    out = subprocess.run(
        ["kubectl", "get", "pods", "-l", "app=worker", "-o", "jsonpath={.items[*].status.containerStatuses[0].restartCount}"],
        capture_output=True, text=True, check=True,
    ).stdout
    return sum(int(x) for x in out.split()) if out.strip() else 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web-base-url", default="http://localhost:8080")
    parser.add_argument("--duration-s", type=float, default=300.0)
    parser.add_argument("--rate", type=float, default=None)
    parser.add_argument("--inject-at-s", type=float, default=150.0)
    parser.add_argument("--inject-poison", action="store_true")
    parser.add_argument("--ids-file", default="results/lab4_seed_ids_100.txt")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    with open(args.ids_file) as fh:
        record_ids = [line.strip() for line in fh if line.strip()]

    rate = args.rate if args.rate is not None else 0.7 * X_R
    restarts_before = _restart_count()

    poison_ids: list[str] = []
    run_start = time.time()
    result_holder: dict = {}

    def _create():
        result_holder["ids"] = create_tasks(args.web_base_url, record_ids, rate=rate, duration_s=args.duration_s, num_connections=16)

    t = threading.Thread(target=_create)
    t.start()
    if args.inject_poison:
        time.sleep(args.inject_at_s)
        poison_ids = _insert_poison_tasks(record_ids[0])
        print(f"injected {len(poison_ids)} poison (seed=0) tasks at t={args.inject_at_s}s", flush=True)
    t.join()
    run_end = time.time()

    # let the queue finish draining (poisoned tasks retry to max_attempts, background load keeps going);
    # FAIL_RATE's container-restart overhead can throttle throughput well below the creation rate, so a
    # full drain isn't guaranteed in any fixed wait -- cap it generously and report whatever's left.
    deadline = time.time() + 240
    remaining = None
    while time.time() < deadline:
        remaining = int(_psql("SELECT count(*) FROM tasks WHERE status IN ('queued','running');"))
        if remaining == 0:
            break
        time.sleep(5)
    drain_end = time.time()
    print(f"drain wait ended with {remaining} tasks still queued/running", flush=True)

    restarts_after = _restart_count()

    start_dt = datetime.fromtimestamp(run_start, tz=timezone.utc)
    end_dt = datetime.fromtimestamp(run_end, tz=timezone.utc)
    rows_raw = _psql(
        "SELECT id, seed, status, attempts, created_at, started_at, finished_at FROM tasks "
        f"WHERE created_at >= '{start_dt.isoformat()}' AND created_at <= '{end_dt.isoformat()}';"
    )
    rows = []
    for line in rows_raw.splitlines():
        if not line.strip():
            continue
        tid, seed, status, attempts, created_s, started_s, finished_s = line.split("|")
        rows.append({
            "id": tid, "seed": int(seed), "status": status, "attempts": int(attempts),
            "created_at": datetime.fromisoformat(created_s),
            "started_at": datetime.fromisoformat(started_s) if started_s else None,
            "finished_at": datetime.fromisoformat(finished_s) if finished_s else None,
        })

    poison_rows = [r for r in rows if r["seed"] == 0]
    other_rows = [r for r in rows if r["seed"] != 0]

    # Tasks never yet claimed (attempts == 0, still sitting in the backlog) would dilute the
    # attempts/failed shares meaninglessly -- restrict both to tasks that were actually attempted.
    # Poisoned (seed=0) tasks are excluded too: they always reach attempts=3/failed by design, which
    # is a separate, deliberate signal (see poison_detail) -- mixing them in would make this share
    # incomparable to f=0.15/f^3, which describe the FAIL_RATE crash path on ordinary tasks only.
    attempted_rows = [r for r in other_rows if r["attempts"] > 0]
    n_total = len(attempted_rows)
    n_attempts_gt1 = sum(1 for r in attempted_rows if r["attempts"] > 1)
    n_failed = sum(1 for r in attempted_rows if r["status"] == "failed")
    attempts_gt1_share = n_attempts_gt1 / n_total if n_total else float("nan")
    failed_share = n_failed / n_total if n_total else float("nan")
    n_backlog = len(other_rows) - n_total

    other_wq = sorted((r["started_at"] - r["created_at"]).total_seconds() for r in other_rows if r["started_at"])
    p99_idx = min(len(other_wq) - 1, max(0, math.ceil(len(other_wq) * 0.99) - 1))
    p99_wq = other_wq[p99_idx] if other_wq else float("nan")

    n_dup = int(_psql(
        "SELECT count(*) FROM (SELECT tr.task_id FROM task_results tr JOIN tasks t ON t.id = tr.task_id "
        f"WHERE t.created_at >= '{start_dt.isoformat()}' AND t.created_at <= '{end_dt.isoformat()}' "
        "GROUP BY tr.task_id HAVING count(*) > 1) sub;"
    )) if rows else 0

    n_done = sum(1 for r in rows if r["status"] == "done")
    x_run = n_done / (drain_end - run_start)

    with open(args.out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "inject_poison", "n_total", "n_attempts_gt1", "attempts_gt1_share", "n_failed", "failed_share",
            "n_dup_results", "x_run", "p99_wq_others_s", "restarts_delta", "n_poison", "n_backlog", "poison_detail",
        ])
        poison_detail = ";".join(
            f"{r['status']}/att={r['attempts']}/dur={(r['finished_at']-r['created_at']).total_seconds() if r['finished_at'] else None}"
            for r in poison_rows
        )
        writer.writerow([
            args.inject_poison, n_total, n_attempts_gt1, attempts_gt1_share, n_failed, failed_share,
            n_dup, x_run, p99_wq, restarts_after - restarts_before, len(poison_rows), n_backlog, poison_detail,
        ])

    print(
        f"inject_poison={args.inject_poison} n={n_total} attempts>1={attempts_gt1_share:.4f} "
        f"(vs f=0.15) failed={failed_share:.6f} (vs f^3={0.15**3:.6f}) n_dup={n_dup} "
        f"X={x_run:.2f} p99_wq_others={p99_wq:.3f}s restarts_delta={restarts_after-restarts_before} "
        f"n_poison={len(poison_rows)}",
        flush=True,
    )
    if poison_rows:
        print("poison detail:", poison_detail, flush=True)


if __name__ == "__main__":
    main()
