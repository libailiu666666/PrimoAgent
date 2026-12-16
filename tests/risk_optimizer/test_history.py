"""Point-in-time return-history tests (P5A)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.risk_optimizer.constants import VOL_WINDOW
from src.risk_optimizer.history import portfolio_return_series


def _closes(n=100, seed=0, symbols=("A", "B")):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=n)
    data = {}
    for j, s in enumerate(symbols):
        base = 100.0 + 10.0 * j
        close = base * np.cumprod(1.0 + rng.normal(0.0, 0.01, n))
        data[s] = close
    return pd.DataFrame(data, index=pd.DatetimeIndex(dates, name="date"))


def test_window_returns_exactly_window_values():
    closes = _closes(n=100)
    rets, missing = portfolio_return_series({"A": 0.5, "B": 0.5}, closes, closes.index[-1])
    assert missing == []
    assert len(rets) == VOL_WINDOW


def test_window_ends_at_as_of_inclusive():
    closes = _closes(n=100)
    as_of = closes.index[70]
    rets, _ = portfolio_return_series({"A": 1.0}, closes, as_of)
    # Returns must not extend beyond as_of.
    assert (rets.index <= as_of).all()
    assert len(rets) == VOL_WINDOW


def test_future_data_does_not_change_history():
    closes = _closes(n=200)
    as_of = closes.index[100]
    rets_trunc, _ = portfolio_return_series({"A": 1.0}, closes.loc[:as_of], as_of)
    rets_full, _ = portfolio_return_series({"A": 1.0}, closes, as_of)
    pd.testing.assert_series_equal(rets_trunc, rets_full)


def test_early_history_uses_what_is_available():
    closes = _closes(n=20)
    rets, _ = portfolio_return_series({"A": 1.0}, closes, closes.index[-1])
    # 20 closes -> 19 returns (< 60); must not fabricate more.
    assert len(rets) == 19


def test_missing_symbol_reported():
    closes = _closes(n=60, symbols=("A",))
    rets, missing = portfolio_return_series({"A": 0.5, "B": 0.5}, closes, closes.index[-1])
    assert missing == ["B"]
    # The remaining symbol still produces a return series.
    assert len(rets) > 0


def test_no_symbols_available_returns_empty():
    closes = _closes(n=60, symbols=("A",))
    rets, missing = portfolio_return_series({"B": 1.0}, closes, closes.index[-1])
    assert missing == ["B"]
    assert len(rets) == 0


def test_nan_rows_dropped_not_zeroed():
    closes = _closes(n=60, symbols=("A", "B"))
    closes.loc[closes.index[10], "B"] = np.nan  # a missing price mid-window
    rets, _ = portfolio_return_series({"A": 0.5, "B": 0.5}, closes, closes.index[-1])
    # The NaN row must be dropped, not silently treated as zero return.
    assert not rets.isna().any()
    assert len(rets) < VOL_WINDOW
