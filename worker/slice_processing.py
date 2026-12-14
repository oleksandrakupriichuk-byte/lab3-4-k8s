from dataclasses import dataclass

LCG_MULTIPLIER = 1103515245
LCG_INCREMENT = 12345
LCG_MODULUS = 2**31
LCG_SHIFT = 19

HISTOGRAM_LEVELS = 4096


class PoisonSeedError(Exception):
    pass


@dataclass
class StretchResult:
    p_lo: int
    p_hi: int
    clipped_count: int
    mean: float
    stddev: float


def generate_slice(seed: int, size: int) -> list[int]:
    if seed == 0:
        raise PoisonSeedError("seed=0 poisons the processing step (Ф3)")

    values = []
    x = seed
    for _ in range(size * size):
        x = (LCG_MULTIPLIER * x + LCG_INCREMENT) % LCG_MODULUS
        values.append(x >> LCG_SHIFT)
    return values


def _value_at_rank(counts: list[int], rank: int) -> int:
    cumulative = 0
    for value, count in enumerate(counts):
        cumulative += count
        if cumulative > rank:
            return value
    return len(counts) - 1


def histogram_stretch(values: list[int], q_lo: float, q_hi: float) -> StretchResult:
    n = len(values)
    counts = [0] * HISTOGRAM_LEVELS
    for v in values:
        counts[v] += 1

    p_lo = _value_at_rank(counts, round(q_lo * (n - 1)))
    p_hi = _value_at_rank(counts, round(q_hi * (n - 1)))

    clipped_count = 0
    total = 0.0
    total_sq = 0.0
    kept = 0
    for v in values:
        if v < p_lo or v > p_hi:
            clipped_count += 1
            continue
        stretched = 0 if p_hi == p_lo else round((HISTOGRAM_LEVELS - 1) * (v - p_lo) / (p_hi - p_lo))
        total += stretched
        total_sq += stretched * stretched
        kept += 1

    mean = total / kept if kept else 0.0
    variance = (total_sq / kept - mean * mean) if kept else 0.0
    stddev = variance**0.5 if variance > 0 else 0.0

    return StretchResult(p_lo=p_lo, p_hi=p_hi, clipped_count=clipped_count, mean=mean, stddev=stddev)
