"""Unified offline research entry (P6).

Runs *validated* (base, risk-mode) arms over the frozen walk-forward protocol
and issues one Decision Passport per rebalance decision. This is the single
offline research surface that reuses the frozen P3/P5B modules — it never copies
an algorithm, never mutates a frozen artifact, never touches realtime data, and
never invokes the external LLM. It is deliberately distinct from the old
LangGraph 5-agent application entry in ``src/workflows``.

Only combinations listed in ``research.constants.VALIDATED_MODES`` may run;
anything else is rejected so an unvalidated arm is never reported as validated.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

import pandas as pd

from ..experiments.execution import CostModel
from ..experiments.folds import select_dates
from ..experiments.metrics import attach_returns, compute_metrics
from ..risk_optimizer.constants import FIXED_EXPOSURE
from ..risk_optimizer.p5b_runner import (
    _anchors,
    _base_schedule,
    calibrate_fixed_budgets,
)
from ..risk_optimizer.p5b_execution import run_p5b_backtest
from .constants import BASES, MODES, resolve_validated_combos
from .context import ResearchContext, load_context, resolve_expert_layer, resolve_fusion_layer
from .passport import build_passport, validate_passport


def _fill_by_decision(result, anchor_dates: Set[pd.Timestamp]) -> Dict[pd.Timestamp, list]:
    """Group the fills of one backtest by their decision (trade) date."""
    by_decision: Dict[pd.Timestamp, list] = {}
    for f in result.fills:
        td = pd.Timestamp(f.trade_date).normalize()
        if td in anchor_dates:
            by_decision.setdefault(td, []).append(f)
    return by_decision


def _record(strategy: str, fold_index: int, cost_bps: float, res, initial_capital: float) -> dict:
    metrics = compute_metrics(
        res.equity,
        initial_capital,
        res.total_commission,
        res.total_slippage,
        res.total_turnover,
        n_trades=len(res.fills),
    )
    metrics = attach_returns(metrics, res.equity)
    extra = getattr(res, "cash_ratio", None)
    holdings = getattr(res, "holdings_count", None)
    metrics["avg_cash_ratio"] = (
        float(extra.mean()) if extra is not None and len(extra) else float("nan")
    )
    metrics["avg_holdings_count"] = (
        float(holdings.mean()) if holdings is not None and len(holdings) else float("nan")
    )
    return {
        "strategy": strategy,
        "fold": fold_index,
        "cost_bps": float(cost_bps),
        "metrics": {k: v for k, v in metrics.items() if not k.startswith("_")},
        "_returns": metrics.get("_returns"),
    }


def _anchor_map(ctx: ResearchContext, fold_index: int) -> Dict[pd.Timestamp, int]:
    """Map a test anchor date -> anchor_id for one fold."""
    out: Dict[pd.Timestamp, int] = {}
    for a in _anchors(ctx.weights, fold_index, "test"):
        out[a["anchor_date"]] = int(a["anchor_id"])
    return out


def run_unified_research(
    *,
    ctx: Optional[ResearchContext] = None,
    bases: Optional[List[str]] = None,
    modes: Optional[List[str]] = None,
    folds: Optional[List[int]] = None,
    cost_grid: Tuple[float, ...] = (0.0, 10.0, 20.0, 50.0),
    slippage_bps: float = 0.0,
    initial_capital: float = 100000.0,
    target_vol: float = 0.15,
    turnover_budget: float = 0.20,
    start_date=None,
    end_date=None,
    emit_passports: bool = True,
) -> dict:
    """Run the validated arms and return results + passports (no file I/O)."""
    if ctx is None:
        ctx = load_context()

    bases = list(bases) if bases is not None else list(BASES)
    modes = list(modes) if modes is not None else list(MODES)
    combos = resolve_validated_combos(bases, modes)

    if folds is None:
        folds = [f.index for f in ctx.folds]
    fold_set = [f for f in ctx.folds if f.index in folds]

    # Fixed-exposure budget (calibration-mean R1), reused from P5B.
    fixed_budgets = calibrate_fixed_budgets(
        UniverseAdapter(ctx), ctx.weights, ctx.evaluation, fold_set, target_vol
    )

    results: List[dict] = []
    equity: Dict[str, pd.Series] = {}
    fills: Dict[str, list] = {}
    passports: List[dict] = []
    validation_problems: List[str] = []

    for fold in fold_set:
        test_dates = select_dates(ctx.dates, fold.test_start, fold.test_end)
        if start_date is not None:
            test_dates = [d for d in test_dates if d >= pd.Timestamp(start_date).normalize()]
        if end_date is not None:
            test_dates = [d for d in test_dates if d <= pd.Timestamp(end_date).normalize()]
        if not test_dates:
            continue

        anchors = _anchors(ctx.weights, fold.index, "test")
        anchor_dates = {a["anchor_date"] for a in anchors}
        rebalance_dates = {
            a["anchor_date"] for a in anchors if a["anchor_date"] in set(test_dates)
        }
        if not rebalance_dates:
            continue

        anchor_id_by_date = _anchor_map(ctx, fold.index)

        for base in sorted({b for b, _ in combos}):
            schedule = _base_schedule(
                base, fold.index, anchors, ctx.symbols, ctx.expert_index, ctx.weight_index
            )
            fn = lambda d, sched=schedule: sched.get(d, {})

            for mode in sorted({m for _, m in combos}):
                if (base, mode) not in combos:
                    continue
                strategy = f"{base}_{mode}"
                fixed_exposure = (
                    fixed_budgets[(base, fold.index)] if mode == FIXED_EXPOSURE else None
                )
                for cost_bps in cost_grid:
                    cost = CostModel(
                        initial_capital=initial_capital,
                        commission_bps=float(cost_bps),
                        slippage_bps=float(slippage_bps),
                    )
                    res, decisions = run_p5b_backtest(
                        strategy, test_dates, ctx.prices, ctx.closes, cost,
                        rebalance_dates, fn, mode=mode, fold_index=fold.index,
                        target_vol=target_vol, turnover_budget=turnover_budget,
                        fixed_exposure=fixed_exposure,
                    )
                    key = f"{strategy}_fold{fold.index}_cost{int(cost_bps)}"
                    results.append(_record(strategy, fold.index, cost_bps, res, initial_capital))
                    equity[key] = res.equity
                    fills[key] = [f.as_dict() for f in res.fills]

                    if emit_passports:
                        by_decision = _fill_by_decision(res, anchor_dates)
                        for dec in decisions:
                            anchor_date = pd.Timestamp(dec["anchor_date"]).normalize()
                            anchor_id = anchor_id_by_date.get(anchor_date)
                            if anchor_id is None:
                                continue
                            expert_layer = resolve_expert_layer(ctx, anchor_id, anchor_date)
                            fusion_layer = resolve_fusion_layer(
                                ctx, base, fold.index, anchor_id, anchor_date
                            )
                            p = build_passport(
                                base=base,
                                mode=mode,
                                fold_id=fold.index,
                                anchor_id=anchor_id,
                                anchor_date=anchor_date,
                                decision=dec,
                                fills=by_decision.get(anchor_date, []),
                                expert_layer=expert_layer,
                                fusion_layer=fusion_layer,
                                ctx=ctx,
                                cost_bps=cost_bps,
                            )
                            problems = validate_passport(p)
                            if problems:
                                validation_problems.extend(
                                    [f"{key}@{anchor_date.date()}: {prob}" for prob in problems]
                                )
                            passports.append(p)

    return {
        "combos": combos,
        "results": results,
        "equity": equity,
        "fills": fills,
        "passports": passports,
        "validation_problems": validation_problems,
        "n_passports": len(passports),
        "fixed_budgets": {f"{b}_fold{f}": v for (b, f), v in fixed_budgets.items()},
        "data_version": ctx.data_version,
        "config_hash": ctx.config_hash,
    }


class UniverseAdapter:
    """Thin adapter exposing the price panel in the shape ``calibrate_fixed_budgets`` expects."""

    def __init__(self, ctx: ResearchContext):
        self.symbols = ctx.symbols
        self.prices = ctx.prices
        self.dates = ctx.dates
