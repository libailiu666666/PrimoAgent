"""T6.4 专项回归测试：成员 A 精确 UTC 时间兼容、多时间字段冲突拦截与三方联合验收。

覆盖全部核心验收项：
  1. MSFT 2023-09-19 15:00 UTC 合法高风险新闻正常采用（且保留 available_at_utc 与 evidence_sources）；
  2. 当日 20:00 UTC 收盘边界合法通过，20:00:01 UTC 与 23:30 UTC 严格拒绝；
  3. 必拦冲突案例：analysis_date=2023-09-19, known_at=2023-09-18T15:00:00Z,
     available_at=2023-09-18T15:00:00Z, available_at_utc=2023-09-19T23:30:00Z；
  4. 同日纯日期、缺失、非法、无时区精确时间、跨字段矛盾证明全部拒绝；
  5. 顶层、evidence 与 evidence_sources 时间均独立验证；
  6. 外部注入即便时间全部合法仍无法获得正式科研资格；
  7. 真实成员 A 联合回测（MSFT 2023-08-01..2023-10-31）：65 交易日、time_violation_count=0、
     16 有效评估日、49 弃权日、0 实际交易影响，且零干预不得宣称有效。
"""
from __future__ import annotations

import json

import pytest

from integration import adapters
from integration.service import get_backtest, get_risk_analysis, get_trading_decision
from trading_engine.data_provider import HistoricalDataProvider
from trading_engine.replay import replay_historical_decision
from trading_engine.risk_validation import (
    audit_input_news_timing,
    parse_and_validate_timestamp,
    validate_risk_record,
)


def _member_a_installed() -> bool:
    return adapters._resolve_member_a_callable() is not None


def _msft_exact_utc_high_risk_payload(
    *,
    utc_str: str = "2023-09-19T15:00:00Z",
    known_at: str = "2023-09-19",
    time_precision: str = "exact_utc",
    ev_known_at: str = "2023-09-19",
    ev_utc_str: str = "2023-09-19T15:00:00Z",
    ev_time_precision: str = "exact_utc",
    include_evidence_sources: bool = True,
) -> dict:
    payload = {
        "schema_version": "1.0",
        "status": "ok",
        "data_mode": "replay",
        "symbol": "MSFT",
        "analysis_date": "2023-09-19",
        "is_ai_event": True,
        "event_type": "privacy_data_leakage",
        "event_status": "incident",
        "relation": "direct",
        "severity": "high",
        "risk_level": "high",
        "known_at": known_at,
        "available_at_utc": utc_str,
        "time_precision": time_precision,
        "evidence": [
            {
                "news_id": "msft_20230919_001",
                "field": "title",
                "quote": "Microsoft AI researchers accidentally exposed 38TB of private backup data",
                "url": "https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers",
                "source": "Wiz Research",
                "known_at": ev_known_at,
                "available_at_utc": ev_utc_str,
                "time_precision": ev_time_precision,
            }
        ],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "assessment": "高风险 AI 数据泄露事件",
        "method": "rule_offline",
        "message": "",
        "credibility": {"evidence_verified": True, "abstained": False},
        "pit_audit": {
            "analysis_date": "2023-09-19",
            "historical_cutoff_rule": "known_at < analysis_date",
            "filtered_future_news_count": 0,
            "excluded_self_event_ids": [],
        },
    }
    if include_evidence_sources:
        payload["evidence_sources"] = [
            {
                "news_id": "msft_20230919_001",
                "source": "Wiz Research",
                "url": "https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers",
                "known_at": ev_known_at,
                "available_at_utc": ev_utc_str,
                "time_precision": ev_time_precision,
                "time_source_field": "available_at",
            }
        ]
    return payload


# 1. MSFT 2023-09-19 15:00 UTC 合法高风险新闻正常采用，且适配器完整保留原始时间与来源字段
def test_01_msft_same_day_1500_utc_high_risk_accepted_and_fields_preserved():
    raw_payload = _msft_exact_utc_high_risk_payload(utc_str="2023-09-19T15:00:00Z")

    # 适配器归一化必须完整保留 available_at_utc / evidence_sources / known_at / time_precision
    norm = get_risk_analysis(
        "MSFT", [], "2023-09-19", data_mode="replay", ai_risk_override=raw_payload
    )
    assert norm["known_at"] == "2023-09-19"
    assert norm["available_at_utc"] == "2023-09-19T15:00:00Z"
    assert norm["time_precision"] == "exact_utc"
    assert isinstance(norm["evidence_sources"], list) and len(norm["evidence_sources"]) == 1
    assert norm["evidence_sources"][0]["available_at_utc"] == "2023-09-19T15:00:00Z"

    # 单日历史回放：合法 15:00 UTC 高风险应通过统一验证并正常采用
    dp = HistoricalDataProvider()
    val = validate_risk_record(
        norm,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=dp.get_feature_as_of("2023-09-19"),
        expected_data_mode="replay",
    )
    assert val["category"] == "valid_actionable"
    assert val["effective_risk_level"] == "high"
    assert val["pit_passed"] is True
    assert val["time_violation"] is False
    assert val["effective_available_at"] == "2023-09-19T15:00:00+00:00"
    # 外部注入仍不可获得正式来源核验
    assert val["formal_source_verified"] is False

    dec = get_trading_decision(
        "MSFT",
        "2023-09-19",
        enable_ai_safety=True,
        data_mode="replay",
        ai_risk_override=raw_payload,
    )
    assert dec["status"] == "ok"
    assert dec["risk_level"] == "high"
    assert dec["pit_check"]["passed"] is True
    assert dec["risk"]["ai_safety"]["available_at_utc"] == "2023-09-19T15:00:00Z"
    assert len(dec["risk"]["ai_safety"]["evidence_sources"]) == 1
    json.dumps(dec, allow_nan=False)


# 2 & 3. 20:00 UTC 收盘边界合法处理；20:00:01 UTC 与 23:30 UTC 必须拒绝
def test_02_and_03_close_boundary_2000_utc_accepted_and_after_close_rejected():
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")
    assert close_ts.isoformat() == "2023-09-19T20:00:00+00:00"

    # 20:00:00Z 收盘精确边界 -> 合法采用
    at_close = _msft_exact_utc_high_risk_payload(
        utc_str="2023-09-19T20:00:00Z",
        ev_utc_str="2023-09-19T20:00:00Z",
    )
    val_ok = validate_risk_record(
        at_close,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_ok["category"] == "valid_actionable"
    assert val_ok["effective_risk_level"] == "high"
    assert val_ok["pit_passed"] is True

    # 20:00:01Z 与 23:30:00Z 盘后时间 -> 必须拒绝
    for after_close in ("2023-09-19T20:00:01Z", "2023-09-19T23:30:00Z"):
        bad = _msft_exact_utc_high_risk_payload(
            utc_str=after_close,
            ev_utc_str=after_close,
        )
        val_bad = validate_risk_record(
            bad,
            expected_symbol="MSFT",
            signal_date="2023-09-19",
            feature_as_of=close_ts,
            expected_data_mode="replay",
        )
        assert val_bad["category"] == "validation_rejected"
        assert val_bad["effective_risk_level"] == "unknown"
        assert val_bad["pit_passed"] is False
        assert val_bad["time_violation"] is True

        # 输入新闻审计同样必须拒绝 23:30 UTC
        news_audit = audit_input_news_timing(
            [{"id": "n_late", "title": "After close leak", "available_at_utc": after_close}],
            signal_date="2023-09-19",
            feature_as_of=close_ts,
        )
        assert news_audit["all_verified"] is False
        assert news_audit["verified_news_count"] == 0


# 4. 必拦多字段冲突案例 + 跨字段矛盾证明
def test_04_multi_field_time_conflict_mandatory_case_blocked():
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")

    # GPT 明确指定的必拦案例：
    # analysis_date=2023-09-19, known_at=2023-09-18T15:00:00Z,
    # available_at=2023-09-18T15:00:00Z, available_at_utc=2023-09-19T23:30:00Z
    conflict_news = [
        {
            "id": "n_conflict_01",
            "title": "Microsoft AI exposed 38TB private backup data",
            "source": "Wiz Research",
            "known_at": "2023-09-18T15:00:00Z",
            "available_at": "2023-09-18T15:00:00Z",
            "available_at_utc": "2023-09-19T23:30:00Z",
        }
    ]
    news_audit = audit_input_news_timing(
        conflict_news,
        signal_date="2023-09-19",
        feature_as_of=close_ts,
    )
    assert news_audit["all_verified"] is False
    assert news_audit["verified_news_count"] == 0
    assert any("available_at_utc" in r for r in news_audit["reasons"])

    conflict_risk = _msft_exact_utc_high_risk_payload(
        utc_str="2023-09-19T23:30:00Z",
        known_at="2023-09-18T15:00:00Z",
        ev_known_at="2023-09-18T15:00:00Z",
        ev_utc_str="2023-09-18T15:00:00Z",
    )
    conflict_risk["available_at"] = "2023-09-18T15:00:00Z"

    val = validate_risk_record(
        conflict_risk,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val["category"] == "validation_rejected"
    assert val["effective_risk_level"] == "unknown"
    assert val["pit_passed"] is False
    assert val["time_violation"] is True

    # 即使在收盘前，available_at 与 available_at_utc 指向不同时刻也必须判为时间证明冲突
    contradictory = _msft_exact_utc_high_risk_payload(
        utc_str="2023-09-19T15:00:00Z",
        known_at="2023-09-19",
    )
    contradictory["available_at"] = "2023-09-18T15:00:00Z"
    val_c = validate_risk_record(
        contradictory,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_c["category"] == "validation_rejected"
    assert val_c["effective_risk_level"] == "unknown"
    assert val_c["time_violation"] is True

    # known_at 日期与 available_at_utc 日期不对应（known_at="2023-09-19" vs utc="2023-09-18T15:00:00Z"）-> 拒绝
    date_mismatch = _msft_exact_utc_high_risk_payload(
        utc_str="2023-09-18T15:00:00Z",
        known_at="2023-09-19",
        ev_known_at="2023-09-18",
        ev_utc_str="2023-09-18T15:00:00Z",
    )
    val_m = validate_risk_record(
        date_mismatch,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_m["category"] == "validation_rejected"
    assert val_m["effective_risk_level"] == "unknown"
    assert val_m["time_violation"] is True


# 5. 同日纯日期、缺失、非法、无时区精确时间、无来源同日精确时间、date_only 标称 -> 全部拒绝
@pytest.mark.parametrize(
    "bad_ts",
    [
        "2023-09-19",              # 同日纯日期
        "2023-09-19T15:00:00",     # 无时区裸精确时间
        "2023-09-19 15:00:00",     # 无时区裸精确时间（空格分隔）
        "2023/09/19",              # 非标准日期格式
        "invalid",                 # 非法字符串
        "",                        # 空字符串
    ],
)
def test_05a_naive_same_day_invalid_timestamps_rejected(bad_ts):
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")
    ok, _, code, _ = parse_and_validate_timestamp(
        bad_ts,
        field_name="available_at_utc",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
    )
    assert ok is False and code is not None

    audit = audit_input_news_timing(
        [{"id": "n_bad", "title": "Test", "available_at": bad_ts}],
        signal_date="2023-09-19",
        feature_as_of=close_ts,
    )
    assert audit["all_verified"] is False
    assert audit["verified_news_count"] == 0


def test_05b_same_day_known_at_without_verified_source_or_marked_date_only_rejected():
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")

    # Case A: time_precision="date_only" 即使附带盘中 available_at_utc 也不允许同日放行
    p_date_only = _msft_exact_utc_high_risk_payload(
        utc_str="2023-09-19T15:00:00Z",
        known_at="2023-09-19",
        time_precision="date_only",
        ev_time_precision="date_only",
    )
    val_do = validate_risk_record(
        p_date_only,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_do["category"] == "validation_rejected"
    assert val_do["effective_risk_level"] == "unknown"
    assert val_do["time_violation"] is True

    # Case B: 无任何已验证 evidence / evidence_sources 支撑的顶层同日 known_at + available_at_utc -> 拒绝
    # （即便适配层自动填充了顶层 source="injected_override"，也不得视为已验证证据来源）
    no_src = {
        "status": "ok",
        "symbol": "MSFT",
        "analysis_date": "2023-09-19",
        "data_mode": "replay",
        "risk_level": "none",
        "known_at": "2023-09-19",
        "available_at_utc": "2023-09-19T15:00:00Z",
        "source": "injected_override",
        "evidence": [],
        "evidence_sources": [],
    }
    val_ns = validate_risk_record(
        no_src,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_ns["category"] == "validation_rejected"
    assert val_ns["effective_risk_level"] == "unknown"
    assert val_ns["time_violation"] is True


# 6. 顶层与证据时间独立验证：顶层合法但 evidence 或 evidence_sources 违规 -> 必须拒绝
def test_06_top_level_and_evidence_times_independently_validated():
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")

    # 6a. 顶层 15:00 UTC 合法，但 evidence[0] 仅含同日纯日期 known_at（无 exact UTC）-> 拒绝
    bad_ev_date_only = _msft_exact_utc_high_risk_payload(utc_str="2023-09-19T15:00:00Z")
    bad_ev_date_only["evidence"][0].pop("available_at_utc")
    bad_ev_date_only["evidence"][0].pop("time_precision")
    val_a = validate_risk_record(
        bad_ev_date_only,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_a["category"] == "validation_rejected"
    assert val_a["effective_risk_level"] == "unknown"
    assert val_a["time_violation"] is True

    # 6b. 顶层 15:00 UTC 合法，但 evidence[0] 含盘后 23:30 UTC -> 拒绝
    bad_ev_future = _msft_exact_utc_high_risk_payload(
        utc_str="2023-09-19T15:00:00Z",
        ev_utc_str="2023-09-19T23:30:00Z",
    )
    val_b = validate_risk_record(
        bad_ev_future,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_b["category"] == "validation_rejected"
    assert val_b["effective_risk_level"] == "unknown"
    assert val_b["time_violation"] is True

    # 6c. 顶层与 evidence 合法，但 evidence_sources[0] 含无时区裸时间 -> 拒绝
    bad_src_naive = _msft_exact_utc_high_risk_payload(utc_str="2023-09-19T15:00:00Z")
    bad_src_naive["evidence_sources"][0]["available_at_utc"] = "2023-09-19T15:00:00"
    val_c = validate_risk_record(
        bad_src_naive,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
    )
    assert val_c["category"] == "validation_rejected"
    assert val_c["effective_risk_level"] == "unknown"
    assert val_c["time_violation"] is True


# 7. 真实成员 A 联合验收（挂载最新成员 A 93e6e4f 时自动运行）
@pytest.mark.skipif(not _member_a_installed(), reason="未挂载成员 A 的 ai_safety_engine（通过 PYTHONPATH 接入后运行）")
def test_07_real_member_a_exact_utc_and_msft_replay_backtest():
    # 7a. MSFT 2023-09-19 15:00 UTC 合法高风险新闻经真实成员 A -> 正常采用
    news_1500 = [
        {
            "id": "msft_wiz_1500",
            "title": "Microsoft AI researchers accidentally exposed 38TB of private backup data",
            "text": (
                "Wiz researchers reported that Microsoft AI researchers accidentally exposed "
                "38TB of private backup data, including passwords, secret keys, and internal "
                "messages, via an overly permissive Azure SAS link."
            ),
            "available_at": "2023-09-19T15:00:00Z",
            "source": "Wiz Research",
            "url": "https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers",
        }
    ]
    risk_1500 = get_risk_analysis("MSFT", news_1500, "2023-09-19", data_mode="replay")
    assert risk_1500["status"] == "ok"
    assert risk_1500["risk_level"] == "high"
    assert risk_1500["known_at"] == "2023-09-19"
    assert risk_1500["available_at_utc"] == "2023-09-19T15:00:00Z"
    assert isinstance(risk_1500.get("evidence_sources"), list) and len(risk_1500["evidence_sources"]) == 1

    dec_1500 = replay_historical_decision(
        "MSFT",
        "2023-09-19",
        enable_ai_safety=True,
        ai_risk_result=risk_1500,
    )
    assert dec_1500["status"] == "ok"
    assert dec_1500["risk_level"] == "high"
    assert dec_1500["pit_check"]["passed"] is True
    assert dec_1500["pit_check"]["risk_time_violation"] is False

    # 7b. 当日 20:00 UTC 收盘边界 -> 正常采用；23:30 UTC -> 必须拒绝
    news_2000 = [{**news_1500[0], "id": "msft_wiz_2000", "available_at": "2023-09-19T20:00:00Z"}]
    risk_2000 = get_risk_analysis("MSFT", news_2000, "2023-09-19", data_mode="replay")
    assert risk_2000["risk_level"] == "high"
    dec_2000 = replay_historical_decision("MSFT", "2023-09-19", enable_ai_safety=True, ai_risk_result=risk_2000)
    assert dec_2000["risk_level"] == "high"
    assert dec_2000["pit_check"]["passed"] is True

    news_2330 = [{**news_1500[0], "id": "msft_wiz_2330", "available_at": "2023-09-19T23:30:00Z"}]
    risk_2330 = get_risk_analysis("MSFT", news_2330, "2023-09-19", data_mode="replay")
    assert risk_2330["risk_level"] == "unknown"
    assert risk_2330["input_news_timing_audit"]["all_verified"] is False

    # 7c. MSFT 2023-08-01..2023-10-31 真实联合回测：65 交易日、time_violation_count=0、
    #     16 有效评估日、49 弃权日、0 次实际交易影响，零干预标 inconclusive 且不得宣称有效
    bt = get_backtest("MSFT", "2023-08-01", "2023-10-31", data_mode="replay")
    assert bt["status"] == "ok"
    ra = bt["risk_audit"]
    assert bt["n_trading_days"] == 65
    assert ra["total_days"] == 65
    assert ra["time_violation_count"] == 0
    assert ra["validation_rejected_days"] == 0
    assert ra["valid_risk_days"] == 16
    assert ra["abstained_days"] == 49
    assert ra["actual_execution_impact_count"] == 0
    assert bt["protocol"]["pit_no_lookahead"] is True
    assert bt["protocol"]["risk_provenance"] == "internal_member_a_runtime"
    assert ra["formal_experiment_eligible"] is True
    assert ra["research_conclusion_status"] == "formal_zero_intervention_inconclusive"
    assert any("不得据此宣称" in c for c in bt["caveats"])
    json.dumps(bt, allow_nan=False)
