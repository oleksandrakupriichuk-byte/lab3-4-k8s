# HPA spike-profile timings

Variant 13: `minReplicas=1`, `maxReplicas=R=4`, target CPU utilization=70%, `behavior.scaleDown.stabilizationWindowSeconds=30`. Deployment stabilized at 1 replica before the run started. Spike profile: `30s @ 283.44 req/s, 60s @ 1417.2 req/s (spike level), 90s @ 283.44 req/s` — identical to the fixed-replica baseline, `results/k8s_spike_fixed_v2.csv`. 32 persistent connections (`--num-connections 32`, i.e. 8 per the `maxReplicas=4` the deployment can reach), held for the whole run regardless of how many replicas are actually serving at a given moment.

**Note on the `_v2` suffix:** re-run with the generator's connection-model and measurement-window fixes (see `results/k8s_series_notes.md`), and a re-derived spike level (`min(1.5*X(1), 0.9*X(R))` using the corrected X(1)=944.8, X(4)=1939.35 → 1417.2, was 1710.18 against the old, bugged X values).

Timestamps reconstructed from `results/k8s_spike_hpa_v2.csv`'s file mtime and its `second` column (no `--start` was captured at launch). Spike segment: local seconds 31-137 (absolute `1797259673`-`1797259779`) — note this already overruns the nominal 60s, since the generator waits for every scheduled request in a phase to finish before advancing to the next one; run ends at local second 227.

| # | Timing | Value |
|---|---|---|
| 1 | Spike start → first desired-replica change (`kube_horizontalpodautoscaler_status_desired_replicas`) | ~0 s (measured 3s *before* the labeled spike start — within this reconstruction's few-second timestamp uncertainty, i.e. the HPA reacted essentially immediately) |
| 2 | Spike start → peak ready-replica count (`kube_deployment_status_replicas_ready` reaches 4) | 32 s |
| 3 | Spike end → client p99 stays < 1.2×p99₀ for 10 consecutive seconds | 0 s (see caveat below) |
| 4 | Spike end → first drop in ready-replica count | 55 s |

## Notes

- **#1/#2**: desired replicas were already at 2 by the start of the spike segment (the generator's own request timing doesn't line up perfectly second-for-second with its CSV's declared `target_rate` transitions, so some of the ramp bleeds slightly earlier) and reached the full 4 replicas 32s into the spike — comfortably inside the ~106s this spike segment actually ran for.
- **#3**: `p99₀` (the fixed-replica run's own client p99 at the spike level, `results/k8s_elasticity_comparison.md`) is **13510.8 ms**; `1.2×` that is `16213.0 ms`. Measuring "stays under 1.2×p99₀ for 10s" from the *spike start* is not meaningful here: the very first seconds of a step have low actual load (only a few of the 32 connections have dispatched their first request of the new rate yet), so p99 is briefly low before the real queueing builds — a naive scan finds a false "recovered" window at second 0. Measuring from *spike end* instead (as reported above) gives 0s, i.e. p99 was already back under the threshold once the spike segment itself ended — but the run's actual peak p99 during the spike (**58,064 ms**, at local second 127, well past the point this run's own replicas reached 4) is far above the threshold, so this metric alone understates how bad the ramp-up period was. See `results/k8s_elasticity_comparison.md` for the full picture (62/180 seconds of the first 180s exceed `2×p99₀`).
- **#4**: scale-down took 55s after the spike segment ended (the HPA's `stabilizationWindowSeconds=30` plus however long CPU utilization takes to fall back under target once traffic actually drops). Much faster than the original run's reported 154s — a byproduct of the spike segment itself running shorter this time (~106s vs ~120s) and the fixed connection model putting less load-independent overhead on the pods.
