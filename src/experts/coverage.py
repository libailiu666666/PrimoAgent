"""Coverage diagnostics for the expert signal layer (Gate 3B-1).

Read-only summaries over the built signal frame: expert x year, expert x symbol,
expert x regime, expert x signal (BUY/HOLD/SELL), and available/unavailable.
"""
from __future__ import annotations

from typing import List

import pandas as pd


def _year(dates: pd.Series) -> pd.Series:
    return pd.to_datetime(dates).dt.year


def signal_label(sig: pd.Series) -> pd.Series:
    """Map directional values; callers must exclude unavailable records."""
    return sig.map({-1: "SELL", 0: "HOLD", 1: "BUY"})


def by_year(frame: pd.DataFrame) -> pd.DataFrame:
    df = frame.copy()
    df["year"] = _year(df["date"])
    return (
        df.groupby(["expert_id", "year"])
        .agg(total=("signal", "size"), available=("available", "sum"))
        .reset_index()
    )


def by_symbol(frame: pd.DataFrame) -> pd.DataFrame:
    return (
        frame.groupby(["expert_id", "symbol"])
        .agg(total=("signal", "size"), available=("available", "sum"))
        .reset_index()
    )


def by_regime(frame: pd.DataFrame) -> pd.DataFrame:
    return (
        frame.groupby(["expert_id", "regime_at_signal"])
        .agg(total=("signal", "size"), available=("available", "sum"))
        .reset_index()
    )


def by_signal(frame: pd.DataFrame) -> pd.DataFrame:
    df = frame.loc[frame["available"]].copy()
    df["label"] = signal_label(df["signal"])
    return (
        df.groupby(["expert_id", "label"])
        .agg(total=("signal", "size"), available=("available", "sum"))
        .reset_index()
    )


def available_split(frame: pd.DataFrame) -> pd.DataFrame:
    return (
        frame.groupby(["expert_id", "available"])
        .agg(total=("signal", "size"))
        .reset_index()
    )


def summarize(frame: pd.DataFrame) -> dict:
    """Return all coverage tables plus a per-expert signal distribution."""
    return {
        "by_year": by_year(frame),
        "by_symbol": by_symbol(frame),
        "by_regime": by_regime(frame),
        "by_signal": by_signal(frame),
        "available_split": available_split(frame),
    }
