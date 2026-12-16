"""retrieval 与 impact 单元测试：验证相似度重归一化、严格 PIT 过滤、样本不足处理与多窗口指标。"""
from __future__ import annotations

import pytest

from ai_safety_engine.data_loader import load_historical_events
from ai_safety_engine.impact import evaluate_market_impact
from ai_safety_engine.retrieval import compute_event_similarity, retrieve_similar_events


def test_similarity_weights_and_missing_field_renormalization() -> None:
    events = load_historical_events()
    assert len(events) == 31

    # 找一条带 regime 的事件与一条不带 regime 的早期事件
    with_regime = next(e for e in events if e.regime is not None and e.ticker == "TSLA")
    without_regime = next(e for e in events if e.regime is None and e.ticker == "TSLA")

    # 全部维度齐全时权重之和 = 1.0，完全一致得分 = 1.0
    sim_full, detail_full = compute_event_similarity(
        query_symbol=with_regime.ticker,
        query_event_type=with_regime.event_type,
        query_severity=with_regime.severity,
        query_regime=with_regime.regime,
        hist=with_regime,
    )
    assert sim_full == pytest.approx(1.0, abs=1e-6)
    assert sum(detail_full["normalized_weights"].values()) == pytest.approx(1.0, abs=1e-5)
    assert detail_full["missing_fields"] == []

    # 缺失 regime 时应自动对剩余三项 (0.4, 0.3, 0.2) 重归一化至和为 1.0
    sim_missing, detail_missing = compute_event_similarity(
        query_symbol=without_regime.ticker,
        query_event_type=without_regime.event_type,
        query_severity=without_regime.severity,
        query_regime="Bull",
        hist=without_regime,
    )
    assert "regime" in detail_missing["missing_fields"]
    assert sum(detail_missing["normalized_weights"].values()) == pytest.approx(1.0, abs=1e-5)
    assert detail_missing["normalized_weights"]["event_type"] == pytest.approx(0.4 / 0.9, abs=1e-5)
    assert sim_missing == pytest.approx(1.0, abs=1e-6)


def test_strict_pit_and_self_exclusion_on_msft_2023_09_19() -> None:
    """2023-09-19 回放 MSFT 数据泄露事件：此前仅 1 条同类型事件 (AMZN 2023-05-31)，应输出样本不足并保留案例。"""
    events = load_historical_events()
    top_sim, matched, excluded = retrieve_similar_events(
        events,
        symbol="MSFT",
        event_type="privacy_data_leakage",
        severity="high",
        event_status="incident",
        analysis_date="2023-09-19",
        regime="Bull",
        window="01",
        top_k=5,
        input_news_dates=["2023-09-18"],
    )

    # 自身事件 AIS-c03262b150a669 必须被自动排除
    assert "AIS-c03262b150a669" in excluded
    assert all(ev["event_id"] != "AIS-c03262b150a669" for ev in top_sim)
    # 2023-09-19 之前仅有 1 条已成熟 privacy_data_leakage（AMZN 2023-05-31）
    assert len(matched) == 1
    assert matched[0].ticker == "AMZN"
    assert len(top_sim) == 1

    impact = evaluate_market_impact(
        matched,
        all_historical_events=events,
        analysis_date="2023-09-19",
        symbol="MSFT",
        event_type="privacy_data_leakage",
        event_status="incident",
        severity="high",
        primary_window="01",
    )
    assert impact["sample_count"] == 1
    assert impact["sufficient_sample"] is False
    assert impact["expected_car"] is None
    assert impact["downside_probability"] is None
    assert impact["volatility_change"] is None
    assert impact["max_drawdown"] is None
    assert impact["impact_direction"] == "uncertain"


def test_sufficient_sample_impact_and_multi_window_calculation() -> None:
    """2026-06-01 查询 safety_critical_ai_failure：具备充足成熟历史样本，返回全部 3 个窗口小数指标。"""
    events = load_historical_events()
    top_sim, matched, _ = retrieve_similar_events(
        events,
        symbol="TSLA",
        event_type="safety_critical_ai_failure",
        severity="high",
        event_status="incident",
        analysis_date="2026-06-01",
        regime="Bull",
        window="01",
        top_k=5,
    )
    assert len(matched) == 24
    assert len(top_sim) == 5
    # 排序应按相似度降序
    sims = [x["similarity"] for x in top_sim]
    assert sims == sorted(sims, reverse=True)

    impact = evaluate_market_impact(
        matched,
        all_historical_events=events,
        analysis_date="2026-06-01",
        symbol="TSLA",
        event_type="safety_critical_ai_failure",
        event_status="incident",
        severity="high",
        primary_window="01",
    )
    assert impact["sufficient_sample"] is True
    assert impact["sample_count"] == 24
    assert impact["expected_car"] is not None
    assert 0.0 <= impact["downside_probability"] <= 1.0
    assert impact["volatility_change"] is not None
    assert impact["max_drawdown"] is not None and impact["max_drawdown"] <= 0.0

    # 验证三个窗口均已输出
    wm = impact["window_metrics"]
    for key in ("window_01", "window_05", "window_020"):
        assert key in wm
        assert wm[key]["sufficient_sample"] is True
        assert wm[key]["metric_nature"] == "historical_empirical_statistics"

    # 验证探索性逻辑回归基线已标注 exploratory_only=True
    exp_pred = impact["exploratory_prediction"]
    assert exp_pred is not None
    assert exp_pred["exploratory_only"] is True
    assert exp_pred["available"] is True
    assert 0.0 <= exp_pred["predicted_downside_probability"] <= 1.0


def test_immature_5d_and_20d_windows_masked_in_similar_events() -> None:
    """回归测试 P0-1：验证 2023-05-26/30 TSLA 与 2025-07-16 META 回放中未成熟 5日/20日指标一律置 None。"""
    events = load_historical_events()

    # 1. 2023-05-26 和 2023-05-30 的 TSLA 回放不得提前返回 2023-06-13 才结束的 20日 CAR/波动/回撤
    for replay_date in ("2023-05-26", "2023-05-30"):
        top_sim, _, _ = retrieve_similar_events(
            events,
            symbol="TSLA",
            event_type="safety_critical_ai_failure",
            severity="medium",
            event_status="incident",
            analysis_date=replay_date,
            window="01",
            top_k=10,
        )
        assert len(top_sim) > 0
        for sim in top_sim:
            mp = sim["market_performance"]
            assert mp["event_end_01"] < replay_date
            if not mp["event_end_05"] or mp["event_end_05"] >= replay_date:
                assert mp["window_maturity"]["05"] is False
                assert mp["car_05"] is None
                assert mp["vol_change_05"] is None
                assert mp["vol_change_05_pp"] is None
                assert mp["mdd_05"] is None
            if not mp["event_end_020"] or mp["event_end_020"] >= replay_date:
                assert mp["window_maturity"]["020"] is False
                assert mp["car_020"] is None
                assert mp["vol_change_020"] is None
                assert mp["vol_change_020_pp"] is None
                assert mp["mdd_020"] is None
        # 确认其中确实存在 2023-06-13 结束的历史事件且其 20日指标已被掩码置 None
        jun13 = [s for s in top_sim if s["market_performance"]["event_end_020"] == "2023-06-13"]
        assert len(jun13) >= 1
        assert jun13[0]["market_performance"]["car_020"] is None
        assert jun13[0]["market_performance"]["mdd_020"] is None

    # 2. 2025-07-16 的 META 回放不得提前返回 MCD 事件（2025-07-17 / 2025-08-07 结束）的 5日及 20日指标
    meta_sim, _, _ = retrieve_similar_events(
        events,
        symbol="META",
        event_type="privacy_data_leakage",
        severity="medium",
        event_status="hazard",
        analysis_date="2025-07-16",
        window="01",
        top_k=10,
    )
    mcd_hits = [s for s in meta_sim if s["symbol"] == "MCD"]
    assert len(mcd_hits) == 1
    mcd_mp = mcd_hits[0]["market_performance"]
    assert mcd_mp["event_end_01"] < "2025-07-16"
    assert mcd_mp["car_01"] is not None
    assert mcd_mp["window_maturity"]["01"] is True
    assert mcd_mp["window_maturity"]["05"] is False
    assert mcd_mp["window_maturity"]["020"] is False
    for k in ("car_05", "vol_change_05", "vol_change_05_pp", "mdd_05", "car_020", "vol_change_020", "vol_change_020_pp", "mdd_020"):
        assert mcd_mp[k] is None
