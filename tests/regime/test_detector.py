"""Regime detector tests (Gate 3A).

Covers: PIT no-lookahead, train-only thresholds, frozen threshold under test
perturbation, classification boundaries, 3-day persistence, determinism,
disabled -> Neutral, and disabled isolation from the frozen Gate 2 path.
"""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from src.regime.detector import (
    BEAR,
    BULL,
    NEUTRAL,
    RegimeDetector,
    _classify,
    _drawdown_signal,
    _persist,
    _trend_signal,
    _volatility_signal,
)


def _series(values, start="2024-01-02"):
    dates = pd.bdate_range(start, periods=len(values))
    return pd.Series([float(v) for v in values], index=dates)


def _flat_series(value, n, start="2024-01-02"):
    return _series([value] * n, start)


def _fitted(enabled=True):
    det = RegimeDetector(enabled=enabled)
    return det


# ---------------------------------------------------------------- PIT safety

def test_no_future_leakage():
    n = 400
    spy = _series(np.linspace(100.0, 200.0, n))
    vix = _flat_series(15.0, n)
    dates = list(spy.index)
    det = _fitted()
    det.fit(vix.iloc[:100], dates[0], dates[99])

    spy_crash = spy.copy()
    spy_crash.iloc[-1] = 1.0  # a future crash must not leak backward
    full = det.detect_series(spy_crash, vix, dates)
    trunc = det.detect_series(spy, vix, dates[:-1])

    # rows before the crash day must be identical whether or not the crash exists
    pd.testing.assert_frame_equal(full.iloc[:-1], trunc, check_dtype=False)
    assert full.iloc[-1]["drawdown"] <= -15.0  # the crash itself is a deep drawdown


def test_thresholds_from_train_only():
    train = pd.Series([10.0, 20.0, 30.0, 40.0, 50.0])
    det = _fitted()
    det.fit(train, "2020-01-01", "2020-01-05")
    assert det.thresholds["q40"] == pytest.approx(float(train.quantile(0.40)))
    assert det.thresholds["q70"] == pytest.approx(float(train.quantile(0.70)))


def test_test_change_does_not_refit_threshold():
    train = pd.Series([10.0, 20.0, 30.0, 40.0, 50.0])
    det = _fitted()
    det.fit(train, "2020-01-01", "2020-01-05")
    q40 = det.thresholds["q40"]
    q70 = det.thresholds["q70"]
    version = det.threshold_version

    spy = _series(np.linspace(100.0, 200.0, 250))
    vix_test = _flat_series(80.0, 250)  # far above q70
    df = det.detect_series(spy, vix_test, list(spy.index))

    assert det.thresholds["q40"] == q40
    assert det.thresholds["q70"] == q70
    assert det.threshold_version == version
    assert (df["train_vix_q40"] == q40).all()
    assert (df["train_vix_q70"] == q70).all()
    assert (df["volatility_signal"] == -1).all()  # VIX 80 >= q70


# -------------------------------------------------------------- classification

def test_classification_boundaries():
    assert _classify(3) == BULL
    assert _classify(2) == BULL
    assert _classify(1) == NEUTRAL
    assert _classify(0) == NEUTRAL
    assert _classify(-1) == NEUTRAL
    assert _classify(-2) == BEAR
    assert _classify(-3) == BEAR


def test_trend_signal():
    assert _trend_signal(210, 205, 200) == 1
    assert _trend_signal(190, 195, 200) == -1
    assert _trend_signal(205, 195, 200) == 0  # close>200 but sma50<200
    assert _trend_signal(195, 205, 200) == 0  # close<200 but sma50>200
    assert _trend_signal(float("nan"), 205, 200) == 0


def test_drawdown_signal():
    assert _drawdown_signal(-3.0) == 1
    assert _drawdown_signal(-5.0) == 0
    assert _drawdown_signal(-10.0) == 0
    assert _drawdown_signal(-15.0) == -1
    assert _drawdown_signal(-20.0) == -1


def test_volatility_signal():
    q40, q70 = 20.0, 30.0
    assert _volatility_signal(15.0, q40, q70) == 1
    assert _volatility_signal(20.0, q40, q70) == 1
    assert _volatility_signal(25.0, q40, q70) == 0
    assert _volatility_signal(30.0, q40, q70) == -1
    assert _volatility_signal(35.0, q40, q70) == -1


# ------------------------------------------------------------------ persistence

def test_persistence_3_day():
    raw = [NEUTRAL, BULL, NEUTRAL, BULL, BULL, BULL, NEUTRAL]
    out = _persist(raw, 3)
    assert out == [NEUTRAL, NEUTRAL, NEUTRAL, NEUTRAL, NEUTRAL, BULL, BULL]


def test_persistence_no_flicker_single_day():
    raw = [BULL, BEAR, BULL, BULL, BULL, BEAR, BEAR, BEAR]
    # a 1-day Bear blip on day 1 must be suppressed; 3-day Bear at the end switches
    out = _persist(raw, 3)
    assert out[0] == BULL
    assert out[1] == BULL  # suppressed
    assert out[2] == BULL
    assert out[3] == BULL
    assert out[4] == BULL
    assert out[5] == BULL  # Bear day1 of 3
    assert out[6] == BULL  # Bear day2 of 3
    assert out[7] == BEAR  # Bear day3 -> switch


# --------------------------------------------------------------- determinism

def test_deterministic():
    spy = _series(np.linspace(100.0, 200.0, 400))
    vix = _series(20.0 + 5.0 * np.sin(np.arange(400)))
    dates = list(spy.index)

    a = _fitted(); a.fit(vix.iloc[:150], dates[0], dates[149])
    b = _fitted(); b.fit(vix.iloc[:150], dates[0], dates[149])

    da = a.detect_series(spy, vix, dates)
    db = b.detect_series(spy, vix, dates)
    pd.testing.assert_frame_equal(da, db)
    assert a.threshold_version == b.threshold_version


# -------------------------------------------------------------------- disabled

def test_disabled_returns_neutral():
    spy = _series(np.linspace(100.0, 200.0, 300))
    vix = _flat_series(15.0, 300)
    dates = list(spy.index)
    det = _fitted(enabled=False)
    det.fit(vix.iloc[:100], dates[0], dates[99])
    df = det.detect_series(spy, vix, dates)
    assert (df["regime"] == NEUTRAL).all()
    assert (df["regime_score"] == 0).all()
    assert det.threshold_version == "disabled"


def test_disabled_isolated_from_gate2():
    from src.config import config

    before = copy.deepcopy(config._config_data)
    spy = _series(np.linspace(100.0, 200.0, 300))
    vix = _flat_series(15.0, 300)
    dates = list(spy.index)
    det = _fitted(enabled=False)
    det.fit(vix.iloc[:100], dates[0], dates[99])
    det.detect_series(spy, vix, dates)
    # the detector must never mutate the frozen global config (Gate 2 baseline)
    assert config._config_data == before


# --------------------------------------------------------------------- output

def test_output_columns():
    spy = _series(np.linspace(100.0, 200.0, 300))
    vix = _flat_series(15.0, 300)
    dates = list(spy.index)
    det = _fitted()
    det.fit(vix.iloc[:100], dates[0], dates[99])
    df = det.detect_series(spy, vix, dates)
    for col in [
        "feature_as_of", "regime", "regime_score", "trend_signal",
        "drawdown_signal", "volatility_signal", "spy_close", "sma50", "sma200",
        "drawdown", "vix", "train_vix_q40", "train_vix_q70", "threshold_version",
    ]:
        assert col in df.columns
    assert len(df) == len(dates)
