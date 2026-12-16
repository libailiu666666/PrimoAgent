"""Append-only expert signal store tests (Gate 3B-1)."""
from __future__ import annotations

import pandas as pd
import pytest

from src.experts.signal import ExpertSignal, feature_and_signal_time, signals_to_frame
from src.experts.store import ExpertSignalStore


def _sig(expert_id, symbol, date_str, version, signal=1, available=True):
    d = pd.Timestamp(date_str)
    feat, sig_time = feature_and_signal_time(d)
    return ExpertSignal(
        expert_id=expert_id,
        symbol=symbol,
        date=d,
        feature_as_of=feat,
        signal_generated_at=sig_time,
        signal=signal,
        available=available,
        signal_version=version,
    )


def _frame(signals):
    return signals_to_frame(signals)


def test_append_writes_and_loads(tmp_path):
    store = ExpertSignalStore(tmp_path / "expert_signals.parquet")
    df = _frame([_sig("technical", "AAPL", "2024-01-02", "v1")])
    summary = store.append(df)
    assert summary["appended"] == 1
    loaded = store.load()
    assert len(loaded) == 1
    assert loaded.iloc[0]["symbol"] == "AAPL"


def test_append_idempotent_same_version(tmp_path):
    store = ExpertSignalStore(tmp_path / "s.parquet")
    df = _frame([_sig("technical", "AAPL", "2024-01-02", "v1")])
    store.append(df)
    summary = store.append(df)
    assert summary["appended"] == 0
    assert summary["skipped"] == 1
    assert len(store.load()) == 1


def test_refuses_different_version(tmp_path):
    store = ExpertSignalStore(tmp_path / "s.parquet")
    store.append(_frame([_sig("technical", "AAPL", "2024-01-02", "v1")]))
    with pytest.raises(ValueError):
        store.append(_frame([_sig("technical", "AAPL", "2024-01-02", "v2")]))


def test_append_new_records_preserves_existing(tmp_path):
    store = ExpertSignalStore(tmp_path / "s.parquet")
    store.append(_frame([_sig("technical", "AAPL", "2024-01-02", "v1")]))
    summary = store.append(_frame([_sig("technical", "MSFT", "2024-01-02", "v1")]))
    assert summary["appended"] == 1
    loaded = store.load()
    assert len(loaded) == 2
    assert set(loaded["symbol"]) == {"AAPL", "MSFT"}


def test_load_empty_when_missing(tmp_path):
    store = ExpertSignalStore(tmp_path / "nope.parquet")
    loaded = store.load()
    assert loaded.empty
    assert list(loaded.columns) == list(
        [
            "expert_id", "symbol", "date", "feature_as_of", "signal_generated_at",
            "signal", "raw_score", "raw_confidence", "available", "evidence_ids",
            "regime_at_signal", "regime_threshold_version", "signal_version",
        ]
    )
