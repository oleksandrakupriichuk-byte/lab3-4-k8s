# Elasticity comparison: fixed-replica vs. HPA spike runs

`compute_elasticity`/`count_threshold_violations` (`scripts/elasticity.py`) over the first 180s of each run (`results/k8s_spike_fixed.csv`, `results/k8s_spike_hpa.csv`). `d(t) = min{N ≤ R : X(N) ≥ z(t)}` using Task 6's measured `X(N)` (1160.2/830.9/1458.1/1900.2 for N=1..4) and each CSV's own `target_rate(t)` as `z(t)`; `s(t) = kube_deployment_status_replicas_ready`, forward-filled between Prometheus scrape points. `p99₀ = 188.4 ms` (mean client p99 over the fixed run's first segment, seconds 0-29, `target_rate=348.06`).

| Metric | Fixed (R=4, no autoscaling) | HPA (1→R=4) |
|---|---|---|
| θ_U (fraction of time understaffed) | 0.000 | 0.211 |
| θ_O (fraction of time overstaffed) | 0.333 | 0.356 |
| a_U (avg replica deficit) | 0.000 | 0.383 |
| a_O (avg replica surplus) | 1.000 | 1.067 |
| W (replica-seconds delivered) | 720 | 558 |
| Threshold-violation seconds (p99 > 2×p99₀) | 148 / 180 | 110 / 180 |
| non-2xx / 2xx responses | 86122 / 58248 | 90547 / 53823 |

## Reading the numbers

- **Fixed run never understaffs** (`θ_U=0`) because it's pinned at `R=4` the whole time — `s(t)=4` always meets or exceeds `d(t)`. Its cost is pure overprovisioning during the two low-load segments (`θ_O=0.333`, `a_O=1.0`): it pays for 4 replicas when 1 would do, for a third of the window.
- **HPA trades some understaffing for less idle capacity**: `θ_U=0.211` (21% of the window demand exceeded what was ready, mostly during the ramp-up before HPA caught up to the spike) in exchange for a lower `W=558` vs. the fixed run's `720` — fewer total replica-seconds consumed over the same window. `θ_O` is actually slightly *higher* for HPA (0.356 vs 0.333) because of the slow scale-down (154s after the spike ended, per `k8s_hpa_timings.md`) holding 4 replicas well into the post-spike low-load segment within this 180s observation window.
- **HPA reduced the threshold-violation count** (110s vs. 148s out of 180s), consistent with it eventually adding capacity the fixed run never had during the spike's worst moments — but both runs spent the majority of the window above `2×p99₀`, because both profiles overran their nominal 60s spike segment badly under real load: the fixed run's own `target_rate=1710.18` label persisted for ~120s (not the nominal 60s) as the generator kept draining a backlog that built up faster than the server could serve it, and the HPA run's equivalent segment ran ~85s — itself evidence that autoscaling shortened, but did not eliminate, the overload.
- **Non-2xx counts are comparable between the two runs** (86122 vs. 90547) — autoscaling reduced latency and replica-seconds consumed, but did not meaningfully reduce the error volume at this spike level, since `0.9·X(R)` was already close to the cluster's practical ceiling (Task 6/7's host-CPU-contention finding) even with all 4 replicas up.

See `results/k8s_elasticity_chart.png` for the four-panel comparison (target vs. achieved rate, client p99, `d(t)`/`s(t)`, CPU usage relative to `requests.cpu`), same axis scales for both runs.
