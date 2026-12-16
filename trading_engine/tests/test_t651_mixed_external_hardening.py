"""T6.5.1 专项回归测试：外部 mixed 风险输入证据来源、关联与顶层 published_at 定向加固。

在真实行情 META 2025-05-28..2025-06-03 上同时验证单日 ai_risk_override 与回测 ai_risk_schedule：
  - 合法对照 A：完整 mixed 风险正常采用（BUY 60% -> BUY 18%，actual_execution_impact_count=1，外部不获正式资格）
  - 合法对照 B：evidence[0] 通过唯一、一致的 news_id 关联已验证 evidence_sources -> 正常采用
  - 异常 1：evidence[0] 删除全部时间字段且 news_id 无法匹配 evidence_sources -> 拒绝
  - 异常 2：evidence_sources 追加空对象 {} -> 拒绝
  - 异常 3：evidence_sources 追加仅有 news_id 无时间证明记录 -> 拒绝
  - 异常 4：date_only 来源删除 news_id / source / url 等可追溯标识 -> 拒绝
  - 异常 5：mixed 顶层添加 published_at="2025-05-28T23:30:00Z"（及盘中因果冲突 16:00Z > 15:00Z）-> 拒绝
"""
from __future__ import annotations

import copy
import json

import pytest

from integration.service import get_backtest, get_risk_analysis, get_trading_decision
from trading_engine.replay import replay_historical_decision


def _meta_mixed_high_risk_payload() -> dict:
    """构造 META 2025-05-28 合法 mixed 高风险基准载荷（对照 T6.5 _mixed_high_risk_payload）。"""
    return {
        "schema_version": "1.0",
        "status": "ok",
        "data_mode": "replay",
        "symbol": "META",
        "analysis_date": "2025-05-28",
        "is_ai_event": True,
        "event_type": "privacy_data_leakage",
        "event_status": "incident",
        "relation": "direct",
        "severity": "high",
        "risk_level": "high",
        "known_at": "2025-05-28",
        "available_at_utc": "2025-05-28T15:00:00Z",
        "time_precision": "mixed",
        "evidence": [
            {
                "news_id": "meta_exact_001",
                "field": "title",
                "quote": "Meta AI assistant exposed private user logs via misconfigured endpoint",
                "url": "https://example.com/meta-ai-leak",
                "source": "Security Research",
                "known_at": "2025-05-28",
                "available_at_utc": "2025-05-28T15:00:00Z",
                "time_precision": "exact_utc",
            }
        ],
        "evidence_sources": [
            {
                "news_id": "meta_exact_001",
                "source": "Security Research",
                "url": "https://example.com/meta-ai-leak",
                "known_at": "2025-05-28",
                "available_at_utc": "2025-05-28T15:00:00Z",
                "time_precision": "exact_utc",
                "time_source_field": "known_at",
            },
            {
                "news_id": "meta_dateonly_002",
                "source": "Reuters",
                "url": "https://reuters.com/meta-update",
                "known_at": "2025-05-27",
                "available_at_utc": "2025-05-28T03:59:59Z",
                "time_precision": "date_only",
                "time_source_field": "known_at",
            },
        ],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "assessment": "META 混合精度高风险 AI 隐私泄露测试案例",
        "method": "rule_offline",
        "message": "",
        "credibility": {"abstained": False, "evidence_verified": True},
        "pit_audit": {
            "analysis_date": "2025-05-28",
            "input_news_total": 2,
            "accepted_news_count": 2,
            "filtered_future_news_count": 0,
            "filtered_after_cutoff_count": 0,
            "filtered_date_only_same_or_future_count": 0,
            "filtered_missing_time_count": 0,
            "filtered_invalid_time_count": 0,
            "filtered_news_audit": [],
            "excluded_self_event_ids": [],
            "historical_cutoff_rule": "known_at < analysis_date",
        },
    }


def _assert_meta_rejected_in_replay_and_backtest(bad_payload: dict) -> None:
    """统一断言异常载荷在单日 replay (ai_risk_override) 与回测 (ai_risk_schedule) 中均被严格拦截。"""
    base = replay_historical_decision("META", "2025-05-28", enable_ai_safety=False)
    assert base["status"] == "ok"
    assert base["base_signal"] == "BUY"
    assert base["base_position"] == pytest.approx(60.0)

    # 1. 单日 replay + ai_risk_override
    dec = get_trading_decision(
        "META",
        "2025-05-28",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override=copy.deepcopy(bad_payload),
    )
    assert dec["status"] == "ok"
    assert dec["risk_level"] == "unknown"
    assert dec["risk"]["validation"]["effective_risk_level"] == "unknown"
    assert dec["risk"]["validation"]["pit_passed"] is False
    assert dec["pit_check"]["passed"] is False
    assert dec["final_signal"] == base["base_signal"]
    assert dec["final_position"] == pytest.approx(base["base_position"])
    assert dec["risk"]["validation"]["formal_source_verified"] is False
    json.dumps(dec, allow_nan=False)

    # 2. 回测 META 2025-05-28..2025-06-03 + ai_risk_schedule
    bt = get_backtest(
        "META",
        "2025-05-28",
        "2025-06-03",
        data_mode="replay",
        ai_risk_schedule={"2025-05-28": copy.deepcopy(bad_payload)},
        is_formal_ai_safety_experiment=True,
    )
    assert bt["status"] == "ok"
    ra = bt["risk_audit"]
    assert ra["validation_rejected_days"] == 1
    assert ra["actual_execution_impact_count"] == 0
    assert ra["ai_decision_adjustments"] == 0
    assert ra["formal_experiment_eligible"] is False
    assert bt["protocol"]["pit_no_lookahead"] is False
    assert bt["protocol"]["is_formal_ai_safety_experiment"] is False
    assert bt["comparisons"]["c_vs_b"]["delta_cumulative_return"] == 0.0
    json.dumps(bt, allow_nan=False)


# 合法对照 A & B：完整 mixed 正常采用，且明确唯一关联 evidence_sources 亦正常采用（外部仍无正式资格）
def test_00_valid_mixed_control_cases_accepted_without_formal_eligibility():
    valid_full = _meta_mixed_high_risk_payload()

    # 对照 B：evidence[0] 省略冗余时间字段，但通过唯一 news_id 与一致 source 明确关联到已验证 evidence_sources[0]
    valid_linked = copy.deepcopy(valid_full)
    valid_linked["evidence"] = [
        {
            "news_id": "meta_exact_001",
            "source": "Security Research",
            "quote": "Meta AI assistant exposed private user logs via misconfigured endpoint",
        }
    ]

    for payload in (valid_full, valid_linked):
        dec = get_trading_decision(
            "META",
            "2025-05-28",
            enable_ai_safety=True,
            data_mode="replay",
            ai_risk_override=copy.deepcopy(payload),
        )
        assert dec["status"] == "ok"
        assert dec["risk_level"] == "high"
        assert dec["pit_check"]["passed"] is True
        assert dec["final_signal"] == "BUY"
        assert dec["final_position"] == pytest.approx(18.0)
        assert dec["risk"]["validation"]["formal_source_verified"] is False

        bt = get_backtest(
            "META",
            "2025-05-28",
            "2025-06-03",
            data_mode="replay",
            ai_risk_schedule={"2025-05-28": copy.deepcopy(payload)},
            is_formal_ai_safety_experiment=True,
        )
        assert bt["status"] == "ok"
        assert bt["risk_audit"]["actual_execution_impact_count"] == 1
        assert bt["risk_audit"]["formal_experiment_eligible"] is False
        assert bt["protocol"]["is_formal_ai_safety_experiment"] is False


# 异常 1：evidence[0] 仅保留 quote、news_id、source（删除全部时间字段），且 news_id 无法匹配 evidence_sources
def test_01_mixed_evidence_without_time_and_unmatched_news_id_rejected():
    bad = _meta_mixed_high_risk_payload()
    bad["evidence"] = [
        {
            "news_id": "unmatched_orphan_999",
            "source": "Security Research",
            "quote": "Meta AI assistant exposed private user logs via misconfigured endpoint",
        }
    ]
    _assert_meta_rejected_in_replay_and_backtest(bad)


# 异常 2：evidence_sources 额外追加空对象 {}
def test_02_mixed_evidence_sources_with_empty_dict_rejected():
    bad = _meta_mixed_high_risk_payload()
    bad["evidence_sources"].append({})
    _assert_meta_rejected_in_replay_and_backtest(bad)


# 异常 3：evidence_sources 额外追加仅有 news_id、无任何时间证明的记录
def test_03_mixed_evidence_sources_with_no_time_proof_entry_rejected():
    bad = _meta_mixed_high_risk_payload()
    bad["evidence_sources"].append({"news_id": "orphan_without_time"})
    _assert_meta_rejected_in_replay_and_backtest(bad)


# 异常 4：date_only 来源删除 news_id、source、url 等可追溯标识
def test_04_mixed_date_only_source_missing_traceable_identifiers_rejected():
    bad = _meta_mixed_high_risk_payload()
    bad["evidence_sources"][1].pop("news_id")
    bad["evidence_sources"][1].pop("source")
    bad["evidence_sources"][1].pop("url")
    _assert_meta_rejected_in_replay_and_backtest(bad)


# 异常 5：mixed 顶层添加 published_at="2025-05-28T23:30:00Z"（及盘中因果冲突 16:00Z > 15:00Z）
@pytest.mark.parametrize(
    "bad_published_at",
    [
        "2025-05-28T23:30:00Z",  # 晚于收盘截断时刻且晚于可用时间
        "2025-05-28T16:00:00Z",  # 虽早于收盘但晚于可用时间 15:00Z（因果冲突）
        "2025-05-28T14:00:00",   # 无时区精确时间
    ],
)
def test_05_mixed_top_level_bad_published_at_preserved_and_rejected(bad_published_at):
    bad = _meta_mixed_high_risk_payload()
    bad["published_at"] = bad_published_at

    # 确认适配器不会悄悄丢弃顶层 published_at
    norm = get_risk_analysis(
        "META", [], "2025-05-28", data_mode="replay", ai_risk_override=copy.deepcopy(bad)
    )
    assert norm["published_at"] == bad_published_at

    _assert_meta_rejected_in_replay_and_backtest(bad)
