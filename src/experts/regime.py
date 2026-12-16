"""Regime metadata provider for the expert signal layer (Gate 3A reuse).

Wraps the frozen ``RegimeDetector`` over the same annual-expanding walk-forward
folds used by the Gate 3A diagnostics. The result is a date-keyed map of
``regime`` and ``threshold_version``; it is attached to expert signals as
metadata only and never changes any signal.
"""
from __future__ import annotations

from typing import List

import pandas as pd

from ..regime.data import load_spy_close, load_vix
from ..regime.detector import RegimeDetector
from .signal import UNKNOWN_REGIME, UNKNOWN_REGIME_VERSION

REGIME_COLUMNS = ["regime", "threshold_version"]


def build_regime_map(
    dates: List[pd.Timestamp],
    spy: pd.Series,
    vix: pd.Series,
    start_year: int,
    train_years: int,
    calibration_years: int,
    test_years: int,
) -> pd.DataFrame:
    """Label each test-fold date with its regime and threshold version.

    Returns a DataFrame with a string ``YYYY-MM-DD`` index and columns
    ``[regime, threshold_version]``. Each fold re-fits the VIX thresholds on its
    train window only (same contract as Gate 3A). Dates outside any test fold
    are simply absent; the caller maps them to ``UNKNOWN_REGIME``.
    """
    from ..experiments.folds import build_annual_expanding_folds, select_dates

    folds = build_annual_expanding_folds(
        dates, start_year, train_years, calibration_years, test_years
    )
    detector = RegimeDetector(enabled=True)

    parts = []
    for fold in folds:
        train_dates = select_dates(dates, fold.train_start, fold.train_end)
        test_dates = select_dates(dates, fold.test_start, fold.test_end)
        detector.fit(vix.reindex(train_dates).dropna(), fold.train_start, fold.train_end)
        if test_dates:
            df = detector.detect_series(spy, vix, test_dates)
            parts.append(df[REGIME_COLUMNS].copy())

    if not parts:
        return pd.DataFrame(columns=REGIME_COLUMNS)

    out = pd.concat(parts)
    out = out[~out.index.duplicated(keep="first")]
    out.index = [d.date().isoformat() for d in out.index]
    return out


def regime_lookup_for(
    dates: List[pd.Timestamp], spy: pd.Series, vix: pd.Series, cfg
) -> pd.DataFrame:
    """Convenience wrapper that resolves the fold parameters from a config."""
    return build_regime_map(
        dates,
        spy,
        vix,
        cfg.start_year,
        cfg.train_years,
        cfg.calibration_years,
        cfg.test_years,
    )
