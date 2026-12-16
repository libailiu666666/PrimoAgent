"""Frozen artifact loader + per-anchor evidence resolver (P6).

Reads the frozen P2/P3/P5B artifacts (aligned evaluation, dynamic weights,
regime history, expert active states + signal events) and the adjusted price
panel, exposing the per-anchor evidence needed to issue a Decision Passport and
to replay a historical decision.

Read-only: it never recomputes, mutates, or rewrites frozen artifacts, and it
activates the historical-mode network guard so no realtime endpoint can be
reached while the context is in use.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from ..data import historical_mode
from ..experiments.config import ExperimentConfig
from ..experiments.data import load_universe
from ..experiments.folds import Fold, build_annual_expanding_folds
from ..fusion.aligned_evaluation import EXPERTS
from ..fusion.p3_targets import (
    build_expert_target_index,
    build_weight_index,
    deserialize_lists,
)

# Frozen artifact locations (P2/P3/P5B outputs; do not change).
EVALUATION_DIR = Path("output/aligned_evaluation/v1")
WEIGHTS_DIR = Path("output/dynamic_weights/v1")
REGIME_FILE = Path("output/regime_history/v1/regime_history.csv")
STATES_FILE = Path("output/expert_states/track_a_states.parquet")
SIGNAL_EVENTS_FILE = Path("output/expert_states/track_a_signal_events.parquet")
CONFIG_FILE = Path("configs/experiments/gate2_baseline.yaml")


def _as_list(value) -> List[str]:
    """Coerce a serialized-or-native list column value into a list of strings."""
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return []
    if isinstance(value, (list, tuple, set)):
        return [str(v) for v in value]
    return [str(value)]


@dataclass
class ResearchContext:
    """Everything needed to run the unified entry / issue a passport."""

    symbols: List[str]
    prices: Dict[str, pd.DataFrame]
    dates: List[pd.Timestamp]
    closes: pd.DataFrame
    evaluation: pd.DataFrame
    weights: pd.DataFrame
    states: pd.DataFrame
    signal_events: pd.DataFrame
    regime: pd.DataFrame
    folds: List[Fold]
    data_version: str
    config_hash: str
    expert_index: Dict[int, Dict[str, dict]] = field(default_factory=dict)
    weight_index: Dict[tuple, dict] = field(default_factory=dict)
    regime_by_fold: Dict[int, Dict[pd.Timestamp, str]] = field(default_factory=dict)
    regime_threshold_by_fold: Dict[int, str] = field(default_factory=dict)

    def date_index(self) -> Dict[pd.Timestamp, int]:
        return {d: i for i, d in enumerate(self.dates)}

    def next_trading_date(self, d: pd.Timestamp) -> Optional[pd.Timestamp]:
        """The next trading date after ``d`` (the T+1 execution date)."""
        idx = self.date_index()
        i = idx.get(pd.Timestamp(d).normalize())
        if i is None or i + 1 >= len(self.dates):
            return None
        return self.dates[i + 1]


def load_context(
    *,
    config_path: Path = CONFIG_FILE,
    evaluation_dir: Path = EVALUATION_DIR,
    weights_dir: Path = WEIGHTS_DIR,
    regime_file: Path = REGIME_FILE,
    states_file: Path = STATES_FILE,
    signal_events_file: Path = SIGNAL_EVENTS_FILE,
    start_year: Optional[int] = None,
    train_years: Optional[int] = None,
    calibration_years: Optional[int] = None,
    test_years: Optional[int] = None,
    enable_guard: bool = True,
) -> ResearchContext:
    """Load the frozen artifacts into a read-only research context."""
    if enable_guard:
        historical_mode.enable_historical_mode()

    cfg = ExperimentConfig.load(config_path)
    start_year = start_year if start_year is not None else cfg.start_year
    train_years = train_years if train_years is not None else cfg.train_years
    calibration_years = calibration_years if calibration_years is not None else cfg.calibration_years
    test_years = test_years if test_years is not None else cfg.test_years

    universe = load_universe(cfg.tickers, cfg.price_source)
    symbols = universe.symbols
    dates = universe.dates
    prices = universe.prices
    closes = pd.DataFrame({s: prices[s]["close"] for s in symbols})
    data_version = universe.snapshot_hash()
    config_hash = cfg.config_hash()

    evaluation = deserialize_lists(
        pd.read_parquet(evaluation_dir / "aligned_evaluation.parquet")
    )
    weights = pd.read_parquet(weights_dir / "dynamic_weights.parquet")
    states = pd.read_parquet(states_file)
    states["date"] = pd.to_datetime(states["date"]).dt.normalize()
    signal_events = pd.read_parquet(signal_events_file)
    signal_events["date"] = pd.to_datetime(signal_events["date"]).dt.normalize()
    regime = pd.read_csv(regime_file)
    regime["date"] = pd.to_datetime(regime["date"]).dt.normalize()

    folds = build_annual_expanding_folds(
        dates, start_year, train_years, calibration_years, test_years
    )

    expert_index = build_expert_target_index(evaluation)
    weight_index = build_weight_index(weights)

    regime_by_fold: Dict[int, Dict[pd.Timestamp, str]] = {}
    regime_threshold_by_fold: Dict[int, str] = {}
    for fold in folds:
        sub = regime[regime["fold_id"] == fold.index]
        regime_by_fold[fold.index] = {
            pd.Timestamp(r.date).normalize(): str(r.regime)
            for r in sub.itertuples(index=False)
        }
        if not sub.empty:
            regime_threshold_by_fold[fold.index] = str(sub["threshold_version"].iloc[0])

    return ResearchContext(
        symbols=symbols,
        prices=prices,
        dates=dates,
        closes=closes,
        evaluation=evaluation,
        weights=weights,
        states=states,
        signal_events=signal_events,
        regime=regime,
        folds=folds,
        data_version=data_version,
        config_hash=config_hash,
        expert_index=expert_index,
        weight_index=weight_index,
        regime_by_fold=regime_by_fold,
        regime_threshold_by_fold=regime_threshold_by_fold,
    )


def resolve_expert_layer(
    ctx: ResearchContext, anchor_id: int, anchor_date: pd.Timestamp
) -> Dict[str, dict]:
    """Per-expert metadata for one anchor (Decision Passport expert layer)."""
    a = pd.Timestamp(anchor_date).normalize()
    out: Dict[str, dict] = {}
    for expert in EXPERTS:
        ev = ctx.evaluation[
            (ctx.evaluation["anchor_id"] == anchor_id)
            & (ctx.evaluation["expert_id"] == expert)
        ]
        row = None if ev.empty else ev.iloc[0]
        available = bool(row["available"]) if row is not None else False
        selected = _as_list(row["selected_symbols"]) if row is not None else []
        target = {s: 1.0 / len(selected) for s in selected} if selected else {}

        st = ctx.states[
            (ctx.states["expert_id"] == expert) & (ctx.states["date"] == a)
        ]
        signal_version = None
        state_version = None
        source_generated_at = None
        carried_forward = False
        n_carried = 0
        if not st.empty:
            sv = st["signal_version"].dropna()
            if not sv.empty:
                signal_version = str(sv.iloc[0])
            state_version = str(st["state_version"].iloc[0])
            gen = st["source_signal_generated_at"].dropna()
            if not gen.empty:
                source_generated_at = pd.Timestamp(gen.min())
            carried_forward = bool(st["carried_forward"].any())
            n_carried = int(st["carried_forward"].sum())

        evidence: Dict[str, List[str]] = {}
        if selected:
            se = ctx.signal_events[
                (ctx.signal_events["expert_id"] == expert)
                & (ctx.signal_events["date"] == a)
                & (ctx.signal_events["symbol"].isin(selected))
            ]
            for r in se.itertuples(index=False):
                ids = _as_list(r.evidence_ids)
                if ids:
                    evidence[str(r.symbol)] = sorted(set(ids))

        out[expert] = {
            "expert_id": expert,
            "signal_id": None,  # frozen artifact has no explicit signal_id
            "state_id": None,  # frozen artifact has no explicit state_id
            "signal_version": signal_version,
            "state_version": state_version,
            "available": available,
            "signal_generated_at": (
                source_generated_at.isoformat() if source_generated_at is not None else None
            ),
            "carried_forward": carried_forward,
            "n_carried_forward_symbols": n_carried,
            "target": {s: float(w) for s, w in sorted(target.items())},
            "evidence_ids": evidence,
        }
    return out


def resolve_fusion_layer(
    ctx: ResearchContext,
    base: str,
    fold_id: int,
    anchor_id: int,
    anchor_date: pd.Timestamp,
) -> Optional[dict]:
    """Fusion metadata for one anchor (None for single-expert / equal-weight).

    ``base`` is one of w0/w1/w2/w3 (the four portfolio-level fusion methods).
    """
    from ..fusion.p3_targets import FUSION_METHODS

    if base not in FUSION_METHODS:
        return None

    wrow = ctx.weights[
        (ctx.weights["fold_id"] == fold_id)
        & (ctx.weights["anchor_id"] == anchor_id)
        & (ctx.weights["method"] == base)
    ]
    if wrow.empty:
        # No test-split weight for this anchor (e.g. not in the fold's test window).
        return None

    r = wrow.iloc[0]
    a = pd.Timestamp(anchor_date).normalize()
    regime = ctx.regime_by_fold.get(fold_id, {}).get(a, "")

    # The current anchor's own outcome becomes available at the end of its 5-day
    # window (informational, not used as an input — recorded for traceability).
    ev = ctx.evaluation[ctx.evaluation["anchor_id"] == anchor_id]
    outcome_available_at = None
    if not ev.empty:
        oaa = ev["outcome_available_at"].dropna()
        if not oaa.empty:
            outcome_available_at = pd.Timestamp(oaa.iloc[0]).isoformat()

    return {
        "fusion_method": base,
        "expert_weights": {
            "technical": float(r["w_technical"]),
            "fundamental": float(r["w_fundamental"]),
        },
        "n_global": int(r["n_global"]),
        "n_regime": int(r["n_regime"]),
        "regime": regime,
        "regime_threshold_version": ctx.regime_threshold_by_fold.get(fold_id, ""),
        "fallback_to": str(r["fallback_to"]) if r["fallback_to"] else None,
        "fallback_reason": str(r["fallback_reason"]) if r["fallback_reason"] else None,
        "maturity_eval_id": None,  # no explicit maturity-eval id in frozen artifacts
        "outcome_available_at": outcome_available_at,
    }
