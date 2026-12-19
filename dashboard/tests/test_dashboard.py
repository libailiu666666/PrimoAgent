from pathlib import Path
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dashboard.services import api, backtesting


def test_meta_demo_is_paired():
    result = api.get_trading_decision("META", "2025-05-28")
    assert result["base_signal"] == result["final_signal"] == "BUY"
    assert (result["base_position"], result["final_position"]) == (60, 18)
    assert result["source"] == "模拟干预"
    replay = api.get_trading_decision("META", "2025-05-28", data_mode="replay")
    assert "final_position" not in replay
    assert replay["legacy_signal"] == "BUY"


def test_available_handoff_cases_preserve_counts_and_future_outcomes():
    cases = api.cases()
    if not cases:
        pytest.skip("Run import_handoff.py to verify delivered case snapshots.")
    assert len(api.events()) == 31
    assert [api.get_risk_analysis(**c["input_request"])["sample_count"] for c in cases] == [1, 17, 0]
    news = dict(cases[0]["input_request"]["news"][0], text="这是一篇与 AI 无关的新稿。")
    result = api.get_risk_analysis("MSFT", [news], "2023-09-19")
    assert result["source"] == "本地规则初筛" and "actual" not in result


def test_dated_news_must_be_public_before_analysis_date():
    with pytest.raises(api.DashboardError):
        api.get_risk_analysis("META", [{"known_at": "2025-01-01"}], "2025-01-01")


def test_pressure_test_rebalances_only_c_after_eligibility(monkeypatch):
    prices = pd.DataFrame({
        "date": ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"],
        "adjOpen": [100., 98., 97., 96.],
        "adjClose": [100., 98., 97., 96.],
    })
    monkeypatch.setattr(backtesting.local, "market", lambda _: prices)
    case = {"input_request": {"analysis_date": "2024-01-04"}}
    result = api.get_backtest("TSLA", "2024-01-01", "2024-01-05", "scenario", case=case)
    assert result["event_date"] == "2024-01-04"
    a, b, c = result["series"]
    assert a["n_trades"] == b["n_trades"] == 1
    assert c["fills"][-1]["date"] == result["event_date"]
    assert c["fills"][-1]["direction"] == "SELL"
    assert c["total_return"] > b["total_return"]
    assert api.get_backtest("TSLA", "2024-01-04", "2024-01-05", "scenario", case=case)["status"] == "no_data"


def test_market_data_accepts_daily_bar_history_and_empty_without_lookahead(monkeypatch):
    cutoff = "2025-05-28"
    local_prices = pd.DataFrame({"date": ["2025-05-27", cutoff, "2025-05-29"], "close": [10, 11, 99]})
    local_marks = local_prices.assign(trading_signal="BUY")
    monkeypatch.setattr(api, "market", lambda _: local_prices)
    monkeypatch.setattr(api.local, "signals", lambda _: local_marks)
    for payload, expected in [
        ({"date": cutoff, "close": 12, "source": "real_bar"}, [10, 12]),
        ({"close": 12}, [10, 12]),
        ([{"date": cutoff, "close": 12}, {"date": "2025-05-29", "close": 99}], [12]),
        ({"date": "2025-05-29", "close": 99}, [10, 11]),
        ({}, [10, 11]), ([], [10, 11]), (None, [10, 11]),
    ]:
        prices, marks = api.chart_data("META", cutoff, {"market_data": payload})
        assert prices["close"].tolist() == expected
        assert prices["date"].le(cutoff).all() and marks["date"].le(cutoff).all()
    monkeypatch.setattr(api, "market", lambda _: pd.DataFrame())
    prices, _ = api.chart_data("MSFT", cutoff, {"market_data": {"date": cutoff, "close": 12}})
    assert prices["close"].tolist() == [12]


def test_nvda_split_day_uses_raw_prices_and_only_known_split_factors(monkeypatch):
    cutoff = "2024-06-10"
    # The first two closes are from the NVDA handoff. The last row is a synthetic future split.
    history = pd.DataFrame([
        {"date": "2024-06-06", "open": 1240.48, "high": 1255.87, "low": 1183.20, "close": 1209.98, "splitFactor": 1.0},
        {"date": "2024-06-07", "open": 1197.70, "high": 1216.9171, "low": 1180.22, "close": 1208.88, "splitFactor": 1.0},
        {"date": "2024-07-01", "open": 60, "high": 62, "low": 59, "close": 61, "splitFactor": 2.0},
    ])
    # A vendor's current adjustment basis can already reflect later actions.
    history["adjClose"] = history["close"] / 20
    monkeypatch.setattr(api, "market", lambda _: history)
    monkeypatch.setattr(api.local, "signals", lambda _: pd.DataFrame())
    live_bar = {"date": cutoff, "open": 120.37, "high": 123.10, "low": 117.01, "close": 121.79,
                "split_factor": 10.0, "adj_close": 60.895}
    after, _ = api.chart_data("NVDA", cutoff, {"market_data": live_bar})
    assert after["date"].tolist() == ["2024-06-06", "2024-06-07", cutoff]
    assert after["close"].tolist() == [1209.98, 1208.88, 121.79]
    assert after["pit_close"].tolist() == pytest.approx([120.998, 120.888, 121.79])
    assert after.iloc[1][["pit_open", "pit_high", "pit_low"]].tolist() == pytest.approx([119.77, 121.69171, 118.022])
    day = after.iloc[-1]
    assert day["daily_change"] == pytest.approx(121.79 / 120.888 - 1)
    assert f'{day["daily_change"]:+.2%}' == "+0.75%"
    expected = pd.Series([120.998, 120.888, 121.79])
    macd = expected.ewm(span=12, adjust=False).mean() - expected.ewm(span=26, adjust=False).mean()
    assert after["macd"].tolist() == pytest.approx(macd.tolist())

    # Replaying before the split day must still use the old share basis.
    local_nvda = pd.concat([history, pd.DataFrame([{**live_bar, "splitFactor": 10.0}])], ignore_index=True)
    monkeypatch.setattr(api, "market", lambda _: local_nvda.drop(columns="split_factor"))
    before, _ = api.chart_data("NVDA", "2024-06-07")
    assert before["pit_close"].tolist() == [1209.98, 1208.88]
    local_after, _ = api.chart_data("NVDA", cutoff)
    assert local_after["pit_close"].tolist() == pytest.approx(after["pit_close"].tolist())


def test_nvda_live_market_regime_and_offline_fallback():
    result = {"symbol": "NVDA", "analysis_date": "2024-06-10", "regime": "Neutral",
              "risk": {"traditional_risk": {"risk_metrics": {"regime": "bull", "regime_score": 0.9229}}}}
    assert api.market_regime(result) == ("偏多", 0.9229)
    result["risk"]["traditional_risk"]["risk_metrics"]["regime"] = " BULL "
    assert api.market_regime(result) == ("偏多", 0.9229)
    label, score = api.market_regime({"regime": "Bear", "risk": {"traditional_risk": {}}})
    assert label == "偏空" and pd.isna(score)
    assert api.market_regime({}) == ("暂无记录", None)


def test_three_strategy_backtest_normalization():
    arm = {
        "metrics": {"cumulative_return": .04, "max_drawdown": -.05, "sharpe_ratio": 1.2,
                    "trade_count": 1, "ai_safety_interventions": 0, "buy_notional_reduction": 0},
        "equity_curve": [{"date": "2025-05-23", "equity": 1100, "close": 10},
                         {"date": "2025-05-27", "equity": 1045, "close": 9}],
        "trades": [{"signal_date": "2025-05-23", "execution_date": "2025-05-27",
                    "side": "SELL", "open_price": 9, "execution_price": 8.95}],
    }
    result = api.normalize_backtest({
        "protocol": {"initial_cash": 1000, "commission_rate": 0, "slippage_rate": .0035},
        "caveats": ["历史限制"], "risk_audit": {"abstained_days": 2},
        "strategies": {"strategy_a": arm, "strategy_b": arm,
                       "strategy_c": {**arm, "metrics": {**arm["metrics"], "ai_safety_interventions": 2}}},
    })
    assert (result["commission_bps"], result["slippage_bps"]) == (0, 35)
    assert result["protocol"]["initial_cash"] == 1000
    assert result["caveats"] == ["历史限制"] and result["risk_audit"]["abstained_days"] == 2
    assert [strategy["id"] for strategy in result["series"]] == ["A", "B", "C"]
    assert [strategy["interventions"] for strategy in result["series"]] == [0, 0, 2]
    strategy = result["series"][2]
    assert (strategy["total_return"], strategy["max_drawdown"], strategy["sharpe"], strategy["n_trades"]) == (.04, -.05, 1.2, 1)
    assert strategy["points"]["nav"].tolist() == [1.1, 1.045]
    assert strategy["points"]["drawdown"].iloc[-1] == pytest.approx(-.05)
    fill = strategy["fills"][0]
    assert (fill["date"], fill["price"], fill["direction"]) == ("2025-05-27", 8.95, "SELL")


def test_real_agent_names_and_nested_safety_results():
    names = ["data_collection_agent", "technical_analysis_agent", "news_intelligence_agent",
             "portfolio_manager_agent", "risk_manager_agent"]
    agent = {"status": "ok", "execution_mode": "offline_rule", "is_real_llm": False,
             "data_source": "historical_pit_news", "result": {"score": 1}, "reasoning": ["字典规则"]}
    case = {"agent_results": dict.fromkeys(names, agent), "risk": {"ai_safety": {
        "method": "rule_offline", "status": "degraded", "risk_level": "medium", "assessment": "有限证据",
        "market_impact": {"sample_count": 2}, "rationale": ["证据不足"]}}}
    models = api.normalized_agents(case)
    assert set(models) == set(api.AGENTS)
    assert models["news"] == agent
    assert models["safety"]["execution_mode"] == "rule_offline"
    assert models["safety"]["reasoning"] == ["证据不足"]
    assert models["impact"]["result"] == {"sample_count": 2}
    case["risk"]["ai_safety"] = {"sample_count": 0, "downside_probability": 0.0}
    assert api.normalized_agents(case)["impact"]["result"]["downside_probability"] == 0.0


@pytest.mark.parametrize("commission, slippage", [(0, 35), (35, 0)])
def test_live_backtest_passes_commission_and_slippage_independently(monkeypatch, commission, slippage):
    observed = {}

    def backtest(symbol, start_date, end_date, data_mode, *, commission_rate, slippage_rate):
        observed.update(commission_rate=commission_rate, slippage_rate=slippage_rate)
        return {"schema_version": "1.0", "status": "ok", "data_mode": data_mode, "protocol": observed.copy()}

    monkeypatch.setattr(api, "import_module", lambda _: SimpleNamespace(get_backtest=backtest))
    result = api.get_backtest("META", "2025-05-23", "2025-05-28", source="live",
                              commission_bps=commission, slippage_bps=slippage)
    assert observed == {"commission_rate": commission / 10000, "slippage_rate": slippage / 10000}
    assert (result["commission_bps"], result["slippage_bps"]) == (commission, slippage)


def test_amazon_medium_risk_applies_seventy_percent_to_new_buys(monkeypatch):
    monkeypatch.setattr(api, "case_for", lambda *_: {
        "case_index": 3, "gold_title_zh": "AWS 中断", "analysis_result": {"risk_level": "medium"},
    })
    result = api.get_trading_decision("AMZN", "2026-02-23")
    assert (result["base_position"], result["final_position"]) == (60, 42)
    assert result["ai_risk_adjusted"] is True
    expected = {"none": ("BUY", 60), "low": ("BUY", 60), "medium": ("BUY", 42),
                "high": ("BUY", 18), "critical": ("HOLD", 0)}
    for level, pair in expected.items():
        assert api.scenario_position("BUY", 60, level)[:2] == pair
        assert api.scenario_position("SELL", 60, level)[:2] == ("SELL", 60)
    assert api.scenario_position("BUY", 60, "unknown") == (
        "BUY", 60, "AI 安全风险未知，保留基础决策，需复核风险证据。")
    assert api.POSITION_UNITS["held_position_pct"] == "卖出占当前持仓的比例"


@pytest.mark.parametrize("status", ["abstained", "degraded", "unavailable"])
def test_controlled_statuses_are_preserved(monkeypatch, status):
    def risk(**kwargs):
        return {"schema_version": "1.0", "status": status, "message": "证据或服务状态说明"}

    monkeypatch.setattr(api, "import_module", lambda _: SimpleNamespace(get_risk_analysis=risk))
    result = api.get_risk_analysis("META", [{"known_at": "2025-05-27"}], "2025-05-28", source="live")
    assert result["status"] == status
    assert result["message"] == "证据或服务状态说明"
    assert api.RESULT_STATUSES[status]


def test_risk_toggle_and_audit_share_selected_plan(monkeypatch):
    from streamlit.testing.v1 import AppTest

    calls = []
    get_decision = api.get_trading_decision

    def tracked_decision(*args, **kwargs):
        calls.append(args)
        return get_decision(*args, **kwargs)

    monkeypatch.setattr(api, "get_trading_decision", tracked_decision)
    monkeypatch.setattr(api, "passports", lambda: {})
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    # Explicitly exercise the archived META stress test regardless of the landing page.
    monkeypatch.setattr(api, "live_available", lambda: False)
    app = AppTest.from_file(str(app_path), default_timeout=15)
    app.session_state["last_mode_local"] = "scenario"
    app.run()
    assert not app.exception
    assert next(item.value for item in app.metric if item.label == "当前交易比例") == "18%"
    app.toggle[0].set_value(False).run()
    assert next(item.value for item in app.metric if item.label == "当前交易比例") == "60%"
    app.switch_page("pages/audit.py").run()
    assert not app.exception
    row = app.dataframe[0].value.iloc[0]
    assert (row["当前方案"], row["当前比例"], row["当前方案应用 AI 调整"]) == ("仅传统风控", 60, "否")
    app.switch_page("pages/trading.py").run()
    assert app.toggle[0].value is False
    app.toggle[0].set_value(True).run()
    app.switch_page("pages/audit.py").run()
    row = app.dataframe[0].value.iloc[0]
    assert (row["当前方案"], row["当前比例"], row["当前方案应用 AI 调整"]) == ("启用 AI 安全风控", 18, "是")
    assert len(calls) == 1
