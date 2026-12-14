"""Glue script: find X(N) in a stepped-series CSV and pull the supporting
metrics (client p99, CPU%, CFS throttling fraction, server p99) for the
step it was reached on, from Prometheus, using the CSV's own file mtime to
approximate that step's wall-clock window (no --start was captured when
the run was launched)."""

from __future__ import annotations

import argparse
import csv
import os
import statistics
import sys
from collections import defaultdict

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis.quantile import estimate_quantile
from loadgen.stepped import TRANSIENT_S, WINDOW_S, SecondSummary, window_average_achieved


def find_x_n(csv_path: str) -> dict:
    with open(csv_path) as fh:
        rows = list(csv.DictReader(fh))

    groups: dict[float, list[dict]] = defaultdict(list)
    for r in rows:
        groups[float(r["target_rate"])].append(r)

    best = None
    for rate, rs in groups.items():
        summaries = [
            SecondSummary(
                second=i,
                target_rate=rate,
                actual_send_rate=int(r["actual_send_rate"]),
                achieved_rate=int(r["achieved_rate"]),
                count_2xx=int(r["count_2xx"]),
                count_non_2xx=int(r["count_non_2xx"]),
                count_conn_errors=int(r["count_conn_errors"]),
                p50_ms=float(r["p50_ms"]),
                p95_ms=float(r["p95_ms"]),
                p99_ms=float(r["p99_ms"]),
            )
            for i, r in enumerate(rs)
        ]
        mean, stddev = window_average_achieved(summaries, TRANSIENT_S, WINDOW_S)
        if best is None or mean > best["x_n"]:
            window_rows = rs[int(TRANSIENT_S) : int(TRANSIENT_S + WINDOW_S)]
            p99s = [float(r["p99_ms"]) for r in window_rows]
            non2xx = sum(int(r["count_non_2xx"]) for r in window_rows)
            twoxx = sum(int(r["count_2xx"]) for r in window_rows)
            best = {
                "target_rate": rate,
                "x_n": mean,
                "spread": stddev,
                "client_p99_ms": statistics.mean(p99s) if p99s else None,
                "non2xx_frac": non2xx / (non2xx + twoxx) if (non2xx + twoxx) else None,
                "window_global_seconds": [int(r["second"]) for r in window_rows],
            }

    # Per the assignment: point N is "not reached" (exclude from the USL fit)
    # if the run's own last (highest-target) step still achieved >= 0.9 of
    # its target -- i.e. the stepped run never actually found a collapse.
    last_rate = max(groups)
    last_summaries = [
        SecondSummary(
            second=i,
            target_rate=last_rate,
            actual_send_rate=int(r["actual_send_rate"]),
            achieved_rate=int(r["achieved_rate"]),
            count_2xx=int(r["count_2xx"]),
            count_non_2xx=int(r["count_non_2xx"]),
            count_conn_errors=int(r["count_conn_errors"]),
            p50_ms=float(r["p50_ms"]),
            p95_ms=float(r["p95_ms"]),
            p99_ms=float(r["p99_ms"]),
        )
        for i, r in enumerate(groups[last_rate])
    ]
    last_mean, _ = window_average_achieved(last_summaries, TRANSIENT_S, WINDOW_S)
    best["last_step_target_rate"] = last_rate
    best["last_step_ratio"] = last_mean / last_rate
    best["reached"] = (last_mean / last_rate) < 0.9

    max_global_second = int(rows[-1]["second"])
    mtime_epoch = int(os.path.getmtime(csv_path))
    start_time = mtime_epoch - max_global_second - 1
    best["window_start_ts"] = start_time + best["window_global_seconds"][0]
    best["window_end_ts"] = start_time + best["window_global_seconds"][-1] + 1
    return best


def query_prometheus(prometheus_url: str, pod_pattern: str, ts: int) -> dict:
    def q(query: str, at_ts: int) -> list:
        r = requests.get(f"{prometheus_url}/api/v1/query", params={"query": query, "time": at_ts}, timeout=10)
        r.raise_for_status()
        return r.json()["data"]["result"]

    # Instant queries this close to "now" occasionally land in a scrape gap
    # and come back empty even though the series exists seconds earlier;
    # step the timestamp back a few scrape intervals until data appears.
    #
    # container_cpu_usage_seconds_total's own rate() is the actual CPU-cores
    # used; a [20s] range frequently comes back empty for this series on this
    # cluster (likely a duplicate-series/staleness artifact), so it's queried
    # over [1m] instead -- container_cpu_cfs_periods_total's rate (an earlier
    # version of this script used periods*0.1 as a CPU-usage proxy) only
    # tells you whether the cgroup was ever runnable in a period, which reads
    # ~100% for any busy pod regardless of how much CPU it actually used; kept
    # here only for the throttled/total periods ratio, which is unaffected.
    cpu_query = f'rate(container_cpu_usage_seconds_total{{pod=~"{pod_pattern}",container="web"}}[1m])'
    periods_query = f'rate(container_cpu_cfs_periods_total{{pod=~"{pod_pattern}",container="web"}}[20s])'
    throttled_query = f'rate(container_cpu_cfs_throttled_periods_total{{pod=~"{pod_pattern}",container="web"}}[20s])'
    # Merge across a few scrape-interval offsets rather than stopping at the
    # first non-empty result -- different pods can land in different gaps.
    per_pod_cpu: dict[str, float] = {}
    periods_by_pod: dict[str, float] = {}
    throttled_by_pod: dict[str, float] = {}
    for offset in (0, 5, 10, 15, 20):
        for row in q(cpu_query, ts - offset):
            pod = row["metric"]["pod"]
            per_pod_cpu.setdefault(pod, float(row["value"][1]))
        for row in q(periods_query, ts - offset):
            pod = row["metric"]["pod"]
            periods_by_pod.setdefault(pod, float(row["value"][1]))
        for row in q(throttled_query, ts - offset):
            pod = row["metric"]["pod"]
            throttled_by_pod.setdefault(pod, float(row["value"][1]))
    buckets_raw = q("sum by (le) (increase(http_request_duration_seconds_bucket[20s]))", ts)

    per_pod_throttle = {}
    for pod, p in periods_by_pod.items():
        t = throttled_by_pod.get(pod, 0.0)
        per_pod_throttle[pod] = (t / p) if p > 0 else 0.0

    buckets = []
    for row in buckets_raw:
        le = row["metric"]["le"]
        le_val = float("inf") if le == "+Inf" else float(le)
        buckets.append((le_val, float(row["value"][1])))
    buckets.sort()
    server_p99, err, exceeds = estimate_quantile(buckets, 0.99)

    return {
        "per_pod_cpu_cores": per_pod_cpu,
        "per_pod_throttle_fraction": per_pod_throttle,
        "server_p99_s": server_p99,
        "server_p99_exceeds_last_finite_bucket": exceeds,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True)
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument("--pod-pattern", default="web-.*")
    args = parser.parse_args()

    x_n_info = find_x_n(args.csv)
    prom_info = query_prometheus(args.prometheus_url, args.pod_pattern, x_n_info["window_end_ts"])

    print("X(N) info:", x_n_info)
    print("Prometheus info:", prom_info)


if __name__ == "__main__":
    main()
