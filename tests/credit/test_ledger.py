"""成熟时间、跨分区、不可用/中性及不可改写的真实反例测试。"""
from dataclasses import replace
import json

import pandas as pd
import pytest

from src.credit.ledger import CausalCreditLedger, build_mature_records
from src.data.contracts import close_time_utc, open_time_utc
from src.experts.signal import ExpertSignal, signals_to_frame


@pytest.fixture
def panel():
    # 跨周末和 Memorial Day，不能使用 BDay 或日历日平移。
    dates = [pd.Timestamp(d) for d in ["2025-05-23", "2025-05-27", "2025-05-28",
                                      "2025-05-29", "2025-05-30", "2025-06-02", "2025-06-03"]]
    frame = pd.DataFrame(dict(open=[100.] * 7, close=[101., 102., 103., 104., 105., 110., 120.],
                              available_at=[close_time_utc(d) for d in dates]), index=dates)
    return dates, {"AAPL": frame}


def event(d, signal=1, available=True, expert="technical"):
    return ExpertSignal(expert_id=expert, symbol="AAPL", date=d, feature_as_of=close_time_utc(d),
                        signal_generated_at=close_time_utc(d), signal=signal, available=available,
                        signal_version=expert + "_test_v1", evidence_ids=["evidence:1"],
                        regime_at_signal="Bull", regime_threshold_version="threshold_v1")


def build(panel, events=None, cut=None, horizon=5, track="track_a"):
    dates, prices = panel
    return build_mature_records(signals_to_frame(events or [event(dates[0])]), dates, prices,
                                feature_as_of=cut if cut is not None else close_time_utc(dates[-1]),
                                track=track, price_snapshot_id="frozen_prices_v1", horizon_trading_days=horizon)


def test_holiday_t_plus_one_and_fixed_horizon(panel):
    records, stats = build(panel)
    r = records[0]
    assert r.execution_at == open_time_utc("2025-05-27")
    assert r.outcome_end_at == close_time_utc("2025-06-02")
    assert r.entry_price == 100 and r.exit_price == 110
    assert r.realized_return == pytest.approx(.10)
    assert r.direction_correct is True and stats["matured"] == 1


def test_before_and_exact_maturity_boundary(panel, tmp_path):
    boundary = close_time_utc(panel[0][5])
    assert build(panel, cut=boundary - pd.Timedelta(nanoseconds=1))[0] == []
    records, _ = build(panel, cut=boundary)
    ledger = CausalCreditLedger(tmp_path / "credit.jsonl")
    with pytest.raises(ValueError, match="未成熟"):
        ledger.append(records, feature_as_of=boundary - pd.Timedelta(nanoseconds=1))
    assert not ledger.path.exists()
    ledger.append(records, feature_as_of=boundary)
    assert ledger.history(feature_as_of=boundary - pd.Timedelta(nanoseconds=1), track="track_a").empty
    assert len(ledger.history(feature_as_of=boundary, track="track_a")) == 1


def test_delayed_exit_quote_not_just_window_end(panel):
    dates, prices = panel
    delayed = close_time_utc(dates[5]) + pd.Timedelta(days=1)
    prices["AAPL"].loc[dates[5], "available_at"] = delayed
    assert not build(panel, cut=close_time_utc(dates[5]))[0]
    assert build(panel, cut=delayed)[0][0].outcome_available_at == delayed


def test_delayed_entry_quote_also_controls_maturity(panel):
    dates, prices = panel
    delayed = close_time_utc(dates[6]) + pd.Timedelta(hours=1)
    prices["AAPL"].loc[dates[1], "available_at"] = delayed
    assert not build(panel)[0]
    assert build(panel, cut=delayed)[0][0].outcome_available_at == delayed


def test_unavailable_excluded_but_neutral_retained(panel):
    dates, _ = panel
    records, stats = build(panel, [event(dates[0], signal=0, available=False),
                                  event(dates[0], signal=0, expert="fundamental")])
    assert stats["unavailable"] == 1 and len(records) == 1
    assert records[0].signal == 0 and records[0].directional_credit == 0
    assert records[0].direction_correct is None


def test_short_opinion_credit_is_diagnostic_not_long_only_trade(panel):
    r = build(panel, [event(panel[0][0], signal=-1)])[0][0]
    assert r.directional_credit == pytest.approx(-.10) and r.direction_correct is False


def test_zero_return_has_no_direction_hit(panel):
    panel[1]["AAPL"].loc[panel[0][5], "close"] = 100.
    r = build(panel)[0][0]
    assert r.realized_return == 0 and r.direction_correct is None


@pytest.mark.parametrize("value", [0, -1, 1.5, True])
def test_invalid_horizon_rejected(panel, value):
    with pytest.raises(ValueError):
        build(panel, horizon=value)


@pytest.mark.parametrize("cut", ["2025-06-03", pd.NaT])
def test_naive_or_missing_cut_rejected(panel, tmp_path, cut):
    with pytest.raises(ValueError):
        build(panel, cut=cut)
    with pytest.raises(ValueError):
        CausalCreditLedger(tmp_path / "x").history(feature_as_of=cut, track="track_a")


def test_future_signal_and_premature_bar_rejected(panel):
    frame = signals_to_frame([event(panel[0][0])])
    frame["signal_generated_at"] = open_time_utc(panel[0][1])
    with pytest.raises(ValueError):
        build_mature_records(frame, *panel, feature_as_of=close_time_utc(panel[0][-1]),
                             track="track_a", price_snapshot_id="p")
    panel[1]["AAPL"].loc[panel[0][5], "available_at"] = open_time_utc(panel[0][5])
    with pytest.raises(ValueError, match="可得时点"):
        build(panel)


def test_missing_price_does_not_shift_or_fill_horizon(panel):
    dates, prices = panel
    prices["AAPL"] = prices["AAPL"].drop(dates[5])
    records, stats = build(panel)
    assert not records and stats["missing_price"] == 1


def test_incomplete_tail_is_not_a_shorter_outcome(panel):
    records, stats = build(panel, [event(panel[0][3])])
    assert not records and stats["immature"] == 1


def test_append_idempotent_and_conflict_never_overwrites(panel, tmp_path):
    records, _ = build(panel)
    r = records[0]
    ledger = CausalCreditLedger(tmp_path / "ledger.jsonl")
    cut = close_time_utc(panel[0][-1])
    assert ledger.append([r, r], feature_as_of=cut) == {"appended": 1, "skipped": 1}
    original = ledger.path.read_bytes()
    assert ledger.append([r], feature_as_of=cut) == {"appended": 0, "skipped": 1}
    with pytest.raises(ValueError, match="改写"):
        ledger.append([replace(r, price_snapshot_id="revised")], feature_as_of=cut)
    assert ledger.path.read_bytes() == original


def test_atomic_batch_rejects_hidden_immature_record(panel, tmp_path):
    first = build(panel)[0][0]
    second = build(panel, [event(panel[0][1])])[0][0]
    ledger = CausalCreditLedger(tmp_path / "ledger.jsonl")
    with pytest.raises(ValueError, match="未成熟"):
        ledger.append([first, second], feature_as_of=first.outcome_available_at)
    assert not ledger.path.exists()


def test_past_history_invariant_after_future_results_added(panel, tmp_path):
    cut = close_time_utc(panel[0][5])
    early = build(panel, cut=cut)[0]
    ledger = CausalCreditLedger(tmp_path / "ledger.jsonl")
    ledger.append(early, feature_as_of=cut)
    before = ledger.history(feature_as_of=cut, track="track_a")
    future = build(panel, [event(panel[0][1])])[0]
    ledger.append(future, feature_as_of=close_time_utc(panel[0][-1]))
    pd.testing.assert_frame_equal(before, ledger.history(feature_as_of=cut, track="track_a"))
    assert len(ledger.history(feature_as_of=close_time_utc(panel[0][-1]), track="track_a")) == 2


def test_future_price_mutation_cannot_change_past_results(panel):
    cut = close_time_utc(panel[0][5])
    events = [event(panel[0][0]), event(panel[0][1])]
    before, _ = build(panel, events, cut=cut)
    panel[1]["AAPL"].loc[panel[0][6], "close"] = 1_000_000.
    after, _ = build(panel, events, cut=cut)
    assert [r.to_record() for r in before] == [r.to_record() for r in after]


def test_split_boundary_purges_crossing_and_exact_boundary_results(panel, tmp_path):
    rows, _ = build(panel, [event(panel[0][0]), event(panel[0][1])])
    ledger = CausalCreditLedger(tmp_path / "ledger.jsonl")
    cut = close_time_utc(panel[0][-1])
    ledger.append(rows, feature_as_of=cut)
    # 即使离线已见所有结果，训练集仍必须在校准开始前严格成熟。
    frame = ledger.history(feature_as_of=cut, track="track_a", prediction_end=open_time_utc(panel[0][2]),
                           outcome_before=rows[1].outcome_available_at)
    assert frame.prediction_id.tolist() == [rows[0].prediction_id]
    assert ledger.history(feature_as_of=cut, track="track_a", outcome_before=rows[0].outcome_available_at).empty


def test_tracks_horizons_versions_are_not_implicitly_mixed(panel, tmp_path):
    a = build(panel)[0][0]
    b = build(panel, track="track_b")[0][0]
    one = build(panel, horizon=1)[0][0]
    ledger = CausalCreditLedger(tmp_path / "ledger.jsonl")
    cut = close_time_utc(panel[0][-1])
    ledger.append([a, b, one], feature_as_of=cut)
    assert len(ledger.history(feature_as_of=cut, track="track_a")) == 1
    assert len(ledger.history(feature_as_of=cut, track="track_b")) == 1
    assert len(ledger.history(feature_as_of=cut, track="track_a", horizon_trading_days=1)) == 1
    assert ledger.history(feature_as_of=cut, track="track_a", signal_version="old_v0").empty
    with pytest.raises(ValueError):
        ledger.history(feature_as_of=cut, track="all")


def test_forged_early_maturity_and_malformed_storage_fail_closed(panel, tmp_path):
    record = build(panel)[0][0]
    with pytest.raises(ValueError, match="全部结果"):
        replace(record, outcome_available_at=record.outcome_end_at - pd.Timedelta(seconds=1))
    row = record.to_record()
    row["outcome_available_at"] = record.feature_as_of.isoformat()
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        CausalCreditLedger(path).history(feature_as_of=close_time_utc(panel[0][-1]), track="track_a")


def test_duplicate_signal_events_and_unsorted_calendar_rejected(panel):
    e = event(panel[0][0])
    with pytest.raises(ValueError, match="重复"):
        build(panel, [e, e])
    with pytest.raises(ValueError, match="交易日期"):
        build((list(reversed(panel[0])), panel[1]))


def test_dst_uses_exchange_time_not_fixed_utc_offset():
    dates = [pd.Timestamp(d) for d in ["2025-03-07", "2025-03-10"]]
    prices = {"AAPL": pd.DataFrame(dict(open=[100., 100.], close=[100., 101.],
                                        available_at=[close_time_utc(d) for d in dates]), index=dates)}
    r = build((dates, prices), horizon=1)[0][0]
    assert r.feature_as_of.hour == 21
    assert r.execution_at.hour == 13 and r.execution_at.minute == 30
    assert r.outcome_available_at.hour == 20


def test_carried_news_state_not_input_as_new_prediction(panel):
    # 同一事件持有五天不会成为五个独立历史结果；新入口仅接受信号事件 schema。
    frame = signals_to_frame([event(panel[0][0], expert="news")])
    records, stats = build_mature_records(frame, *panel, feature_as_of=close_time_utc(panel[0][-1]),
                                         track="track_b", price_snapshot_id="p")
    assert len(records) == 1 and stats["candidates"] == 1
    assert records[0].prediction_kind == "signal_event"
    from src.experts.state import build_daily_expert_states
    states = build_daily_expert_states(frame, panel[0])
    assert states.available.sum() == 5
    with pytest.raises(ValueError, match="独立 ExpertSignal"):
        build_mature_records(states, *panel, feature_as_of=close_time_utc(panel[0][-1]),
                             track="track_b", price_snapshot_id="p")
