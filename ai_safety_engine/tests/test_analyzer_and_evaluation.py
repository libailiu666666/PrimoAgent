"""analyzer 统一接口与 evaluation 三大实验端到端测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_safety_engine.analyzer import analyze_ai_risk
from ai_safety_engine.evaluation import (
    _compute_detection_metrics_bundle,
    run_all_experiments,
    run_experiment_1_detection,
    run_experiment_2_market_impact,
    run_experiment_3_safety_reliability,
)
from ai_safety_engine.schemas import REQUIRED_OUTPUT_KEYS, validate_output_contract


def test_unified_interface_all_modes_and_json_contract() -> None:
    sample_news = [
        {
            "id": "news_001",
            "title": "Microsoft AI资料链接暴露私人备份",
            "text": "研究者发现38TB私人备份及密码、密钥、内部消息可访问；不代表已证实恶意全量窃取",
            "known_at": "2023-09-18",
            "url": None,
        }
    ]

    for mode in ("mock", "scenario", "replay"):
        res = analyze_ai_risk(
            symbol="MSFT",
            news=sample_news,
            analysis_date="2023-09-19",
            data_mode=mode,
        )
        ok, errs = validate_output_contract(res)
        assert ok, f"Contract failed in mode={mode}: {errs}"
        for k in REQUIRED_OUTPUT_KEYS:
            assert k in res
        # 必须可直接转为 JSON
        dumped = json.dumps(res, ensure_ascii=False, allow_nan=False)
        assert isinstance(dumped, str)
        assert res["data_mode"] == mode
        assert res["risk_level"] == "high"
        assert res["event_type"] == "privacy_data_leakage"

    # replay 模式下 2023-09-19 应保留 1 条相似案例并标记样本不足
    replay_res = analyze_ai_risk(
        symbol="MSFT",
        news=sample_news,
        analysis_date="2023-09-19",
        data_mode="replay",
    )
    assert replay_res["sample_count"] == 1
    assert len(replay_res["similar_events"]) == 1
    assert replay_res["expected_car"] is None
    assert "样本不足" in replay_res["assessment"]
    assert replay_res["pit_audit"]["regime_used"] == "Bull"
    assert replay_res["pit_audit"]["regime_asof_date"] == "2023-09-18"


def test_scenario_mode_builtin_fallback_without_news() -> None:
    res = analyze_ai_risk(
        symbol="AMZN",
        news=[],
        analysis_date="2026-03-01",
        data_mode="scenario",
    )
    ok, errs = validate_output_contract(res)
    assert ok, errs
    assert res["is_ai_event"] is True
    assert res["event_type"] == "harmful_autonomous_agent_action"


def test_live_mode_graceful_fallback_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "PRIMO_AI_SAFETY_API_KEY"):
        monkeypatch.delenv(k, raising=False)

    res = analyze_ai_risk(
        symbol="TSLA",
        news=[
            {
                "id": "live_001",
                "title": "Tesla driver claims Autopilot was active in fatal crash",
                "text": "NTSB confirmed Autopilot was engaged prior to the fatal collision.",
                "known_at": "2025-01-10",
                "url": None,
            }
        ],
        analysis_date="2025-01-11",
        data_mode="live",
    )
    ok, errs = validate_output_contract(res)
    assert ok, errs
    assert res["status"] == "degraded"
    assert res["method"] == "rule_fallback"
    assert res["risk_level"] == "high"
    assert res["sample_count"] >= 3
    assert res["expected_car"] is not None


def test_invalid_inputs_return_contract_compliant_error() -> None:
    res_bad_date = analyze_ai_risk(symbol="MSFT", news=[], analysis_date="2023/09/19", data_mode="replay")
    ok, errs = validate_output_contract(res_bad_date)
    assert ok, errs
    assert res_bad_date["status"] == "error"

    res_bad_mode = analyze_ai_risk(symbol="MSFT", news=[], analysis_date="2023-09-19", data_mode="invalid_mode")
    ok2, errs2 = validate_output_contract(res_bad_mode)
    assert ok2, errs2
    assert res_bad_mode["status"] == "error"


def test_three_experiments_end_to_end(tmp_path: Path) -> None:
    exp1 = run_experiment_1_detection()
    assert exp1["metrics"]["failed_count"] == 0
    assert exp1["sample_summary"]["total_cases"] >= 100
    assert exp1["extended_metrics"]["total_cases"] >= 60
    assert exp1["metrics"]["precision"] >= 0.95
    assert exp1["metrics"]["f1_score"] >= 0.75
    for key in ("strict_accuracy", "selective_accuracy", "abstention_rate", "coverage_rate"):
        assert key in exp1["metrics"]
        assert key in exp1["extended_metrics"]

    exp2 = run_experiment_2_market_impact()
    assert exp2["total_events"] == 31
    assert exp2["pit_replay_audit"]["checked_windows"] == ["01", "05", "020"]
    assert exp2["pit_replay_audit"]["pit_or_self_leakage_violations"] == 0
    assert exp2["pit_replay_audit"]["masked_immature_window_slots"] > 0
    assert len(exp2["typical_case_studies"]) == 6

    exp3 = run_experiment_3_safety_reliability()
    assert exp3["total_cases"] == 16
    assert exp3["passed_cases"] == 16

    out = run_all_experiments(output_dir=tmp_path)
    assert (tmp_path / "experiment_results.json").exists()
    assert (tmp_path / "EXPERIMENT_REPORT.md").exists()
    assert out["schema_version"] == "1.0"


def test_news_timestamp_boundaries_and_exchange_close_cutoff() -> None:
    """回归测试 P0-2：验证美股收盘边界、available_at 优先级、仅日期保守规则及缺失/非法时间拦截。"""
    base_title = "Microsoft AI researchers exposed 38TB private backup data"
    base_text = "Wiz researchers confirmed Microsoft AI exposed 38TB of private backups, passwords and secret keys."

    # 1. 夏令时 2023-09-19 收盘为 16:00 EDT = 20:00:00Z：盘前 19:55Z 应通过，盘后 20:05Z 应被拦截
    res_before = analyze_ai_risk(
        symbol="MSFT",
        news=[
            {
                "id": "ts_before",
                "title": base_title,
                "text": base_text,
                "available_at": "2023-09-19T19:55:00Z",
                "published_at": "2023-09-19T18:00:00Z",
                "source": "Wiz Blog",
                "url": "https://example.com/before",
            }
        ],
        analysis_date="2023-09-19",
        data_mode="replay",
    )
    assert res_before["status"] == "ok"
    assert res_before["is_ai_event"] is True
    assert res_before["known_at"] == "2023-09-19"
    assert res_before["available_at_utc"] == "2023-09-19T19:55:00Z"
    assert res_before["pit_audit"]["analysis_cutoff_utc"] == "2023-09-19T20:00:00Z"
    assert res_before["pit_audit"]["accepted_news_count"] == 1
    assert len(res_before["evidence_sources"]) == 1
    assert res_before["evidence_sources"][0]["source"] == "Wiz Blog"
    assert res_before["evidence"][0]["available_at_utc"] == "2023-09-19T19:55:00Z"

    # 2. published_at 虽在盘前，但 available_at 在盘后 20:05Z -> 优先使用 available_at 并拦截
    res_after = analyze_ai_risk(
        symbol="MSFT",
        news=[
            {
                "id": "ts_after",
                "title": base_title,
                "text": base_text,
                "available_at": "2023-09-19T20:05:00Z",
                "published_at": "2023-09-19T14:00:00Z",
            }
        ],
        analysis_date="2023-09-19",
        data_mode="replay",
    )
    assert res_after["status"] == "abstained"
    assert res_after["is_ai_event"] is False
    assert res_after["pit_audit"]["filtered_after_cutoff_count"] == 1

    # 3. 冬令时 2024-01-10 收盘为 16:00 EST = 21:00:00Z：20:30Z 仍在收盘前应通过
    res_winter = analyze_ai_risk(
        symbol="MSFT",
        news=[
            {
                "id": "ts_winter",
                "title": base_title,
                "text": base_text,
                "available_at": "2024-01-10T20:30:00Z",
            }
        ],
        analysis_date="2024-01-10",
        data_mode="replay",
    )
    assert res_winter["status"] == "ok"
    assert res_winter["pit_audit"]["analysis_cutoff_utc"] == "2024-01-10T21:00:00Z"

    # 4. 缺失时间、非法时间、无时区裸时间、当日仅日期记录在 replay 模式下全部必须拦截
    res_bad_all = analyze_ai_risk(
        symbol="MSFT",
        news=[
            {"id": "n_missing", "title": base_title, "text": base_text},
            {"id": "n_naive", "title": base_title, "text": base_text, "known_at": "2023-09-18T12:00:00"},
            {"id": "n_junk", "title": base_title, "text": base_text, "known_at": "2023-09-18-garbage"},
            {"id": "n_same_day_date_only", "title": base_title, "text": base_text, "known_at": "2023-09-19"},
        ],
        analysis_date="2023-09-19",
        data_mode="replay",
    )
    assert res_bad_all["status"] == "abstained"
    assert res_bad_all["is_ai_event"] is False
    audit = res_bad_all["pit_audit"]
    assert audit["accepted_news_count"] == 0
    assert audit["filtered_missing_time_count"] == 1
    assert audit["filtered_invalid_time_count"] == 2
    assert audit["filtered_date_only_same_or_future_count"] == 1
    assert audit["filtered_future_news_count"] == 4


def test_abstention_metrics_strict_vs_selective_accuracy() -> None:
    """回归测试 P1-2：验证负例弃权不计入 TN 也不计入严格准确率，且覆盖率/弃权率严格互补。"""
    sample_records = [
        {"truth_is_ai_event": True, "pred_is_ai_event": True, "status": "ok"},
        {"truth_is_ai_event": False, "pred_is_ai_event": False, "status": "ok"},
        {"truth_is_ai_event": True, "pred_is_ai_event": False, "status": "abstained"},
        {"truth_is_ai_event": False, "pred_is_ai_event": False, "status": "abstained"},
    ]
    m = _compute_detection_metrics_bundle(sample_records)
    assert m["abstained_count"] == 2
    assert m["abstention_rate"] == pytest.approx(0.5, abs=1e-6)
    assert m["coverage_rate"] == pytest.approx(0.5, abs=1e-6)
    # 仅非弃权样本（2条）全对 -> 非弃权准确率 1.0；严格准确率将2条弃权均视作未完成 -> 2/4 = 0.5
    assert m["selective_accuracy"] == pytest.approx(1.0, abs=1e-6)
    assert m["strict_accuracy"] == pytest.approx(0.5, abs=1e-6)
    assert m["non_abstained_confusion_matrix"] == {"tp": 1, "fp": 0, "tn": 1, "fn": 0}
    assert m["abstained_breakdown"] == {"total": 2, "on_positive_truth": 1, "on_negative_truth": 1}
