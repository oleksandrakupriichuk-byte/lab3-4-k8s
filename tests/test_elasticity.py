import pytest

from scripts.elasticity import compute_elasticity, count_threshold_violations


def test_compute_elasticity_perfect_match_is_zero():
    d = [(0, 2), (1, 2)]
    s = [(0, 2), (1, 2)]
    out = compute_elasticity(d, s, duration_s=2)
    assert out["theta_u"] == 0 and out["theta_o"] == 0


def test_compute_elasticity_understaffed_counts_deficit():
    d = [(0, 3), (1, 3)]
    s = [(0, 1), (1, 1)]
    out = compute_elasticity(d, s, duration_s=2)
    assert out["theta_u"] == 1.0
    assert out["a_u"] == pytest.approx(2.0)


def test_compute_elasticity_overstaffed_counts_surplus():
    d = [(0, 1), (1, 1)]
    s = [(0, 4), (1, 4)]
    out = compute_elasticity(d, s, duration_s=2)
    assert out["theta_o"] == 1.0
    assert out["a_o"] == pytest.approx(3.0)
    assert out["w"] == 8


def test_count_threshold_violations_counts_seconds_over_2x_p99_0():
    series = [(0, 100.0), (1, 500.0), (2, 201.0), (3, 199.0)]
    assert count_threshold_violations(series, p99_0=100.0) == 2
