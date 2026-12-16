"""Fold-specific historical regime labels (P1 data preparation).

For each annual-expanding fold the frozen :class:`RegimeDetector` fits its VIX
q40/q70 on the fold's *train* window only, then labels the full history
(train + calibration + test) with the fold's frozen thresholds.

Every output row carries a ``labeling_mode`` so the two very different meanings
of a historical label cannot be confused:

- ``"pit"``           — the fold threshold was already determinable at this date
  (the date lies *after* ``fit_cutoff = train_end``). These are genuinely
  point-in-time labels: at any calibration/test date the threshold is known.
- ``"retrospective"`` — the label is a historical conditional classification
  using thresholds fit on the *whole* train window. At a train date the fold
  threshold was not yet determinable, so this label must **never** be presented
  as a state that was available in real time.

This is a *new* derived artifact. It does not modify the frozen
``RegimeDetector`` definition, does not overwrite the frozen Ledger
``regime_at_signal`` column (which stays test-fold only), and does not change
any threshold or classification rule.
"""
from __future__ import annotations

from typing import Iterable, List, Sequence

import pandas as pd

from .detector import RegimeDetector

LABEL_PIT = "pit"
LABEL_RETROSPECTIVE = "retrospective"

HISTORY_COLUMNS = [
    "fold_id",
    "date",
    "split",
    "regime",
    "regime_score",
    "trend_signal",
    "drawdown_signal",
    "volatility_signal",
    "train_vix_q40",
    "train_vix_q70",
    "threshold_version",
    "fit_cutoff",
    "labeling_mode",
]

REGIMES = ("Bull", "Neutral", "Bear")


def _split_of(date, train_set, cal_set) -> str:
    d = pd.Timestamp(date).normalize()
    if d in train_set:
        return "train"
    if d in cal_set:
        return "calibration"
    return "test"


def build_regime_history(
    folds: Iterable,
    dates: Sequence[pd.Timestamp],
    spy: pd.Series,
    vix: pd.Series,
    *,
    detector: RegimeDetector | None = None,
) -> pd.DataFrame:
    """Label the full history for every fold with that fold's frozen thresholds.

    ``folds`` are ``Fold`` objects (``src.experiments.folds``). ``dates`` is the
    ascending common trading-date list. ``spy`` / ``vix`` are series indexed by
    trading date. ``detector`` is reused across folds (fit is overwritten per
    fold); pass a fresh one if isolation matters.
    """
    det = detector if detector is not None else RegimeDetector(enabled=True)

    parts: List[pd.DataFrame] = []
    for fold in folds:
        train_dates = [d for d in dates if fold.train_start <= d <= fold.train_end]
        cal_dates = [d for d in dates if fold.calibration_start <= d <= fold.calibration_end]
        test_dates = [d for d in dates if fold.test_start <= d <= fold.test_end]

        vix_train = vix.reindex(train_dates).dropna()
        if vix_train.empty:
            continue

        det.fit(vix_train, fold.train_start, fold.train_end)

        hist_dates = train_dates + cal_dates + test_dates
        if not hist_dates:
            continue

        df = det.detect_series(spy, vix, hist_dates).reset_index()
        df["fold_id"] = int(fold.index)
        df["fit_cutoff"] = pd.Timestamp(fold.train_end).normalize()

        train_set = {pd.Timestamp(d).normalize() for d in train_dates}
        cal_set = {pd.Timestamp(d).normalize() for d in cal_dates}
        df["split"] = [ _split_of(d, train_set, cal_set) for d in df["date"] ]
        df["labeling_mode"] = [
            LABEL_PIT if s in ("calibration", "test") else LABEL_RETROSPECTIVE
            for s in df["split"]
        ]

        parts.append(df)

    if not parts:
        return pd.DataFrame(columns=HISTORY_COLUMNS)

    out = pd.concat(parts, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"]).dt.normalize()
    return (
        out[HISTORY_COLUMNS]
        .sort_values(["fold_id", "date"])
        .reset_index(drop=True)
    )


def regime_distribution(frame: pd.DataFrame) -> dict:
    """Count Bull/Neutral/Bear and percentage over the given rows."""
    n = int(len(frame))
    out: dict = {}
    for r in REGIMES:
        c = int((frame["regime"] == r).sum())
        out[r] = {"days": c, "pct": round(100.0 * c / n, 2) if n else 0.0}
    out["total"] = n
    return out


def evaluation_anchors(dates: Sequence[pd.Timestamp], step: int = 5) -> List[pd.Timestamp]:
    """Non-overlapping five-trading-day evaluation anchors.

    Anchors are ``dates[0::step]``. An anchor at ``dates[i]`` is only usable for
    a 5-day window when ``dates[i + step]`` exists (entry ``i+1``, exit
    ``i+step``); the final partial window is therefore excluded by the caller.
    """
    dates = [pd.Timestamp(d).normalize() for d in dates]
    return dates[0::step]


def usable_anchors(dates: Sequence[pd.Timestamp], step: int = 5) -> List[pd.Timestamp]:
    """Anchors whose full ``step``-day forward window exists (entry i+1, exit i+step)."""
    dates = [pd.Timestamp(d).normalize() for d in dates]
    indices = range(0, len(dates), step)
    return [dates[i] for i in indices if i + step < len(dates)]
