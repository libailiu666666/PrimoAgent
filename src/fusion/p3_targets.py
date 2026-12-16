"""P3 target-portfolio reconstruction from frozen P2 artifacts.

P3 does not recompute expert targets or W0-W3 weights — it *reads* them from the
frozen ``aligned_evaluation`` and ``dynamic_weights`` artifacts so the execution
experiment is bit-for-bit consistent with the mechanism already validated in P2.
This module only assembles the per-(fold, anchor, strategy) target weight
vectors (stock weights; cash is implicit) plus the metadata needed for decision
logs.
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional

import pandas as pd

from .aligned_evaluation import CASH_KEY, EXPERTS, expert_targets_at
from .portfolio import fused_target_weights
from .weights import W0, W1, W2, W3

# Strategy ids (b0 is the tradeable SPY buy-and-hold reference; handled by the
# runner with the frozen Gate 2 engine, not by the 5-day anchor grid).
B0 = "b0"
B1 = "b1"
B2 = "b2"
B3 = "b3"

FIVE_DAY_STRATEGIES = [B1, B2, B3, W0, W1, W2, W3]
FUSION_METHODS = [W0, W1, W2, W3]
EXPERT_SINGLE = {B2: "technical", B3: "fundamental"}


def deserialize_lists(df: pd.DataFrame) -> pd.DataFrame:
    """JSON-decode the list columns serialized in the P2 parquet artifacts."""
    out = df.copy()
    for col in ("selected_symbols", "benchmark_symbols"):
        if col in out.columns:
            out[col] = out[col].map(lambda v: json.loads(v) if isinstance(v, str) else v)
    return out


def build_expert_target_index(evaluation: pd.DataFrame) -> Dict[int, Dict[str, dict]]:
    """Map ``anchor_id -> {expert_id: {"weights": {...}, "available": bool}}``."""
    index: Dict[int, Dict[str, dict]] = {}
    for r in evaluation.itertuples(index=False):
        anchor_id = int(r.anchor_id)
        weights, status = _expert_weights_from_row(r)
        index.setdefault(anchor_id, {})[r.expert_id] = {
            "weights": weights,
            "available": status != "unavailable",
            "cash_target": status == "cash",
        }
    return index


def _expert_weights_from_row(r):
    """Reconstruct ``(weights, status)`` for one expert evaluation row."""
    if not bool(r.available):
        return {}, "unavailable"
    selected = list(r.selected_symbols)
    if not selected:
        return {}, "cash"
    return {s: 1.0 / len(selected) for s in selected}, "selected"


def build_weight_index(weights_df: pd.DataFrame) -> Dict[tuple, dict]:
    """Map ``(fold_id, anchor_id, method) -> {w_technical, w_fundamental, ...}``."""
    index: Dict[tuple, dict] = {}
    for r in weights_df.itertuples(index=False):
        key = (int(r.fold_id), int(r.anchor_id), str(r.method))
        index[key] = {
            "w_technical": float(r.w_technical),
            "w_fundamental": float(r.w_fundamental),
            "n_global": int(r.n_global),
            "n_regime": int(r.n_regime),
            "fallback_to": str(r.fallback_to),
            "regime": str(r.regime),
        }
    return index


def target_weights_for(
    strategy: str,
    fold_index: int,
    anchor_id: int,
    symbols: List[str],
    expert_index: Dict[int, Dict[str, dict]],
    weight_index: Dict[tuple, dict],
) -> Dict[str, float]:
    """Stock target weights (no cash key) for one (strategy, fold, anchor)."""
    if strategy == B1:
        return {s: 1.0 / len(symbols) for s in symbols} if symbols else {}

    if strategy in EXPERT_SINGLE:
        expert = EXPERT_SINGLE[strategy]
        entry = expert_index.get(anchor_id, {}).get(expert)
        if entry is None or not entry["available"]:
            return {}
        return dict(entry["weights"])

    if strategy in FUSION_METHODS:
        return _fused_stock_weights(
            strategy, fold_index, anchor_id, expert_index, weight_index
        )

    raise ValueError(f"unknown strategy: {strategy!r}")


def _fused_stock_weights(strategy, fold_index, anchor_id, expert_index, weight_index):
    wkey = weight_index.get((fold_index, anchor_id, strategy))
    if wkey is None:
        return {}
    available = {
        e for e in EXPERTS if expert_index.get(anchor_id, {}).get(e, {}).get("available")
    }
    expert_weights = {e: wkey[f"w_{e}"] for e in available}
    targets = {
        e: expert_index.get(anchor_id, {}).get(e, {}).get("weights", {})
        for e in available
    }
    fused = fused_target_weights(expert_weights, targets)
    return {s: w for s, w in fused.items() if s != CASH_KEY}


def decision_record(
    strategy: str,
    fold_index: int,
    anchor_id: int,
    anchor_date: pd.Timestamp,
    symbols: List[str],
    expert_index: Dict[int, Dict[str, dict]],
    weight_index: Dict[tuple, dict],
) -> dict:
    """Metadata for one rebalance decision (for ``decision_logs``)."""
    stock_weights = target_weights_for(
        strategy, fold_index, anchor_id, symbols, expert_index, weight_index
    )
    cash_weight = round(1.0 - sum(stock_weights.values()), 12)
    cash_weight = max(0.0, cash_weight)
    record = {
        "fold_id": int(fold_index),
        "anchor_id": int(anchor_id),
        "anchor_date": pd.Timestamp(anchor_date).date().isoformat(),
        "strategy": strategy,
        "n_positions": int(sum(1 for w in stock_weights.values() if w > 0)),
        "cash_weight": float(cash_weight),
        "selected_symbols": sorted(k for k, v in stock_weights.items() if v > 0),
    }
    if strategy in FUSION_METHODS:
        wkey = weight_index.get((fold_index, anchor_id, strategy), {})
        record.update(
            {
                "w_technical": float(wkey.get("w_technical", 0.0)),
                "w_fundamental": float(wkey.get("w_fundamental", 0.0)),
                "n_global": int(wkey.get("n_global", 0)),
                "n_regime": int(wkey.get("n_regime", 0)),
                "fallback_to": str(wkey.get("fallback_to", "")),
                "regime": str(wkey.get("regime", "")),
            }
        )
    return record
