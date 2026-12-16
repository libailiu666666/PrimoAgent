"""Gate 3B-1.5 event-to-active-state temporal contracts."""
from __future__ import annotations

import pandas as pd
import pytest

from src.experts.news import NewsExpert
from src.experts.signal import ExpertSignal, feature_and_signal_time, signals_to_frame
from src.experts.state import NEWS_VALID_TRADING_DAYS, build_daily_expert_states, resolve_expert_state


def _event(expert, date, signal=0, available=True, symbol="AAPL", evidence=None, regime="Bull"):
    d = pd.Timestamp(date)
    cut, generated = feature_and_signal_time(d)
    return ExpertSignal(
        expert_id=expert, symbol=symbol, date=d, feature_as_of=cut,
        signal_generated_at=generated, signal=signal, available=available,
        signal_version=f"{expert}_test_v1", evidence_ids=evidence or [],
        regime_at_signal=regime, regime_threshold_version="regime_v1",
    )


def _states(events, dates):
    frame = build_daily_expert_states(signals_to_frame(events), dates)
    return {(r.expert_id, r.symbol, r.date): r for r in frame.itertuples(index=False)}


def test_technical_starts_on_its_date_and_next_signal_supersedes():
    dates = list(pd.bdate_range("2025-05-01", periods=3))
    s = _states([_event("technical", dates[1], 1), _event("technical", dates[2], -1)], dates)
    assert not s["technical", "AAPL", dates[0]].available
    assert s["technical", "AAPL", dates[1]].signal == 1
    assert s["technical", "AAPL", dates[1]].valid_until == feature_and_signal_time(dates[2])[0]
    assert s["technical", "AAPL", dates[2]].signal == -1
    assert not s["technical", "AAPL", dates[2]].carried_forward


def test_monthly_fundamental_persists_and_next_rebalance_replaces():
    dates = list(pd.bdate_range("2025-05-01", "2025-06-04"))
    june = pd.Timestamp("2025-06-02")
    s = _states([_event("fundamental", dates[0], 1), _event("fundamental", june, 0)], dates)
    may_end = s["fundamental", "AAPL", pd.Timestamp("2025-05-30")]
    assert may_end.available and may_end.signal == 1 and may_end.carried_forward
    assert may_end.valid_until == feature_and_signal_time(june)[0]
    assert may_end.source_signal_date == dates[0]
    june_state = s["fundamental", "AAPL", june]
    assert june_state.available and june_state.signal == 0
    assert june_state.state_reason == "new_signal"  # valid evidence, zero target allocation
    assert s["fundamental", "AAPL", pd.Timestamp("2025-06-03")].signal == 0


def test_missing_fundamental_rebalance_does_not_inherit_previous_month():
    dates = list(pd.bdate_range("2025-05-01", "2025-06-04"))
    june = pd.Timestamp("2025-06-02")
    s = _states([_event("fundamental", dates[0], 1), _event("fundamental", june, 0, False)], dates)
    for d in (june, pd.Timestamp("2025-06-03")):
        assert not s["fundamental", "AAPL", d].available
        assert s["fundamental", "AAPL", d].signal == 0
        assert s["fundamental", "AAPL", d].state_reason == "missing_source"
        assert s["fundamental", "AAPL", d].source_signal_date == june


def test_news_t_plus_one_five_days_then_expired_with_source_time_preserved():
    dates = list(pd.bdate_range("2025-05-01", periods=8))
    features = pd.DataFrame([{"date": "2025-05-01", "symbol": "AAPL", "news_relevance": 1,
                              "trend_direction": 1, "price_impact_potential": 2}])
    events = NewsExpert(features).build("AAPL", dates)
    s = _states(events, dates)
    assert not s["news", "AAPL", dates[0]].available  # same-day forbidden
    source_time = events[1].signal_generated_at
    for age in range(NEWS_VALID_TRADING_DAYS):
        state = s["news", "AAPL", dates[age + 1]]
        assert state.available and state.signal == 1
        assert state.age_trading_days == age
        assert state.source_signal_generated_at == source_time
        assert state.source_signal_generated_at <= state.feature_as_of
        assert state.carried_forward == (age > 0)
        assert state.regime_at_source == ""
    expired = s["news", "AAPL", dates[6]]
    assert not expired.available and expired.signal == 0
    assert not expired.carried_forward
    assert expired.state_reason == "expired"
    assert expired.valid_until == feature_and_signal_time(dates[6])[0]


def test_new_news_supersedes_and_ambiguous_candidate_does_not_erase_active():
    dates = list(pd.bdate_range("2025-05-01", periods=8))
    events = [
        _event("news", dates[0], 1),
        _event("news", dates[2], 0, False, evidence=["ambiguous_provenance:AAPL:2025-05-05"]),
        _event("news", dates[3], -1),
    ]
    s = _states(events, dates)
    ambiguous_day = s["news", "AAPL", dates[2]]
    assert ambiguous_day.available and ambiguous_day.signal == 1
    assert ambiguous_day.source_signal_date == dates[0]
    assert ambiguous_day.state_reason == "carried_forward"
    assert s["news", "AAPL", dates[3]].signal == -1
    assert s["news", "AAPL", dates[3]].source_signal_date == dates[3]


def test_ambiguous_without_active_is_distinct_from_neutral():
    dates = list(pd.bdate_range("2025-05-01", periods=2))
    s = _states([_event("news", dates[0], 0, False, evidence=["ambiguous_provenance:AAPL:2025-05-01"])], dates)
    state = s["news", "AAPL", dates[0]]
    assert not state.available and state.signal == 0
    assert state.state_reason == "ambiguous_provenance"


def test_future_event_cannot_affect_history_and_output_is_deterministic():
    dates = list(pd.bdate_range("2025-05-01", periods=4))
    events = [_event("news", dates[2], 1), _event("fundamental", dates[0], 0)]
    frame = signals_to_frame(events)
    first = build_daily_expert_states(frame, dates)
    second = build_daily_expert_states(frame.sample(frac=1, random_state=7), dates)
    pd.testing.assert_frame_equal(first, second)
    assert not first[(first.expert_id == "news") & (first.date < dates[2])].available.any()
    assert all(first.loc[first.source_signal_generated_at.notna(), "source_signal_generated_at"] <=
               first.loc[first.source_signal_generated_at.notna(), "feature_as_of"])
    without_future = build_daily_expert_states(signals_to_frame([events[1]]), dates)
    before_future = first[(first.expert_id == "fundamental") & (first.date < dates[2])].reset_index(drop=True)
    before_without = without_future[without_future.date < dates[2]].reset_index(drop=True)
    pd.testing.assert_frame_equal(before_future, before_without, check_dtype=False)


def test_resolve_one_state_and_regime_source_are_stable():
    dates = list(pd.bdate_range("2025-05-01", periods=3))
    event = _event("fundamental", dates[0], 1, regime="Bear")
    current_regime_event = _event("technical", dates[2], 1, regime="Bull")
    state = resolve_expert_state([event, current_regime_event], "fundamental", "AAPL", feature_and_signal_time(dates[2])[0], dates)
    assert state.available and state.carried_forward
    assert state.regime_at_source == "Bear"
    assert state.regime_at_feature_as_of == "Bull"
    assert state.source_signal_generated_at == event.signal_generated_at
    with pytest.raises(ValueError):
        resolve_expert_state([event], "fundamental", "AAPL", feature_and_signal_time(dates[2])[0] + pd.Timedelta(hours=1), dates)
