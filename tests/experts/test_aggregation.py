"""Gate 3B-1 Item 3: ``available=False`` is never a HOLD.

A future aggregation/fusion interface (Dynamic Weight is NOT implemented this
round) must operate only on the ``available=True`` subset. These tests pin the
contract: unavailable placeholders carry no directional opinion and must be
dropped before any cross-expert aggregation.
"""
from __future__ import annotations

import pandas as pd
import pytest

from src.experts.signal import ExpertSignal, feature_and_signal_time, signals_to_frame
from src.experts.coverage import by_signal


def _sig(expert_id, symbol, date_str, signal, available, raw_score=None):
    d = pd.Timestamp(date_str)
    feat, t = feature_and_signal_time(d)
    return ExpertSignal(
        expert_id=expert_id,
        symbol=symbol,
        date=d,
        feature_as_of=feat,
        signal_generated_at=t,
        signal=signal,
        available=available,
        signal_version="test_v1",
        raw_score=raw_score,
    )


def test_unavailable_with_nonzero_signal_raises():
    # available=False must never carry a directional opinion (no HOLD shortcut).
    with pytest.raises(ValueError):
        _sig("news", "AAPL", "2024-01-02", 1, False)


def test_unavailable_is_never_hold():
    frame = signals_to_frame(
        [
            _sig("technical", "AAPL", "2024-01-02", 1, True, raw_score=1.0),
            _sig("fundamental", "AAPL", "2024-01-02", 0, False),
            _sig("news", "AAPL", "2024-01-02", -1, True, raw_score=-2.0),
            _sig("news", "MSFT", "2024-01-02", 0, False),
        ]
    )
    assert (frame.loc[~frame["available"], "signal"] == 0).all()


def test_future_aggregation_operates_only_on_available():
    frame = signals_to_frame(
        [
            _sig("technical", "AAPL", "2024-01-02", 1, True, raw_score=1.0),
            _sig("fundamental", "AAPL", "2024-01-02", 0, True, raw_score=0.0),
            _sig("news", "AAPL", "2024-01-02", -1, True, raw_score=-2.0),
            _sig("news", "MSFT", "2024-01-02", 0, False),
        ]
    )

    avail = frame[frame["available"]]

    # A future fusion pivots to one signal per expert; only available records
    # may feed it, so an unavailable-only symbol is dropped entirely.
    pivot = avail.pivot_table(index="symbol", columns="expert_id", values="signal", aggfunc="count")
    assert set(pivot.columns) == {"technical", "fundamental", "news"}
    assert "MSFT" not in pivot.index  # its only record was unavailable
    assert pivot.loc["AAPL"].sum() == 3  # three available experts remain


def test_signal_coverage_does_not_count_unavailable_as_hold():
    frame = signals_to_frame([
        _sig("news", "AAPL", "2024-01-02", 0, False),
        _sig("news", "MSFT", "2024-01-02", 0, True),
    ])
    summary = by_signal(frame)
    assert len(summary) == 1
    assert summary.iloc[0]["label"] == "HOLD"
    assert summary.iloc[0]["total"] == 1
