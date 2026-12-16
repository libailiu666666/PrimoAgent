"""Fold-specific regime history label tests (P1 data preparation).

Covers: output columns, labeling_mode semantics (train -> retrospective,
cal/test -> pit), fit_cutoff == train_end, per-fold threshold isolation,
determinism, and no-lookahead (a future bar must not change earlier labels).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.experiments.folds import Fold
from src.regime.history import (
    HISTORY_COLUMNS,
    LABEL_PIT,
    LABEL_RETROSPECTIVE,
    build_regime_history,
    evaluation_anchors,
    usable_anchors,
)


def _dates(n=300, start="2021-01-01"):
    return list(pd.bdate_range(start, periods=n))


def _fold(dates, train=(0, 99), cal=(100, 199), test=(200, 299)):
    return Fold(
        index=0,
        train_start=dates[train[0]],
        train_end=dates[train[1]],
        calibration_start=dates[cal[0]],
        calibration_end=dates[cal[1]],
        test_start=dates[test[0]],
        test_end=dates[test[1]],
        is_partial_test=False,
    )


def _series(values, start="2021-01-01"):
    dates = pd.bdate_range(start, periods=len(values))
    return pd.Series([float(v) for v in values], index=dates)


def _spy_vix(n=300):
    spy = _series(np.linspace(100.0, 200.0, n))
    vix = _series([15.0] * n)
    return spy, vix


# ------------------------------------------------------------------ structure

def test_columns_and_labeling_mode():
    dates = _dates()
    spy, vix = _spy_vix(len(dates))
    fold = _fold(dates)
    df = build_regime_history([fold], dates, spy, vix)

    assert list(df.columns) == HISTORY_COLUMNS
    assert len(df) == len(dates)

    train_mask = df["date"] <= pd.Timestamp(dates[99]).normalize()
    cal_mask = (df["date"] > pd.Timestamp(dates[99]).normalize()) & (
        df["date"] <= pd.Timestamp(dates[199]).normalize()
    )
    test_mask = df["date"] > pd.Timestamp(dates[199]).normalize()

    assert (df.loc[train_mask, "split"] == "train").all()
    assert (df.loc[cal_mask, "split"] == "calibration").all()
    assert (df.loc[test_mask, "split"] == "test").all()

    assert (df.loc[train_mask, "labeling_mode"] == LABEL_RETROSPECTIVE).all()
    assert (df.loc[cal_mask, "labeling_mode"] == LABEL_PIT).all()
    assert (df.loc[test_mask, "labeling_mode"] == LABEL_PIT).all()


def test_fit_cutoff_equals_train_end():
    dates = _dates()
    spy, vix = _spy_vix(len(dates))
    fold = _fold(dates)
    df = build_regime_history([fold], dates, spy, vix)
    expected = pd.Timestamp(dates[99]).normalize()
    assert (pd.to_datetime(df["fit_cutoff"]) == expected).all()


def test_same_train_window_gives_same_threshold():
    dates = _dates()
    spy, vix = _spy_vix(len(dates))
    fold0 = Fold(0, dates[0], dates[99], dates[100], dates[149], dates[150], dates[299], False)
    fold1 = Fold(1, dates[0], dates[99], dates[100], dates[149], dates[150], dates[299], False)

    df = build_regime_history([fold0, fold1], dates, spy, vix)
    v0 = df[df["fold_id"] == 0]["threshold_version"].iloc[0]
    v1 = df[df["fold_id"] == 1]["threshold_version"].iloc[0]
    assert v0 == v1  # same train window -> identical thresholds


def test_per_fold_different_train_gives_different_version():
    dates = _dates(n=400)
    spy, vix = _spy_vix(len(dates))
    fold0 = Fold(0, dates[0], dates[99], dates[100], dates[149], dates[150], dates[199], False)
    fold1 = Fold(1, dates[0], dates[199], dates[200], dates[249], dates[250], dates[399], False)
    df = build_regime_history([fold0, fold1], dates, spy, vix)
    v0 = df[df["fold_id"] == 0]["threshold_version"].iloc[0]
    v1 = df[df["fold_id"] == 1]["threshold_version"].iloc[0]
    assert v0 != v1


# ------------------------------------------------------------------- safety

def test_no_lookahead_future_bar_does_not_change_past():
    dates = _dates(n=400)
    spy, vix = _spy_vix(len(dates))
    fold = Fold(0, dates[0], dates[149], dates[150], dates[199], dates[200], dates[399], False)

    spy_crash = spy.copy()
    spy_crash.iloc[-1] = 1.0

    full = build_regime_history([fold], dates, spy_crash, vix)
    trunc = build_regime_history([fold], dates, spy, vix)

    # every row before the final date must be identical (no future leakage)
    pd.testing.assert_frame_equal(full.iloc[:-1], trunc.iloc[:-1], check_dtype=False)
    # the crash IS visible in the final row's raw drawdown signal, but the 3-day
    # persistence filter suppresses a one-day blip from the *reported* regime.
    assert full.iloc[-1]["drawdown_signal"] != trunc.iloc[-1]["drawdown_signal"]


def test_deterministic():
    dates = _dates()
    spy, vix = _spy_vix(len(dates))
    fold = _fold(dates)
    a = build_regime_history([fold], dates, spy, vix)
    b = build_regime_history([fold], dates, spy, vix)
    pd.testing.assert_frame_equal(a, b, check_dtype=False)


def test_empty_train_vix_skips_fold():
    dates = _dates()
    spy = _series(np.linspace(100.0, 200.0, len(dates)))
    # no VIX data in the train window -> the fold is skipped
    vix = pd.Series(dtype=float)
    fold = _fold(dates)
    df = build_regime_history([fold], dates, spy, vix)
    assert df.empty or len(df) == 0


# ------------------------------------------------------------------- anchors

def test_usable_anchors_exclude_partial_window():
    dates = _dates(n=300)
    assert len(evaluation_anchors(dates, step=5)) == 60  # 0,5,...,295
    usable = usable_anchors(dates, step=5)
    assert usable == dates[0:300:5][:59]  # drop the last anchor (no full 5-day window)
    assert dates[295] not in usable
