"""T6.2 专项测试：统一单日/回测风险校验、空/稀疏覆盖率、来源与证据审计、决策与执行影响分离。

完整覆盖要求的全部 12 项新增测试场景：
  1. 单日决策未来时间风险
  2. 单日决策非法时间风险
  3. 单日决策弃权与等级冲突
  4. 空风险 schedule
  5. 稀疏风险 schedule 覆盖率
  6. 空证据对象（含仅当天日期精度无证据、仅 pit_audit.analysis_date + evidence=[{}]）
  7. 股票代码不匹配
  8. 分析日期不匹配
  9. available_at 晚于收盘
 10. replay 混入 mock 数据
 11. 回测末日不可执行干预
 12. 正常可执行干预
"""
from __future__ import annotations

import json

import pytest

from integration.service import get_backtest, get_trading_decision
from trading_engine.backtest import run_three_strategy_backtest
from trading_engine.data_provider import HistoricalDataProvider
from trading_engine.engine import run_five_agent_pipeline
from trading_engine.replay import replay_historical_decision


def _valid_evidence(tag: str = "ev1"):
    return [
        {
            "news_id": tag,
            "source": "public_news_test",
            "quote": "Confirmed AI privacy data leakage affecting target company.",
            "url": "https://example.com/news/1",
        }
    ]


# 1. 单日决策未来时间风险（GPT 实测案：META 2025-05-28 注入 2099 年 critical）
def test_01_single_day_future_risk_rejected():
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    assert base["status"] == "ok"
    assert base["base_signal"] == "BUY"

    res = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override={
            "status": "ok",
            "symbol": "META",
            "analysis_date": "2025-05-28",
            "data_mode": "replay",
            "risk_level": "critical",
            "known_at": "2099-01-01T00:00:00+00:00",
            "evidence": _valid_evidence(),
        },
    )
    assert res["final_signal"] == base["base_signal"]
    assert res["final_position"] == base["base_position"]
    assert res["risk_level"] == "unknown"
    assert res["raw_risk_level"] == "critical"
    assert res["pit_check"]["passed"] is False
    assert res["pit_check"]["risk_validation_passed"] is False
    assert res["risk"]["raw_ai_safety"]["risk_level"] == "critical"
    assert res["risk"]["adopted_ai_safety"]["risk_level"] == "unknown"
    json.dumps(res, allow_nan=False)


# 2. 单日决策非法时间风险（META 2025-05-28 注入 known_at="invalid"）
def test_02_single_day_invalid_known_at_rejected():
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    res = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override={
            "status": "ok",
            "symbol": "META",
            "analysis_date": "2025-05-28",
            "data_mode": "replay",
            "risk_level": "critical",
            "known_at": "invalid",
            "evidence": _valid_evidence(),
        },
    )
    assert res["final_signal"] == base["base_signal"]
    assert res["final_position"] == base["base_position"]
    assert res["risk_level"] == "unknown"
    assert res["pit_check"]["passed"] is False
    assert res["pit_check"]["risk_time_violation"] is True


# 3. 单日决策弃权与等级冲突（status="abstained" + risk_level="high"）
def test_03_single_day_abstained_level_conflict_rejected():
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    res = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override={
            "status": "abstained",
            "symbol": "META",
            "analysis_date": "2025-05-28",
            "data_mode": "replay",
            "risk_level": "high",
            "known_at": "2025-05-28T15:00:00+00:00",
            "evidence": _valid_evidence(),
        },
    )
    assert res["final_signal"] == base["base_signal"]
    assert res["final_position"] == base["base_position"]
    assert res["risk_level"] == "unknown"
    assert res["raw_risk_level"] == "high"
    assert res["pit_check"]["passed"] is False
    assert len(res["risk"]["validation"]["violations"]) >= 1


# 4. 空风险 schedule（GPT 实测案：META 2025-05-28..2025-06-03 ai_risk_schedule={}）
def test_04_empty_risk_schedule_zero_coverage_and_not_formal():
    res = get_backtest(
        "META",
        "2025-05-28",
        "2025-06-03",
        data_mode="replay",
        ai_risk_schedule={},
        is_formal_ai_safety_experiment=True,
    )
    assert res["status"] == "ok"
    ra = res["risk_audit"]
    assert ra["total_days"] == 5
    assert ra["uncovered_days"] == 5
    assert ra["assessed_days"] == 0
    assert ra["valid_risk_days"] == 0
    assert ra["risk_coverage_rate"] == 0.0
    assert ra["assessment_coverage_rate"] == 0.0
    assert ra["event_coverage_rate"] == 0.0
    assert ra["formal_experiment_eligible"] is False
    assert res["protocol"]["is_formal_ai_safety_experiment"] is False


# 5. 稀疏风险 schedule 覆盖率（5 天中仅 1 天有事件，其余 4 天为 uncovered）
def test_05_sparse_risk_schedule_coverage_separated():
    res = get_backtest(
        "META",
        "2025-05-28",
        "2025-06-03",
        data_mode="replay",
        ai_risk_schedule={
            "2025-05-28": {
                "status": "ok",
                "symbol": "META",
                "analysis_date": "2025-05-28",
                "data_mode": "replay",
                "risk_level": "high",
                "known_at": "2025-05-28T15:00:00+00:00",
                "evidence": _valid_evidence(),
            }
        },
    )
    assert res["status"] == "ok"
    ra = res["risk_audit"]
    assert ra["total_days"] == 5
    assert ra["assessed_days"] == 1
    assert ra["uncovered_days"] == 4
    assert ra["valid_risk_days"] == 1
    assert ra["actionable_risk_days"] == 1
    assert ra["risk_coverage_rate"] == pytest.approx(0.2)
    assert ra["event_coverage_rate"] == pytest.approx(0.2)
    assert ra["formal_experiment_eligible"] is False


# 6. 空证据对象 & 仅当天日期精度无证据 & 仅 pit_audit.analysis_date + evidence=[{}]
def test_06_empty_evidence_and_date_only_same_day_rejected():
    # Case 6a: 仅传当天日期精度 known_at="2025-05-28" 且无证据
    res_a = run_three_strategy_backtest(
        "META",
        "2025-05-28",
        "2025-06-03",
        data_mode="replay",
        ai_risk_schedule={
            "2025-05-28": {
                "status": "ok",
                "symbol": "META",
                "analysis_date": "2025-05-28",
                "data_mode": "replay",
                "risk_level": "critical",
                "known_at": "2025-05-28",  # 仅日期精度且同日，不可默认收盘前已知
                "evidence": [],
            }
        },
        ai_safety_risk_source="external_pit_risk_series",
        is_formal_ai_safety_experiment=True,
    )
    assert res_a["strategies"]["strategy_c"]["metrics"]["ai_decision_adjustments"] == 0
    assert res_a["risk_audit"]["validation_rejected_days"] == 1
    assert res_a["protocol"]["pit_no_lookahead"] is False
    assert res_a["protocol"]["is_formal_ai_safety_experiment"] is False

    # Case 6b: 仅传 pit_audit.analysis_date + evidence=[{}]
    res_b = run_three_strategy_backtest(
        "META",
        "2025-05-28",
        "2025-06-03",
        data_mode="replay",
        ai_risk_schedule={
            "2025-05-28": {
                "status": "ok",
                "symbol": "META",
                "analysis_date": "2025-05-28",
                "data_mode": "replay",
                "risk_level": "critical",
                "pit_audit": {"analysis_date": "2025-05-28"},
                "evidence": [{}],
            }
        },
        ai_safety_risk_source="external_pit_risk_series",
        is_formal_ai_safety_experiment=True,
    )
    assert res_b["strategies"]["strategy_c"]["metrics"]["ai_decision_adjustments"] == 0
    assert res_b["risk_audit"]["validation_rejected_days"] == 1
    assert res_b["protocol"]["pit_no_lookahead"] is False
    assert res_b["protocol"]["is_formal_ai_safety_experiment"] is False


# 7. 股票代码不匹配
def test_07_symbol_mismatch_rejected():
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    res = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override={
            "status": "ok",
            "symbol": "AAPL",  # 错误股票代码
            "analysis_date": "2025-05-28",
            "data_mode": "replay",
            "risk_level": "critical",
            "known_at": "2025-05-28T15:00:00+00:00",
            "evidence": _valid_evidence(),
        },
    )
    assert res["final_signal"] == base["base_signal"]
    assert res["final_position"] == base["base_position"]
    assert res["risk_level"] == "unknown"
    assert res["pit_check"]["passed"] is False


# 8. 分析日期不匹配
def test_08_analysis_date_mismatch_rejected():
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    res = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override={
            "status": "ok",
            "symbol": "META",
            "analysis_date": "2025-05-20",  # 错误分析日期
            "data_mode": "replay",
            "risk_level": "critical",
            "known_at": "2025-05-28T15:00:00+00:00",
            "evidence": _valid_evidence(),
        },
    )
    assert res["final_signal"] == base["base_signal"]
    assert res["final_position"] == base["base_position"]
    assert res["risk_level"] == "unknown"
    assert res["pit_check"]["passed"] is False


# 9. available_at 晚于收盘（即使 known_at 合法，双时间取保守可用时间拦截）
def test_09_future_available_at_rejected_even_if_known_at_valid():
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    res = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override={
            "status": "ok",
            "symbol": "META",
            "analysis_date": "2025-05-28",
            "data_mode": "replay",
            "risk_level": "critical",
            "known_at": "2025-05-28T14:00:00+00:00",
            "available_at": "2025-05-28T23:30:00+00:00",  # 晚于当日美股收盘 20:00 UTC
            "evidence": _valid_evidence(),
        },
    )
    assert res["final_signal"] == base["base_signal"]
    assert res["final_position"] == base["base_position"]
    assert res["risk_level"] == "unknown"
    assert res["pit_check"]["passed"] is False
    assert res["pit_check"]["risk_time_violation"] is True


# 10. replay 混入 mock 数据被拦截
def test_10_replay_rejects_mock_data_mode():
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    res = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override={
            "status": "ok",
            "symbol": "META",
            "analysis_date": "2025-05-28",
            "data_mode": "mock",  # replay 严禁混入 mock
            "risk_level": "critical",
            "known_at": "2025-05-28T15:00:00+00:00",
            "evidence": _valid_evidence(),
        },
    )
    assert res["final_signal"] == base["base_signal"]
    assert res["final_position"] == base["base_position"]
    assert res["risk_level"] == "unknown"
    assert res["pit_check"]["passed"] is False


# 11. 回测末日不可执行干预（区分决策调整与实际执行影响）
def test_11_last_day_unexecutable_intervention_separated():
    dp = HistoricalDataProvider()
    dates = dp.list_available_dates("META", "2025-05-20", "2025-06-03")
    # 找最后一个为 BUY 的日期作为回测末日
    last_buy_day = None
    for dt in reversed(dates):
        if run_five_agent_pipeline("META", dt, provider=dp).get("base_signal") == "BUY":
            last_buy_day = dt
            break
    assert last_buy_day is not None

    res = get_backtest(
        "META",
        dates[0],
        last_buy_day,
        data_mode="replay",
        ai_risk_schedule={
            last_buy_day: {
                "status": "ok",
                "symbol": "META",
                "analysis_date": last_buy_day,
                "data_mode": "replay",
                "risk_level": "critical",
                "known_at": f"{last_buy_day}T15:00:00+00:00",
                "evidence": _valid_evidence("last_day"),
            }
        },
    )
    assert res["status"] == "ok"
    cm = res["strategies"]["strategy_c"]["metrics"]
    ra = res["risk_audit"]
    # 末日触发 1 次决策调整，但无下一交易日可执行，因此实际执行影响为 0、B/C 净值一致
    assert cm["ai_decision_adjustments"] == 1
    assert cm["executable_ai_adjustments"] == 0
    assert cm["actual_execution_impact_count"] == 0
    assert cm["blocked_planned_buys"] == 0
    assert cm["buy_notional_reduction"] == 0.0
    assert cm["unexecuted_due_to_end_of_backtest"] == 1
    assert ra["unexecuted_due_to_end_of_backtest"] == 1
    assert res["comparisons"]["c_vs_b"]["delta_cumulative_return"] == 0.0


# 12. 正常可执行干预（非末日 BUY 日触发 critical 阻止买入 & high 缩减买入规模）
def test_12_executable_intervention_blocks_buy_and_reduces_notional():
    dp = HistoricalDataProvider()
    dates = dp.list_available_dates("META", "2025-05-20", "2025-06-06")
    # 找两个非末日的 BUY 日
    buy_days = [
        dt for dt in dates[:-1]
        if run_five_agent_pipeline("META", dt, provider=dp).get("base_signal") == "BUY"
    ]
    assert len(buy_days) >= 2

    res = get_backtest(
        "META",
        dates[0],
        dates[-1],
        data_mode="replay",
        ai_risk_schedule={
            buy_days[0]: {
                "status": "ok",
                "symbol": "META",
                "analysis_date": buy_days[0],
                "data_mode": "replay",
                "risk_level": "critical",
                "known_at": f"{buy_days[0]}T15:00:00+00:00",
                "evidence": _valid_evidence("exec_crit"),
            },
            buy_days[1]: {
                "status": "ok",
                "symbol": "META",
                "analysis_date": buy_days[1],
                "data_mode": "replay",
                "risk_level": "high",
                "known_at": f"{buy_days[1]}T15:00:00+00:00",
                "evidence": _valid_evidence("exec_high"),
            },
        },
    )
    assert res["status"] == "ok"
    cm = res["strategies"]["strategy_c"]["metrics"]
    assert cm["ai_decision_adjustments"] == 2
    assert cm["executable_ai_adjustments"] == 2
    assert cm["actual_execution_impact_count"] == 2
    assert cm["blocked_planned_buys"] == 1
    assert cm["buy_notional_reduction"] > 0.0
    assert cm["unexecuted_due_to_end_of_backtest"] == 0
    assert res["comparisons"]["c_vs_b"]["delta_total_traded_notional"] != 0.0
