"""ExpertSignal schema and PIT invariant tests (Gate 3B-1)."""
from __future__ import annotations

import pandas as pd
import pytest

from src.experts.signal import (
    EXPERT_FUNDAMENTAL,
    EXPERT_IDS,
    EXPERT_NEWS,
    EXPERT_TECHNICAL,
    SIGNAL_COLUMNS,
    ExpertSignal,
    feature_and_signal_time,
    signals_to_frame,
)


def _base(**overrides):
    kw = dict(
        expert_id=EXPERT_TECHNICAL,
        symbol="AAPL",
        date=pd.Timestamp("2024-01-02"),
        feature_as_of=feature_and_signal_time(pd.Timestamp("2024-01-02"))[0],
        signal_generated_at=feature_and_signal_time(pd.Timestamp("2024-01-02"))[1],
        signal=1,
        available=True,
        signal_version="technical_sma20_50_v1",
    )
    kw.update(overrides)
    return ExpertSignal(**kw)


def test_three_experts_only():
    assert set(EXPERT_IDS) == {EXPERT_TECHNICAL, EXPERT_FUNDAMENTAL, EXPERT_NEWS}
    assert len(EXPERT_IDS) == 3


def test_signal_must_be_in_range():
    with pytest.raises(ValueError):
        _base(signal=2)
    with pytest.raises(ValueError):
        _base(signal=-2)


def test_unknown_expert_rejected():
    with pytest.raises(ValueError):
        _base(expert_id="portfolio_manager")


def test_available_false_requires_zero_signal():
    with pytest.raises(ValueError):
        _base(available=False, signal=1)
    # available=False with signal=0 is legal (no data != neutral)
    s = _base(available=False, signal=0)
    assert s.signal == 0


def test_feature_as_of_must_not_exceed_signal_time():
    later = pd.Timestamp("2024-01-03", tz="UTC")
    earlier = pd.Timestamp("2024-01-02", tz="UTC")
    with pytest.raises(ValueError):
        _base(feature_as_of=later, signal_generated_at=earlier)


def test_feature_and_signal_time_is_tz_aware_utc():
    feat, sig = feature_and_signal_time(pd.Timestamp("2024-01-02"))
    assert feat.tzinfo is not None
    assert sig.tzinfo is not None
    assert feat == sig


def test_to_record_matches_schema():
    s = _base(raw_score=1.5, evidence_ids=["market:AAPL:2024-01-02"])
    rec = s.to_record()
    assert set(rec.keys()) == set(SIGNAL_COLUMNS)
    assert rec["date"] == "2024-01-02"
    assert rec["raw_score"] == pytest.approx(1.5)
    assert rec["signal"] == 1
    assert rec["available"] is True


def test_signals_to_frame_columns_and_roundtrip():
    s = _base()
    df = signals_to_frame([s])
    assert list(df.columns) == SIGNAL_COLUMNS
    assert len(df) == 1
    assert df.iloc[0]["expert_id"] == EXPERT_TECHNICAL


def test_empty_signals_to_frame_has_schema():
    df = signals_to_frame([])
    assert list(df.columns) == SIGNAL_COLUMNS
    assert df.empty
