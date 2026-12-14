# Elasticity comparison: fixed-replica vs. HPA spike runs

`compute_elasticity`/`count_threshold_violations` (`scripts/elasticity.py`) over the first 180s of each run (`results/k8s_spike_fixed.csv`, `results/k8s_spike_hpa.csv`). `d(t) = min{N ≤ R : X(N) ≥ z(t)}` using Task 6's measured `X(N)` (1160.2/830.9/1458.1/1900.2 for N=1..4) and each CSV's own `target_rate(t)` as `z(t)`; `s(t) = kube_deployment_status_replicas_ready`, forward-filled between Prometheus scrape points. Per the assignment's own wording, `p99₀` is the fixed-replica run's own p99 **at the spike level** (`target_rate=1710.18`, not its low-load segment): `p99₀ = 21128.3 ms` (mean client p99 over that run's `target_rate=1710.18` rows) — the fixed run's own baseline was already deep into queueing collapse at that load level.

| Metric | Fixed (R=4, no autoscaling) | HPA (1→R=4) |
|---|---|---|
| θ_U (fraction of time understaffed) | 0.000 | 0.211 |
| θ_O (fraction of time overstaffed) | 0.333 | 0.356 |
| a_U (avg replica deficit) | 0.000 | 0.383 |
| a_O (avg replica surplus) | 1.000 | 1.067 |
| W (replica-seconds delivered) | 720 | 558 |
| Threshold-violation seconds (p99 > 2×p99₀) | 20 / 180 | 0 / 180 |
| non-2xx / 2xx responses | 86122 / 58248 | 90547 / 53823 |

## Reading the numbers

- **Fixed run never understaffs** (`θ_U=0`) because it's pinned at `R=4` the whole time — `s(t)=4` always meets or exceeds `d(t)`. Its cost is pure overprovisioning during the two low-load segments (`θ_O=0.333`, `a_O=1.0`): it pays for 4 replicas when 1 would do, for a third of the window.
- **HPA trades some understaffing for less idle capacity**: `θ_U=0.211` (21% of the window demand exceeded what was ready, mostly during the ramp-up before HPA caught up to the spike) in exchange for a lower `W=558` vs. the fixed run's `720` — fewer total replica-seconds consumed over the same window. `θ_O` is actually slightly *higher* for HPA (0.356 vs 0.333) because of the slow scale-down (154s after the spike ended, per `k8s_hpa_timings.md`) holding 4 replicas well into the post-spike low-load segment within this 180s observation window.
- **Threshold violations (p99 > 2×p99₀) are rare for both runs, by construction**: `p99₀` is itself the fixed run's own catastrophic spike-level p99 (21.1s), so "twice that" is an extreme bar — the fixed run only clears it 20/180 seconds (its own worst variance spikes), and the HPA run never does (0/180), because HPA's added capacity kept its own p99 below the fixed run's already-degenerate baseline throughout. Read together with Task 9's "time until p99 stays under 1.2×p99₀ for 10s" (`k8s_hpa_timings.md`, which also uses this same spike-level `p99₀`), the two metrics agree: HPA's latency never got anywhere near as bad as the no-autoscaling baseline, whereas the fixed run (being the baseline itself) occasionally breaches even its own doubled threshold under variance.
- **Non-2xx counts are comparable between the two runs** (86122 vs. 90547) — autoscaling reduced latency and replica-seconds consumed, but did not meaningfully reduce the error volume at this spike level, since `0.9·X(R)` was already close to the cluster's practical ceiling (Task 6/7's host-CPU-contention finding) even with all 4 replicas up. Both profiles also overran their nominal 60s spike segment badly under real load — the fixed run's own `target_rate=1710.18` label persisted for ~120s (not the nominal 60s) as the generator kept draining a backlog that built up faster than the server could serve it, and the HPA run's equivalent segment ran ~85s, itself evidence that autoscaling shortened, but did not eliminate, the overload.

See `results/k8s_elasticity_chart.png` for the four-panel comparison (target vs. achieved rate, client p99, `d(t)`/`s(t)`, CPU usage relative to `requests.cpu`), same axis scales for both runs.
