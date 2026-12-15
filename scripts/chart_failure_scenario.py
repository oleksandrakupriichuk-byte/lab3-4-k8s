"""Chart tasks_queued, tasks_running, and completions/s over the Ф3 run,
with the poison-injection moment marked."""

import argparse

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import requests

PROMETHEUS_URL = "http://localhost:9090"


def _range(query: str, start: float, end: float, step: float = 2.0) -> list[tuple[float, float]]:
    r = requests.get(
        f"{PROMETHEUS_URL}/api/v1/query_range",
        params={"query": query, "start": start, "end": end, "step": step},
        timeout=15,
    )
    r.raise_for_status()
    result = r.json()["data"]["result"]
    if not result:
        return []
    return [(float(ts), float(v)) for ts, v in result[0]["values"]]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=float, required=True)
    parser.add_argument("--end", type=float, required=True)
    parser.add_argument("--inject-at", type=float, required=True)
    parser.add_argument("--out", default="results/failure_scenario_f3_chart.png")
    args = parser.parse_args()

    queued = _range("tasks_queued", args.start, args.end)
    running = _range("tasks_running", args.start, args.end)
    completions = _range("rate(worker_tasks_total[10s])", args.start, args.end)

    fig, ax = plt.subplots(figsize=(10, 6))
    if queued:
        ax.plot([t - args.start for t, _ in queued], [v for _, v in queued], label="tasks_queued")
    if running:
        ax.plot([t - args.start for t, _ in running], [v for _, v in running], label="tasks_running")
    if completions:
        ax.plot(
            [t - args.start for t, _ in completions], [v for _, v in completions],
            label="completions/s (rate(worker_tasks_total))",
        )
    ax.axvline(args.inject_at - args.start, color="red", linestyle="--", label="Ф3 poison injection")
    ax.set_xlabel("seconds since run start")
    ax.set_ylabel("count / rate")
    ax.set_title("Failure scenario Ф3: queue depth and completions over time")
    ax.legend()
    fig.tight_layout()
    fig.savefig(args.out, dpi=120)
    print(f"saved {args.out}")


if __name__ == "__main__":
    main()
