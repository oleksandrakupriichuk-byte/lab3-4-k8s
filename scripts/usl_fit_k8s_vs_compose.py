"""Fit the USL for the K8s series and plot it alongside the Lab 2 Compose
series (both C(N) and their fitted curves) for comparison."""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from analysis.scalability import fit_usl, optimal_n, usl_throughput

# Lab 2 (Docker Compose), variant 13 -- finalized after the final-review fix.
COMPOSE_X = {1: 608.4, 2: 1016.8, 3: 1399.3, 4: 1599.7}
COMPOSE_SPREAD = {1: 80.2, 2: 117.3, 3: 42.0, 4: 22.9}

# Lab 3 (kind), this run (results/k8s_series_notes.md).
K8S_X = {1: 944.8, 2: 1016.35, 3: 1531.1, 4: 1939.35}
K8S_SPREAD = {1: 156.45, 2: 151.07, 3: 414.94, 4: 404.74}


def main() -> None:
    compose_lam = COMPOSE_X[1]
    compose_points = [(n, x) for n, x in COMPOSE_X.items() if n > 1]
    compose_sigma, compose_kappa = fit_usl(compose_points, compose_lam)
    compose_n_star = optimal_n(compose_sigma, compose_kappa)

    k8s_lam = K8S_X[1]
    k8s_points = [(n, x) for n, x in K8S_X.items() if n > 1]
    k8s_sigma, k8s_kappa = fit_usl(k8s_points, k8s_lam)
    k8s_n_star = optimal_n(k8s_sigma, k8s_kappa)

    print(f"Compose: sigma={compose_sigma:.4f} kappa={compose_kappa:.4f} N*={compose_n_star}")
    print(f"K8s:     sigma={k8s_sigma:.4f} kappa={k8s_kappa:.4f} N*={k8s_n_star}")

    ns = sorted(COMPOSE_X.keys())
    fine_ns = [1 + i * 0.1 for i in range(int((max(ns) - 1) / 0.1) + 1)]

    fig, ax = plt.subplots(figsize=(9, 6))

    ax.errorbar(
        ns,
        [COMPOSE_X[n] for n in ns],
        yerr=[COMPOSE_SPREAD[n] for n in ns],
        fmt="o",
        color="#4F81BD",
        label="Compose: measured X(N)",
        capsize=4,
    )
    ax.plot(
        fine_ns,
        [usl_throughput(n, compose_lam, compose_sigma, compose_kappa) for n in fine_ns],
        color="#4F81BD",
        linestyle="--",
        label=f"Compose: USL fit (σ={compose_sigma:.3f}, κ={compose_kappa:.4f})",
    )

    ax.errorbar(
        ns,
        [K8S_X[n] for n in ns],
        yerr=[K8S_SPREAD[n] for n in ns],
        fmt="s",
        color="#C0504D",
        label="K8s: measured X(N)",
        capsize=4,
    )
    ax.plot(
        fine_ns,
        [usl_throughput(n, k8s_lam, k8s_sigma, k8s_kappa) for n in fine_ns],
        color="#C0504D",
        linestyle="--",
        label=f"K8s: USL fit (σ={k8s_sigma:.3f}, κ={k8s_kappa:.4f})",
    )

    ax.set_xlabel("N (instances / replicas)")
    ax.set_ylabel("X(N), req/s")
    ax.set_title("Universal Scalability Law: Compose vs. Kubernetes (kind)")
    ax.legend()
    fig.tight_layout()
    fig.savefig("results/usl_fit_k8s_vs_compose.png", dpi=120)


if __name__ == "__main__":
    main()
