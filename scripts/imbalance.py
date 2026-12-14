"""Per-pod load-imbalance coefficient: I = X_max / X_avg."""

from __future__ import annotations

import argparse

import requests


def compute_imbalance(per_pod_rates: dict[str, float]) -> tuple[float, float, float]:
    rates = list(per_pod_rates.values())
    x_max = max(rates)
    x_avg = sum(rates) / len(rates)
    i = x_max / x_avg
    return i, x_max, x_avg


def fetch_per_pod_rate(prometheus_url: str, window: str = "20s", at_ts: int | None = None) -> dict[str, float]:
    """Query Prometheus for per-pod request rate of the web Deployment.

    `at_ts` (epoch seconds) makes this an instant query at a past moment --
    for re-deriving a run's imbalance coefficient after the fact from its
    already-recorded window, instead of only while the run is live."""
    query = f'sum by (pod) (rate(http_requests_total{{pod=~"web-.*"}}[{window}]))'
    params = {"query": query}
    if at_ts is not None:
        params["time"] = at_ts
    response = requests.get(f"{prometheus_url}/api/v1/query", params=params, timeout=10)
    response.raise_for_status()
    result = response.json()["data"]["result"]
    return {row["metric"]["pod"]: float(row["value"][1]) for row in result}


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute the per-pod load-imbalance coefficient")
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument("--window", default="20s")
    parser.add_argument("--at-ts", type=int, default=None, help="Epoch seconds for a historical instant query")
    args = parser.parse_args()

    per_pod_rates = fetch_per_pod_rate(args.prometheus_url, args.window, args.at_ts)
    i, x_max, x_avg = compute_imbalance(per_pod_rates)
    print(f"per-pod rates: {per_pod_rates}")
    print(f"I={i:.3f} X_max={x_max:.2f} X_avg={x_avg:.2f}")


if __name__ == "__main__":
    main()
