"""Signal-layer orchestrator (Gate 3B-1).

Builds the three independent experts over the full universe x trading-date grid,
attaches Gate 3A regime metadata by date, and returns a single DataFrame of
``ExpertSignal`` records. No Portfolio Manager / Risk Manager LLM is called and
no signal is adjusted by regime or by any test return.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from ..data.historical_store import HistoricalDataStore
from ..experiments.data import load_universe
from ..regime.data import load_spy_close, load_vix
from .fundamental import FundamentalExpert
from .news import NewsExpert, load_news_features
from .regime import build_regime_map
from .signal import (
    SIGNAL_COLUMNS,
    UNKNOWN_REGIME,
    UNKNOWN_REGIME_VERSION,
    signals_to_frame,
)
from .technical import TechnicalExpert


def build_expert_signals(
    cfg,
    *,
    universe=None,
    news_features: Optional[pd.DataFrame] = None,
    spy: Optional[pd.Series] = None,
    vix: Optional[pd.Series] = None,
    store: Optional[HistoricalDataStore] = None,
) -> pd.DataFrame:
    """Build all three experts' signals over the universe's common dates.

    Optional dependencies can be injected for tests; any omitted one is loaded
    from disk.
    """
    if universe is None:
        universe = load_universe(cfg.tickers, cfg.price_source)
    if not universe.dates:
        raise RuntimeError("universe produced no common trading dates")

    dates = universe.dates
    store = store if store is not None else HistoricalDataStore(mode="historical")
    if news_features is None:
        news_features = load_news_features()

    technical = TechnicalExpert(sma_fast=20, sma_slow=50)
    fundamental = FundamentalExpert(store)
    news = NewsExpert(news_features)

    frames = []
    # Fundamental is a monthly cross-sectional top-K ranking over the whole
    # universe, so it is built once (not per symbol) to mirror Gate 2.
    frames.append(fundamental.build(universe.symbols, dates))
    for symbol in universe.symbols:
        frames.append(technical.build(symbol, universe.prices[symbol], dates))
        frames.append(news.build(symbol, dates))

    signals = signals_to_frame([s for chunk in frames for s in chunk])

    # Attach regime metadata by date (market-wide; never alters the signal).
    if spy is None:
        spy = load_spy_close(cfg.spy_ticker)
    if vix is None:
        vix = load_vix()
    regime_map = build_regime_map(
        dates,
        spy,
        vix,
        cfg.start_year,
        cfg.train_years,
        cfg.calibration_years,
        cfg.test_years,
    )
    if not regime_map.empty:
        signals["regime_at_signal"] = (
            signals["date"].map(regime_map["regime"]).fillna(UNKNOWN_REGIME)
        )
        signals["regime_threshold_version"] = (
            signals["date"].map(regime_map["threshold_version"]).fillna(UNKNOWN_REGIME_VERSION)
        )
    else:
        signals["regime_at_signal"] = UNKNOWN_REGIME
        signals["regime_threshold_version"] = UNKNOWN_REGIME_VERSION

    return signals[SIGNAL_COLUMNS]
