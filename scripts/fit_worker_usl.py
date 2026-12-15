"""Fit the USL to the measured X(W) series at W=1,2,R (results/worker_throughput_*.csv)
and plot it against the naive X(1) estimate 1/(t_io + t_cpu + T_poll/2)."""

from __future__ import annotations

import csv

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from analysis.scalability import fit_usl, optimal_n, usl_throughput

CSV_PATHS = {
    1: "results/worker_throughput_1.csv",
    2: "results/worker_throughput_2.csv",
    4: "results/worker_throughput_4.csv",
}

# Task 7 (results/worker_t_io_t_cpu.md), this variant's T_poll = 0.1s.
T_IO_S = 0.019427
T_CPU_S = 0.022135
T_POLL_S = 0.1


def _load() -> dict[int, tuple[float, float]]:
    out = {}
    for w, path in CSV_PATHS.items():
        with open(path) as fh:
            row = next(csv.DictReader(fh))
            out[w] = (float(row["X_W"]), float(row["X_W_stddev"]))
    return out


def main() -> None:
    x = _load()
    lam = x[1][0]
    points = [(w, xw) for w, (xw, _) in x.items() if w > 1]
    sigma, kappa = fit_usl(points, lam)
    w_star = optimal_n(sigma, kappa)

    naive_x1 = 1 / (T_IO_S + T_CPU_S + T_POLL_S / 2)

    print(f"X(1)={x[1][0]:.2f} X(2)={x[2][0]:.2f} X(4)={x[4][0]:.2f}")
    print(f"naive 1/(t_io+t_cpu+T_poll/2) = {naive_x1:.2f}")
    print(f"sigma={sigma:.4f} kappa={kappa:.4f} W*={w_star}")

    ws = sorted(x.keys())
    fine_ws = [1 + i * 0.1 for i in range(int((max(ws) - 1) / 0.1) + 1)]

    fig, ax = plt.subplots(figsize=(9, 6))
    ax.errorbar(
        ws, [x[w][0] for w in ws], yerr=[x[w][1] for w in ws],
        fmt="s", color="#C0504D", label="measured X(W)", capsize=4,
    )
    ax.plot(
        fine_ws, [usl_throughput(w, lam, sigma, kappa) for w in fine_ws],
        color="#C0504D", linestyle="--",
        label=f"USL fit (σ={sigma:.3f}, κ={kappa:.4f})",
    )
    ax.axhline(naive_x1, color="#4F81BD", linestyle=":", label=f"naive 1/(t_io+t_cpu+T_poll/2)={naive_x1:.1f}")
    ax.set_xlabel("W (workers)")
    ax.set_ylabel("X(W), tasks/s")
    ax.set_title("Worker pool throughput: Universal Scalability Law fit")
    ax.legend()
    fig.tight_layout()
    fig.savefig("results/worker_usl_fit.png", dpi=120)


if __name__ == "__main__":
    main()
