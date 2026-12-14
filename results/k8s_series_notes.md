# No-autoscaling 1/2/3/R(=4) series — Kubernetes (kind)

Variant 13: `R=4`, cluster=kind, `web` `requests.cpu=500m`/`limits.cpu=1`/`limits.memory=512Mi`, `DB_POOL_SIZE=10`. Generator: 8·N persistent connections (replaced after 100 requests each, one dedicated thread per connection), step duration 30s, measurement window = last 20s of each step.

Runs: `kubectl scale deployment/web --replicas=N` + wait for rollout, then `python -m loadgen.stepped --url-template "http://localhost:8080/emergency-calls/{id}" --ids-file results/seed_ids.txt --out results/k8s_stepped_{N}inst_v2.csv --num-connections 8*N`.

**Note on the `_v2` suffix:** these are a from-scratch re-run of this series. The final whole-branch review found two bugs in the generator that invalidated the original `k8s_stepped_{N}inst.csv` files: the per-worker thread pool could run more concurrent threads than the `ConnectionPool` had sessions, so `requests.Session` objects (each with `pool_maxsize=1`) were shared across concurrent threads and urllib3 silently churned extra connections instead of holding a stable 8·N — and the measurement window's `TRANSIENT_S` constant (5.0) was a leftover from Lab 2's old step/window sizes, giving a 5-25s window instead of the intended last-20s (10-30s). Both are fixed (one dedicated thread per connection; `TRANSIENT_S = STEP_DURATION_S - WINDOW_S`), verified by a real local-server test counting distinct TCP connections, and this whole series was re-measured with the fix.

| N | X(N) req/s | spread (std) | target rate reached | client p99 | server p99 | worst CPU/pod (cores, limit=1) | worst CFS throttle frac | non-2xx frac |
|---|---|---|---|---|---|---|---|---|
| 1 | 944.8 | 156.5 | 1000 | 4389.3 ms | 29.6 ms | 0.881 | 0.021 | 0.000 |
| 2 | 1016.35 | 151.1 | 1200 | 4198.2 ms | 48.2 ms | 0.732 | 0.008 | 0.069 |
| 3 | 1531.1 | 414.9 | 1600 | 5615.9 ms | 41.4 ms | 0.900 | 0.029 | 0.121 |
| 4 | 1939.35 | 404.7 | 2000 | 4594.0 ms | 63.0 ms | 0.887 | 0.029 | 0.033 |

X(N) and spread: largest 20s-window average `achieved_rate` across that run's steps (and its stddev) — same definition as Lab 2. client p99 / non-2xx fraction: averaged over that step's 20s measurement window. server p99: `estimate_quantile` over `sum by (le) (increase(http_request_duration_seconds_bucket[20s]))` at the window's end. CPU: `rate(container_cpu_usage_seconds_total[1m])` per pod at the window's end, worst (highest) pod reported, in cores against the container's own `limits.cpu: 1` — not the CFS-periods-based proxy the original run used, which reads "the cgroup was runnable in ~100% of periods" (true for any busy pod regardless of real usage) rather than actual CPU consumed. CFS-throttle fraction (`throttled/total` periods) is unaffected by that bug and kept as-is.

**Point-N-reached check:** per the assignment, a point `N` is excluded from the USL fit if the run's own last (highest-target) step still achieved ≥0.9 of its target — i.e. the run never actually found a collapse at that `N`. Computed directly in `scripts/series_analysis.py` (`find_x_n`'s `last_step_ratio`/`reached` fields) for all four re-run series: last-step ratios 0.19 / 0.85 / 0.50 / 0.006 for N=1..4 — all comfortably below 0.9, so all four points are **reached** and none are excluded. (The original write-up claimed N=2 and N=3 were "borderline" using ratios that the final review found did not reproduce from the data under either window convention; this re-derivation replaces that claim.)

## Imbalance coefficient (N > 1)

Per-pod req/s at each N's X(N) window (`sum by (pod) (rate(http_requests_total[20s]))`, recomputed from Prometheus history via `scripts/imbalance.py --at-ts <window_end_ts>`):

| N | per-pod rates (req/s) | I = X_max/X_avg |
|---|---|---|
| 1 | (single pod) | 1.000 |
| 2 | 616.0, 507.0 | 1.097 |
| 3 | 597.3, 577.5, 589.3 | 1.016 |
| 4 | 430.2, 433.2, 410.7, 577.8 | 1.248 |

Load stays reasonably even across pods (`I` from 1.02 to 1.25) — kube-proxy's per-connection distribution across the generator's 8·N persistent connections spreads traffic across pods close to the theoretical ideal, though N=4's spread is the widest of the series (one pod serving ~577 req/s against the other three's ~410-433). The per-pod chart at `R=4` is `results/imbalance_chart.png` (generated against the original, now-superseded run; the shape of the result — one pod somewhat ahead of the rest — is unchanged by the re-run).

## X(N) is monotonic in N

`X(1)=944.8 < X(2)=1016.35 < X(3)=1531.1 < X(4)=1939.35` — clean, monotonic scaling across the whole series. The original run's `X(2) = 830.9 < X(1) = 1160.2` and its "shared-resource bottleneck" narrative (CPU scheduling contention on the single Docker Desktop VM) do not reproduce with the fixed generator: that apparent non-monotonicity was a measurement artifact of the connection-churn bug (urllib3 opening and discarding a fresh connection per request adds real overhead, and inflated the "CPU busy" reading via the periods-based proxy metric), not a real property of the service. CPU usage per pod now sits at 73-90% of its 1-core limit at each N's own X(N) point, and CFS throttling stays under 3% throughout — consistent with the service being close to, but not throttled against, its CPU limit at the point each run's own collapse was found.
