"""Risk Optimizer v1 (P5A) — portfolio risk and turnover controls.

Long-only overlay applied to a base target portfolio (B1 or W0) before
execution. Pure, deterministic, and point-in-time safe: the volatility estimate
uses only trailing daily returns up to the decision date's close, and turnover
control blends toward the current holdings captured at the same close.

Public surface (used by P5B and the tests):

- ``apply_risk_overlay`` — dispatch R0/R1/R2/R3/fixed-exposure.
- ``estimate_volatility`` / ``vol_target_scale`` / ``apply_volatility_target``.
- ``one_sided_turnover`` / ``turnover_eta`` / ``apply_turnover_control``.
- ``portfolio_return_series`` — trailing portfolio returns from price closes.
- ``calibration_mean_exposure`` — fold-level fixed-exposure budget.
- ``RiskDecision`` / ``VolTargetResult`` / ``TurnoverResult`` — diagnostics.
"""
from __future__ import annotations

from .constants import (
    CASH_KEY,
    FALLBACK_INSUFFICIENT,
    FALLBACK_INVALID,
    FALLBACK_MISSING,
    FIXED_EXPOSURE,
    MIN_VOL_RETURNS,
    MODES,
    R0,
    R1,
    R2,
    R3,
    TARGET_VOL,
    TRADING_DAYS,
    TURNOVER_BUDGET,
    VOL_WINDOW,
)
from .history import portfolio_return_series
from .pipeline import (
    FLAG_RISK_TARGET_NOT_REACHED,
    RiskDecision,
    apply_risk_overlay,
    calibration_mean_exposure,
)
from .targeting import (
    VolTargetResult,
    apply_volatility_target,
    estimate_volatility,
    scale_stock_weights,
    vol_target_scale,
)
from .turnover import (
    TurnoverResult,
    apply_turnover_control,
    blend,
    one_sided_turnover,
    turnover_eta,
)
from .weights import stock_only, stock_sum, validate_long_only, with_cash

__all__ = [
    "CASH_KEY",
    "FALLBACK_INSUFFICIENT",
    "FALLBACK_INVALID",
    "FALLBACK_MISSING",
    "FIXED_EXPOSURE",
    "FLAG_RISK_TARGET_NOT_REACHED",
    "MIN_VOL_RETURNS",
    "MODES",
    "R0",
    "R1",
    "R2",
    "R3",
    "RiskDecision",
    "TARGET_VOL",
    "TRADING_DAYS",
    "TURNOVER_BUDGET",
    "TurnoverResult",
    "VOL_WINDOW",
    "VolTargetResult",
    "apply_risk_overlay",
    "apply_turnover_control",
    "apply_volatility_target",
    "blend",
    "calibration_mean_exposure",
    "estimate_volatility",
    "one_sided_turnover",
    "portfolio_return_series",
    "scale_stock_weights",
    "stock_only",
    "stock_sum",
    "turnover_eta",
    "validate_long_only",
    "vol_target_scale",
    "with_cash",
]
