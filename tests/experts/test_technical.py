"""Technical expert tests (Gate 3B-1).

Verifies parity with the frozen Gate 2 ``technical_only`` SMA20/SMA50 rule, the
trailing-window no-lookahead property, and determinism.
"""
from __future__ import annotations

import pandas as pd

from src.experts.signal import EXPERT_TECHNICAL
from src.experts.technical import TechnicalExpert


def test_signal_matches_sma_crossover_rule(make_prices):
    prices, dates = make_prices(["AAPL"], n_days=120, seed=1)
    close = prices["AAPL"]["close"]

    expert = TechnicalExpert(sma_fast=20, sma_slow=50)
    signals = expert.build("AAPL", prices["AAPL"], dates)
    by_date = {s.date: s for s in signals}

    fast = close.rolling(20).mean()
    slow = close.rolling(50).mean()

    for d in dates:
        s = by_date[d]
        f, sl = fast.loc[d], slow.loc[d]
        if pd.isna(f) or pd.isna(sl):
            assert s.available is False and s.signal == 0
            continue
        expected = 1 if f > sl else (-1 if f < sl else 0)
        assert s.signal == expected
        assert s.available is True
        assert s.raw_score == f - sl


def test_version_encodes_parameters():
    e20 = TechnicalExpert(sma_fast=20, sma_slow=50)
    e10 = TechnicalExpert(sma_fast=10, sma_slow=50)
    assert e20.signal_version == "technical_sma20_50_v1"
    assert e10.signal_version != e20.signal_version


def test_fast_must_be_less_than_slow():
    import pytest

    with pytest.raises(ValueError):
        TechnicalExpert(sma_fast=50, sma_slow=20)


def test_no_lookahead(make_prices):
    prices, dates = make_prices(["AAPL"], n_days=120, seed=2)
    close = prices["AAPL"]["close"]

    full = TechnicalExpert().build("AAPL", prices["AAPL"], dates)
    # truncating the future must not change earlier signals
    trunc_dates = dates[:60]
    trunc_prices = prices["AAPL"].loc[trunc_dates]
    trunc = TechnicalExpert().build("AAPL", trunc_prices, trunc_dates)

    full_head = {s.date: s for s in full}
    for s in trunc:
        assert full_head[s.date].signal == s.signal
        assert full_head[s.date].available == s.available


def test_deterministic(make_prices):
    prices, dates = make_prices(["AAPL", "MSFT"], n_days=120, seed=3)
    a = TechnicalExpert().build("AAPL", prices["AAPL"], dates)
    b = TechnicalExpert().build("AAPL", prices["AAPL"], dates)
    assert [s.signal for s in a] == [s.signal for s in b]
    assert [s.raw_score for s in a] == [s.raw_score for s in b]
