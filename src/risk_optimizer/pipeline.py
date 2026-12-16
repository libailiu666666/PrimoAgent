"""Risk overlay pipeline: R0 / R1 / R2 / R3 / fixed-exposure (P5A).

The overlay is a pure function of (base target, trailing returns, current
holdings, mode) so it can be tested in isolation and, in P5B, wired into the
frozen ``run_p3_backtest`` engine as the ``target_weights_fn``.

Modes (frozen in ``constants.MODES``):

- ``r0``  — raw portfolio, no risk control (must reproduce P3 B1/W0 exactly).
- ``r1``  — volatility targeting only.
- ``r2``  — turnover control only.
- ``r3``  — volatility targeting, then turnover control.
- ``fixed_exposure`` — constant stock exposure scaled from the calibration-mean
  R1 exposure (frozen per fold; never fitted on test data).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .constants import (
    CASH_KEY,
    FIXED_EXPOSURE,
    MODES,
    R0,
    R1,
    R2,
    R3,
    TARGET_VOL,
    TURNOVER_BUDGET,
)
from .targeting import apply_volatility_target
from .turnover import apply_turnover_control
from .weights import stock_sum, with_cash

FLAG_RISK_TARGET_NOT_REACHED = "risk_target_not_reached"


def _normalize_current(current_weights):
    """Coerce the current holdings into a full vector (stocks + cash)."""
    if not current_weights:
        return {CASH_KEY: 1.0}
    cur = dict(current_weights)
    if CASH_KEY not in cur:
        cur[CASH_KEY] = 1.0 - stock_sum(cur)
    return cur


@dataclass
class RiskDecision:
    """One rebalance decision with the full diagnostic chain (Section 6)."""

    mode: str
    original_weights: Dict[str, float]
    final_weights: Dict[str, float] = field(default_factory=dict)
    final_stock_exposure: float = 0.0
    estimated_vol: Optional[float] = None
    vol_scale_k: Optional[float] = None
    n_returns: int = 0
    vol_reason: str = ""
    risk_adjusted_weights: Dict[str, float] = field(default_factory=dict)
    turnover: Optional[float] = None
    turnover_eta: Optional[float] = None
    turnover_controlled: bool = False
    first_build: bool = False
    fixed_exposure: Optional[float] = None
    flags: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "original_weights": dict(self.original_weights),
            "final_weights": dict(self.final_weights),
            "final_stock_exposure": self.final_stock_exposure,
            "estimated_vol": self.estimated_vol,
            "vol_scale_k": self.vol_scale_k,
            "n_returns": self.n_returns,
            "vol_reason": self.vol_reason,
            "risk_adjusted_weights": dict(self.risk_adjusted_weights),
            "turnover": self.turnover,
            "turnover_eta": self.turnover_eta,
            "turnover_controlled": self.turnover_controlled,
            "first_build": self.first_build,
            "fixed_exposure": self.fixed_exposure,
            "flags": list(self.flags),
        }


def _scale_to_exposure(stock_weights: Dict[str, float], fixed_exposure: float) -> Dict[str, float]:
    """Scale so the stock sum equals ``min(fixed_exposure, current_sum)``."""
    s = stock_sum(stock_weights)
    if s <= 0.0:
        return {}
    k = min(1.0, fixed_exposure / s)
    return {sym: float(w) * k for sym, w in stock_weights.items()}


def apply_risk_overlay(
    stock_weights: Dict[str, float],
    *,
    mode: str = R0,
    returns=None,
    current_weights: Optional[Dict[str, float]] = None,
    target_vol: float = TARGET_VOL,
    turnover_budget: float = TURNOVER_BUDGET,
    fixed_exposure: Optional[float] = None,
) -> RiskDecision:
    """Apply the requested risk overlay and return a full ``RiskDecision``.

    ``returns`` is the trailing portfolio return series for the *original*
    target (R1/R3). ``current_weights`` is the full current-holdings vector
    including cash (R2/R3). ``fixed_exposure`` is required for the
    ``fixed_exposure`` mode.
    """
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")

    decision = RiskDecision(mode=mode, original_weights=dict(stock_weights))

    if mode == R0:
        decision.final_weights = dict(stock_weights)
        decision.final_stock_exposure = stock_sum(stock_weights)
        return decision

    if mode == R1:
        vt = apply_volatility_target(stock_weights, returns, target_vol)
        _record_vol(decision, vt)
        decision.final_weights = vt.risk_adjusted_weights
        decision.final_stock_exposure = vt.stock_exposure
        return decision

    if mode == R2:
        target_full = with_cash(stock_weights)
        cur_full = _normalize_current(current_weights)
        tr = apply_turnover_control(target_full, cur_full, turnover_budget)
        _record_turnover(decision, tr)
        decision.final_weights = tr.final_weights
        decision.final_stock_exposure = tr.stock_exposure
        return decision

    if mode == R3:
        vt = apply_volatility_target(stock_weights, returns, target_vol)
        _record_vol(decision, vt)
        risk_exposure = vt.stock_exposure

        target_full = with_cash(vt.risk_adjusted_weights)
        cur_full = _normalize_current(current_weights)
        tr = apply_turnover_control(target_full, cur_full, turnover_budget)
        _record_turnover(decision, tr)
        decision.final_weights = tr.final_weights
        decision.final_stock_exposure = tr.stock_exposure

        if abs(decision.final_stock_exposure - risk_exposure) > 1e-12:
            decision.flags.append(FLAG_RISK_TARGET_NOT_REACHED)
        return decision

    # FIXED_EXPOSURE
    if fixed_exposure is None:
        raise ValueError("fixed_exposure is required for fixed_exposure mode")
    decision.fixed_exposure = float(fixed_exposure)
    decision.final_weights = _scale_to_exposure(stock_weights, decision.fixed_exposure)
    decision.final_stock_exposure = stock_sum(decision.final_weights)
    return decision


def _record_vol(decision: RiskDecision, vt) -> None:
    decision.estimated_vol = vt.estimated_vol
    decision.vol_scale_k = vt.k
    decision.n_returns = vt.n_returns
    decision.vol_reason = vt.reason
    decision.risk_adjusted_weights = vt.risk_adjusted_weights
    if vt.reason:
        decision.flags.append(vt.reason)


def _record_turnover(decision: RiskDecision, tr) -> None:
    decision.turnover = tr.turnover
    decision.turnover_eta = tr.eta
    decision.turnover_controlled = tr.controlled
    decision.first_build = tr.first_build


def calibration_mean_exposure(exposures) -> float:
    """Mean stock exposure over calibration (frozen for the fixed-exposure arm)."""
    vals = [float(e) for e in exposures if e is not None]
    if not vals:
        raise ValueError("no calibration exposures to average")
    return sum(vals) / len(vals)
