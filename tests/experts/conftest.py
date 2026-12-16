"""Fixtures for the expert signal layer tests (Gate 3B-1)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


@pytest.fixture(autouse=True)
def _clean_historical_mode():
    """Leave historical mode off before and after every test."""
    from src.data import historical_mode

    historical_mode.disable_historical_mode()
    yield
    historical_mode.disable_historical_mode()


@pytest.fixture
def make_prices():
    """Build a small deterministic synthetic OHLCV panel.

    Returns ``(prices, dates)``; ``prices`` maps symbol -> DataFrame indexed by
    business dates with ``open/high/low/close/volume`` columns.
    """

    def _make(symbols, n_days: int = 80, start: str = "2024-01-02", seed: int = 0):
        rng = np.random.default_rng(seed)
        dates = list(pd.bdate_range(start, periods=n_days))
        prices = {}
        for j, s in enumerate(symbols):
            base = 100.0 + 10.0 * j
            rets = rng.normal(0.0004, 0.012, n_days)
            close = base * np.cumprod(1.0 + rets)
            open_ = close * (1.0 + rng.normal(0.0, 0.0005, n_days))
            high = np.maximum(open_, close) * 1.002
            low = np.minimum(open_, close) * 0.998
            prices[s] = pd.DataFrame(
                {
                    "open": open_,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": np.full(n_days, 1_000_000.0),
                },
                index=pd.DatetimeIndex(dates, name="date"),
            )
        return prices, dates

    return _make


@pytest.fixture
def fake_store():
    """A duck-typed store returning empty fundamentals for any query."""

    class _Store:
        def get_fundamentals(self, symbol, as_of):
            return pd.DataFrame()

    return _Store()
