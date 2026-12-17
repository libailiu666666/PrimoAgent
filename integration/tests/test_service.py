"""T1/T6/T8 统一业务接口契约与三方联调隔离测试。"""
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
from trading_engine.schemas import (
    REQUIRED_RISK_ANALYSIS_KEYS,
    REQUIRED_TRADING_DECISION_KEYS,
)


def test_required_imports_and_msft_unified_demo_case():
    """验证统一演示案例：MSFT 2023-09-19 high 风险下 60% -> 18%，统计字段为 null。"""
    dec = get_trading_decision("MSFT", "2023-09-19", enable_ai_safety=True, data_mode="mock")
    for k in REQUIRED_TRADING_DECISION_KEYS:
        assert k in dec, f"缺少交易决策必需字段: {k}"

    assert dec["status"] == "ok"
    assert dec["data_mode"] == "mock"
    assert dec["symbol"] == "MSFT"
    assert dec["analysis_date"] == "2023-09-19"
    assert dec["original_signal"] == "BUY"
    assert dec["base_signal"] == "BUY"
    assert dec["original_position"] == 60.0
    assert dec["base_position"] == 60.0
    assert dec["confidence"] == 0.8
    assert dec["risk_level"] == "high"
    assert dec["final_signal"] == "BUY"
    assert dec["final_position"] == 18.0
    assert dec["position_unit"] == "available_cash_pct"
    assert dec["risk_adjusted"] is True

    # 历史相似事件不足时统计指标返回 null
    ai_risk = dec["risk"]["ai_safety"]
    for k in REQUIRED_RISK_ANALYSIS_KEYS:
        assert k in ai_risk, f"缺少风险分析必需字段: {k}"
    assert ai_risk["sample_count"] == 0
    assert ai_risk["expected_car"] is None
    assert ai_risk["downside_probability"] is None
    assert ai_risk["volatility_change"] is None
    assert ai_risk["max_drawdown"] is None

    # 严格 JSON 序列化
    json.dumps(dec, allow_nan=False)


def test_ai_safety_switch_on_trading_decision():
    on = get_trading_decision("MSFT", "2023-09-19", enable_ai_safety=True, data_mode="mock")
    off = get_trading_decision("MSFT", "2023-09-19", enable_ai_safety=False, data_mode="mock")
    assert on["final_position"] == 18.0
    assert off["final_position"] == 60.0
    assert off["final_signal"] == "BUY"
    assert off["ai_risk_adjusted"] is False


def test_invalid_inputs_return_structured_error_json():
    bad_sym = get_trading_decision("12345!!!", "2023-09-19", data_mode="mock")
    assert bad_sym["status"] == "error"
    json.dumps(bad_sym, allow_nan=False)

    bad_date = get_trading_decision("MSFT", "2023-02-30", data_mode="mock")
    assert bad_date["status"] == "error"
    json.dumps(bad_date, allow_nan=False)

    bad_mode = get_trading_decision("MSFT", "2023-09-19", data_mode="invalid_mode")
    assert bad_mode["status"] == "error"
    json.dumps(bad_mode, allow_nan=False)

    bad_risk = get_risk_analysis("$$$", [], "2023-09-19", data_mode="mock")
    assert bad_risk["status"] == "error"
    json.dumps(bad_risk, allow_nan=False)

    bad_bt = get_backtest("MSFT", "2023-10-01", "2023-08-01", data_mode="mock")
    assert bad_bt["status"] == "error"
    json.dumps(bad_bt, allow_nan=False)


def test_replay_mode_strict_isolation_when_member_a_missing(monkeypatch):
    """成员 A 模块缺失时（通过 monkeypatch 隔离），replay 模式严禁静默降级为 mock。"""
    monkeypatch.setattr(adapters, "_resolve_member_a_callable", lambda: None)

    risk = get_risk_analysis("MSFT", [], "2023-09-19", data_mode="replay")
    assert risk["data_mode"] == "replay"
    assert risk["status"] == "unavailable"
    assert risk["risk_level"] == "unknown"

    dec = get_trading_decision("MSFT", "2023-09-19", enable_ai_safety=True, data_mode="replay")
    assert dec["status"] == "ok"
    assert dec["data_mode"] == "replay"
    assert dec["decision_origin"] == "historical_recomputed_rule"
    assert dec["risk_level"] == "unknown"
    assert dec["risk"]["ai_safety"]["status"] == "unavailable"
    json.dumps(dec, allow_nan=False)


def test_member_a_adapter_injection_works():
    """模拟成员 A 的 analyze_ai_risk 已接入时的真实调用链路。"""
    def fake_member_a(symbol, news, analysis_date, data_mode):
        return {
            "status": "ok",
            "risk_level": "critical",
            "event_type": "safety_critical_ai_failure",
            "evidence": [{"snippet": "injected test"}],
            "similar_events": [],
            "sample_count": 0,
            "expected_car": -0.05,  # 样本数为 0 时适配器应将其置为 None
            "assessment": "来自模拟成员 A 函数的 critical 评估",
        }

    risk = get_risk_analysis(
        "MSFT", [], "2023-09-19", data_mode="replay", member_a_fn=fake_member_a
    )
    assert risk["status"] == "ok"
    assert risk["risk_level"] == "critical"
    assert risk["expected_car"] is None  # 样本不足保护生效
    assert risk["source"] == "member_a_ai_safety_engine"


@pytest.mark.parametrize(
    "scenario_id,expected_sig,expected_pos",
    [
        ("high_risk_privacy_leak", "BUY", 18.0),
        ("critical_risk_block_buy", "HOLD", 0.0),
        ("medium_risk_moderate_cut", "BUY", 42.0),
        ("low_risk_keep_position", "BUY", 40.0),
        ("unknown_risk_warn_keep", "BUY", 50.0),
        ("sell_independent_execution", "SELL", 100.0),
    ],
)
def test_preset_scenarios(scenario_id, expected_sig, expected_pos):
    res = get_trading_decision(
        "MSFT", "2023-09-19", enable_ai_safety=True, data_mode="scenario", scenario_id=scenario_id
    )
    assert res["status"] == "ok"
    assert res["data_mode"] == "scenario"
    assert res["decision_origin"] == "preset_scenario"
    assert res["final_signal"] == expected_sig
    assert res["final_position"] == pytest.approx(expected_pos)


def test_live_mode_controlled_unavailable():
    dec = get_trading_decision("MSFT", "2023-09-19", data_mode="live")
    assert dec["status"] == "unavailable"
    assert dec["data_mode"] == "live"

    risk = get_risk_analysis("MSFT", [], "2023-09-19", data_mode="live")
    assert risk["status"] == "unavailable"
    assert risk["data_mode"] == "live"

    bt = get_backtest("MSFT", "2023-08-01", "2023-10-31", data_mode="live")
    assert bt["status"] == "unavailable"
    assert bt["data_mode"] == "live"


def test_get_backtest_mock_and_replay_isolation(monkeypatch):
    monkeypatch.setattr(adapters, "_resolve_member_a_callable", lambda: None)

    bt_mock = get_backtest("MSFT", "2023-09-01", "2023-10-15", data_mode="mock")
    assert bt_mock["status"] == "ok"
    assert bt_mock["data_mode"] == "mock"
    assert bt_mock["protocol"]["is_formal_ai_safety_experiment"] is False
    assert "simulated" in bt_mock["protocol"]["ai_safety_risk_source"]

    bt_replay = get_backtest("MSFT", "2023-09-01", "2023-10-15", data_mode="replay")
    assert bt_replay["status"] == "ok"
    assert bt_replay["data_mode"] == "replay"
    # 成员 A 未就绪时，replay 模式严禁注入模拟风险，C 组干预次数必为 0
    assert bt_replay["strategies"]["strategy_c"]["metrics"]["ai_safety_interventions"] == 0
    assert bt_replay["protocol"]["ai_safety_risk_source"] == "ai_safety_engine_unavailable_replay_no_fallback"
    assert bt_replay["protocol"]["is_formal_ai_safety_experiment"] is False


def test_check_integration_readiness(monkeypatch):
    monkeypatch.setattr(adapters, "_resolve_member_a_callable", lambda: None)
    r = check_integration_readiness()
    assert r["trading_engine_ready"] is True
    assert r["integration_service_ready"] is True
    assert r["historical_data_ready"] is True
    assert r["ohlcv_symbols_count"] >= 30
    assert r["member_a_ai_safety_engine"]["analyze_ai_risk_available"] is False
    assert r["member_a_ai_safety_engine"]["status"] == "pending_merge"
    json.dumps(r, allow_nan=False)
