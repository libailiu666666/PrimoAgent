"""Point-in-time portfolio return history for volatility estimation (R1).

The volatility estimate uses the *original* target portfolio's trailing daily
returns, computed with the target weights held fixed over the window and cash
earning zero. The window is strictly bounded by the decision date's close
(``index <= as_of``): the estimate never reads the execution day or any future
bar.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import pandas as pd

from .constants import VOL_WINDOW


def portfolio_return_series(
    stock_weights: Dict[str, float],
    closes: pd.DataFrame,
    as_of,
    window: int = VOL_WINDOW,
) -> Tuple[pd.Series, List[str]]:
    """Return ``(returns, missing_symbols)`` for the trailing window.

    ``closes`` is a DataFrame indexed by trading date with one column per
    symbol. The portfolio return on day ``t`` is ``sum_s w_s * r_s(t)`` where
    ``r_s`` is the close-to-close return and cash weight earns zero. Any row
    with a NaN for a required symbol is dropped (missing data is never silently
    zeroed). Symbols required by ``stock_weights`` but absent from ``closes``
    are reported in ``missing_symbols``.
    """
    w = {s: float(v) for s, v in (stock_weights or {}).items() if v and v > 0}
    if not w:
        return pd.Series(dtype=float), []

    missing = [s for s in w if s not in closes.columns]
    syms = [s for s in w if s in closes.columns]
    if not syms:
        return pd.Series(dtype=float), missing

    sub = closes[syms].sort_index()
    sub = sub[sub.index <= pd.Timestamp(as_of)]
    sub = sub.tail(window + 1)
    if len(sub) < 2:
        return pd.Series(dtype=float), missing

    rets = sub.pct_change(fill_method=None).iloc[1:]
    rets = rets.dropna()  # drop rows missing any required symbol
    port = rets.dot(pd.Series({s: w[s] for s in syms}))
    return port, missing
