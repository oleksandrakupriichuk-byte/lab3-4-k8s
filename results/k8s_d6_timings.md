# Д6: 15s startup delay — time-to-ready and elasticity impact

`STARTUP_DELAY_S=15` (an `asyncio.sleep(15)` in the FastAPI startup event, `app/main.py:_startup_delay`, gated by `app/config.py`'s `startup_delay_s` field, default `0` — confirmed unchanged for every earlier task's manifest) plus a `startupProbe` (`periodSeconds: 5, failureThreshold: 6` → 30s budget, `k8s-extra/web-deployment-d6.yaml`) so `readinessProbe`/`livenessProbe` don't start counting failures until the app is actually listening. The budget was widened from an original `failureThreshold: 4` (20s) after the final review found that left only ~1s of margin against the measured ~19s real start-to-ready time — risking a probe-induced restart under any extra scheduling jitter. Verified empirically across the HPA-spike re-run below: 0 restarts on either Д6-variant pod that appeared during it.

## Time-to-ready for a single new replica

Measured via a rolling pod replacement (not a scale-out, to isolate one pod's own startup time from HPA scheduling):

| | creation → container start | container start → Ready |
|---|---|---|
| Without delay (`k8s/web-deployment.yaml`) | 1s | 5s |
| With Д6, 30s probe budget (`k8s-extra/web-deployment-d6.yaml`) | 1s | 18s |

The ~13s difference matches the 15s `asyncio.sleep` plus one `startupProbe` cycle needed to observe the app come up (close to, but slightly under, the 15s delay itself — the probe's first successful check can land within the same 5s period the delay finishes in).

## Elasticity impact: re-running the HPA spike profile with the delay enabled

Same spike profile (`30s @ 283.44, 60s @ 1417.2 (spike level), 90s @ 283.44`, re-derived from the corrected X(1)/X(R) — see `results/k8s_series_notes.md`), same HPA (`minReplicas=1, maxReplicas=4, target CPU=70%`), over the first 180s of each run:

| Metric | HPA (no delay) | HPA + Д6 delay |
|---|---|---|
| θ_U (fraction of time understaffed) | 0.178 | 0.356 |
| θ_O (fraction of time overstaffed) | 0.650 | 0.433 |
| a_U (avg replica deficit) | 0.189 | 0.544 |
| a_O (avg replica surplus) | 1.117 | 1.000 |
| W (replica-seconds delivered) | 561 | 406 |
| Threshold-violation seconds (p99 > 2×p99₀ = 27021.7 ms) | 62 / 180 | 0 / 180 |
| non-2xx / 2xx responses (first 180s) | 61696 / 43744 | 72806 / 42834 |
| Ready replicas reach 2 (from spike start) | — (already past 2 by spike start, see `k8s_hpa_timings.md`) | +34s |
| Ready replicas reach peak (4) | +32s | +79s |

## Reading the numbers

**Re-run note:** both runs use the generator's fixed connection model and the re-derived spike level; the original write-up's Task 9/Task 11 figures (+40s/+225s peak-ready, 0/93 threshold violations) do not reproduce and are superseded here.

The Д6 delay still clearly costs capacity: peak-ready takes 79s vs. 32s without it (~2.5× slower, not the dramatic 5-6× the original run showed), `θ_U` roughly doubles (0.356 vs 0.178), and `W` drops by ~28% (406 vs 561) for the same demand profile — consistent with a slower-to-join replica meaning fewer total replica-seconds served over the window.

The **threshold-violation count inverts relative to the no-delay run** (0/180 for Д6 vs. 62/180 without the delay) — the opposite direction from what "Д6 makes things worse" would predict, and the opposite of the original write-up's framing. The reason is visible in the non-2xx/2xx split: the Д6 run fails *more* requests outright (72806 non-2xx vs 61696, out of a similar total) while its mean p99 is far lower (5.7s vs 18.3s, `results/k8s_elasticity_comparison.md`). This is consistent with existing TCP connections staying pinned to whichever pod they were already talking to (kube-proxy/iptables route a connection once, at dial time) — when a new pod takes longer to become `Ready` and starts handling traffic, the generator's already-open connections queue against the *same*, already-overloaded pod(s) for longer, and more of those requests simply time out or get reset (counted as non-2xx) rather than completing slowly (counted in p99). So the lower threshold-violation count here is not evidence that the delay is harmless — it's evidence that the delay converts "slow" into "failed," which the p99-based threshold metric alone does not capture. The non-2xx/2xx split and `θ_U`/`W` above are the metrics that actually show the cost.

This is still the clearest finding in the lab for why the assignment calls startup latency out as its own additional requirement, but the mechanism is more specific than "HPA converges slower": a slow-to-ready replica doesn't just delay when capacity arrives, it also means the requests already queued against old capacity are more likely to fail outright than to simply get slower, because the generator's existing connections never migrate to the new pod on their own.
