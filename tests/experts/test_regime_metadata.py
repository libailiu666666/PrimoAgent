"""Regime metadata tests (Gate 3B-1).

Regime from the Gate 3A detector is attached to expert signals as metadata only:
it populates ``regime_at_signal`` / ``regime_threshold_version`` and must never
change the directional signal.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.experts.regime import build_regime_map
from src.experts.signal import (
    ExpertSignal,
    UNKNOWN_REGIME,
    UNKNOWN_REGIME_VERSION,
    feature_and_signal_time,
    signals_to_frame,
)


def _market(dates):
    spy = pd.Series(
        np.linspace(100.0, 400.0, len(dates)), index=pd.DatetimeIndex(dates, name="date")
    )
    vix = pd.Series(
        20.0 + 5.0 * np.sin(np.arange(len(dates)) * 0.05),
        index=pd.DatetimeIndex(dates, name="date"),
    )
    return spy, vix


def test_build_regime_map_has_metadata_columns():
    dates = list(pd.bdate_range("2017-01-02", "2024-12-31"))
    spy, vix = _market(dates)
    m = build_regime_map(dates, spy, vix, 2017, 4, 1, 1)
    assert not m.empty
    assert list(m.columns) == ["regime", "threshold_version"]
    assert set(m["regime"].unique()) <= {"Bull", "Neutral", "Bear"}
    # every index is a YYYY-MM-DD string
    assert all(len(x) == 10 and x[4] == "-" for x in m.index)


def test_threshold_version_varies_by_fold():
    dates = list(pd.bdate_range("2017-01-02", "2024-12-31"))
    spy, vix = _market(dates)
    m = build_regime_map(dates, spy, vix, 2017, 4, 1, 1)
    # each expanding fold has its own frozen thresholds -> multiple versions
    assert len(set(m["threshold_version"].unique())) >= 2


def test_regime_metadata_does_not_change_signal():
    # a technical signal with an explicit +1 must stay +1 after regime attach
    dates = list(pd.bdate_range("2022-01-03", "2022-12-30"))
    spy, vix = _market(dates)
    m = build_regime_map(dates, spy, vix, 2017, 4, 1, 1)

    sigs = []
    for d in dates:
        feat, sig_time = feature_and_signal_time(d)
        sigs.append(
            ExpertSignal(
                expert_id="technical",
                symbol="AAPL",
                date=d,
                feature_as_of=feat,
                signal_generated_at=sig_time,
                signal=1,
                available=True,
                signal_version="technical_sma20_50_v1",
            )
        )
    frame = signals_to_frame(sigs)
    before_signal = frame["signal"].copy()
    before_raw = frame["raw_score"].copy()

    frame["regime_at_signal"] = frame["date"].map(m["regime"]).fillna(UNKNOWN_REGIME)
    frame["regime_threshold_version"] = (
        frame["date"].map(m["threshold_version"]).fillna(UNKNOWN_REGIME_VERSION)
    )

    assert frame["signal"].tolist() == before_signal.tolist()
    assert frame["raw_score"].tolist() == before_raw.tolist()
    assert not frame["regime_at_signal"].isna().all()
    assert not frame["regime_threshold_version"].isna().all()
