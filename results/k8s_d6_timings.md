# Д6: 15s startup delay — time-to-ready and elasticity impact

`STARTUP_DELAY_S=15` (an `asyncio.sleep(15)` in the FastAPI startup event, `app/main.py:_startup_delay`, gated by `app/config.py`'s `startup_delay_s` field, default `0` — confirmed unchanged for every earlier task's manifest) plus a `startupProbe` (`periodSeconds: 5, failureThreshold: 4` → 20s budget, `k8s-extra/web-deployment-d6.yaml`) so `readinessProbe`/`livenessProbe` don't start counting failures until the app is actually listening.

## Time-to-ready for a single new replica

Measured via a rolling-update pod replacement (not a scale-out, to isolate one pod's own startup time from HPA scheduling):

| | creation → container start | container start → Ready |
|---|---|---|
| Without delay (`k8s/web-deployment.yaml`) | 1s | 5s |
| With Д6 (`k8s-extra/web-deployment-d6.yaml`) | 1s | 19s |

The ~14s difference matches the 15s `asyncio.sleep` plus one `readinessProbe`/`startupProbe` cycle needed to observe the app come up.

## Elasticity impact: re-running Task 9's HPA spike profile with the delay enabled

Same spike profile (`30s @ 0.3·X(1), 60s @ spike_level, 90s @ 0.3·X(1)`), same HPA (`minReplicas=1, maxReplicas=4, target CPU=70%`), same 60s pre-run stabilization at 1 replica, over the first 180s of each run:

| Metric | Task 9 (HPA, no delay) | Task 11 (HPA + Д6 delay) |
|---|---|---|
| θ_U (fraction of time understaffed) | 0.211 | 0.833 |
| θ_O (fraction of time overstaffed) | 0.356 | 0.000 |
| a_U (avg replica deficit) | 0.383 | 1.561 |
| a_O (avg replica surplus) | 1.067 | 0.000 |
| W (replica-seconds delivered) | 558 | 349 |
| Threshold-violation seconds (p99 > 2×p99₀, `p99₀`=21128.3 ms = Task 8's own spike-level p99) | 0 / 180 | 93 / 180 |
| non-2xx / 2xx responses | 90547 / 53823 | 98907 / 45463 |
| Ready replicas reach 2 (from spike start) | +10s | +24s |
| Ready replicas reach peak (4) | +40s | **+225s** |

## Reading the numbers

The single-pod startup-time difference (~14s) looks modest in isolation, but it compounds badly once HPA is scaling under load: reaching the full `R=4` replicas took **+225s** with the delay vs. **+40s** without it — more than 5× slower, not ~15s slower. This happens because HPA's own scaling decisions are themselves gated on each newly added pod actually becoming Ready and reporting CPU metrics before the controller's next evaluation can justify adding more; a pod that takes 4× longer to go Ready (19s vs 5s) delays every subsequent scaling step in the same chain, and the controller's sync/stabilization intervals add on top of that per step. The result is that `θ_U` nearly quadruples (0.833 vs 0.211) and `θ_O` drops to zero — with the delay, the cluster never catches up with demand long enough within this window to become overstaffed at all. `W` (replica-seconds delivered) drops by ~37% even though the spike's *demand* was identical, because most of the run was spent waiting for replicas rather than running them. Non-2xx responses rose accordingly (98907 vs 90547) despite the demand profile being unchanged. The threshold-violation count makes the same point starkly: the no-delay HPA run never once doubled Task 8's already-catastrophic baseline p99 (0/180), while the Д6 run breached that same bar for over half the window (93/180) — the startup delay didn't just slow convergence, it pushed latency past a threshold the undelayed HPA run never came close to.

This is the clearest finding in the whole lab for why the assignment calls startup latency out as its own additional requirement: it isn't just "slower pods," it's a latency that HPA's own reactive control loop amplifies, because autoscaling is a closed loop whose convergence time is bounded by its slowest component's readiness latency.
