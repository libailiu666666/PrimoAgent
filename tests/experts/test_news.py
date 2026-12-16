"""News expert tests (Gate 3B-1).

Verifies the conservative T+1 PIT rule: a news row dated ``T`` is only known at
``T+1``'s close, so its signal is emitted on the next trading day and ``T`` itself
is ``available=False``. Also verifies ``trend_direction`` is the sole directional
source, ``price_impact_potential`` is recorded only as raw strength, and a missing
or irrelevant-news day never becomes a fabricated HOLD.
"""
from __future__ import annotations

import pandas as pd

from src.experts.news import NewsExpert, load_news_features
from src.experts.signal import EXPERT_NEWS

DATES = [pd.Timestamp("2025-01-02"), pd.Timestamp("2025-01-03"), pd.Timestamp("2025-01-06")]


def _features(rows):
    cols = ["date", "symbol", "news_relevance", "trend_direction", "price_impact_potential"]
    return pd.DataFrame(rows, columns=cols)


def test_signal_shifted_to_next_trading_day():
    feats = _features(
        [{"date": "2025-01-02", "symbol": "AAPL", "news_relevance": 2, "trend_direction": 2, "price_impact_potential": 1}]
    )
    sig = {s.date: s for s in NewsExpert(feats).build("AAPL", DATES)}
    # T itself: news window extends to T+1 open -> not yet known -> unavailable
    assert sig[DATES[0]].available is False
    # T+1: the T-row signal becomes available, evidence points at the T row
    assert sig[DATES[1]].available is True
    assert sig[DATES[1]].signal == 1
    assert sig[DATES[1]].evidence_ids == ["nlp_features:AAPL:2025-01-02"]


def test_holiday_row_waits_until_next_trading_day():
    feats = _features(
        [{"date": "2025-01-01", "symbol": "AAPL", "news_relevance": 2, "trend_direction": 1, "price_impact_potential": 1}]
    )
    sig = {s.date: s for s in NewsExpert(feats).build("AAPL", DATES)}
    assert sig[DATES[0]].available is True
    assert sig[DATES[0]].evidence_ids == ["nlp_features:AAPL:2025-01-01"]
    assert sig[DATES[1]].available is False  # no forward fill


def test_future_row_cannot_enter_earlier_signal():
    feats = _features(
        [{"date": "2025-01-06", "symbol": "AAPL", "news_relevance": 2, "trend_direction": -1, "price_impact_potential": 1}]
    )
    assert all(not s.available for s in NewsExpert(feats).build("AAPL", DATES))


def test_ambiguous_rows_for_same_eligible_day_are_unavailable():
    feats = _features([
        {"date": "2025-01-01", "symbol": "AAPL", "news_relevance": 2, "trend_direction": 1, "price_impact_potential": 1},
        {"date": "2024-12-31", "symbol": "AAPL", "news_relevance": 2, "trend_direction": -1, "price_impact_potential": 1},
    ])
    event = NewsExpert(feats).build("AAPL", DATES)[0]
    assert event.available is False
    assert event.evidence_ids == ["ambiguous_provenance:AAPL:2025-01-02"]


def test_trend_direction_is_primary_direction():
    feats = _features(
        [
            {"date": "2025-01-02", "symbol": "AAPL", "news_relevance": 2, "trend_direction": 2, "price_impact_potential": -1},
            {"date": "2025-01-03", "symbol": "AAPL", "news_relevance": 2, "trend_direction": -2, "price_impact_potential": 1},
        ]
    )
    sig = {s.date: s for s in NewsExpert(feats).build("AAPL", DATES)}
    # direction comes from trend_direction, NOT price_impact_potential
    assert sig[DATES[0]].available is False
    assert sig[DATES[1]].signal == 1  # from 01-02 row (trend=+2)
    assert sig[DATES[2]].signal == -1  # from 01-03 row (trend=-2)


def test_price_impact_is_raw_score_only():
    feats = _features(
        [{"date": "2025-01-02", "symbol": "AAPL", "news_relevance": 2, "trend_direction": 1, "price_impact_potential": 2}]
    )
    s = {x.date: x for x in NewsExpert(feats).build("AAPL", DATES)}[DATES[1]]
    assert s.signal == 1
    assert s.raw_score == 2.0


def test_no_row_is_unavailable_not_hold():
    sig = NewsExpert(_features([])).build("AAPL", DATES)
    assert all(s.available is False and s.signal == 0 for s in sig)


def test_irrelevant_news_is_unavailable_not_hold():
    # news_relevance == 0 means no relevant news -> must NOT become a HOLD
    feats = _features(
        [{"date": "2025-01-02", "symbol": "AAPL", "news_relevance": 0, "trend_direction": 0, "price_impact_potential": 0}]
    )
    sig = NewsExpert(feats).build("AAPL", DATES)
    assert all(s.available is False and s.signal == 0 for s in sig)


def test_neutral_news_is_available_hold():
    # relevant news present but neutral direction -> explicit neutral (available)
    feats = _features(
        [{"date": "2025-01-02", "symbol": "AAPL", "news_relevance": 1, "trend_direction": 0, "price_impact_potential": 0}]
    )
    sig = {s.date: s for s in NewsExpert(feats).build("AAPL", DATES)}
    assert sig[DATES[1]].available is True
    assert sig[DATES[1]].signal == 0


def test_load_news_features_reads_real_csvs():
    df = load_news_features()
    assert {"date", "symbol", "trend_direction"}.issubset(set(df.columns))
    assert (df["symbol"].astype(str).str.isupper().all())
