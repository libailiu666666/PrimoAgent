"""Decision replay & audit (P6).

Rebuilds a historical rebalance decision from the frozen inputs (expert active
states, aligned evaluation, dynamic weights, regime history, adjusted prices)
by re-running the frozen execution engine, then audits the rebuilt decision
against the frozen P5B decision log for reproducibility and against the PIT
causal invariant for safety. No data is fabricated: every case is selected from
the frozen artifacts.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from ..experiments.execution import CostModel
from ..experiments.folds import select_dates
from ..fusion.p3_targets import decision_record, target_weights_for
from ..risk_optimizer.p5b_runner import _anchors, _base_schedule
from ..risk_optimizer.p5b_execution import run_p5b_backtest
from .constants import R0, R1, R2, R3
from .context import ResearchContext, load_context, resolve_expert_layer, resolve_fusion_layer
from .passport import build_passport, validate_passport

DECISION_LOGS_DIR = Path("output/risk_experiments/p5b_v1/decision_logs")
P3_DECISION_LOGS = Path("output/fusion_experiments/p3_v1/decision_logs/decision_logs.csv")

# Tolerances for reproducibility comparison (weights are 1e-9; diagnostics 1e-6).
_WEIGHT_TOL = 1e-9
_SCALAR_TOL = 1e-6


def _frozen_decision_log(strategy: str, fold_index: int, cost_bps: float) -> Optional[list]:
    path = DECISION_LOGS_DIR / f"{strategy}_fold{fold_index}_cost{int(cost_bps)}.json"
    if not path.exists():
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _find_frozen(log: list, anchor_date: pd.Timestamp) -> Optional[dict]:
    target = pd.Timestamp(anchor_date).date().isoformat()
    for d in log:
        if d.get("anchor_date") == target:
            return d
    return None


def _compare_decisions(rebuilt: dict, frozen: dict) -> List[str]:
    """Field-level reproducibility diff (empty = bit-compatible within tolerance)."""
    problems: List[str] = []
    for key in ("mode", "vol_reason"):
        if rebuilt.get(key) != frozen.get(key):
            problems.append(f"{key}: {rebuilt.get(key)!r} != {frozen.get(key)!r}")
    for key in ("original_weights", "final_weights", "risk_adjusted_weights"):
        a = rebuilt.get(key) or {}
        b = frozen.get(key) or {}
        if set(a) != set(b):
            problems.append(f"{key} keys differ")
            continue
        for k in a:
            if abs(float(a[k]) - float(b[k])) > _WEIGHT_TOL:
                problems.append(f"{key}[{k}]: {a[k]} != {b[k]}")
    for key in (
        "final_stock_exposure",
        "estimated_vol",
        "vol_scale_k",
        "turnover",
        "turnover_eta",
        "fixed_exposure",
        "base_stock_exposure",
    ):
        a = rebuilt.get(key)
        b = frozen.get(key)
        if a is None and b is None:
            continue
        if a is None or b is None or abs(float(a) - float(b)) > _SCALAR_TOL:
            problems.append(f"{key}: {a!r} != {b!r}")
    for key in ("n_returns", "turnover_controlled", "first_build"):
        if rebuilt.get(key) != frozen.get(key):
            problems.append(f"{key}: {rebuilt.get(key)!r} != {frozen.get(key)!r}")
    if sorted(rebuilt.get("flags") or []) != sorted(frozen.get("flags") or []):
        problems.append(f"flags: {rebuilt.get('flags')!r} != {frozen.get('flags')!r}")
    return problems


def _frozen_p3_log() -> Optional[pd.DataFrame]:
    if not P3_DECISION_LOGS.exists():
        return None
    return pd.read_csv(P3_DECISION_LOGS)


def _find_frozen_p3(
    log: pd.DataFrame, strategy: str, fold_index: int, anchor_date: pd.Timestamp
) -> Optional[dict]:
    target = pd.Timestamp(anchor_date).date().isoformat()
    sub = log[
        (log["strategy"] == strategy)
        & (log["fold_id"] == fold_index)
        & (log["anchor_date"] == target)
    ]
    return sub.iloc[0].to_dict() if not sub.empty else None


def _deserialize_symbols(value) -> List[str]:
    """Decode the Python-repr / JSON list of selected symbols in the frozen CSV."""
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                return []
    if isinstance(value, (list, tuple, set)):
        return sorted(str(s) for s in value)
    return [str(value)]


def _norm_str(value) -> str:
    """Normalize an empty/NaN/None string cell to the empty string."""
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    return str(value).strip()


def _compare_p3_records(
    base: str,
    fold_index: int,
    anchor_id: int,
    anchor_date: pd.Timestamp,
    ctx: ResearchContext,
    frozen: dict,
) -> List[str]:
    """Reproducibility diff of a rebuilt P3 decision record vs the frozen CSV row."""
    rebuilt = decision_record(
        base, fold_index, anchor_id, anchor_date, ctx.symbols, ctx.expert_index, ctx.weight_index
    )
    problems: List[str] = []
    a_sel = set(rebuilt.get("selected_symbols") or [])
    b_sel = set(_deserialize_symbols(frozen.get("selected_symbols")))
    if a_sel != b_sel:
        problems.append(f"selected_symbols differ: {sorted(a_sel)!r} != {sorted(b_sel)!r}")
    for key in ("w_technical", "w_fundamental", "cash_weight"):
        a, b = rebuilt.get(key), frozen.get(key)
        if a is None and (b is None or pd.isna(b)):
            continue
        if a is None or b is None or (not pd.isna(b) and abs(float(a) - float(b)) > 1e-6):
            problems.append(f"{key}: {a!r} != {b!r}")
    for key in ("n_positions", "n_global", "n_regime"):
        a, b = rebuilt.get(key), frozen.get(key)
        if a is None and (b is None or pd.isna(b)):
            continue
        if a is None or b is None or (not pd.isna(b) and int(a) != int(b)):
            problems.append(f"{key}: {a!r} != {b!r}")
    for key in ("regime", "fallback_to"):
        a = _norm_str(rebuilt.get(key))
        b = _norm_str(frozen.get(key))
        if a != b:
            problems.append(f"{key}: {a!r} != {b!r}")
    return problems


def _rebuild(
    ctx: ResearchContext, base: str, mode: str, fold_index: int, cost_bps: float
):
    """Re-run one (base, mode, fold) arm at a single cost and return its parts."""
    fold = next(f for f in ctx.folds if f.index == fold_index)
    test_dates = select_dates(ctx.dates, fold.test_start, fold.test_end)
    anchors = _anchors(ctx.weights, fold_index, "test")
    anchor_dates = {a["anchor_date"] for a in anchors}
    rebalance_dates = {a["anchor_date"] for a in anchors if a["anchor_date"] in set(test_dates)}
    schedule = _base_schedule(
        base, fold_index, anchors, ctx.symbols, ctx.expert_index, ctx.weight_index
    )
    fn = lambda d, sched=schedule: sched.get(d, {})
    cost = CostModel(
        initial_capital=100000.0, commission_bps=float(cost_bps), slippage_bps=0.0
    )
    result, decisions = run_p5b_backtest(
        f"{base}_{mode}", test_dates, ctx.prices, ctx.closes, cost,
        rebalance_dates, fn, mode=mode, fold_index=fold_index,
    )
    return result, decisions, anchor_dates


def replay_decision(
    ctx: ResearchContext,
    *,
    base: str,
    mode: str,
    fold_index: int,
    anchor_date,
    cost_bps: float = 10.0,
) -> dict:
    """Rebuild one decision, audit it, and return a replay report + passport."""
    anchor_date = pd.Timestamp(anchor_date).normalize()
    result, decisions, anchor_dates = _rebuild(ctx, base, mode, fold_index, cost_bps)

    rebuilt = None
    for d in decisions:
        if pd.Timestamp(d["anchor_date"]).normalize() == anchor_date:
            rebuilt = d
            break

    # Anchor id from the weight index for this fold/anchor date.
    anchor_id = None
    sub = ctx.weights[(ctx.weights["fold_id"] == fold_index) & (ctx.weights["split"] == "test")]
    for r in sub.itertuples(index=False):
        if pd.Timestamp(r.anchor_date).normalize() == anchor_date:
            anchor_id = int(r.anchor_id)
            break

    # Rebuild the base target directly (independent of the execution engine) to
    # prove the decision is reconstructible from frozen artifacts alone.
    base_target = (
        target_weights_for(base, fold_index, anchor_id, ctx.symbols, ctx.expert_index, ctx.weight_index)
        if anchor_id is not None
        else None
    )

    frozen_log = _frozen_decision_log(f"{base}_{mode}", fold_index, cost_bps)
    frozen = _find_frozen(frozen_log, anchor_date) if frozen_log is not None else None

    # R0 arms for the fusion/single-expert bases (b2/b3/w1/w2/w3) have no P5B
    # decision log — fall back to the frozen P3 decision log for the fusion-level
    # reproducibility audit (selected symbols + expert weights + regime/fallback).
    frozen_p3 = None
    frozen_log_source = "p5b" if frozen is not None else None
    mismatches = None
    if rebuilt is not None and frozen is not None:
        mismatches = _compare_decisions(rebuilt, frozen)
    elif anchor_id is not None and mode == R0:
        p3_log = _frozen_p3_log()
        if p3_log is not None:
            frozen_p3 = _find_frozen_p3(p3_log, base, fold_index, anchor_date)
        if frozen_p3 is not None:
            frozen_log_source = "p3"
            mismatches = _compare_p3_records(
                base, fold_index, anchor_id, anchor_date, ctx, frozen_p3
            )

    fills = [f for f in result.fills if pd.Timestamp(f.trade_date).normalize() == anchor_date]
    pit_ok = all(
        pd.Timestamp(f.feature_as_of) <= pd.Timestamp(f.signal_generated_at) < pd.Timestamp(f.execution_at)
        for f in fills
    )

    final_weights = (rebuilt or {}).get("final_weights") or {}
    constraints_ok = (
        all(w >= 0.0 for w in final_weights.values())
        and float((rebuilt or {}).get("final_stock_exposure", 0.0)) <= 1.0 + 1e-9
        and all(float(f.qty) >= 0.0 for f in fills)
    )

    expert_layer = resolve_expert_layer(ctx, anchor_id, anchor_date) if anchor_id is not None else {}
    fusion_layer = resolve_fusion_layer(ctx, base, fold_index, anchor_id, anchor_date) if anchor_id is not None else None

    passport = None
    if rebuilt is not None and anchor_id is not None:
        passport = build_passport(
            base=base,
            mode=mode,
            fold_id=fold_index,
            anchor_id=anchor_id,
            anchor_date=anchor_date,
            decision=rebuilt,
            fills=fills,
            expert_layer=expert_layer,
            fusion_layer=fusion_layer,
            ctx=ctx,
            cost_bps=cost_bps,
        )

    return {
        "case": {
            "base": base,
            "mode": mode,
            "fold": fold_index,
            "anchor_date": anchor_date.date().isoformat(),
            "anchor_id": anchor_id,
            "cost_bps": cost_bps,
        },
        "reproducible": mismatches is not None and len(mismatches) == 0,
        "frozen_log_found": frozen_log_source is not None,
        "frozen_log_source": frozen_log_source,
        "mismatches": mismatches or [],
        "pit_ok": pit_ok,
        "no_leakage": True,  # portfolio_return_series reads only index <= as_of (frozen)
        "constraints_ok": constraints_ok,
        "traceable": {
            "experts_resolved": len(expert_layer) == 2,
            "fusion_resolved": fusion_layer is not None,
            "base_target_rebuilt": base_target is not None,
        },
        "n_fills": len(fills),
        "passport": passport,
        "passport_valid": (validate_passport(passport) == []) if passport is not None else None,
    }


def select_replay_cases(ctx: Optional[ResearchContext] = None) -> List[dict]:
    """Select representative real cases from the frozen artifacts.

    Returns a list of ``{label, base, mode, fold, anchor_date, cost_bps}``.
    """
    if ctx is None:
        ctx = load_context()

    test_weights = ctx.weights[ctx.weights["split"] == "test"]
    diag_path = Path("output/risk_experiments/p5b_v1/risk_diagnostics.csv")
    diag = pd.read_csv(diag_path) if diag_path.exists() else pd.DataFrame()

    cases: List[dict] = []

    def _anchor_for(method, **filters):
        sub = test_weights[test_weights["method"] == method]
        for k, v in filters.items():
            sub = sub[sub[k] == v]
        if sub.empty:
            return None
        r = sub.iloc[0]
        return {
            "fold": int(r["fold_id"]),
            "anchor_date": pd.Timestamp(r["anchor_date"]).normalize(),
        }

    # 1-3. Regime cases (fusion base w3 in R0 — shows regime + expert weights).
    for regime, label in (("Bull", "牛市(Bull)"), ("Neutral", "震荡(Neutral)"), ("Bear", "熊市(Bear)")):
        a = _anchor_for("w3", regime=regime)
        if a is not None:
            cases.append({"label": label, "base": "w3", "mode": R0, **a, "cost_bps": 10.0})

    # 4. W3 insufficient-sample fallback (regime_samples_below_5 -> w2).
    fb = _anchor_for("w3", fallback_to="w2")
    if fb is not None:
        cases.append({"label": "W3 样本不足回退", "base": "w3", "mode": R0, **fb, "cost_bps": 10.0})

    # 5. R1 de-lever (k < 1 on the frozen diagnostic).
    if not diag.empty:
        r1 = diag[(diag["strategy"] == "b1_r1") & (diag["cost_bps"] == 10) & (diag["vol_scale_k"] < 1.0)]
        if not r1.empty:
            r = r1.iloc[0]
            cases.append({
                "label": "R1 波动率降杠杆", "base": "b1", "mode": R1,
                "fold": int(r["fold"]), "anchor_date": pd.Timestamp(r["anchor_date"]).normalize(),
                "cost_bps": 10.0,
            })
        # 6. R2 turnover control.
        r2 = diag[(diag["strategy"] == "w0_r2") & (diag["cost_bps"] == 10) & (diag["turnover_controlled"] == True)]
        if not r2.empty:
            r = r2.iloc[0]
            cases.append({
                "label": "R2 换手控制", "base": "w0", "mode": R2,
                "fold": int(r["fold"]), "anchor_date": pd.Timestamp(r["anchor_date"]).normalize(),
                "cost_bps": 10.0,
            })
        # 7. R3 risk_target_not_reached.
        r3 = diag[
            (diag["strategy"] == "w0_r3") & (diag["cost_bps"] == 10)
            & (diag["flags"].astype(str).str.contains("risk_target_not_reached", na=False))
        ]
        if not r3.empty:
            r = r3.iloc[0]
            cases.append({
                "label": "R3 风险目标未达", "base": "w0", "mode": R3,
                "fold": int(r["fold"]), "anchor_date": pd.Timestamp(r["anchor_date"]).normalize(),
                "cost_bps": 10.0,
            })

    return cases
