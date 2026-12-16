"""P3 cash-safe execution engine (long-only, no leverage, T close -> T+1 open).

Reuses the frozen Gate 2 ``CostModel`` / ``Fill`` dataclasses and the causal
``feature_as_of <= signal_generated_at < execution_at`` invariant, but adds the
two things P3 requires that the Gate 2 baselines did not:

1. explicit 5-trading-day rebalance anchors (a set of decision dates), and
2. cash safety — a rebalance never drives cash negative (no implicit leverage):
   when the target would overspend available cash after costs, the whole target
   is scaled down proportionally so the post-trade cash is non-negative.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set

import pandas as pd

from ..data.contracts import close_time_utc, open_time_utc, validate_causal_order
from ..experiments.execution import CostModel, Fill


@dataclass
class P3BacktestResult:
    strategy: str
    fold_index: int
    equity: pd.Series
    cash_ratio: pd.Series
    holdings_count: pd.Series
    fills: List[Fill] = field(default_factory=list)
    total_commission: float = 0.0
    total_slippage: float = 0.0
    total_turnover: float = 0.0


def _clip_weights(weights: Dict[str, float], investable: float) -> Dict[str, float]:
    clipped = {s: max(0.0, float(w)) for s, w in (weights or {}).items() if w and w > 0}
    total = sum(clipped.values())
    if total <= 0:
        return {}
    if total <= investable:
        return clipped
    scale = investable / total
    return {s: v * scale for s, v in clipped.items()}


def _cash_safe_rebalance(
    weights: Dict[str, float],
    open_px: Dict[str, float],
    cash: float,
    shares: Dict[str, float],
    investable: float,
    commission_rate: float,
    slippage_rate: float,
    decision_date: pd.Timestamp,
    execution_date: pd.Timestamp,
):
    """Execute target weights at the execution-day open without negative cash.

    Returns ``(shares, cash, fills, commission, slippage, turnover)``.
    """
    w = _clip_weights(weights, investable)
    symbols = sorted(open_px)
    rate = commission_rate + slippage_rate
    value = cash + sum(shares.get(s, 0.0) * open_px.get(s, 0.0) for s in symbols)

    feature_as_of = close_time_utc(decision_date)
    signal_generated_at = close_time_utc(decision_date)
    execution_at = open_time_utc(execution_date)
    validate_causal_order(feature_as_of, signal_generated_at, execution_at)

    if value <= 0 or not w:
        # Full liquidation to cash (100% cash target or empty account).
        lam = 0.0
    else:
        target_notional = {s: w.get(s, 0.0) * value for s in symbols}
        holding = {s: shares.get(s, 0.0) * open_px.get(s, 0.0) for s in symbols}

        def cash_after(lam: float) -> float:
            buys = 0.0
            sells = 0.0
            for s in symbols:
                t = lam * target_notional.get(s, 0.0)
                h = holding.get(s, 0.0)
                if t > h:
                    buys += t - h
                else:
                    sells += h - t
            cost = (buys + sells) * rate
            return cash + sells - buys - cost

        if cash_after(1.0) >= 0.0:
            lam = 1.0
        else:
            lo, hi = 0.0, 1.0
            for _ in range(80):
                mid = (lo + hi) / 2.0
                if cash_after(mid) >= 0.0:
                    lo = mid
                else:
                    hi = mid
            lam = lo

    fills: List[Fill] = []
    comm_total = 0.0
    slip_total = 0.0
    turnover = 0.0

    for s in symbols:
        px = open_px[s]
        if px <= 0:
            continue
        target_shares = lam * w.get(s, 0.0) * value / px
        cur = shares.get(s, 0.0)
        delta = target_shares - cur
        if abs(delta) < 1e-9:
            continue

        direction = "BUY" if delta > 0 else "SELL"
        qty = abs(delta)
        gross = qty * px
        slip = gross * slippage_rate
        comm = gross * commission_rate
        turnover += gross
        comm_total += comm
        slip_total += slip

        if direction == "BUY":
            cash -= gross + slip + comm
        else:
            cash += gross - slip - comm
        shares[s] = target_shares

        fills.append(
            Fill(
                symbol=s,
                trade_date=pd.Timestamp(decision_date),
                execution_date=pd.Timestamp(execution_date),
                feature_as_of=feature_as_of,
                signal_generated_at=signal_generated_at,
                execution_at=execution_at,
                direction=direction,
                qty=qty,
                fill_price=px,
                notional=gross,
                commission=comm,
                slippage=slip,
            )
        )

    return shares, cash, fills, comm_total, slip_total, turnover


def run_p3_backtest(
    strategy_name: str,
    dates: Iterable[pd.Timestamp],
    prices: Dict[str, pd.DataFrame],
    costs: CostModel,
    rebalance_dates: Set[pd.Timestamp],
    target_weights_fn,
    fold_index: int = 0,
) -> P3BacktestResult:
    """Run one strategy over ``dates``, rebalancing only at ``rebalance_dates``.

    ``target_weights_fn(date)`` returns a long-only ``{symbol: weight}`` target
    formed at that date's close; it is executed at the next trading day's open.
    Between anchors positions drift with no active rebalancing.
    """
    dates = [pd.Timestamp(d).normalize() for d in dates]
    symbols = sorted(prices)
    shares: Dict[str, float] = {s: 0.0 for s in symbols}
    cash = costs.initial_capital
    investable = costs.investable_fraction
    commission_rate = costs.commission_rate
    slippage_rate = costs.slippage_rate
    rebalance = {pd.Timestamp(d).normalize() for d in rebalance_dates}

    fills: List[Fill] = []
    total_commission = 0.0
    total_slippage = 0.0
    total_turnover = 0.0

    equity_dates: List[pd.Timestamp] = []
    equity_vals: List[float] = []
    cash_ratio_vals: List[float] = []
    holdings_vals: List[int] = []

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

        v = cash + sum(shares[s] * close_px.get(s, 0.0) for s in symbols)
        equity_dates.append(d)
        equity_vals.append(v)
        cash_ratio_vals.append(cash / v if v > 0 else 0.0)
        holdings_vals.append(int(sum(1 for s in symbols if shares.get(s, 0.0) > 0)))

        if d in rebalance:
            pending_weights = target_weights_fn(d)
            pending_decision_date = d

    idx = pd.DatetimeIndex(equity_dates, name="date")
    return P3BacktestResult(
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
