"""T5 三组策略对照回测测试（含资金/佣金精度、T+1 执行、未来事件拦截、止损独立执行）。"""
from __future__ import annotations

import json

import pytest

from trading_engine.backtest import (
    BacktestConfig,
    _TrustedInternalRiskRunner,
    _simulate_single_strategy,
    run_three_strategy_backtest,
)
from trading_engine.data_provider import HistoricalDataProvider


def test_single_strategy_cash_position_commission_and_t_plus_1_accounting():
    """手算校验买入/卖出资金、持股数、滑点、佣金与 T+1 成交时间顺序。"""
    cfg = BacktestConfig(
        initial_cash=10_000.0,
        commission_rate=0.001,  # 0.1%
        slippage_rate=0.0,      # 设为 0 便于精确手算
        stop_loss_pct=0.08,
        allow_fractional_shares=False,
    )
    bars = [
        {"date": "2023-09-18", "open": 100.0, "high": 102.0, "low": 99.0, "close": 100.0, "volume": 1000},
        {"date": "2023-09-19", "open": 100.0, "high": 105.0, "low": 99.0, "close": 105.0, "volume": 1000},
        {"date": "2023-09-20", "open": 110.0, "high": 112.0, "low": 108.0, "close": 110.0, "volume": 1000},
    ]
    decisions = [
        {
            "signal_date": "2023-09-18",
            "final_signal": "BUY",
            "final_position": 50.0,
            "original_position": 50.0,
            "base_position": 50.0,
            "risk_level": "none",
            "ai_risk_adjusted": False,
            "position_adjusted": False,
        },
        {
            "signal_date": "2023-09-19",
            "final_signal": "SELL",
            "final_position": 100.0,
            "original_position": 100.0,
            "base_position": 100.0,
            "risk_level": "critical",
            "ai_risk_adjusted": False,
            "position_adjusted": False,
        },
        {
            "signal_date": "2023-09-20",
            "final_signal": "HOLD",
            "final_position": 0.0,
            "original_position": 0.0,
            "base_position": 0.0,
            "risk_level": "none",
            "ai_risk_adjusted": False,
            "position_adjusted": False,
        },
    ]

    res = _simulate_single_strategy(
        strategy_id="test",
        strategy_name="test",
        symbol="TEST",
        bars=bars,
        daily_decisions=decisions,
        config=cfg,
        enable_stop_loss=False,
    )
    assert len(res["trades"]) == 2
    t_buy, t_sell = res["trades"]

    # 买入在 09-18 收盘发出，在 09-19 开盘 100.0 成交
    assert t_buy["signal_date"] == "2023-09-18"
    assert t_buy["execution_date"] == "2023-09-19"
    # 预算 5000 / 1.001 = 4995.0049 -> 整股 49 股，成交额 4900，手续费 4.90
    assert t_buy["qty"] == 49.0
    assert t_buy["notional"] == pytest.approx(4900.0)
    assert t_buy["commission"] == pytest.approx(4.9)

    # 卖出在 09-19 收盘发出，在 09-20 开盘 110.0 成交
    assert t_sell["signal_date"] == "2023-09-19"
    assert t_sell["execution_date"] == "2023-09-20"
    assert t_sell["qty"] == 49.0
    assert t_sell["notional"] == pytest.approx(5390.0)
    assert t_sell["commission"] == pytest.approx(5.39)

    # 最终权益 = 10000 - 4900 - 4.9 + 5390 - 5.39 = 10479.71
    assert res["metrics"]["final_equity"] == pytest.approx(10479.71, abs=0.01)
    assert all(pt["cash"] >= 0.0 for pt in res["equity_curve"])


def test_stop_loss_triggers_independently_in_backtest():
    """验证止损在持仓跌破止损线时自动于 T+1 开盘清仓，不受 AI critical 阻断。"""
    cfg = BacktestConfig(initial_cash=10_000.0, commission_rate=0.0, slippage_rate=0.0, stop_loss_pct=0.08)
    bars = [
        {"date": "2023-09-18", "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1000},
        {"date": "2023-09-19", "open": 100.0, "high": 100.0, "low": 88.0, "close": 90.0, "volume": 1000},
        {"date": "2023-09-20", "open": 89.0, "high": 90.0, "low": 85.0, "close": 86.0, "volume": 1000},
    ]
    decisions = [
        {"signal_date": "2023-09-18", "final_signal": "BUY", "final_position": 50.0, "risk_level": "none", "ai_risk_adjusted": False, "position_adjusted": False},
        {"signal_date": "2023-09-19", "final_signal": "HOLD", "final_position": 0.0, "risk_level": "critical", "ai_risk_adjusted": False, "position_adjusted": False},
        {"signal_date": "2023-09-20", "final_signal": "HOLD", "final_position": 0.0, "risk_level": "critical", "ai_risk_adjusted": False, "position_adjusted": False},
    ]
    res = _simulate_single_strategy(
        strategy_id="sl_test",
        strategy_name="sl_test",
        symbol="TEST",
        bars=bars,
        daily_decisions=decisions,
        config=cfg,
        enable_stop_loss=True,
    )
    assert len(res["trades"]) == 2
    assert res["trades"][1]["side"] == "SELL"
    assert res["trades"][1]["is_stop_loss"] is True
    assert res["trades"][1]["execution_date"] == "2023-09-20"


def test_three_strategy_comparability_and_future_risk_interception():
    """验证三组策略同日历可比、注入风险产生 C 组干预、并拦截未来 known_at 风险事件。"""
    provider = HistoricalDataProvider()
    dates = provider.list_available_dates("MSFT", "2023-08-01", "2023-10-15")
    # 选一个合法 PIT 风险日 + 一个故意超前的未来风险日
    risk_schedule = {
        dates[5]: {
            "symbol": "MSFT",
            "analysis_date": dates[5],
            "risk_level": "high",
            "event_type": "privacy_data_leakage",
            "known_at": f"{dates[5]}T15:00:00+00:00",
            "evidence": [{"source": "unit_test", "news_id": "t1", "quote": "MSFT AI data exposure test"}],
        },
        dates[10]: {
            "symbol": "MSFT",
            "analysis_date": dates[10],
            "risk_level": "critical",
            "event_type": "future_leak_test",
            # 故意晚于当日收盘，应被 PIT 拦截
            "known_at": f"{dates[12]}T15:00:00+00:00",
            "evidence": [{"source": "unit_test", "news_id": "t2", "quote": "Future leak event test"}],
        },
    }

    res = run_three_strategy_backtest(
        "MSFT",
        "2023-08-01",
        "2023-10-15",
        provider=provider,
        ai_risk_schedule=risk_schedule,
        ai_safety_risk_source="simulated_risk_series_unit_test",
        is_formal_ai_safety_experiment=False,
        data_mode="mock",
    )
    assert res["status"] == "ok"
    assert res["protocol"]["market_and_news_pit_verified"] is True
    # 因为注入了 1 条未来 known_at 风险事件，虽然已被拦截，但 pit_no_lookahead 必须忠实标为 False
    assert res["protocol"]["pit_no_lookahead"] is False
    assert res["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res["risk_audit"]["time_violation_count"] == 1
    assert len(res["protocol"]["intercepted_future_risk_events"]) == 1

    sa = res["strategies"]["strategy_a"]
    sb = res["strategies"]["strategy_b"]
    sc = res["strategies"]["strategy_c"]
    assert len(sa["equity_curve"]) == len(sb["equity_curve"]) == len(sc["equity_curve"]) == res["n_trading_days"]

    # 检查全部成交严格满足 signal_date < execution_date
    for strat in (sa, sb, sc):
        for tr in strat["trades"]:
            assert tr["signal_date"] < tr["execution_date"]
        for pt in strat["equity_curve"]:
            assert pt["cash"] >= 0.0

    assert set(res["comparisons"].keys()) == {"b_vs_a", "c_vs_b", "c_vs_a"}
    json.dumps(res, allow_nan=False)


def test_three_strategy_abc_produce_observable_differences_on_buy_days():
    """验证当买入日命中高/严重风险且存在传统风控约束时，A/B/C 三组能真实区分出增量差异。"""
    provider = HistoricalDataProvider()
    # 先探查 2023-06-01..2023-08-31 中 MSFT 的实际 BUY 信号日，构造对齐的模拟风险序列
    dates = provider.list_available_dates("MSFT", "2023-06-01", "2023-08-31")
    from trading_engine.engine import run_five_agent_pipeline

    buy_dates = []
    for dt in dates:
        p = run_five_agent_pipeline("MSFT", dt, provider=provider)
        if p.get("status") == "ok" and p.get("base_signal") == "BUY":
            buy_dates.append(dt)
    assert len(buy_dates) >= 2, "测试区间内应存在至少 2 个 BUY 信号日"

    risk_schedule = {
        buy_dates[0]: {
            "symbol": "MSFT",
            "analysis_date": buy_dates[0],
            "risk_level": "high",
            "event_type": "privacy_data_leakage",
            "known_at": f"{buy_dates[0]}T15:00:00+00:00",
            "evidence": [{"source": "unit_test", "news_id": "buy0", "quote": "Simulated high risk on buy day"}],
        },
        buy_dates[1]: {
            "symbol": "MSFT",
            "analysis_date": buy_dates[1],
            "risk_level": "critical",
            "event_type": "safety_critical_ai_failure",
            "known_at": f"{buy_dates[1]}T15:00:00+00:00",
            "evidence": [{"source": "unit_test", "news_id": "buy1", "quote": "Simulated critical risk on buy day"}],
        },
    }

    res = run_three_strategy_backtest(
        "MSFT",
        "2023-06-01",
        "2023-08-31",
        provider=provider,
        ai_risk_schedule=risk_schedule,
        ai_safety_risk_source="simulated_risk_series_unit_test",
        is_formal_ai_safety_experiment=False,
        data_mode="mock",
    )
    assert res["status"] == "ok"
    m_b = res["strategies"]["strategy_b"]["metrics"]
    m_c = res["strategies"]["strategy_c"]["metrics"]

    # C 组在两个 BUY 风险日均应记录 AI 安全干预，且成交规模/交易次数与 B 组产生差异
    assert m_b["ai_safety_interventions"] == 0
    assert m_c["ai_safety_interventions"] >= 2
    assert res["comparisons"]["c_vs_b"]["ai_safety_interventions"] >= 2
    assert (
        m_c["total_traded_notional"] != m_b["total_traded_notional"]
        or m_c["trade_count"] != m_b["trade_count"]
    )


def test_synthetic_split_and_dividend_exact_accounting():
    """手算验证合成 10 拆 1、拆股当日盘前调仓顺序、止损基准同步与现金分红。"""
    cfg = BacktestConfig(
        initial_cash=100_000.0,
        commission_rate=0.0,
        slippage_rate=0.0,
        stop_loss_pct=0.08,
        allow_fractional_shares=False,
    )
    bars = [
        # Day 0: 发出 BUY 50% 信号
        {"date": "2024-06-06", "open": 1000.0, "high": 1000.0, "low": 1000.0, "close": 1000.0, "volume": 1000, "split_factor": 1.0, "div_cash": 0.0},
        # Day 1: 开盘 1000 买入 50 股（耗资 50,000，剩余现金 50,000），收盘 1000
        {"date": "2024-06-07", "open": 1000.0, "high": 1000.0, "low": 1000.0, "close": 1000.0, "volume": 1000, "split_factor": 1.0, "div_cash": 0.0},
        # Day 2: 10 拆 1 生效日！开盘前 50 股 -> 500 股，avg_cost 1000 -> 100；
        #        同时当日开盘以拆股后价格 100 再执行 10% 可用现金买入（50 股，耗资 5,000），收盘 102
        {"date": "2024-06-10", "open": 100.0, "high": 103.0, "low": 99.0, "close": 102.0, "volume": 10000, "split_factor": 10.0, "div_cash": 0.0},
        # Day 3: 除息日每股分红 0.50（550 股获现金 275.0），收盘 102
        {"date": "2024-06-11", "open": 102.0, "high": 102.0, "low": 101.0, "close": 102.0, "volume": 10000, "split_factor": 1.0, "div_cash": 0.5},
    ]
    decisions = [
        {"signal_date": "2024-06-06", "final_signal": "BUY", "final_position": 50.0, "risk_level": "none", "ai_risk_adjusted": False, "position_adjusted": False},
        {"signal_date": "2024-06-07", "final_signal": "BUY", "final_position": 10.0, "risk_level": "none", "ai_risk_adjusted": False, "position_adjusted": False},
        {"signal_date": "2024-06-10", "final_signal": "HOLD", "final_position": 0.0, "risk_level": "none", "ai_risk_adjusted": False, "position_adjusted": False},
        {"signal_date": "2024-06-11", "final_signal": "HOLD", "final_position": 0.0, "risk_level": "none", "ai_risk_adjusted": False, "position_adjusted": False},
    ]
    res = _simulate_single_strategy(
        strategy_id="split_synth",
        strategy_name="split_synth",
        symbol="SYNTH",
        bars=bars,
        daily_decisions=decisions,
        config=cfg,
        enable_stop_loss=True,
    )
    ec = {x["date"]: x for x in res["equity_curve"]}
    # Day 1 收盘：50 股 @ 1000 + 50,000 现金 = 100,000
    assert ec["2024-06-07"]["shares"] == pytest.approx(50.0)
    assert ec["2024-06-07"]["equity"] == pytest.approx(100_000.0)

    # Day 2 拆股生效（50 -> 500 股，avg_cost -> 100）+ 开盘买 50 股 @ 100 = 550 股，现金 45,000
    # 收盘 102：市值 56,100 + 现金 45,000 = 101,100；且不应触发虚假止损！
    assert ec["2024-06-10"]["shares"] == pytest.approx(550.0)
    assert ec["2024-06-10"]["avg_cost"] == pytest.approx(100.0)
    assert ec["2024-06-10"]["cash"] == pytest.approx(45_000.0)
    assert ec["2024-06-10"]["equity"] == pytest.approx(101_100.0)

    # Day 3 收到分红 550 * 0.5 = 275，总现金 45,275，总权益 101,375，且无虚假止损卖出
    assert ec["2024-06-11"]["cash"] == pytest.approx(45_275.0)
    assert ec["2024-06-11"]["equity"] == pytest.approx(101_375.0)
    assert res["metrics"]["total_dividends_received"] == pytest.approx(275.0)
    assert res["metrics"]["split_adjustments_applied"] == 1
    assert all(not t["is_stop_loss"] for t in res["trades"])


def test_pit_split_adjusted_window_no_future_leakage():
    """验证 PIT 局部拆股复权：拆股前绝不使用未来拆股因子，拆股当日正确对齐历史窗口。"""
    provider = HistoricalDataProvider()
    w_before = provider.get_ohlcv_window("NVDA", "2024-06-07", lookback_days=20)
    adj_before = HistoricalDataProvider.build_pit_split_adjusted_ohlcv(w_before["df"])
    # 2024-06-07 看不到 2024-06-10 的 10 拆 1，收盘价应维持原始 1208.88
    assert float(adj_before["close"].iloc[-1]) == pytest.approx(1208.88, rel=1e-4)
    assert (adj_before["pit_cum_split_after"] == 1.0).all()

    w_on = provider.get_ohlcv_window("NVDA", "2024-06-10", lookback_days=20)
    adj_on = HistoricalDataProvider.build_pit_split_adjusted_ohlcv(w_on["df"])
    # 2024-06-10 当日收盘维持 121.79，前一日 2024-06-07 自动折算为 120.888（真实涨幅 +0.75%）
    assert float(adj_on["close"].iloc[-1]) == pytest.approx(121.79, rel=1e-4)
    assert float(adj_on["close"].iloc[-2]) == pytest.approx(120.888, rel=1e-4)
    daily_ret = float(adj_on["close"].iloc[-1]) / float(adj_on["close"].iloc[-2]) - 1.0
    assert -0.05 < daily_ret < 0.05


def test_nvda_real_cross_split_2024_06_10():
    """真实 NVDA 跨 2024-06-10 (10 拆 1) 三组策略回测，确认彻底消除 89% 虚假亏损。"""
    provider = HistoricalDataProvider()
    res = run_three_strategy_backtest(
        "NVDA",
        "2024-05-01",
        "2024-06-25",
        provider=provider,
        ai_safety_risk_source="simulated_risk_series_split_test",
        data_mode="mock",
    )
    assert res["status"] == "ok"

    for sid in ("strategy_a", "strategy_b", "strategy_c"):
        strat = res["strategies"][sid]
        ec = {x["date"]: x for x in strat["equity_curve"]}
        assert "2024-06-07" in ec and "2024-06-10" in ec
        eq_before = ec["2024-06-07"]["equity"]
        eq_after = ec["2024-06-10"]["equity"]
        day_change = (eq_after / eq_before) - 1.0
        # 拆股日真实变动约 +0.5% ~ +1%，绝不允许出现虚假 -89% 暴跌
        assert day_change > -0.10, f"{sid} 在 NVDA 拆股日出现异常权益跳变: {day_change:.4f}"
        if ec["2024-06-07"]["shares"] > 0:
            assert strat["metrics"]["split_adjustments_applied"] == 1
            assert ec["2024-06-10"]["shares"] >= ec["2024-06-07"]["shares"] * 9.0
        # 全区间最大回撤合理（不会因拆股出现 -89%）
        assert strat["metrics"]["max_drawdown"] > -0.25


def test_invalid_missing_future_known_at_blocked_and_pit_flag_false():
    """验证 known_at='invalid' / 缺失 / 未来 的风险全部被拦截为 unknown，0 次错误干预，且 pit_no_lookahead=False。"""
    provider = HistoricalDataProvider()
    dates = provider.list_available_dates("MSFT", "2023-06-01", "2023-08-31")
    from trading_engine.engine import run_five_agent_pipeline

    buy_dates = [
        dt for dt in dates
        if run_five_agent_pipeline("MSFT", dt, provider=provider).get("base_signal") == "BUY"
    ]
    assert len(buy_dates) >= 3

    bad_schedule = {
        buy_dates[0]: {"risk_level": "critical", "known_at": "invalid"},
        buy_dates[1]: {"risk_level": "critical"},  # 缺失 known_at 且无 pit_audit
        buy_dates[2]: {"risk_level": "high", "known_at": "2099-01-01T00:00:00+00:00"},
    }

    # 即使调用方故意传入 is_formal_ai_safety_experiment=True，系统也必须拒绝
    res = run_three_strategy_backtest(
        "MSFT",
        "2023-06-01",
        "2023-08-31",
        provider=provider,
        ai_risk_schedule=bad_schedule,
        ai_safety_risk_source="external_pit_risk_series",
        is_formal_ai_safety_experiment=True,
        data_mode="replay",
    )
    assert res["status"] == "ok"
    assert res["strategies"]["strategy_c"]["metrics"]["ai_safety_interventions"] == 0
    assert res["risk_audit"]["time_violation_count"] == 3
    assert res["protocol"]["pit_no_lookahead"] is False
    assert res["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res["risk_audit"]["formal_experiment_eligible"] is False
    assert res["risk_audit"]["research_conclusion_status"] == "not_formal_experiment"
    # B 与 C 必须完全一致（非法风险绝未参与任何交易调整）
    assert res["comparisons"]["c_vs_b"]["delta_cumulative_return"] == 0.0
    assert res["comparisons"]["c_vs_b"]["delta_trade_count"] == 0


def test_formal_experiment_eligibility_and_zero_intervention_status():
    """验证 mock/scenario 与匿名外部注入永不获正式资格；真实运行时核验零干预标为 inconclusive。"""
    provider = HistoricalDataProvider()

    # 1. mock 模式即使强传 True 也无条件禁止
    res_mock = run_three_strategy_backtest(
        "MSFT",
        "2023-09-01",
        "2023-10-15",
        provider=provider,
        ai_risk_resolver=lambda s, d: {"status": "ok", "risk_level": "none", "method": "rule_offline"},
        ai_safety_risk_source="member_a_ai_safety_engine",
        is_formal_ai_safety_experiment=True,
        data_mode="mock",
    )
    assert res_mock["protocol"]["is_formal_ai_safety_experiment"] is False

    # 2. replay 模式下仅靠外部 lambda 与 source 字符串，未经真实运行时核验，仍不得获得正式资格（P0-3）
    res_unverified_lambda = run_three_strategy_backtest(
        "MSFT",
        "2023-09-01",
        "2023-10-15",
        provider=provider,
        ai_risk_resolver=lambda s, d: {
            "status": "ok",
            "symbol": s,
            "analysis_date": d,
            "data_mode": "replay",
            "risk_level": "none",
            "method": "rule_offline",
            "pit_audit": {
                "analysis_date": d,
                "historical_cutoff_rule": "known_at < analysis_date",
                "filtered_future_news_count": 0,
                "excluded_self_event_ids": [],
            },
            "credibility": {"abstained": False},
        },
        ai_safety_risk_source="member_a_ai_safety_engine",
        is_formal_ai_safety_experiment=True,
        data_mode="replay",
    )
    assert res_unverified_lambda["protocol"]["pit_no_lookahead"] is True
    assert res_unverified_lambda["risk_audit"]["risk_coverage_rate"] == 1.0
    assert res_unverified_lambda["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res_unverified_lambda["risk_audit"]["research_conclusion_status"] == "not_formal_experiment"

    # 3. P0-1：外部 ai_risk_resolver 即使伪造 _runtime_audit，仍被识别为外部测试来源，绝不得正式资格
    res_forged_resolver = run_three_strategy_backtest(
        "MSFT",
        "2023-09-01",
        "2023-10-15",
        provider=provider,
        ai_risk_resolver=lambda s, d: {
            "status": "ok",
            "symbol": s,
            "analysis_date": d,
            "data_mode": "replay",
            "risk_level": "none",
            "method": "rule_offline",
            "_runtime_audit": {
                "provider": "member_a_ai_safety_engine",
                "verified_runtime_call": True,
                "input_news_count": 1,
                "input_news_pit_verified": True,
            },
        },
        ai_safety_risk_source="member_a_ai_safety_engine",
        is_formal_ai_safety_experiment=True,
        data_mode="replay",
    )
    assert res_forged_resolver["protocol"]["risk_provenance"] == "external_resolver"
    assert res_forged_resolver["protocol"]["is_formal_ai_safety_experiment"] is False
    assert res_forged_resolver["risk_audit"]["formal_experiment_eligible"] is False
    assert res_forged_resolver["risk_audit"]["research_conclusion_status"] == "not_formal_experiment"

    # 4. 仅当通过程序内部受控成员 A 调用路径（_TrustedInternalRiskRunner）且全区间核验通过时，
    #    零干预实验才获正式资格，且结论忠实标为 formal_zero_intervention_inconclusive
    internal_runner = _TrustedInternalRiskRunner(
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
    res_zero_verified = run_three_strategy_backtest(
        "MSFT",
        "2023-09-01",
        "2023-10-15",
        provider=provider,
        ai_safety_risk_source="member_a_ai_safety_engine",
        data_mode="replay",
        _trusted_internal_runner=internal_runner,
    )
    assert res_zero_verified["protocol"]["risk_provenance"] == "internal_member_a_runtime"
    assert res_zero_verified["protocol"]["pit_no_lookahead"] is True
    assert res_zero_verified["protocol"]["is_formal_ai_safety_experiment"] is True
    assert res_zero_verified["risk_audit"]["ai_safety_interventions"] == 0
    assert res_zero_verified["risk_audit"]["actual_execution_impact_count"] == 0
    assert res_zero_verified["risk_audit"]["risk_coverage_rate"] == 1.0
    assert res_zero_verified["risk_audit"]["research_conclusion_status"] == "formal_zero_intervention_inconclusive"
    assert any("不得据此宣称" in c for c in res_zero_verified["caveats"])
