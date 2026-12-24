"""Deterministic rules for paired samples. No database connections required."""

from __future__ import annotations

from statistics import median

from .config import Thresholds


def mad(values: list[float]) -> float:
    """Median absolute deviation, in the original measurement units."""
    center = median(values)
    return median(abs(value - center) for value in values)


def latency(base: list[float], candidate: list[float], limits: Thresholds) -> dict:
    """Compare medians and check whether a majority of matched pairs agrees."""
    if not base or len(base) != len(candidate):
        raise ValueError("Expected at least one complete pair of timings")

    def crosses(before, after):
        delta = after - before
        return delta >= limits.latency_ms and delta * 100 >= limits.latency_percent * before

    times = {"base": median(base), "candidate": median(candidate)}
    spread = {"base": mad(base), "candidate": mad(candidate)}
    reasons = []
    for side, center in times.items():
        # A few microseconds can be a large percentage on an indexed lookup.
        if (
            spread[side] >= limits.min_mad_ms
            and spread[side] * 100 > limits.max_mad_percent * center
        ):
            reasons.append(f"{side} timings vary too much")

    crossed = crosses(times["base"], times["candidate"])
    votes = sum(crosses(before, after) for before, after in zip(base, candidate))
    support = votes if crossed else len(base) - votes
    if support * 2 <= len(base):
        reasons.append("no majority of pairs agrees with the median verdict")

    return {
        "median_ms": times,
        "delta_ms": times["candidate"] - times["base"],
        "mad_ms": spread,
        "pairs_over_threshold": votes,
        "noise_reasons": reasons,
        "regression": crossed and not reasons,
    }
