"""P1 成员 A（ai_safety_engine）联合集成与七类边界场景测试。

覆盖全部 7 种必测场景：
  1. 成员 A 不存在（monkeypatch 隔离）
  2. 成员 A 真实存在（挂载 PYTHONPATH 时自动执行真实联合验证）
  3. 成员 A 返回合法结果（含新闻时间与证据字段完整透传）
  4. 成员 A 弃权（status='abstained', risk_level='unknown'）
  5. 成员 A 异常（replay 不降级为 mock）
  6. 成员 A 返回未验证时间的结果（known_at='invalid' / 缺失 / 错配日期）
  7. 成员 A 返回完整扩展字段及双向别名兼容（event_status/event_nature, relation/company_relation 等）
"""
from __future__ import annotations

import json

import pytest

from integration import adapters
from integration.service import (
    check_integration_readiness,
    get_backtest,
    get_risk_analysis,
    get_trading_decision,
)


def _member_a_installed() -> bool:
    return adapters._resolve_member_a_callable() is not None


# 1. 成员 A 不存在
def test_member_a_missing_isolated(monkeypatch):
    monkeypatch.setattr(adapters, "_resolve_member_a_callable", lambda: None)
    risk = get_risk_analysis("MSFT", [], "2023-09-19", data_mode="replay")
    assert risk["status"] == "unavailable"
    assert risk["risk_level"] == "unknown"
    assert risk["data_mode"] == "replay"
    assert risk["source"] == "ai_safety_engine_missing"


# 3. 成员 A 返回合法结果 + 完整透传新闻时间与证据字段
def test_member_a_valid_result_and_news_fields_preserved():
    captured_news = []

    def fake_member_a(symbol, news, analysis_date, data_mode):
        captured_news.extend(news)
        return {
            "schema_version": "1.0",
            "status": "ok",
            "data_mode": data_mode,
            "symbol": symbol,
            "analysis_date": analysis_date,
            "is_ai_event": True,
            "event_type": "privacy_data_leakage",
            "event_status": "incident",
            "relation": "direct",
            "severity": "high",
            "risk_level": "high",
            "evidence": [{"news_id": "n1", "field": "title", "quote": "exposed 38TB", "url": "https://example.com/1"}],
            "similar_events": [],
            "sample_count": 0,
            "expected_car": None,
            "downside_probability": None,
            "volatility_change": None,
            "max_drawdown": None,
            "assessment": "高风险隐私泄露",
            "method": "rule_offline",
            "message": "",
            "pit_audit": {"analysis_date": analysis_date, "filtered_future_news_count": 0},
        }

    input_news = [
        {
            "id": "n1",
            "title": "Microsoft AI exposed 38TB private backup",
            "summary": "Exposed private backup via Azure SAS link",
            "url": "https://example.com/1",
            "published_at": "2023-09-18T12:00:00+00:00",
            "available_at": "2023-09-18T14:00:00+00:00",
        }
    ]
    res = get_risk_analysis(
        "MSFT", input_news, "2023-09-19", data_mode="replay", member_a_fn=fake_member_a
    )
    assert res["status"] == "ok"
    assert res["risk_level"] == "high"
    assert len(captured_news) == 1
    passed = captured_news[0]
    assert passed["id"] == "n1"
    assert passed["title"] == input_news[0]["title"]
    assert passed["summary"] == input_news[0]["summary"]
    assert passed["url"] == "https://example.com/1"
    assert passed["published_at"] == "2023-09-18T12:00:00+00:00"
    assert passed["available_at"] == "2023-09-18T14:00:00+00:00"
    assert passed["known_at"] == "2023-09-18T14:00:00+00:00"


# 4. 成员 A 弃权
def test_member_a_abstained_behavior():
    def abstaining_member_a(symbol, news, analysis_date, data_mode):
        return {
            "status": "abstained",
            "risk_level": "unknown",
            "is_ai_event": False,
            "event_type": None,
            "event_status": None,
            "relation": "unrelated",
            "severity": "unknown",
            "evidence": [],
            "similar_events": [],
            "sample_count": 0,
            "assessment": "证据不足，主动弃权",
            "method": "rule_offline",
            "message": "abstained",
            "credibility": {"abstained": True},
            "pit_audit": {"analysis_date": analysis_date},
        }

    risk = get_risk_analysis("MSFT", [], "2023-09-19", data_mode="replay", member_a_fn=abstaining_member_a)
    assert risk["status"] == "abstained"
    assert risk["risk_level"] == "unknown"
    assert risk["credibility"]["abstained"] is True

    bt = get_backtest(
        "MSFT",
        "2023-09-01",
        "2023-09-20",
        data_mode="replay",
        ai_risk_resolver=lambda s, d: get_risk_analysis(s, [], d, data_mode="replay", member_a_fn=abstaining_member_a),
        ai_safety_risk_source="member_a_ai_safety_engine",
    )
    assert bt["status"] == "ok"
    assert bt["risk_audit"]["abstained_days"] == bt["n_trading_days"]
    assert bt["risk_audit"]["valid_risk_days"] == 0
    assert bt["risk_audit"]["ai_safety_interventions"] == 0
    assert bt["protocol"]["is_formal_ai_safety_experiment"] is False


# 5. 成员 A 异常（replay 绝不降级为 mock）
def test_member_a_exception_never_falls_back_to_mock():
    def broken_member_a(symbol, news, analysis_date, data_mode):
        raise RuntimeError("simulated member A crash")

    risk = get_risk_analysis("MSFT", [], "2023-09-19", data_mode="replay", member_a_fn=broken_member_a)
    assert risk["status"] == "error"
    assert risk["data_mode"] == "replay"
    assert risk["risk_level"] == "unknown"
    assert "simulated member A crash" in risk["message"]
    assert risk["source"] == "member_a_error"


# 6. 成员 A 返回未验证时间的结果
def test_member_a_unverified_time_blocked_in_backtest():
    def unverified_member_a(symbol, news, analysis_date, data_mode):
        return {
            "status": "ok",
            "risk_level": "critical",
            "known_at": "invalid",
            "event_type": "privacy_data_leakage",
            "evidence": [{"quote": "test"}],
            "assessment": "未验证时间测试",
        }

    bt = get_backtest(
        "MSFT",
        "2023-09-01",
        "2023-09-25",
        data_mode="replay",
        ai_risk_resolver=lambda s, d: get_risk_analysis(s, [], d, data_mode="replay", member_a_fn=unverified_member_a),
        ai_safety_risk_source="member_a_ai_safety_engine",
        is_formal_ai_safety_experiment=True,
    )
    assert bt["status"] == "ok"
    assert bt["strategies"]["strategy_c"]["metrics"]["ai_safety_interventions"] == 0
    assert bt["risk_audit"]["time_violation_count"] == bt["n_trading_days"]
    assert bt["protocol"]["pit_no_lookahead"] is False
    assert bt["protocol"]["is_formal_ai_safety_experiment"] is False


# 7. 成员 A 返回完整扩展字段与兼容别名保留
def test_member_a_extended_fields_and_aliases_preserved():
    def rich_member_a(symbol, news, analysis_date, data_mode):
        return {
            "schema_version": "1.0",
            "status": "ok",
            "data_mode": data_mode,
            "symbol": symbol,
            "analysis_date": analysis_date,
            "is_ai_event": True,
            "event_type": "privacy_data_leakage",
            "event_status": "incident",
            "relation": "direct",
            "severity": "high",
            "risk_level": "high",
            "evidence": [{"news_id": "n1", "field": "title", "quote": "38TB", "url": "https://wiz.io"}],
            "similar_events": [{"event_id": "AIS-001", "similarity": 0.88}],
            "sample_count": 3,
            "expected_car": -0.015,
            "downside_probability": 0.67,
            "volatility_change": 0.12,
            "max_drawdown": -0.04,
            "assessment": "详细评估结论",
            "method": "rule_offline",
            "message": "",
            "impact_direction": "negative",
            "rationale": ["直接关联", "实际损害"],
            "risk_factors": {"severity_score": 0.8},
            "window_metrics": {"01": {"mean_car": -0.015}},
            "credibility": {"evidence_verified": True, "credibility_score": 0.9},
            "pit_audit": {"analysis_date": analysis_date, "filtered_future_news_count": 0},
        }

    res = get_risk_analysis("MSFT", [], "2023-09-19", data_mode="replay", member_a_fn=rich_member_a)
    # 双向兼容别名
    assert res["event_status"] == "incident"
    assert res["event_nature"] == "incident"
    assert res["relation"] == "direct"
    assert res["company_relation"] == "direct"
    # 扩展字段全部保留
    for key in (
        "severity",
        "method",
        "credibility",
        "pit_audit",
        "window_metrics",
        "risk_factors",
        "rationale",
        "impact_direction",
    ):
        assert res[key] is not None, f"扩展字段 {key} 不应丢失"
    assert res["expected_car"] == pytest.approx(-0.015)
    assert res["downside_probability"] == pytest.approx(0.67)
    json.dumps(res, allow_nan=False)


# 2. 成员 A 真实存在时的联合测试（挂载 PYTHONPATH 后自动运行）
@pytest.mark.skipif(not _member_a_installed(), reason="未挂载成员 A 的 ai_safety_engine（通过 PYTHONPATH 接入后运行）")
def test_real_member_a_present_joint_integration():
    # (a) 就绪度检查应识别成员 A 已就绪
    r = check_integration_readiness()
    assert r["member_a_ai_safety_engine"]["analyze_ai_risk_available"] is True
    assert r["member_a_ai_safety_engine"]["status"] == "ready"

    # (b) 预设场景绝不被成员 A 默认 MSFT 事件覆盖
    sc_crit = get_trading_decision(
        "MSFT", "2023-09-19", enable_ai_safety=True, data_mode="scenario", scenario_id="critical_risk_block_buy"
    )
    assert sc_crit["final_signal"] == "HOLD" and sc_crit["final_position"] == 0.0

    sc_med = get_trading_decision(
        "MSFT", "2023-09-19", enable_ai_safety=True, data_mode="scenario", scenario_id="medium_risk_moderate_cut"
    )
    assert sc_med["final_signal"] == "BUY" and sc_med["final_position"] == 42.0

    sc_low = get_trading_decision(
        "MSFT", "2023-09-19", enable_ai_safety=True, data_mode="scenario", scenario_id="low_risk_keep_position"
    )
    assert sc_low["final_signal"] == "BUY" and sc_low["final_position"] == 40.0

    sc_unk = get_trading_decision(
        "MSFT", "2023-09-19", enable_ai_safety=True, data_mode="scenario", scenario_id="unknown_risk_warn_keep"
    )
    assert sc_unk["final_signal"] == "BUY" and sc_unk["final_position"] == 50.0

    # (c) 保留成员 A 在 scenario 模式下独立分析自定义新闻的能力（不传 scenario_id 且传自定义新闻）
    custom_news = [
        {
            "id": "custom_msft_001",
            "title": "Microsoft AI researchers accidentally exposed 38TB of private backup data",
            "summary": "Wiz researchers reported Microsoft AI researchers exposed 38TB of private backup data via Azure SAS link.",
            "known_at": "2023-09-18",
            "url": "https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers",
        }
    ]
    custom_risk = get_risk_analysis("MSFT", custom_news, "2023-09-19", data_mode="scenario")
    assert custom_risk["source"] == "member_a_ai_safety_engine"
    assert custom_risk["risk_level"] in ("medium", "high", "critical")
    assert custom_risk["event_status"] is not None
    assert custom_risk["event_nature"] == custom_risk["event_status"]
    assert custom_risk["relation"] is not None
    assert custom_risk["company_relation"] == custom_risk["relation"]
    assert custom_risk["pit_audit"] is not None
    assert custom_risk["credibility"] is not None

    # (d) replay 模式真实联合回测 MSFT 2023-08-01..2023-10-31
    bt = get_backtest("MSFT", "2023-08-01", "2023-10-31", data_mode="replay")
    assert bt["status"] == "ok"
    assert bt["protocol"]["ai_safety_risk_source"] == "member_a_ai_safety_engine"
    assert bt["risk_audit"]["total_days"] == 65
    assert bt["risk_audit"]["time_violation_count"] == 0
    assert bt["protocol"]["pit_no_lookahead"] is True
    assert bt["risk_audit"]["unknown_days"] + bt["risk_audit"]["valid_risk_days"] == 65
    if bt["risk_audit"]["ai_safety_interventions"] == 0 and bt["risk_audit"]["formal_experiment_eligible"]:
        assert bt["risk_audit"]["research_conclusion_status"] == "formal_zero_intervention_inconclusive"
    json.dumps(bt, allow_nan=False)
