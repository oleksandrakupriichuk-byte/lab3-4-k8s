"""Glue script: build d(t)/s(t) for a spike-profile run and compute its
SPEC-RG elasticity metrics + threshold-violation count, reading the run's
wall-clock window from the CSV's own file mtime (no --start was captured
at launch) and s(t) from a live/historical Prometheus range query."""

from __future__ import annotations

import argparse
import csv
import os
import statistics

import requests

from scripts.elasticity import compute_elasticity, count_threshold_violations

# X(N) measured by the N=1..4 stepped series re-run (see results/k8s_stepped_*_v2.csv).
X_N = {1: 944.8, 2: 1016.35, 3: 1531.1, 4: 1939.35}
MAX_N = max(X_N)


def d_of(target_rate: float) -> int:
    for n in sorted(X_N):
        if X_N[n] >= target_rate:
            return n
    return MAX_N


def fetch_ready_series(prometheus_url: str, start: int, end: int) -> dict[int, int]:
    query = 'kube_deployment_status_replicas_ready{deployment="web"}'
    r = requests.get(
        f"{prometheus_url}/api/v1/query_range",
        params={"query": query, "start": start, "end": end, "step": "1s"},
        timeout=30,
    )
    r.raise_for_status()
    result = r.json()["data"]["result"]
    if not result:
        return {}
    return {int(float(ts)): int(v) for ts, v in result[0]["values"]}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True)
    parser.add_argument("--p99-0", type=float, required=True)
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument("--window-s", type=int, default=180)
    parser.add_argument("--fixed-replicas", type=int, default=None, help="Set for a no-HPA run (s(t) is constant)")
    args = parser.parse_args()

    with open(args.csv, newline="") as fh:
        rows = list(csv.DictReader(fh))

    max_second = int(rows[-1]["second"])
    mtime_epoch = int(os.path.getmtime(args.csv))
    start_time = mtime_epoch - max_second - 1

    window_rows = [r for r in rows if int(r["second"]) < args.window_s]

    d_series = [(start_time + int(r["second"]), d_of(float(r["target_rate"]))) for r in window_rows]
    p99_series = [(start_time + int(r["second"]), float(r["p99_ms"])) for r in window_rows]

    if args.fixed_replicas is not None:
        s_series = [(t, args.fixed_replicas) for t, _ in d_series]
    else:
        ready = fetch_ready_series(args.prometheus_url, start_time, start_time + args.window_s + 1)
        last = next(iter(sorted(ready.items())))[1] if ready else 1
        s_series = []
        for t, _ in d_series:
            if t in ready:
                last = ready[t]
            s_series.append((t, last))

    elasticity = compute_elasticity(d_series, s_series, duration_s=len(window_rows))
    violations = count_threshold_violations(p99_series, args.p99_0)

    non2xx = sum(int(r["count_non_2xx"]) for r in window_rows)
    twoxx = sum(int(r["count_2xx"]) for r in window_rows)

    print(f"window_seconds={len(window_rows)} start_time={start_time}")
    print(f"elasticity={elasticity}")
    print(f"threshold_violations={violations}/{len(window_rows)} (p99 > {2*args.p99_0:.1f}ms)")
    print(f"first_{args.window_s}s non2xx={non2xx} 2xx={twoxx}")
    print(f"d(t) distribution: {sorted({d for _, d in d_series})}")
    print(f"s(t) distribution sample: min={min(s for _, s in s_series)} max={max(s for _, s in s_series)}")
    print(f"client_p99 mean over window: {statistics.mean(p99 for _, p99 in p99_series):.1f}ms")


if __name__ == "__main__":
    main()
