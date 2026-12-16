"""Aligned expert evaluation layer (P2).

One non-overlapping five-trading-day evaluation per anchor, per expert. Each
expert's target portfolio is reconstructed from its frozen daily active state at
the anchor close; the benchmark is the equal-weight fixed universe pool. This is
a *portfolio-state* performance evaluation — not a new independent prediction
event — and it never writes to the frozen Credit Ledger.

Semantics fixed here:

- an ``available`` expert with no ``signal=+1`` stock is 100% cash, gross return 0;
- an expert with zero available opinions is ``unavailable`` (never mistaken for cash);
- a missing/invalid price anywhere in the fixed pool fails the whole anchor with a
  recorded reason (never silently dropping a stock and re-normalizing);
- ``hit`` uses a fixed 1e-12 tolerance so floating noise cannot mint a false
  positive excess return.
"""
from __future__ import annotations

import math
from typing import Mapping, Sequence

import pandas as pd

from ..data.contracts import close_time_utc, open_time_utc

EVALUATION_VERSION = "aligned_expert_evaluation_v1"
HORIZON_TRADING_DAYS = 5
ANCHOR_STEP = 5
TOLERANCE = 1e-12
EXPERTS = ("technical", "fundamental")

CASH_KEY = "CASH"

EVALUATION_COLUMNS = [
    "anchor_id",
    "anchor_date",
    "expert_id",
    "feature_as_of",
    "execution_at",
    "outcome_end_at",
    "outcome_available_at",
    "selected_symbols",
    "benchmark_symbols",
    "expert_gross_return",
    "benchmark_gross_return",
    "credit",
    "hit",
    "available",
    "cash_target",
    "failure_reason",
    "evaluation_version",
    "data_version",
]

PAIR_COLUMNS = [
    "anchor_id",
    "anchor_date",
    "outcome_available_at",
    "benchmark_gross_return",
    "credit_technical",
    "hit_technical",
    "credit_fundamental",
    "hit_fundamental",
]


def anchor_indices(dates, step: int = ANCHOR_STEP, horizon: int = HORIZON_TRADING_DAYS):
    """Indices into ``dates`` that begin a full non-overlapping ``horizon`` window."""
    return [i for i in range(0, len(dates), step) if i + horizon < len(dates)]


def _normalize_dates(dates):
    return sorted({pd.Timestamp(d).normalize() for d in dates})


def _normalize_states(states: pd.DataFrame, experts) -> pd.DataFrame:
    df = states[states["expert_id"].isin(experts)].copy()
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    df["symbol"] = df["symbol"].astype(str).str.upper()
    df["available"] = df["available"].astype(bool)
    df["signal"] = df["signal"].astype(int)
    return df[["expert_id", "symbol", "date", "available", "signal"]]


def expert_target_weights(state_rows):
    """One expert's per-symbol states at a date -> ``(weights, status)``.

    ``status`` is one of ``"selected"`` (non-empty equal weight), ``"cash"``
    (available but no +1), or ``"unavailable"`` (no available opinion).
    """
    if state_rows is None or state_rows.empty:
        return {}, "unavailable"
    avail = state_rows[state_rows["available"]]
    if avail.empty:
        return {}, "unavailable"
    selected = avail[avail["signal"] == 1]
    if selected.empty:
        return {}, "cash"
    syms = sorted(selected["symbol"].tolist())
    return {s: 1.0 / len(syms) for s in syms}, "selected"


def build_aligned_evaluation(
    dates: Sequence[pd.Timestamp],
    prices: Mapping[str, pd.DataFrame],
    states: pd.DataFrame,
    *,
    experts: Sequence[str] = EXPERTS,
    step: int = ANCHOR_STEP,
    horizon: int = HORIZON_TRADING_DAYS,
    tolerance: float = TOLERANCE,
    data_version: str = "",
) -> pd.DataFrame:
    """Label every usable anchor with each expert's 5-day excess return.

    ``prices`` maps symbol -> DataFrame indexed by trading date with ``open``/
    ``close`` columns. ``states`` must carry ``expert_id``/``symbol``/``date``/
    ``available``/``signal`` (the frozen daily active-state snapshot).
    """
    dates = _normalize_dates(dates)
    symbols = sorted(prices.keys())
    if not dates or not symbols:
        return pd.DataFrame(columns=EVALUATION_COLUMNS)

    price_lookup = {
        sym: df[["open", "close"]].to_dict("index") for sym, df in prices.items()
    }
    st = _normalize_states(states, experts)
    state_lookup = {(e, d): g for (e, d), g in st.groupby(["expert_id", "date"])}

    rows = []
    for anchor_id, i in enumerate(anchor_indices(dates, step, horizon)):
        a = dates[i]
        entry_date = dates[i + 1]
        exit_date = dates[i + horizon]
        feature_as_of = close_time_utc(a)
        execution_at = open_time_utc(entry_date)
        outcome_end_at = close_time_utc(exit_date)
        outcome_available_at = close_time_utc(exit_date)

        expert_info = {}
        for expert in experts:
            weights, status = expert_target_weights(state_lookup.get((expert, a)))
            expert_info[expert] = (weights, status)

        returns = {}
        missing = []
        for sym in symbols:
            entry_bar = price_lookup[sym].get(entry_date)
            exit_bar = price_lookup[sym].get(exit_date)
            if entry_bar is None or exit_bar is None:
                missing.append(sym)
                continue
            entry_open = float(entry_bar["open"])
            exit_close = float(exit_bar["close"])
            if (
                not (math.isfinite(entry_open) and math.isfinite(exit_close))
                or entry_open <= 0
                or exit_close <= 0
            ):
                missing.append(sym)
                continue
            returns[sym] = exit_close / entry_open - 1.0

        failure = f"missing_price:{','.join(sorted(missing))}" if missing else ""
        benchmark_gross = None if failure else sum(returns.values()) / len(returns)

        for expert in experts:
            weights, status = expert_info[expert]
            available = status != "unavailable"
            cash_target = status == "cash"
            selected = sorted(weights)

            if failure or not available:
                gross = credit = hit = float("nan")
            elif cash_target:
                gross = 0.0
                credit = -benchmark_gross
                hit = 1.0 if credit > tolerance else 0.0
            else:
                gross = sum(returns[s] for s in selected) / len(selected)
                credit = gross - benchmark_gross
                hit = 1.0 if credit > tolerance else 0.0

            rows.append(
                {
                    "anchor_id": anchor_id,
                    "anchor_date": a,
                    "expert_id": expert,
                    "feature_as_of": feature_as_of,
                    "execution_at": execution_at,
                    "outcome_end_at": outcome_end_at,
                    "outcome_available_at": outcome_available_at,
                    "selected_symbols": selected,
                    "benchmark_symbols": symbols,
                    "expert_gross_return": gross,
                    "benchmark_gross_return": (
                        benchmark_gross if benchmark_gross is not None else float("nan")
                    ),
                    "credit": credit,
                    "hit": hit,
                    "available": available,
                    "cash_target": cash_target,
                    "failure_reason": failure,
                    "evaluation_version": EVALUATION_VERSION,
                    "data_version": data_version,
                }
            )

    if not rows:
        return pd.DataFrame(columns=EVALUATION_COLUMNS)
    return pd.DataFrame(rows, columns=EVALUATION_COLUMNS)


def build_pairs(evaluation: pd.DataFrame, experts: Sequence[str] = EXPERTS) -> pd.DataFrame:
    """One row per anchor where both experts have a valid (non-failed) evaluation."""
    valid = evaluation[
        (evaluation["failure_reason"] == "") & (evaluation["available"])
    ]
    if valid.empty:
        return pd.DataFrame(columns=PAIR_COLUMNS)
    rows = []
    for anchor_id, grp in valid.groupby("anchor_id", sort=True):
        by_expert = {row.expert_id: row for row in grp.itertuples(index=False)}
        if any(e not in by_expert for e in experts):
            continue
        rows.append(
            {
                "anchor_id": int(anchor_id),
                "anchor_date": grp["anchor_date"].iloc[0],
                "outcome_available_at": grp["outcome_available_at"].iloc[0],
                "benchmark_gross_return": float(grp["benchmark_gross_return"].iloc[0]),
                **{f"credit_{e}": float(by_expert[e].credit) for e in experts},
                **{f"hit_{e}": int(by_expert[e].hit) for e in experts},
            }
        )
    return pd.DataFrame(rows, columns=PAIR_COLUMNS)


def expert_targets_at(
    evaluation: pd.DataFrame, anchor_id, experts: Sequence[str] = EXPERTS
) -> dict:
    """Reconstruct ``{expert: {symbol: weight}}`` for one anchor (available experts)."""
    out = {}
    for expert in experts:
        sub = evaluation[
            (evaluation["anchor_id"] == anchor_id)
            & (evaluation["expert_id"] == expert)
        ]
        if sub.empty:
            continue
        r = sub.iloc[0]
        if not bool(r["available"]):
            continue
        selected = list(r["selected_symbols"])
        out[expert] = {s: 1.0 / len(selected) for s in selected} if selected else {}
    return out
