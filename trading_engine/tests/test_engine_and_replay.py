"""T2 五智能体离线流程与 T3 历史数据/决策回放测试（含 PIT 防未来数据泄露核验）。"""
from __future__ import annotations

import json

import pandas as pd

from trading_engine.data_provider import HistoricalDataProvider
from trading_engine.engine import run_five_agent_pipeline
from trading_engine.replay import query_available_universe, replay_historical_decision


def test_query_available_universe_real_data():
    provider = HistoricalDataProvider()
    info = query_available_universe(provider)
    assert info["ohlcv_symbols_count"] >= 30
    assert "MSFT" in info["ohlcv_symbols"]
    assert info["pit_news"]["exists"] is True
    assert info["pit_news"]["rows"] > 0
    assert "AAPL" in info["legacy_5agent_csv"]


def test_five_agent_pipeline_offline_real_pit():
    provider = HistoricalDataProvider()
    out = run_five_agent_pipeline("MSFT", "2023-09-19", provider=provider)
    assert out["status"] == "ok"
    assert out["symbol"] == "MSFT"
    assert out["analysis_date"] == "2023-09-19"
    assert out["decision_origin"] == "historical_recomputed_rule"

    agents = out["agent_results"]
    expected_agents = (
        "data_collection_agent",
        "technical_analysis_agent",
        "news_intelligence_agent",
        "portfolio_manager_agent",
        "risk_manager_agent",
    )
    for name in expected_agents:
        assert name in agents
        assert agents[name]["status"] == "ok"
        assert "execution_mode" in agents[name]
        assert "is_real_llm" in agents[name]
        assert "reasoning" in agents[name]

    # 离线规则版绝不冒充真实在线 LLM
    assert agents["news_intelligence_agent"]["is_real_llm"] is False
    assert agents["portfolio_manager_agent"]["is_real_llm"] is False
    # 技术指标和传统风控为真实确定性计算
    assert agents["technical_analysis_agent"]["execution_mode"] == "deterministic_real"
    assert agents["risk_manager_agent"]["execution_mode"] == "deterministic_real"
    assert out["market_data"]["close"] == 328.65


def test_pit_no_future_data_leakage():
    provider = HistoricalDataProvider()
    target_date = "2023-09-19"
    feature_as_of = provider.get_feature_as_of(target_date)

    mkt = provider.get_ohlcv_window("MSFT", target_date, lookback_days=120)
    assert mkt["available"] is True
    assert mkt["window_end"] == target_date
    assert (mkt["df"]["date_str"] <= target_date).all()
    assert (mkt["df"]["known_at"] <= feature_as_of).all()

    news = provider.get_pit_news("MSFT", target_date, lookback_days=30, limit=50)
    assert news["available"] is True
    for item in news["items"]:
        avail_ts = pd.Timestamp(item["available_at"])
        assert avail_ts <= feature_as_of


def test_replay_historical_legacy_csv_record():
    provider = HistoricalDataProvider()
    res = replay_historical_decision(
        "AAPL",
        "2025-06-30",
        enable_ai_safety=True,
        prefer_legacy_csv=True,
        provider=provider,
    )
    assert res["status"] == "ok"
    assert res["data_mode"] == "replay"
    assert res["decision_origin"] == "historical_decision_record"
    assert res["agent_results"]["portfolio_manager_agent"]["execution_mode"] == "historical_record"
    # 可严格 JSON 序列化
    json.dumps(res, allow_nan=False)


def test_replay_missing_data_returns_unavailable_never_mock():
    provider = HistoricalDataProvider()
    # 1. 不存在的股票
    r1 = replay_historical_decision("ZZZZZ", "2023-09-19", provider=provider)
    assert r1["status"] == "unavailable"
    assert r1["data_mode"] == "replay"
    assert r1["decision_origin"] == "unavailable"

    # 2. 非交易日（2023-09-17 为周日）
    r2 = replay_historical_decision("MSFT", "2023-09-17", provider=provider)
    assert r2["status"] == "unavailable"
    assert r2["data_mode"] == "replay"

    # 3. 历史起点之前
    r3 = replay_historical_decision("MSFT", "2005-01-03", provider=provider)
    assert r3["status"] == "unavailable"
    assert r3["data_mode"] == "replay"
