"""T6.3 专项回归测试：正式来源调用路径资格、输入新闻双时间校验、完整真实交易日历与语义一致性。

完整覆盖要求的全部 9 项（及扩展）核心回归测试：
  1. 外部 ai_risk_schedule 携带 _runtime_audit -> 不得获得正式科研资格
  2. 外部 ai_risk_resolver 携带 _runtime_audit -> 不得获得正式科研资格
  3. 修改历史记录后保留原运行标记 -> 不得获得 formal_with_execution_impact
  4. 输入新闻 available_at / known_at 全部缺失 -> 拒绝且不得产生正式风险干预
  5. 输入新闻 available_at 合法但 known_at 为未来时间 -> 拦截过滤，不得进入成员 A 分析
  6. 非标准同日纯日期（2025/05/28 等）及同日纯日期 -> 严格拒绝
  7. 智能体单日执行失败时完整保留交易日历（META 2025-05-28..2025-06-05 完整 7 天）
  8. 智能体失败日仍正常执行上一日待执行订单（5/28 订单在 5/29 执行而非延至 5/30）及缺失行情显式 unavailable
  9. is_ai_event=False 与 critical/medium 风险冲突（及 credibility/unrelated 冲突）-> 降级 unknown
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from integration.service import get_backtest, get_risk_analysis, get_trading_decision
from trading_engine import backtest as backtest_mod
from trading_engine.backtest import run_three_strategy_backtest
from trading_engine.data_provider import HistoricalDataProvider
from trading_engine.replay import replay_historical_decision
from trading_engine.risk_validation import (
    audit_input_news_timing,
    parse_and_validate_timestamp,
)


def _forged_audit() -> dict:
    return {
        "provider": "member_a_ai_safety_engine",
        "verified_runtime_call": True,
        "input_news_count": 2,
        "input_news_pit_verified": True,
    }


def _complete_pit_audit(dt: str) -> dict:
    return {
        "analysis_date": dt,
        "historical_cutoff_rule": "known_at < analysis_date",
        "filtered_future_news_count": 0,
        "excluded_self_event_ids": [],
    }


def _valid_evidence(tag: str = "ev_t63") -> list:
    return [
        {
            "news_id": tag,
            "source": "public_news_t63",
            "quote": "Confirmed AI privacy data leakage impacting company.",
            "url": "https://example.com/t63/1",
        }
    ]


# 1. 外部 ai_risk_schedule 携带 _runtime_audit -> 绝不得获得正式科研资格
def test_01_external_schedule_with_runtime_audit_never_formal():
    dp = HistoricalDataProvider()
    dates = dp.list_available_dates("META", "2025-05-28", "2025-06-05")
    schedule = {
        dt: {
            "status": "ok",
            "symbol": "META",
            "analysis_date": dt,
            "data_mode": "replay",
            "risk_level": "none",
            "method": "rule_offline",
            "credibility": {"abstained": False, "evidence_verified": True},
            "pit_audit": _complete_pit_audit(dt),
            "_runtime_audit": _forged_audit(),
        }
        for dt in dates
    }
    res = get_backtest(
        "META",
        "2025-05-28",
        "2025-06-05",
        data_mode="replay",
        ai_risk_schedule=schedule,
        ai_safety_risk_source="member_a_ai_safety_engine",
        is_formal_ai_safety_experiment=True,
    )
    assert res["status"] == "ok"
    assert res["protocol"]["risk_provenance"] == "external_schedule"
    assert res["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res["risk_audit"]["formal_experiment_eligible"] is False
    assert res["risk_audit"]["formal_source_days"] == 0
    assert res["risk_audit"]["research_conclusion_status"] == "not_formal_experiment"
    json.dumps(res, allow_nan=False)


# 2. 外部 ai_risk_resolver 携带 _runtime_audit -> 绝不得获得正式科研资格
def test_02_external_resolver_with_runtime_audit_never_formal():
    def forged_resolver(symbol: str, dt: str) -> dict:
        return {
            "status": "ok",
            "symbol": symbol,
            "analysis_date": dt,
            "data_mode": "replay",
            "risk_level": "none",
            "method": "rule_offline",
            "credibility": {"abstained": False, "evidence_verified": True},
            "pit_audit": _complete_pit_audit(dt),
            "_runtime_audit": _forged_audit(),
        }

    res = get_backtest(
        "META",
        "2025-05-28",
        "2025-06-05",
        data_mode="replay",
        ai_risk_resolver=forged_resolver,
        ai_safety_risk_source="member_a_ai_safety_engine",
        is_formal_ai_safety_experiment=True,
    )
    assert res["status"] == "ok"
    assert res["protocol"]["risk_provenance"] == "external_resolver"
    assert res["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res["risk_audit"]["formal_experiment_eligible"] is False
    assert res["risk_audit"]["formal_source_days"] == 0
    assert res["risk_audit"]["research_conclusion_status"] == "not_formal_experiment"


# 3. 修改历史记录后保留原运行标记 -> 可做交易逻辑测试，但绝不得 formal_with_execution_impact
def test_03_tampered_historical_record_keeping_runtime_audit_not_formal():
    dp = HistoricalDataProvider()
    dates = dp.list_available_dates("META", "2025-05-28", "2025-06-05")
    # 构造看似完整且携带 _runtime_audit 的“篡改后历史记录”（在 2025-05-28 BUY 日改为 critical）
    tampered_schedule = {}
    for dt in dates:
        if dt == "2025-05-28":
            tampered_schedule[dt] = {
                "status": "ok",
                "symbol": "META",
                "analysis_date": dt,
                "data_mode": "replay",
                "is_ai_event": True,
                "risk_level": "critical",
                "known_at": "2025-05-28T15:00:00+00:00",
                "method": "rule_offline",
                "evidence": _valid_evidence("tampered_0528"),
                "credibility": {"abstained": False, "evidence_verified": True},
                "pit_audit": _complete_pit_audit(dt),
                "_runtime_audit": _forged_audit(),
            }
        else:
            tampered_schedule[dt] = {
                "status": "ok",
                "symbol": "META",
                "analysis_date": dt,
                "data_mode": "replay",
                "risk_level": "none",
                "method": "rule_offline",
                "credibility": {"abstained": False, "evidence_verified": True},
                "pit_audit": _complete_pit_audit(dt),
                "_runtime_audit": _forged_audit(),
            }

    res = get_backtest(
        "META",
        "2025-05-28",
        "2025-06-05",
        data_mode="replay",
        ai_risk_schedule=tampered_schedule,
        ai_safety_risk_source="member_a_ai_safety_engine",
        is_formal_ai_safety_experiment=True,
    )
    assert res["status"] == "ok"
    # 允许用于交易逻辑测试（2025-05-28 产生 1 次实际执行拦截），但绝不得获得正式科研资格
    assert res["risk_audit"]["actual_execution_impact_count"] == 1
    assert res["risk_audit"]["formal_experiment_eligible"] is False
    assert res["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res["risk_audit"]["research_conclusion_status"] == "not_formal_experiment"


# 4. 输入新闻 available_at 与 known_at 全部缺失 -> 拒绝且不得产生正式风险干预
def test_04_news_missing_all_timestamps_rejected():
    dp = HistoricalDataProvider()
    feature_as_of = dp.get_feature_as_of("2025-05-28")
    missing_time_news = [
        {
            "id": "n_no_time",
            "title": "Meta AI critical safety incident",
            "summary": "Severe AI data leak without timestamp",
        }
    ]
    audit = audit_input_news_timing(
        missing_time_news,
        signal_date="2025-05-28",
        feature_as_of=feature_as_of,
    )
    assert audit["all_verified"] is False
    assert audit["verified_news_count"] == 0
    assert audit["rejected_news_count"] == 1
    assert any("全部缺失" in r for r in audit["reasons"])

    # 验证通过适配层调用成员 A 时，未验证新闻被完全剔除，且输入审计随结果透传
    received_news = []

    def stub_member_a(symbol, news, analysis_date, data_mode):
        received_news.extend(news)
        return {
            "status": "ok",
            "symbol": symbol,
            "analysis_date": analysis_date,
            "data_mode": data_mode,
            "is_ai_event": True,
            "risk_level": "critical",
            "known_at": f"{analysis_date}T15:00:00+00:00",
            "evidence": _valid_evidence("stub_missing_ts"),
        }

    risk = get_risk_analysis(
        "META",
        missing_time_news,
        "2025-05-28",
        data_mode="replay",
        member_a_fn=stub_member_a,
    )
    assert received_news == []
    assert risk["input_news_timing_audit"]["all_verified"] is False
    assert risk["input_news_timing_audit"]["rejected_news_count"] == 1

    # 即使外部 stub 强行返回 critical，经 replay 统一校验也必须拦截为 unknown
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    dec = replay_historical_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        ai_risk_result=risk,
    )
    assert dec["final_signal"] == base["base_signal"]
    assert dec["final_position"] == base["base_position"]
    assert dec["risk_level"] == "unknown"
    assert dec["pit_check"]["passed"] is False
    assert dec["pit_check"]["risk_time_violation"] is True


# 5. 输入新闻 available_at 合法但 known_at 晚于收盘 -> 必须拦截，不得利用 available_at 绕过
def test_05_news_valid_available_at_but_future_known_at_rejected():
    dp = HistoricalDataProvider()
    feature_as_of = dp.get_feature_as_of("2025-05-28")
    mixed_news = [
        {
            "id": "n_future_known",
            "title": "Meta AI future leak",
            "summary": "Available timestamp looks valid but known_at is after close",
            "available_at": "2025-05-28T14:00:00+00:00",
            "known_at": "2025-05-29T10:00:00+00:00",
        }
    ]
    audit = audit_input_news_timing(
        mixed_news,
        signal_date="2025-05-28",
        feature_as_of=feature_as_of,
    )
    assert audit["all_verified"] is False
    assert audit["verified_news_count"] == 0
    assert audit["rejected_news_count"] == 1
    assert any("known_at" in r for r in audit["reasons"])

    received_news = []

    def stub_member_a(symbol, news, analysis_date, data_mode):
        received_news.extend(news)
        return {
            "status": "abstained",
            "symbol": symbol,
            "analysis_date": analysis_date,
            "data_mode": data_mode,
            "risk_level": "unknown",
            "evidence": [],
        }

    risk = get_risk_analysis(
        "META",
        mixed_news,
        "2025-05-28",
        data_mode="replay",
        member_a_fn=stub_member_a,
    )
    # 未来 known_at 新闻绝不能传入成员 A
    assert received_news == []
    assert risk["input_news_timing_audit"]["all_verified"] is False
    assert risk["input_news_timing_audit"]["rejected_news_count"] == 1


# 6. 非标准同日纯日期（如 2025/05/28）及标准同日纯日期 -> 严格拒绝
def test_06_nonstandard_and_same_day_pure_date_rejected():
    dp = HistoricalDataProvider()
    feature_as_of = dp.get_feature_as_of("2025-05-28")

    for bad_date in ("2025/05/28", "2025.05.28", "2025/05/27", "2025-05-28"):
        ok, _, code, _ = parse_and_validate_timestamp(
            bad_date,
            field_name="known_at",
            signal_date="2025-05-28",
            feature_as_of=feature_as_of,
        )
        assert ok is False, f"{bad_date!r} 必须被拒绝"
        assert code is not None

    # 严格早于分析日的标准纯日期 YYYY-MM-DD 应当合法
    ok_prev, ts_prev, _, _ = parse_and_validate_timestamp(
        "2025-05-27",
        field_name="known_at",
        signal_date="2025-05-28",
        feature_as_of=feature_as_of,
    )
    assert ok_prev is True and ts_prev is not None

    # 在输入新闻审计与单日决策中均拒绝 2025/05/28
    news_audit = audit_input_news_timing(
        [{"id": "n_slash", "title": "Non-ISO date", "known_at": "2025/05/28"}],
        signal_date="2025-05-28",
        feature_as_of=feature_as_of,
    )
    assert news_audit["all_verified"] is False
    assert news_audit["verified_news_count"] == 0

    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    dec = get_trading_decision(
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
            "known_at": "2025/05/28",
            "evidence": _valid_evidence("nonstandard_date"),
        },
    )
    assert dec["final_signal"] == base["base_signal"]
    assert dec["final_position"] == base["base_position"]
    assert dec["risk_level"] == "unknown"
    assert dec["pit_check"]["passed"] is False


# 7 & 8. 智能体单日执行失败时完整保留交易日历，且失败日仍正常执行前一日待执行订单
def test_07_and_08_pipeline_failure_keeps_full_calendar_and_executes_prior_order(monkeypatch):
    dp = HistoricalDataProvider()
    expected_dates = dp.list_available_dates("META", "2025-05-28", "2025-06-05")
    assert len(expected_dates) == 7
    assert expected_dates[0] == "2025-05-28"
    assert expected_dates[1] == "2025-05-29"

    orig_pipeline = backtest_mod.run_five_agent_pipeline

    def fail_on_may_29(symbol, analysis_date, **kwargs):
        if analysis_date == "2025-05-29":
            return {"status": "error", "message": "simulated five-agent failure on 2025-05-29"}
        return orig_pipeline(symbol, analysis_date, **kwargs)

    monkeypatch.setattr(backtest_mod, "run_five_agent_pipeline", fail_on_may_29)

    # 即使使用内部受控成员 A 通道，只要存在智能体决策失败日，也绝不得获得正式实验资格
    internal_runner = backtest_mod._TrustedInternalRiskRunner(
        lambda s, d: (
            {
                "status": "ok",
                "symbol": s,
                "analysis_date": d,
                "data_mode": "replay",
                "risk_level": "none",
                "method": "rule_offline",
            },
            True,
            True,
        )
    )
    res = run_three_strategy_backtest(
        "META",
        "2025-05-28",
        "2025-06-05",
        provider=dp,
        ai_safety_risk_source="member_a_ai_safety_engine",
        data_mode="replay",
        _trusted_internal_runner=internal_runner,
    )
    assert res["status"] == "ok"
    # P0-3 #1/#2：完整保留全部 7 个真实交易日，绝不缩减为 6 天
    assert res["n_trading_days"] == 7
    for sid in ("strategy_a", "strategy_b", "strategy_c"):
        curve_dates = [pt["date"] for pt in res["strategies"][sid]["equity_curve"]]
        assert curve_dates == expected_dates

    # P0-3 #3：2025-05-28 发出的 BUY 订单必须在 2025-05-29 开盘正常成交，绝不延迟至 2025-05-30
    for sid in ("strategy_a", "strategy_b", "strategy_c"):
        trades = res["strategies"][sid]["trades"]
        may28_orders = [t for t in trades if t["signal_date"] == "2025-05-28"]
        assert len(may28_orders) == 1
        assert may28_orders[0]["execution_date"] == "2025-05-29"
        # 失败日 2025-05-29 当日保守暂停新开仓（不产生 signal_date == "2025-05-29" 的 BUY 订单）
        may29_buys = [t for t in trades if t["signal_date"] == "2025-05-29" and t["side"] == "BUY"]
        assert len(may29_buys) == 0

    # P0-3 #6/#7/#8：记录失败日期与原因、纳入分母 total_days=7、取消正式实验资格
    ra = res["risk_audit"]
    assert ra["total_days"] == 7
    assert ra["pipeline_failure_days"] == 1
    assert ra["pipeline_failures"][0]["date"] == "2025-05-29"
    assert "simulated five-agent failure" in ra["pipeline_failures"][0]["reason"]
    assert ra["valid_risk_days"] == 6
    assert ra["uncovered_days"] == 1
    assert ra["risk_coverage_rate"] == pytest.approx(6 / 7, abs=1e-5)
    assert ra["formal_experiment_eligible"] is False
    assert res["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res["protocol"]["pipeline_failure_days"] == 1
    json.dumps(res, allow_nan=False)


# P0-3 #9：缺少执行所需真实行情时返回明确 unavailable，绝不伪造成交或静默跨日
def test_08b_missing_execution_ohlcv_returns_explicit_unavailable(monkeypatch):
    dp = HistoricalDataProvider()
    orig_get_ohlcv = dp.get_ohlcv_window

    def missing_may29(symbol, analysis_date, **kwargs):
        if analysis_date == "2025-05-29":
            return {"available": False, "reason": "simulated missing OHLCV bar", "bar": None}
        return orig_get_ohlcv(symbol, analysis_date, **kwargs)

    monkeypatch.setattr(dp, "get_ohlcv_window", missing_may29)
    res = run_three_strategy_backtest(
        "META",
        "2025-05-28",
        "2025-06-05",
        provider=dp,
        data_mode="replay",
    )
    assert res["status"] == "unavailable"
    assert "2025-05-29" in res.get("missing_market_dates", [])
    json.dumps(res, allow_nan=False)


# 9. P1：is_ai_event=False 与 critical/medium 风险冲突（及 credibility/unrelated 冲突）-> 降级 unknown
@pytest.mark.parametrize(
    "conflict_fields,risk_level",
    [
        ({"is_ai_event": False}, "critical"),
        ({"is_ai_event": False}, "medium"),
        ({"is_ai_event": True, "credibility": {"abstained": True}}, "high"),
        ({"is_ai_event": True, "credibility": {"evidence_verified": False}}, "critical"),
        ({"is_ai_event": True, "relation": "unrelated"}, "high"),
    ],
)
def test_09_semantic_conflicts_downgraded_to_unknown_in_replay_and_backtest(conflict_fields, risk_level):
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    assert base["base_signal"] == "BUY"

    payload = {
        "status": "ok",
        "symbol": "META",
        "analysis_date": "2025-05-28",
        "data_mode": "replay",
        "risk_level": risk_level,
        "known_at": "2025-05-28T15:00:00+00:00",
        "evidence": _valid_evidence("semantic_conflict"),
        **conflict_fields,
    }

    # 单日历史决策：必须降级为 unknown、保持基础决策、保留原始风险与拒绝原因
    dec = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override=payload,
    )
    assert dec["final_signal"] == base["base_signal"]
    assert dec["final_position"] == base["base_position"]
    assert dec["risk_level"] == "unknown"
    assert dec["raw_risk_level"] == risk_level
    assert dec["pit_check"]["passed"] is False
    assert dec["risk"]["raw_ai_safety"]["risk_level"] == risk_level
    assert dec["risk"]["adopted_ai_safety"]["risk_level"] == "unknown"
    assert any("语义冲突" in v for v in dec["risk"]["validation"]["violations"])

    # 回测路径：同步拦截，0 次干预，拒绝正式实验资格
    bt = get_backtest(
        "META",
        "2025-05-28",
        "2025-06-05",
        data_mode="replay",
        ai_risk_schedule={"2025-05-28": payload},
    )
    assert bt["status"] == "ok"
    assert bt["strategies"]["strategy_c"]["metrics"]["ai_decision_adjustments"] == 0
    assert bt["risk_audit"]["validation_rejected_days"] == 1
    assert bt["risk_audit"]["formal_experiment_eligible"] is False
    assert any("语义冲突" in v for v in bt["risk_audit"]["validation_violations"])
