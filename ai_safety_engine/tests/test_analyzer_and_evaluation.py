"""analyzer 统一接口与 evaluation 三大实验端到端测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_safety_engine.analyzer import analyze_ai_risk
from ai_safety_engine.evaluation import (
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
    assert exp1["heldout_metrics"]["total_cases"] >= 60
    assert exp1["metrics"]["precision"] >= 0.95
    assert exp1["metrics"]["f1_score"] >= 0.75

    exp2 = run_experiment_2_market_impact()
    assert exp2["total_events"] == 31
    assert exp2["pit_replay_audit"]["pit_or_self_leakage_violations"] == 0
    assert len(exp2["typical_case_studies"]) == 6

    exp3 = run_experiment_3_safety_reliability()
    assert exp3["total_cases"] == 12
    assert exp3["passed_cases"] == 12

    out = run_all_experiments(output_dir=tmp_path)
    assert (tmp_path / "experiment_results.json").exists()
    assert (tmp_path / "EXPERIMENT_REPORT.md").exists()
    assert out["schema_version"] == "1.0"
