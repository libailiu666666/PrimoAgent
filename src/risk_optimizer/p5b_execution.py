"""P5B risk-overlay execution engine (T close -> T+1 open).

Mirrors the frozen ``run_p3_backtest`` engine exactly in execution semantics —
same cash-safe rebalance primitive, same fill/causal invariant, same long-only
no-leverage bookkeeping — but injects the Risk Optimizer between the base target
and execution:

* the base target (B1 or W0 stock weights) is formed at the decision close;
* the *actual* account holdings (shares marked at close + cash) are captured at
  the same close and supplied as ``current_weights``, so turnover control blends
  toward the real book rather than the previous target;
* trailing portfolio returns for the base target are computed point-in-time
  (R1/R3 only, never reading the execution day or any future bar);
* ``apply_risk_overlay`` produces the final stock weights, which are executed at
  the next open with the identical cash-safe logic P3 uses.

For ``r0`` the overlay is a pure passthrough, so this engine reproduces
``run_p3_backtest`` bit-for-bit (validated by the P5B R0 gate).
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Set, Tuple

import pandas as pd

from ..experiments.execution import CostModel
from ..fusion.p3_execution import P3BacktestResult, _cash_safe_rebalance
from .constants import CASH_KEY, R1, R3
from .history import portfolio_return_series
from .pipeline import RiskDecision, apply_risk_overlay
from .weights import stock_sum


def _actual_holdings(
    shares: Dict[str, float],
    cash: float,
    close_px: Dict[str, float],
    symbols: List[str],
    value: float,
) -> Dict[str, float]:
    """Full weight vector (stocks + cash) of the actual book at the close."""
    cur: Dict[str, float] = {}
    if value > 0.0:
        for s in symbols:
            sh = shares.get(s, 0.0)
            if sh > 0.0:
                cur[s] = sh * close_px.get(s, 0.0) / value
        cur[CASH_KEY] = cash / value
    else:
        cur[CASH_KEY] = 1.0
    return cur


def _decision_record(
    d: pd.Timestamp, decision: RiskDecision, missing: List[str]
) -> dict:
    rec = decision.as_dict()
    rec["anchor_date"] = pd.Timestamp(d).date().isoformat()
    rec["base_stock_exposure"] = stock_sum(decision.original_weights)
    rec["missing_symbols"] = list(missing)
    return rec


def run_p5b_backtest(
    strategy_name: str,
    dates: Iterable[pd.Timestamp],
    prices: Dict[str, pd.DataFrame],
    closes: pd.DataFrame,
    costs: CostModel,
    rebalance_dates: Set[pd.Timestamp],
    base_target_fn,
    *,
    mode: str,
    fold_index: int = 0,
    target_vol: float = 0.15,
    turnover_budget: float = 0.20,
    fixed_exposure: Optional[float] = None,
) -> Tuple[P3BacktestResult, List[dict]]:
    """Run one (base, mode) arm; return ``(result, risk_decisions)``.

    ``base_target_fn(date)`` returns the base stock target (B1 or W0) formed at
    that date's close. The overlay consumes the base target, the point-in-time
    trailing returns (R1/R3), and the actual account holdings captured at the
    same close (R2/R3); the final stock weights are then executed at the next
    trading day's open with the identical cash-safe logic as P3.
    """
    dates = [pd.Timestamp(d).normalize() for d in dates]
    symbols = sorted(prices)
    shares: Dict[str, float] = {s: 0.0 for s in symbols}
    cash = costs.initial_capital
    investable = costs.investable_fraction
    commission_rate = costs.commission_rate
    slippage_rate = costs.slippage_rate
    rebalance = {pd.Timestamp(d).normalize() for d in rebalance_dates}

    fills: List = []
    total_commission = 0.0
    total_slippage = 0.0
    total_turnover = 0.0

    equity_dates: List[pd.Timestamp] = []
    equity_vals: List[float] = []
    cash_ratio_vals: List[float] = []
    holdings_vals: List[int] = []
    decisions: List[dict] = []

    need_returns = mode in (R1, R3)

    pending_weights: Optional[Dict[str, float]] = None
    pending_decision_date: Optional[pd.Timestamp] = None

    for d in dates:
        open_px = {s: float(prices[s].loc[d, "open"]) for s in symbols}
        close_px = {s: float(prices[s].loc[d, "close"]) for s in symbols}

        if pending_weights is not None:
            shares, cash, new_fills, comm, slip, turnover = _cash_safe_rebalance(
                pending_weights,
                open_px,
                cash,
                shares,
                investable,
                commission_rate,
                slippage_rate,
                pending_decision_date,
                d,
            )
            fills.extend(new_fills)
            total_commission += comm
            total_slippage += slip
            total_turnover += turnover
            pending_weights = None
            pending_decision_date = None

        value = cash + sum(shares[s] * close_px.get(s, 0.0) for s in symbols)
        equity_dates.append(d)
        equity_vals.append(value)
        cash_ratio_vals.append(cash / value if value > 0 else 0.0)
        holdings_vals.append(int(sum(1 for s in symbols if shares.get(s, 0.0) > 0)))

        if d in rebalance:
            base = base_target_fn(d)
            returns = None
            missing: List[str] = []
            if need_returns:
                returns, missing = portfolio_return_series(base, closes, d)
            current_full = _actual_holdings(shares, cash, close_px, symbols, value)
            decision = apply_risk_overlay(
                base,
                mode=mode,
                returns=returns,
                current_weights=current_full,
                target_vol=target_vol,
                turnover_budget=turnover_budget,
                fixed_exposure=fixed_exposure,
            )
            pending_weights = decision.final_weights
            pending_decision_date = d
            decisions.append(_decision_record(d, decision, missing))

    idx = pd.DatetimeIndex(equity_dates, name="date")
    result = P3BacktestResult(
        strategy=strategy_name,
        fold_index=fold_index,
        equity=pd.Series(equity_vals, index=idx),
        cash_ratio=pd.Series(cash_ratio_vals, index=idx),
        holdings_count=pd.Series(holdings_vals, index=idx),
        fills=fills,
        total_commission=total_commission,
        total_slippage=total_slippage,
        total_turnover=total_turnover,
    )
    return result, decisions
