"""Guarantees that the expert signal layer never calls an LLM.

The three experts are deterministic and read pre-computed features/facts/prices
only. Portfolio Manager and Risk Manager LLMs are excluded from this stage. We
patch the LLM entry points (``ModelFactory`` and the API-key accessor) to raise,
then build the news expert and the full signal layer; any LLM call would blow up.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.experts.builder import build_expert_signals
from src.experts.news import NewsExpert


def _features(rows):
    cols = ["date", "symbol", "news_relevance", "trend_direction", "price_impact_potential"]
    return pd.DataFrame(rows, columns=cols)


def _universe(prices, dates):
    from src.experiments.data import UniversePrices

    return UniversePrices(prices=prices, dates=dates)


def _cfg():
    return SimpleNamespace(
        tickers=["AAPL"],
        price_source="tiingo",
        spy_ticker="SPY",
        start_year=2017,
        train_years=4,
        calibration_years=1,
        test_years=1,
    )


@pytest.fixture
def _no_llm(monkeypatch):
    """Patch every LLM entry point to raise if touched."""
    from src.config.model_factory import ModelFactory

    def boom(*a, **k):
        raise AssertionError("an LLM was invoked during expert signal construction")

    for name in dir(ModelFactory):
        if name.startswith("get_") or name == "create_model":
            monkeypatch.setattr(ModelFactory, name, boom)


def test_news_expert_does_not_call_llm(_no_llm):
    feats = _features(
        [{"date": "2025-01-02", "symbol": "AAPL", "news_relevance": 2, "trend_direction": 1, "price_impact_potential": 1}]
    )
    sig = NewsExpert(feats).build("AAPL", [pd.Timestamp("2025-01-02"), pd.Timestamp("2025-01-03")])
    assert sig[0].available is False
    assert sig[1].available is True
    assert sig[1].signal == 1


def test_builder_excludes_portfolio_and_risk_llm(_no_llm, make_prices, fake_store):
    prices, dates = make_prices(["AAPL"], n_days=100)
    universe = _universe(prices, dates)
    spy = pd.Series(np.linspace(100.0, 200.0, len(dates)), index=pd.DatetimeIndex(dates))
    vix = pd.Series(np.full(len(dates), 20.0), index=pd.DatetimeIndex(dates))
    news = pd.DataFrame(columns=["date", "symbol", "news_relevance", "trend_direction", "price_impact_potential"])

    frame = build_expert_signals(
        _cfg(), universe=universe, news_features=news, spy=spy, vix=vix, store=fake_store
    )

    assert set(frame["expert_id"].unique()) == {"technical", "fundamental", "news"}
