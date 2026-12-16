"""Long-only weight-vector helpers (stocks + explicit cash).

A *stock-only* vector maps ``symbol -> weight`` (cash is implicit as
``1 - sum(stock weights)``). A *full* vector additionally carries the explicit
``CASH`` key and sums to exactly 1. The overlay works on full vectors so cash is
part of the turnover L1 distance; the execution engine consumes stock-only
vectors.
"""
from __future__ import annotations

from typing import Dict, Mapping

from .constants import CASH_KEY


def with_cash(stock_weights: Mapping[str, float]) -> Dict[str, float]:
    """Return a full vector ``{symbol: w, CASH: 1 - sum(w)}``."""
    stocks = {
        s: float(w) for s, w in (stock_weights or {}).items() if w and w > 0
    }
    total = sum(stocks.values())
    if total < 0.0 or total > 1.0 + 1e-9:
        raise ValueError(f"stock weights sum to {total}, must be in [0, 1]")
    out = dict(stocks)
    out[CASH_KEY] = 1.0 - total
    return out


def stock_only(full_weights: Mapping[str, float]) -> Dict[str, float]:
    """Strip the CASH key, returning positive stock weights only."""
    return {
        s: float(w)
        for s, w in (full_weights or {}).items()
        if s != CASH_KEY and w > 0
    }


def stock_sum(weights: Mapping[str, float]) -> float:
    """Sum of non-cash weights (the invested fraction)."""
    return sum(w for s, w in (weights or {}).items() if s != CASH_KEY)


def validate_long_only(full_weights: Mapping[str, float], tol: float = 1e-9) -> None:
    """Assert non-negative, finite weights summing to 1 (no leverage)."""
    total = 0.0
    for s, w in (full_weights or {}).items():
        if w < -tol:
            raise ValueError(f"negative weight {s}={w}")
        if w != w or w in (float("inf"), float("-inf")):
            raise ValueError(f"non-finite weight {s}={w}")
        total += w
    if abs(total - 1.0) > tol:
        raise ValueError(f"weights sum to {total}, must be 1.0")
