"""Shared synthetic fixtures for fusion-layer tests."""
from __future__ import annotations

import pandas as pd
import pytest


@pytest.fixture
def make_dates():
    def _make(n=40, start="2021-01-01"):
        return [pd.Timestamp(d) for d in pd.bdate_range(start, periods=n)]

    return _make


@pytest.fixture
def make_flat_prices():
    def _make(dates, symbols, ret):
        """Constant open/close per symbol so each 5-day window return == ret[symbol]."""
        out = {}
        for s in symbols:
            o = 100.0
            c = 100.0 * (1.0 + ret.get(s, 0.0))
            out[s] = pd.DataFrame(
                {"open": [o] * len(dates), "close": [c] * len(dates)},
                index=pd.DatetimeIndex(dates, name="date"),
            )
        return out

    return _make


@pytest.fixture
def make_states():
    def _make(dates, symbols, *, tech_long=(), fund_long=(), tech_available=True, fund_available=True):
        rows = []
        for d in dates:
            for s in symbols:
                rows.append(
                    {
                        "expert_id": "technical",
                        "symbol": s,
                        "date": d,
                        "available": tech_available,
                        "signal": 1 if s in tech_long else 0,
                    }
                )
                rows.append(
                    {
                        "expert_id": "fundamental",
                        "symbol": s,
                        "date": d,
                        "available": fund_available,
                        "signal": 1 if s in fund_long else 0,
                    }
                )
        return pd.DataFrame(rows)

    return _make
