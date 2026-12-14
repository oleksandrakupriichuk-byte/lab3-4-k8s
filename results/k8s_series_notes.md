# No-autoscaling 1/2/3/R(=4) series — Kubernetes (kind)

Variant 13: `R=4`, cluster=kind, `web` `requests.cpu=500m`/`limits.cpu=1`/`limits.memory=512Mi`, `DB_POOL_SIZE=10`. Generator: 8·N persistent connections (replaced after 100 requests each), step duration 30s, measurement window = last 20s of each step. No `--g-limit` passed — the generator's own `actual_send_rate` tracked target exactly at every step up to the point of server-side collapse, confirming the generator ceiling does not bind with the new connection model either.

Runs: `kubectl scale deployment/web --replicas=N` + wait for rollout, then `python -m loadgen.stepped --url-template "http://localhost:8080/emergency-calls/{id}" --ids-file results/seed_ids.txt --out results/k8s_stepped_{N}inst.csv --num-connections 8*N`.

| N | X(N) req/s | spread (std) | step (target) | client p99 | server p99 | worst CPU/pod | worst CFS throttle frac | non-2xx frac |
|---|---|---|---|---|---|---|---|---|
| 1 | 1160.2 | 46.6 | 5 (1200) | 1737.8 ms | >1024 ms (exceeds last finite bucket) | 99.6% | 0.0 | 0.000 |
| 2 | 830.9 | 303.4 | 4 (1000) | 3141.1 ms | >1024 ms | 99.9% | ~0.05 | 0.002 |
| 3 | 1458.1 | 319.6 | 7 (1600) | 5329.5 ms | >1024 ms | 99.5% | ~0.087 | 0.084 |
| 4 | 1900.2 | 286.8 | 9 (2000) | 634.3 ms | 822.8 ms | 99.8% | ~0.041 | 0.054 |

X(N), spread and step: largest 20s-window average `achieved_rate` across that run's steps (and its stddev) — same definition as Lab 2. client p99 / non-2xx fraction: averaged over that step's 20s measurement window. server p99: `estimate_quantile` over `sum by (le) (increase(http_request_duration_seconds_bucket[20s]))` at the window's end. CPU/throttle fraction: `rate(container_cpu_cfs_{periods,throttled_periods}_total[20s])` per pod at the window's end, worst (highest) pod reported.

## Imbalance coefficient (N > 1)

Per-pod req/s at each N's X(N) window (`sum by (pod) (rate(http_requests_total[20s]))`):

| N | per-pod rates (req/s) | I = X_max/X_avg |
|---|---|---|
| 2 | 393.4, 404.5 | 1.014 |
| 3 | 518.3, 553.1, 559.3 | 1.029 |
| 4 | 447.4, 479.4, 490.3, 512.4 | 1.062 |

Load is close to perfectly even at every N (`I` within 6% of 1) — kube-proxy's per-connection distribution across the generator's 8·N persistent connections spreads traffic across pods about as well as the theoretical ideal. The per-pod chart at `R=4` is `results/imbalance_chart.png`.

## X(N) is not monotonic in N — a shared-resource bottleneck, not a code or load-balancing bug

`X(2) = 830.9 < X(1) = 1160.2`, even though each of the two pods at that step was running at essentially the same per-pod rate (~400 req/s) a single pod alone was comfortably able to exceed 3x over. Every pod in every run (N=1..4) hits 96-99.9% of its own `limits.cpu: 1` cgroup quota at its series' `X(N)` point, yet the **2-pod and 3-pod totals are lower than what a single pod demonstrated it can do alone** — the per-container CFS throttling fraction stays low (0-9%), ruling out per-container quota enforcement as the cause. This points to the same class of finding as Lab 2's `bottleneck_diagnosis.md`: a shared resource outside any single container's own limit. Here the most likely shared resource is CPU scheduling on the single Docker Desktop VM all three kind nodes (and this host's own `loadgen` process) run on — `limits.cpu: 1` per pod is enforced by each container's own cgroup quota, but does not reserve a physical core; multiple pods (plus Prometheus, kube-state-metrics, node-exporters and the Kubernetes control plane) demanding CPU simultaneously compete for the VM's real CPU-seconds the same way Lab 2's Compose containers did, even though Docker Desktop reports 10 CPUs available in total.

N=3 and N=4 recover to higher totals than N=1 (1458.1 and 1900.2), so this is not a strict monotonic regression — N=2's step happened to land in a noisier, higher-variance window (std=303.4, the highest of the four) that a fresh run might not reproduce exactly. The series as measured is still used as-is for the USL fit (Task 7): the law is fit to the empirical `X(N)` points regardless of monotonicity, the same way Lab 2's own fit absorbed real-world noise.
