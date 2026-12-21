"""Hand-written statistics: Wilson interval, exact McNemar, pass^k, majority vote."""

from __future__ import annotations

from math import comb, sqrt


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (centre - margin) / denom), min(1.0, (centre + margin) / denom))


def mcnemar_exact(x_only: int, y_only: int) -> float:
    """Two-sided exact McNemar p-value from the two discordant counts."""
    n = x_only + y_only
    if n == 0:
        return 1.0
    tail = sum(comb(n, i) for i in range(min(x_only, y_only) + 1))
    return min(1.0, 2 * tail / 2**n)


def pass_k(outcomes: list[bool], k: int) -> bool:
    """pass^k: every one of exactly k runs succeeded."""
    return len(outcomes) == k and all(outcomes)


def majority(outcomes: list[bool]) -> bool | None:
    """Majority of valid runs; None when there are no valid runs (task excluded)."""
    if not outcomes:
        return None
    return sum(outcomes) * 2 > len(outcomes)


def intervals_overlap(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]
