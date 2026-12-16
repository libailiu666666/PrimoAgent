"""R1 volatility targeting.

Scale the original target portfolio toward a fixed annualized volatility target
by de-levering into cash when the trailing estimate exceeds the target. Cash
earns zero, so scaling stock weights down by ``k`` and letting cash absorb the
remainder lowers both expected return and volatility. ``k`` is capped at 1 so
the overlay can never add leverage.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd

from .constants import (
    FALLBACK_INSUFFICIENT,
    FALLBACK_INVALID,
    MIN_VOL_RETURNS,
    TARGET_VOL,
    TRADING_DAYS,
)


def estimate_volatility(
    returns,
    min_samples: int = MIN_VOL_RETURNS,
    trading_days: int = TRADING_DAYS,
) -> Tuple[Optional[float], int, str]:
    """Annualize a trailing return series; return ``(vol, n, reason)``.

    ``reason`` is empty on success, or ``FALLBACK_INSUFFICIENT`` /
    ``FALLBACK_INVALID``. A missing/empty series (or too few valid returns) is
    *never* treated as zero volatility.
    """
    r = pd.Series(returns).dropna() if returns is not None else pd.Series(dtype=float)
    n = int(len(r))
    if n < min_samples:
        return None, n, FALLBACK_INSUFFICIENT
    std = float(r.std(ddof=1))
    if not np.isfinite(std) or std <= 0.0:
        return None, n, FALLBACK_INVALID
    return std * np.sqrt(trading_days), n, ""


def vol_target_scale(estimated_vol: Optional[float], target_vol: float = TARGET_VOL) -> float:
    """Risk-scaling factor ``k = min(1, target_vol / estimated_vol)``."""
    if estimated_vol is None or not np.isfinite(estimated_vol) or estimated_vol <= 0.0:
        return 1.0
    return min(1.0, target_vol / estimated_vol)


def scale_stock_weights(stock_weights: Dict[str, float], k: float) -> Dict[str, float]:
    """``x_risk[s] = k * x_original[s]``; cash absorbs the remainder."""
    return {s: float(w) * k for s, w in (stock_weights or {}).items()}


@dataclass
class VolTargetResult:
    estimated_vol: Optional[float]
    n_returns: int
    reason: str
    k: float
    risk_adjusted_weights: Dict[str, float]  # stock-only
    stock_exposure: float

    def as_dict(self) -> dict:
        return {
            "estimated_vol": self.estimated_vol,
            "n_returns": self.n_returns,
            "reason": self.reason,
            "k": self.k,
            "risk_adjusted_weights": dict(self.risk_adjusted_weights),
            "stock_exposure": self.stock_exposure,
        }


def apply_volatility_target(
    stock_weights: Dict[str, float],
    returns,
    target_vol: float = TARGET_VOL,
    min_samples: int = MIN_VOL_RETURNS,
) -> VolTargetResult:
    """Full R1: estimate vol, compute ``k``, scale stock weights into cash.

    When the estimate is unavailable (insufficient / invalid), the conservative
    fallback is ``k = 1.0`` (keep the original target unchanged) with the reason
    recorded — the overlay never de-levers on a fabricated estimate and never
    interprets missing data as zero volatility.
    """
    est, n, reason = estimate_volatility(returns, min_samples)
    k = vol_target_scale(est, target_vol)
    risk = scale_stock_weights(stock_weights, k)
    return VolTargetResult(
        estimated_vol=est,
        n_returns=n,
        reason=reason,
        k=k,
        risk_adjusted_weights=risk,
        stock_exposure=sum(risk.values()),
    )
