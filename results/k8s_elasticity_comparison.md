# Elasticity comparison: fixed-replica vs. HPA spike runs

`compute_elasticity`/`count_threshold_violations` (`scripts/elasticity.py`, driven by the new `scripts/run_elasticity.py`) over the first 180s of each run (`results/k8s_spike_fixed_v2.csv`, `results/k8s_spike_hpa_v2.csv`). `d(t) = min{N ≤ R : X(N) ≥ z(t)}` using the corrected X(N) (944.8/1016.35/1531.1/1939.35 for N=1..4, `results/k8s_series_notes.md`) and each CSV's own `target_rate(t)` as `z(t)`; `s(t) = kube_deployment_status_replicas_ready`, forward-filled between Prometheus scrape points. Per the assignment's own wording, `p99₀` is the fixed-replica run's own p99 **at the spike level** (`target_rate=1417.2`, not its low-load segment): `p99₀ = 13510.8 ms`.

**Note on the `_v2` suffix:** re-run with the generator's connection-model and measurement-window fixes, and a re-derived spike level (1417.2 req/s, was 1710.18). Both the elasticity metrics and the threshold-violation counts below materially change from the original write-up as a result — see "Reading the numbers".

| Metric | Fixed (R=4, no autoscaling) | HPA (1→R=4) |
|---|---|---|
| θ_U (fraction of time understaffed) | 0.000 | 0.178 |
| θ_O (fraction of time overstaffed) | 1.000 | 0.650 |
| a_U (avg replica deficit) | 0.000 | 0.189 |
| a_O (avg replica surplus) | 2.144 | 1.117 |
| W (replica-seconds delivered) | 720 | 561 |
| Threshold-violation seconds (p99 > 2×p99₀ = 27021.7 ms) | 0 / 180 | 62 / 180 |
| non-2xx / 2xx responses (first 180s) | 50009 / 64211 | 61696 / 43744 |

## Reading the numbers

- **Fixed run never understaffs** (`θ_U=0`) because it's pinned at `R=4` the whole time. But because the corrected spike level (1417.2 req/s) sits below X(3)=1531.1, `d(t)` never exceeds 3 — so the fixed run is **overstaffed the entire 180s window** (`θ_O=1.0`, `a_O=2.14`): a flat `R=4` is more capacity than this spike level ever actually needs, not just during the low-load segments either side of it.
- **HPA trades some understaffing for much less idle capacity**: `θ_U=0.178` (18% of the window demand exceeded what was ready, during the ramp-up before HPA caught up) against `θ_O=0.65` and `a_O=1.117` — both lower than the fixed run's, and `W=561` vs. the fixed run's `720`: HPA delivers the same spike at meaningfully fewer total replica-seconds, as intended.
- **Threshold violations tell a different story from the original write-up**: with the corrected numbers, the **fixed run never violates `2×p99₀`** (0/180 — unsurprising, since `p99₀` is itself derived from this same run's own spike-level p99) but **the HPA run violates it 62/180 times (34%)**. This reverses the original claim that "HPA's latency never got anywhere near the fixed run's baseline" — the HPA run's own peak p99 during this re-run reached **58,064 ms** (`results/k8s_hpa_timings.md`), almost 4.3× `p99₀`, during the cold-start window before replicas caught up with demand. Autoscaling here buys lower steady-state idle capacity at the cost of a real, measurable latency spike during the ramp, not a strictly-better result on every axis.
- **Non-2xx counts are now clearly different between the runs, not comparable** (50009/114220 ≈ 44% for fixed vs. 61696/105440 ≈ 59% for HPA) — the HPA run fails a larger share of its requests outright, consistent with the understaffed window (`θ_U=0.178`) where only 1-3 replicas are available against demand that needs more.
- Both profiles still overran their nominal 60s spike segment under real load, though much less than the original (buggy-generator) runs: the fixed run's spike segment ran ~77s (was ~120s), the HPA run's ~106s (was ~85s — longer this time because the corrected connection model lets more requests actually queue rather than being lost to connection churn, so there's a larger genuine backlog to drain). The Д6 run's own figures are in `results/k8s_d6_timings.md`.

See `results/usl_fit_k8s_vs_compose.png` for the corrected USL fit; the four-panel per-run chart (`results/k8s_elasticity_chart.png`) was built from the original (now-superseded) runs and has not been regenerated in this pass — the CPU panel in particular used the same flawed CFS-periods proxy as the stepped-series analysis, so it should not be read as current.
