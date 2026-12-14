# HPA spike-profile timings

Variant 13: `minReplicas=1`, `maxReplicas=R=4`, target CPU utilization=70%, `behavior.scaleDown.stabilizationWindowSeconds=30`. Deployment stabilized at 1 replica for 60 continuous seconds before the run started (`kubectl get hpa` polled every 3s). Spike profile: `30s @ 348.06 req/s, 60s @ 1710.18 req/s (spike level), 90s @ 348.06 req/s` — identical to Task 8's fixed-replica baseline, `results/k8s_spike_fixed.csv`.

Timestamps reconstructed from `results/k8s_spike_hpa.csv`'s file mtime and its `second` column (no `--start` was captured at launch, same approach as `scripts/series_analysis.py`). Spike segment: local seconds 30-89 (absolute `1797255551`-`1797255611`); run ends at local second ~180 (absolute `~1797255701`).

| # | Timing | Value |
|---|---|---|
| 1 | Spike start → first desired-replica change (`kube_horizontalpodautoscaler_status_desired_replicas`) | 5 s (1→2 replicas) |
| 2 | Spike start → peak ready-replica count (`kube_deployment_status_replicas_ready` reaches 4) | 40 s |
| 3 | Spike start → client p99 stays < 1.2×(Task 8 baseline spike p99) for 10 consecutive seconds | 0 s (see caveat below) |
| 4 | Spike end → first drop in ready-replica count | 154 s |

## Notes

- **#1/#2**: the HPA's first reaction (desired 1→2) came 5s after the spike began, then ramped through 2→3→4 roughly every 15s (one `kubelet`/metrics-server sync interval apart), reaching the full `R=4` replicas 40s into the spike — well inside the 60s spike segment, so the HPA had time to fully scale out before the spike ended.
- **#3**: Task 8's baseline spike-segment p99 (mean of per-second p99s during its own `60s @ 1710.18` segment) was **21128.3 ms** — the fixed-4-replica baseline was already deep into queueing collapse at that load level, not a healthy reference point. `1.2×` that baseline is `25354 ms`, and this run's own p99 never approached that figure even in its first second, so the "10 consecutive seconds under threshold" condition is met trivially from the very start. This timing is not a meaningful measure of HPA recovery speed in this run — it says more about how bad the no-autoscaling baseline already was. A tighter, more informative threshold (e.g. a fixed absolute latency bound, or the client p99 of a steady low-load period) would be needed to measure recovery speed properly; left as a limitation rather than re-defined mid-run.
- **#4**: scale-down took 154s after the spike ended (well past the 90s "cool down" segment of the profile, into the idle period after the run). The drop was not gradual — ready replicas went straight from 4 to 1 between two 2s-spaced samples, i.e. all 3 extra pods were removed in one HPA decision once the 30s stabilization window's maximum recommendation finally fell to 1.
