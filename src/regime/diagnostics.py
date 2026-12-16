"""Diagnostics for the regime detector (Gate 3A).

All distribution / duration / transition / post-hoc statistics here are
*sanity checks*. The post-hoc forward returns and realized volatility use
future data by construction and are therefore kept strictly out of the
detector; they never feed the classification.
"""
from __future__ import annotations

from typing import Dict, List

import numpy as np
import pandas as pd

TRADING_DAYS = 252
REGIMES = ["Bull", "Neutral", "Bear"]


def _runs(regimes: pd.Series) -> List[tuple]:
    """Yield (regime, start, end, length) for each contiguous run."""
    if regimes.empty:
        return []
    runs = []
    idx = regimes.index
    cur = regimes.iloc[0]
    start_i = 0
    for i in range(1, len(regimes)):
        if regimes.iloc[i] != cur:
            runs.append((cur, idx[start_i], idx[i - 1], i - start_i))
            cur = regimes.iloc[i]
            start_i = i
    runs.append((cur, idx[start_i], idx[-1], len(regimes) - start_i))
    return runs


def distribution(regimes: pd.Series) -> Dict[str, dict]:
    """Count and percentage of days in each regime."""
    n = len(regimes)
    out = {}
    for r in REGIMES:
        c = int((regimes == r).sum())
        out[r] = {"days": c, "pct": round(100.0 * c / n, 2) if n else 0.0}
    out["total"] = n
    return out


def durations(regimes: pd.Series) -> Dict[str, dict]:
    """Number of runs and mean duration per regime."""
    runs = _runs(regimes)
    by = {r: [] for r in REGIMES}
    for regime, _s, _e, length in runs:
        by[regime].append(length)
    out = {}
    for r in REGIMES:
        lens = by[r]
        out[r] = {
            "runs": len(lens),
            "mean_duration": round(float(np.mean(lens)), 2) if lens else 0.0,
            "max_duration": int(max(lens)) if lens else 0,
        }
    return out


def transitions(regimes: pd.Series) -> int:
    """Number of regime switches across the series."""
    if len(regimes) < 2:
        return 0
    return int((regimes.iloc[1:] != regimes.iloc[:-1].to_numpy()).sum())


def posthoc_returns(regimes: pd.Series, spy_close: pd.Series) -> Dict[str, dict]:
    """Per-regime forward 5/20-day SPY returns and realized volatility.

    Purely a sanity check; uses forward (future) returns and is NOT part of the
    classification.
    """
    close = spy_close.reindex(regimes.index)
    daily_ret = close.pct_change()
    fwd5 = close.shift(-5) / close - 1.0
    fwd20 = close.shift(-20) / close - 1.0

    out = {}
    for r in REGIMES:
        mask = (regimes == r).to_numpy()
        r_daily = daily_ret[mask].dropna()
        r_fwd5 = fwd5[mask].dropna()
        r_fwd20 = fwd20[mask].dropna()
        realized_vol = (
            float(r_daily.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(r_daily) > 1 else 0.0
        )
        out[r] = {
            "days": int(mask.sum()),
            "fwd_5d_return_pct": round(float(r_fwd5.mean()) * 100, 2) if len(r_fwd5) else None,
            "fwd_20d_return_pct": round(float(r_fwd20.mean()) * 100, 2) if len(r_fwd20) else None,
            "realized_vol_ann_pct": round(realized_vol * 100, 2),
        }
    return out


def notable_periods(regimes: pd.Series, top_n: int = 5) -> List[dict]:
    """Longest contiguous span of *each* regime, for manual inspection.

    Returns up to one period per regime (Bull / Neutral / Bear) so a typical
    market period of each kind is surfaced, ordered by start date.
    """
    runs = _runs(regimes)
    longest_by_regime: Dict[str, tuple] = {}
    for regime, s, e, length in runs:
        if regime not in longest_by_regime or length > longest_by_regime[regime][3]:
            longest_by_regime[regime] = (regime, s, e, length)

    out = []
    for regime in REGIMES:
        if regime in longest_by_regime:
            _, s, e, length = longest_by_regime[regime]
            out.append(
                {
                    "regime": regime,
                    "start": s.date().isoformat(),
                    "end": e.date().isoformat(),
                    "days": length,
                }
            )
    return out[:top_n]
