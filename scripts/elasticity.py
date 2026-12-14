"""SPEC Research Group elasticity metrics: theta_U/theta_O (fraction of
time under/over-provisioned), a_U/a_O (average deficit/surplus replicas),
W (replica-seconds delivered), and threshold-violation seconds."""

from __future__ import annotations


def compute_elasticity(
    d_series: list[tuple[float, int]],
    s_series: list[tuple[float, int]],
    duration_s: float,
) -> dict:
    d_map = dict(d_series)
    s_map = dict(s_series)
    timestamps = sorted(set(d_map) & set(s_map))

    theta_u_count = 0
    theta_o_count = 0
    a_u_sum = 0.0
    a_o_sum = 0.0
    w_sum = 0

    for t in timestamps:
        d = d_map[t]
        s = s_map[t]
        if s < d:
            theta_u_count += 1
        elif s > d:
            theta_o_count += 1
        a_u_sum += max(d - s, 0)
        a_o_sum += max(s - d, 0)
        w_sum += s

    return {
        "theta_u": theta_u_count / duration_s,
        "theta_o": theta_o_count / duration_s,
        "a_u": a_u_sum / duration_s,
        "a_o": a_o_sum / duration_s,
        "w": w_sum,
    }


def count_threshold_violations(client_p99_series: list[tuple[float, float]], p99_0: float) -> int:
    threshold = 2 * p99_0
    return sum(1 for _, p99 in client_p99_series if p99 > threshold)
