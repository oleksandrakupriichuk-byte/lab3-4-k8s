import pytest

from scripts.imbalance import compute_imbalance


def test_compute_imbalance_perfectly_even():
    i, x_max, x_avg = compute_imbalance({"web-a": 100.0, "web-b": 100.0})
    assert i == pytest.approx(1.0)
    assert x_max == pytest.approx(100.0)
    assert x_avg == pytest.approx(100.0)


def test_compute_imbalance_worst_case():
    i, x_max, x_avg = compute_imbalance({"web-a": 200.0, "web-b": 0.0})
    assert i == pytest.approx(2.0)
    assert x_max == pytest.approx(200.0)
    assert x_avg == pytest.approx(100.0)
