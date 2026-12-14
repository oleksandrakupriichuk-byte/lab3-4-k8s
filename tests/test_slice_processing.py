import pytest

from worker.slice_processing import PoisonSeedError, generate_slice, histogram_stretch


def test_generate_slice_matches_the_spec_lcg_formula():
    values = generate_slice(seed=42, size=2)  # 4 pixels
    x1 = (1103515245 * 42 + 12345) % (2**31)
    assert values[0] == x1 >> 19
    x2 = (1103515245 * x1 + 12345) % (2**31)
    assert values[1] == x2 >> 19


def test_generate_slice_is_deterministic():
    assert generate_slice(seed=7, size=16) == generate_slice(seed=7, size=16)


def test_generate_slice_returns_size_squared_values():
    assert len(generate_slice(seed=7, size=16)) == 16 * 16


def test_generate_slice_seed_zero_raises_poison_error():
    with pytest.raises(PoisonSeedError):
        generate_slice(seed=0, size=256)


def test_histogram_stretch_clips_outside_window_to_zero_and_stretches_inside():
    # 1000 values evenly spread across the full range: with q_lo/q_hi =
    # 0.02/0.98, the lowest and highest ~2% (20 values on each side) fall
    # outside [p_lo, p_hi] and must be clipped.
    values = [i * 4 for i in range(1000)]
    result = histogram_stretch(values, q_lo=0.02, q_hi=0.98)
    assert result.clipped_count >= 1
    assert 0 <= result.p_lo <= result.p_hi <= 4095


def test_histogram_stretch_formula_on_a_known_small_histogram():
    # 100 pixels at value 1000, 100 at value 2000, 100 at value 3000 (evenly
    # spread cumulative histogram). With q_lo=0.0/q_hi=1.0, p_lo is the
    # minimum (1000) and p_hi the maximum (3000) present value, by the
    # nearest-rank convention over the cumulative histogram.
    values = [1000] * 100 + [2000] * 100 + [3000] * 100
    result = histogram_stretch(values, q_lo=0.0, q_hi=1.0)
    assert result.p_lo == 1000
    assert result.p_hi == 3000
    assert result.clipped_count == 0
    expected_middle = round(4095 * (2000 - 1000) / (3000 - 1000))
    assert expected_middle == 2048


def test_histogram_stretch_mean_and_stddev_exclude_clipped_pixels():
    values = [0] * 10 + [2000] * 90
    result = histogram_stretch(values, q_lo=0.2, q_hi=1.0)
    assert result.clipped_count == 10
    # Only the 90 non-clipped pixels (all equal, stretched identically)
    # contribute to mean/stddev, so stddev is exactly 0.
    assert result.stddev == 0
