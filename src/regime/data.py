"""SPY / VIX market data loading for the regime detector (Gate 3A).

Reads the Yahoo daily parquet cache. SPY uses the dividend-adjusted close
(``AdjClose``), consistent with the Gate 2 benchmark's ``close`` column; VIX is
a level index where ``Close == AdjClose``.
"""
from __future__ import annotations

from typing import List, Optional

import pandas as pd

from ..config.paths import YAHOO_DATA_DIR


def _load_yahoo_close(symbol: str) -> pd.Series:
    path = YAHOO_DATA_DIR / f"{symbol}_daily.parquet"
    if not path.exists():
        raise FileNotFoundError(f"missing market data: {path}")
    raw = pd.read_parquet(path)
    dates = pd.to_datetime(raw["Date"], errors="coerce")
    close = pd.to_numeric(raw["AdjClose"], errors="coerce")
    s = pd.Series(close.to_numpy(dtype=float), index=pd.DatetimeIndex(dates.dt.normalize(), name="date"))
    s = s[~s.index.duplicated(keep="first")].sort_index()
    s.name = symbol
    return s


def load_spy_close(ticker: str = "SPY") -> pd.Series:
    return _load_yahoo_close(ticker.upper())


def load_vix(ticker: str = "VIX") -> pd.Series:
    return _load_yahoo_close(ticker.upper())


def common_trading_dates(*series: pd.Series) -> List[pd.Timestamp]:
    """Intersection of the date indexes of the given series (ascending)."""
    if not series:
        return []
    common = set(series[0].index)
    for s in series[1:]:
        common &= set(s.index)
    return sorted(pd.Timestamp(d) for d in common)
