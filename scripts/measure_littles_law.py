"""Little's Law verification (Lab 4 Step 7 of the spec): L_q = lambda * W_q.

Generator creates tasks at `intensity_factor * X(R)` (R=4, Task 11's measured
X(4)=50.00 tasks/s) for `duration_s`, with R workers running throughout. Over
the trailing `window_s` seconds: lambda = tasks created / window_s, L_q = mean
of the `tasks_queued` Prometheus gauge sampled over that window, W_q = mean
(started_at - created_at) over tasks created in that window.
"""

import argparse
import csv
import os
import subprocess
import statistics
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from loadgen.tasks import create_tasks  # noqa: E402
from scripts.measure_duplication import _db_env  # noqa: E402

X_R = 50.00  # Task 11, results/worker_throughput_4.csv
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


def _task_timing(start_dt: datetime, end_dt: datetime) -> list[tuple[datetime, datetime | None]]:
    out = _psql(
        "SELECT created_at, started_at FROM tasks WHERE created_at >= "
        f"'{start_dt.isoformat()}' AND created_at <= '{end_dt.isoformat()}' ORDER BY created_at;"
    )
    rows = []
    for line in out.splitlines():
        if not line.strip():
            continue
        created_s, _, started_s = line.partition("|")
        created = datetime.fromisoformat(created_s.strip())
        started = datetime.fromisoformat(started_s.strip()) if started_s.strip() else None
        rows.append((created, started))
    return rows


def _tasks_queued_series(start_ts: float, end_ts: float, step_s: float = 5.0) -> list[tuple[float, float]]:
    import requests

    r = requests.get(
        f"{PROMETHEUS_URL}/api/v1/query_range",
        params={"query": "tasks_queued", "start": start_ts, "end": end_ts, "step": step_s},
        timeout=15,
    )
    r.raise_for_status()
    result = r.json()["data"]["result"]
    if not result:
        return []
    return [(float(ts), float(v)) for ts, v in result[0]["values"]]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web-base-url", default="http://localhost:8080")
    parser.add_argument("--intensity-factor", type=float, required=True)
    parser.add_argument("--duration-s", type=float, required=True)
    parser.add_argument("--window-s", type=float, default=None)
    parser.add_argument("--ids-file", default="results/lab4_seed_ids_100.txt")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    with open(args.ids_file) as fh:
        record_ids = [line.strip() for line in fh if line.strip()]

    rate = args.intensity_factor * X_R
    window_s = args.window_s if args.window_s is not None else args.duration_s

    run_start = time.time()
    task_ids = create_tasks(args.web_base_url, record_ids, rate=rate, duration_s=args.duration_s, num_connections=16)
    run_end = time.time()

    timing = _task_timing(
        datetime.fromtimestamp(run_start, tz=timezone.utc),
        datetime.fromtimestamp(run_end, tz=timezone.utc),
    )
    window_start_dt = datetime.fromtimestamp(run_end - window_s, tz=timezone.utc)
    window_rows = [(c, s) for c, s in timing if c >= window_start_dt]

    lam = len(window_rows) / window_s
    w_q_values = [(s - c).total_seconds() for c, s in window_rows if s is not None]
    w_q = statistics.mean(w_q_values) if w_q_values else float("nan")

    series = _tasks_queued_series(run_end - window_s, run_end)
    l_q_measured = statistics.mean(v for _, v in series) if series else float("nan")

    l_q_predicted = lam * w_q
    discrepancy_pct = (
        100.0 * (l_q_predicted - l_q_measured) / l_q_measured if l_q_measured not in (0, float("nan")) else float("nan")
    )

    final_queue_len = int(_psql("SELECT count(*) FROM tasks WHERE status = 'queued';"))

    first_100 = timing[:100]
    last_100 = timing[-100:]
    w_q_first_100 = statistics.mean(
        (s - c).total_seconds() for c, s in first_100 if s is not None
    ) if any(s for _, s in first_100) else float("nan")
    w_q_last_100 = statistics.mean(
        (s - c).total_seconds() for c, s in last_100 if s is not None
    ) if any(s for _, s in last_100) else float("nan")

    with open(args.out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "intensity_factor", "rate", "n_created", "n_window", "lambda", "W_q",
            "L_q_measured", "L_q_predicted", "discrepancy_pct", "final_queue_len",
            "W_q_first_100", "W_q_last_100",
        ])
        writer.writerow([
            args.intensity_factor, rate, len(task_ids), len(window_rows), lam, w_q,
            l_q_measured, l_q_predicted, discrepancy_pct, final_queue_len,
            w_q_first_100, w_q_last_100,
        ])

    print(
        f"factor={args.intensity_factor} rate={rate:.1f} lambda={lam:.2f} W_q={w_q:.3f}s "
        f"L_q_measured={l_q_measured:.2f} L_q_predicted={l_q_predicted:.2f} "
        f"discrepancy={discrepancy_pct:.1f}% final_queue={final_queue_len} "
        f"W_q_first100={w_q_first_100:.3f}s W_q_last100={w_q_last_100:.3f}s"
    )


if __name__ == "__main__":
    main()
