"""T6.5 专项回归测试：零新闻 missing 弃权、mixed 多精度新闻、输入因果审计一致与三区间联合验收。

完整覆盖要求的全部 10 类回归测试及三个真实联合回测区间：
  1. 真实零新闻正常弃权（12 项条件同时满足 -> abstained, pit_passed=True, formal_source_verified=True）；
  2. missing 搭配 high / critical 严格拒绝；
  3. 全部输入新闻因时间违规被拒，绝不可伪装为正常零新闻弃权；
  4. 合法 mixed 新闻（MSFT 2023-09-19: 15:00Z + 2023-09-18）正常采用为 high；
  5. mixed 包含盘后新闻（23:30Z）必须拦截；
  6. mixed 包含同日纯日期（2023-09-19 date_only）必须拦截；
  7. mixed 包含缺失/非法/无时区时间或非混合伪造必须拦截；
  8. 单篇新闻多时间字段精确冲突及 published_at > available_at 因果冲突必须拦截；
  9. 合法新闻与违规新闻同时输入时，交易层与成员 A 审计计数、all_verified、pit_passed 严格一致；
 10. 外部伪造 missing / mixed 绝不得获得正式科研资格；
 11. 真实成员 A ec3f017 三区间联合回测验收（MSFT / NVDA / META）。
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
    validate_risk_record,
)


def _member_a_installed() -> bool:
    return adapters._resolve_member_a_callable() is not None


def _valid_zero_news_missing_payload(symbol: str = "MSFT", dt: str = "2023-08-01") -> dict:
    return {
        "schema_version": "1.0",
        "status": "abstained",
        "data_mode": "replay",
        "symbol": symbol,
        "analysis_date": dt,
        "is_ai_event": False,
        "event_type": None,
        "event_status": None,
        "relation": "unrelated",
        "severity": "unknown",
        "risk_level": "unknown",
        "known_at": None,
        "available_at_utc": None,
        "time_precision": "missing",
        "evidence": [],
        "evidence_sources": [],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "assessment": "无输入新闻，系统主动弃权。",
        "method": "rule_offline",
        "message": "",
        "credibility": {"abstained": True, "evidence_verified": False},
        "pit_audit": {
            "analysis_date": dt,
            "input_news_total": 0,
            "accepted_news_count": 0,
            "filtered_future_news_count": 0,
            "filtered_after_cutoff_count": 0,
            "filtered_date_only_same_or_future_count": 0,
            "filtered_missing_time_count": 0,
            "filtered_invalid_time_count": 0,
            "filtered_news_audit": [],
            "accepted_news_audit": [],
            "excluded_self_event_ids": [],
            "historical_cutoff_rule": "known_at < analysis_date",
        },
        "input_news_timing_audit": {
            "total_input_news": 0,
            "verified_news_count": 0,
            "rejected_news_count": 0,
            "all_verified": True,
            "reasons": [],
        },
    }


def _mixed_high_risk_payload(
    *,
    src0_override: dict | None = None,
    src1_override: dict | None = None,
    ev0_override: dict | None = None,
    top_override: dict | None = None,
) -> dict:
    src0 = {
        "news_id": "msft_exact_001",
        "source": "Wiz Research",
        "url": "https://www.wiz.io/blog/38-terabytes",
        "known_at": "2023-09-19",
        "available_at_utc": "2023-09-19T15:00:00Z",
        "time_precision": "exact_utc",
        "time_source_field": "known_at",
    }
    if src0_override:
        src0.update(src0_override)

    src1 = {
        "news_id": "msft_dateonly_002",
        "source": "Reuters",
        "url": "https://reuters.com/msft-update",
        "known_at": "2023-09-18",
        "available_at_utc": "2023-09-19T03:59:59Z",
        "time_precision": "date_only",
        "time_source_field": "known_at",
    }
    if src1_override:
        src1.update(src1_override)

    ev0 = {
        "news_id": "msft_exact_001",
        "field": "title",
        "quote": "Microsoft AI researchers accidentally exposed 38TB of private backup data",
        "url": "https://www.wiz.io/blog/38-terabytes",
        "source": "Wiz Research",
        "known_at": "2023-09-19",
        "available_at_utc": "2023-09-19T15:00:00Z",
        "time_precision": "exact_utc",
    }
    if ev0_override:
        ev0.update(ev0_override)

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
        "known_at": "2023-09-19",
        "available_at_utc": "2023-09-19T15:00:00Z",
        "time_precision": "mixed",
        "evidence": [ev0],
        "evidence_sources": [src0, src1],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "assessment": "混合精度新闻检出高风险 AI 数据泄露事件",
        "method": "rule_offline",
        "message": "",
        "credibility": {"abstained": False, "evidence_verified": True},
        "pit_audit": {
            "analysis_date": "2023-09-19",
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
    if top_override:
        payload.update(top_override)
    return payload


# 1. 真实零新闻正常弃权（全部 12 项条件满足）
def test_01_real_zero_news_missing_abstention_accepted():
    dp = HistoricalDataProvider()
    payload = _valid_zero_news_missing_payload("MSFT", "2023-08-01")
    val = validate_risk_record(
        payload,
        expected_symbol="MSFT",
        signal_date="2023-08-01",
        feature_as_of=dp.get_feature_as_of("2023-08-01"),
        expected_data_mode="replay",
        trusted_member_a_runtime=True,
        trusted_input_news_pit_ok=True,
    )
    assert val["category"] == "abstained"
    assert val["effective_status"] == "abstained"
    assert val["effective_risk_level"] == "unknown"
    assert val["pit_passed"] is True
    assert val["time_violation"] is False
    assert val["formal_source_verified"] is True
    # 保留原始 missing 字段，绝不把弃权算作 valid_none
    assert val["adopted_risk_item"]["time_precision"] == "missing"
    assert val["category"] != "valid_none"


# 2. missing 搭配 high / critical 严格拒绝
@pytest.mark.parametrize("bad_level", ["high", "critical"])
def test_02_missing_precision_with_high_or_critical_rejected(bad_level):
    dp = HistoricalDataProvider()
    payload = _valid_zero_news_missing_payload("MSFT", "2023-09-19")
    payload.update(
        {
            "status": "ok",
            "is_ai_event": True,
            "risk_level": bad_level,
            "credibility": {"abstained": False, "evidence_verified": True},
        }
    )
    val = validate_risk_record(
        payload,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=dp.get_feature_as_of("2023-09-19"),
        expected_data_mode="replay",
        trusted_member_a_runtime=True,
        trusted_input_news_pit_ok=True,
    )
    assert val["category"] == "validation_rejected"
    assert val["effective_risk_level"] == "unknown"
    assert val["pit_passed"] is False
    assert val["time_violation"] is True
    assert val["formal_source_verified"] is False


# 3. 全部输入新闻因时间违规被拒，绝不可伪装为正常零新闻弃权
def test_03_all_rejected_news_cannot_disguise_as_zero_news_abstention():
    dp = HistoricalDataProvider()
    payload = _valid_zero_news_missing_payload("MSFT", "2023-09-19")
    payload["input_news_timing_audit"] = {
        "total_input_news": 1,
        "verified_news_count": 0,
        "rejected_news_count": 1,
        "all_verified": False,
        "reasons": ["news[0](bad1): known_at=2023-09-19T23:30:00+00:00 晚于分析日收盘"],
    }
    val = validate_risk_record(
        payload,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=dp.get_feature_as_of("2023-09-19"),
        expected_data_mode="replay",
        trusted_member_a_runtime=True,
        trusted_input_news_pit_ok=False,
    )
    assert val["category"] == "validation_rejected"
    assert val["pit_passed"] is False
    assert val["time_violation"] is True
    assert val["formal_source_verified"] is False


# 4. 合法 mixed 新闻正常采用（单元验证）
def test_04_valid_mixed_precision_accepted():
    dp = HistoricalDataProvider()
    payload = _mixed_high_risk_payload()
    val = validate_risk_record(
        payload,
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


# 5. mixed 包含盘后新闻必须拦截
def test_05_mixed_with_after_close_news_rejected():
    dp = HistoricalDataProvider()
    payload = _mixed_high_risk_payload(
        src0_override={"available_at_utc": "2023-09-19T23:30:00Z"},
        ev0_override={"available_at_utc": "2023-09-19T23:30:00Z"},
        top_override={"available_at_utc": "2023-09-19T23:30:00Z"},
    )
    val = validate_risk_record(
        payload,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=dp.get_feature_as_of("2023-09-19"),
        expected_data_mode="replay",
    )
    assert val["category"] == "validation_rejected"
    assert val["effective_risk_level"] == "unknown"
    assert val["pit_passed"] is False
    assert val["time_violation"] is True


# 6. mixed 包含同日纯日期必须拦截
def test_06_mixed_with_same_day_date_only_rejected():
    dp = HistoricalDataProvider()
    payload = _mixed_high_risk_payload(
        src1_override={
            "known_at": "2023-09-19",
            "available_at_utc": "2023-09-20T03:59:59Z",
            "time_precision": "date_only",
        }
    )
    val = validate_risk_record(
        payload,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=dp.get_feature_as_of("2023-09-19"),
        expected_data_mode="replay",
    )
    assert val["category"] == "validation_rejected"
    assert val["effective_risk_level"] == "unknown"
    assert val["pit_passed"] is False
    assert val["time_violation"] is True


# 7. mixed 包含缺失或非法时间（或非真混合伪造）必须拦截
def test_07_mixed_with_missing_or_invalid_or_fake_sources_rejected():
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")

    # 7a. 其中一条来源为无时区非法时间
    p_invalid = _mixed_high_risk_payload(
        src0_override={"available_at_utc": "2023-09-19T15:00:00"}
    )
    v_inv = validate_risk_record(
        p_invalid, expected_symbol="MSFT", signal_date="2023-09-19", feature_as_of=close_ts
    )
    assert v_inv["category"] == "validation_rejected" and v_inv["time_violation"] is True

    # 7b. 其中一条来源 time_precision="missing"
    p_missing = _mixed_high_risk_payload(
        src1_override={"known_at": None, "available_at_utc": None, "time_precision": "missing"}
    )
    v_mis = validate_risk_record(
        p_missing, expected_symbol="MSFT", signal_date="2023-09-19", feature_as_of=close_ts
    )
    assert v_mis["category"] == "validation_rejected" and v_mis["time_violation"] is True

    # 7c. 伪造 mixed（实际上全部来源只有 date_only，没有 exact_utc）
    p_fake_mixed = _mixed_high_risk_payload(
        src0_override={
            "known_at": "2023-09-18",
            "available_at_utc": "2023-09-19T03:59:59Z",
            "time_precision": "date_only",
        },
        ev0_override={
            "known_at": "2023-09-18",
            "available_at_utc": "2023-09-19T03:59:59Z",
            "time_precision": "date_only",
        },
    )
    v_fake = validate_risk_record(
        p_fake_mixed, expected_symbol="MSFT", signal_date="2023-09-19", feature_as_of=close_ts
    )
    assert v_fake["category"] == "validation_rejected" and v_fake["time_violation"] is True


# 8. 单篇新闻多时间字段精确冲突与 published_at 因果冲突
def test_08_single_news_multi_field_and_published_at_causality_conflicts():
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")

    # 8a. known_at 与 available_at 均为合法收盘前精确 UTC，但时刻冲突
    a_exact_conflict = audit_input_news_timing(
        [
            {
                "id": "n_conflict_exact",
                "title": "Microsoft AI event",
                "known_at": "2023-09-19T14:00:00Z",
                "available_at": "2023-09-19T15:00:00Z",
            }
        ],
        signal_date="2023-09-19",
        feature_as_of=close_ts,
    )
    assert a_exact_conflict["all_verified"] is False
    assert a_exact_conflict["verified_news_count"] == 0

    # 8b. published_at 晚于实际可用时间 available_at（违背因果）
    a_pub_after_avail = audit_input_news_timing(
        [
            {
                "id": "n_pub_future",
                "title": "Microsoft AI event",
                "available_at": "2023-09-19T14:00:00Z",
                "published_at": "2023-09-19T15:00:00Z",
            }
        ],
        signal_date="2023-09-19",
        feature_as_of=close_ts,
    )
    assert a_pub_after_avail["all_verified"] is False
    assert a_pub_after_avail["verified_news_count"] == 0
    assert any("因果" in r for r in a_pub_after_avail["reasons"])

    # 8c. date_only 场景下 published_at 晚于 known_at 日期
    a_pub_after_date = audit_input_news_timing(
        [
            {
                "id": "n_pub_date_conflict",
                "title": "Microsoft AI event",
                "known_at": "2023-09-17",
                "published_at": "2023-09-18",
            }
        ],
        signal_date="2023-09-19",
        feature_as_of=close_ts,
    )
    assert a_pub_after_date["all_verified"] is False
    assert a_pub_after_date["verified_news_count"] == 0


# 9. 合法新闻与违规新闻同时输入时的审计一致性（含成员 A pit_audit 过滤计数对照）
def test_09_mixed_valid_and_invalid_input_news_audit_consistency():
    dp = HistoricalDataProvider()
    close_ts = dp.get_feature_as_of("2023-09-19")

    two_news = [
        {
            "id": "n_ok",
            "title": "Microsoft AI researchers accidentally exposed 38TB of private backup data",
            "text": "Microsoft AI researchers accidentally exposed 38TB of private backup data via Azure SAS.",
            "available_at": "2023-09-19T15:00:00Z",
            "source": "Wiz Research",
            "url": "https://wiz.io/1",
        },
        {
            "id": "n_bad_causality",
            "title": "Follow-up article",
            "text": "Published after available timestamp.",
            "available_at": "2023-09-19T14:00:00Z",
            "published_at": "2023-09-19T15:30:00Z",
            "source": "NewsWire",
        },
    ]

    # 9a. 交易层输入审计必须检出 1 条通过、1 条拒绝、all_verified=False
    audit = audit_input_news_timing(two_news, signal_date="2023-09-19", feature_as_of=close_ts)
    assert audit["total_input_news"] == 2
    assert audit["verified_news_count"] == 1
    assert audit["rejected_news_count"] == 1
    assert audit["all_verified"] is False

    # 9b. 即使某成员 A 回调声称 filtered_invalid_time_count=1 且 accepted_news_count=1，
    #     交易层 validate_risk_record 与 adapters 仍必须标记 all_verified=False、pit_passed=False、formal_source_verified=False
    def stub_member_a_with_filter(symbol, news, analysis_date, data_mode):
        return {
            "status": "ok",
            "symbol": symbol,
            "analysis_date": analysis_date,
            "data_mode": data_mode,
            "is_ai_event": True,
            "risk_level": "high",
            "known_at": "2023-09-19",
            "available_at_utc": "2023-09-19T15:00:00Z",
            "time_precision": "exact_utc",
            "evidence": [
                {
                    "news_id": "n_ok",
                    "field": "title",
                    "quote": "exposed 38TB",
                    "source": "Wiz Research",
                    "known_at": "2023-09-19",
                    "available_at_utc": "2023-09-19T15:00:00Z",
                    "time_precision": "exact_utc",
                }
            ],
            "evidence_sources": [
                {
                    "news_id": "n_ok",
                    "source": "Wiz Research",
                    "known_at": "2023-09-19",
                    "available_at_utc": "2023-09-19T15:00:00Z",
                    "time_precision": "exact_utc",
                }
            ],
            "method": "rule_offline",
            "credibility": {"abstained": False, "evidence_verified": True},
            "pit_audit": {
                "analysis_date": analysis_date,
                "input_news_total": 2,
                "accepted_news_count": 1,
                "filtered_future_news_count": 1,
                "filtered_invalid_time_count": 1,
                "filtered_news_audit": [{"news_id": "n_bad_causality", "rejection_reason": "invalid_timestamp"}],
                "excluded_self_event_ids": [],
                "historical_cutoff_rule": "known_at < analysis_date",
            },
        }

    # 即便传入单条合法新闻但成员 A pit_audit 报告有过滤违规，适配层也必须同步标 all_verified=False
    risk_out = get_risk_analysis(
        "MSFT", [two_news[0]], "2023-09-19", data_mode="replay", member_a_fn=stub_member_a_with_filter
    )
    assert risk_out["input_news_timing_audit"]["all_verified"] is False
    assert risk_out["input_news_timing_audit"]["member_a_filtered_news_count"] == 1

    val = validate_risk_record(
        risk_out,
        expected_symbol="MSFT",
        signal_date="2023-09-19",
        feature_as_of=close_ts,
        expected_data_mode="replay",
        trusted_member_a_runtime=True,
        trusted_input_news_pit_ok=True,
    )
    assert val["pit_passed"] is False
    assert val["time_violation"] is True
    assert val["formal_source_verified"] is False
    assert val["category"] == "validation_rejected"


# 10. 外部伪造 missing / mixed 不得获得正式科研资格
def test_10_external_forged_missing_and_mixed_cannot_get_formal_eligibility():
    dp = HistoricalDataProvider()
    dates = dp.list_available_dates("MSFT", "2023-09-14", "2023-09-22")

    # 10a. 外部 schedule 伪造 missing -> 拒绝且不获正式资格
    missing_sched = {dt: _valid_zero_news_missing_payload("MSFT", dt) for dt in dates}
    bt_missing = get_backtest(
        "MSFT",
        "2023-09-14",
        "2023-09-22",
        data_mode="replay",
        ai_risk_schedule=missing_sched,
        is_formal_ai_safety_experiment=True,
    )
    assert bt_missing["protocol"]["risk_provenance"] == "external_schedule"
    assert bt_missing["risk_audit"]["formal_experiment_eligible"] is False
    assert bt_missing["protocol"]["is_formal_ai_safety_experiment"] is False
    assert bt_missing["risk_audit"]["validation_rejected_days"] == len(dates)

    # 10b. 外部 schedule 传入合法 mixed -> 可参与交易逻辑测试，但绝不获正式科研资格
    bt_mixed = get_backtest(
        "MSFT",
        "2023-09-14",
        "2023-09-22",
        data_mode="replay",
        ai_risk_schedule={"2023-09-19": _mixed_high_risk_payload()},
        is_formal_ai_safety_experiment=True,
    )
    assert bt_mixed["protocol"]["risk_provenance"] == "external_schedule"
    assert bt_mixed["risk_audit"]["formal_experiment_eligible"] is False
    assert bt_mixed["protocol"]["is_formal_ai_safety_experiment"] is False
    assert bt_mixed["risk_audit"]["valid_risk_days"] == 1


# 11. 真实成员 A ec3f017 混合新闻、冲突输入及三区间联合回测验收
@pytest.mark.skipif(not _member_a_installed(), reason="未挂载成员 A 的 ai_safety_engine（通过 PYTHONPATH 接入后运行）")
def test_11_real_member_a_ec3f017_mixed_causality_and_three_backtests():
    # 11a. 真实成员 A：MSFT 2023-09-19 混合合法新闻（15:00Z + 2023-09-18）-> time_precision=mixed, risk=high
    mixed_news = [
        {
            "id": "msft_mix_exact",
            "title": "Microsoft AI researchers accidentally exposed 38TB of private backup data",
            "text": (
                "Wiz researchers reported that Microsoft AI researchers accidentally exposed "
                "38TB of private backup data, including passwords, secret keys, and internal "
                "messages, via an overly permissive Azure SAS link."
            ),
            "known_at": "2023-09-19T15:00:00Z",
            "source": "Wiz Research",
            "url": "https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers",
        },
        {
            "id": "msft_mix_dateonly",
            "title": "Microsoft announces regular Azure cloud region maintenance schedule",
            "text": "Microsoft published its regular Azure cloud maintenance note.",
            "known_at": "2023-09-18",
            "source": "Reuters",
            "url": "https://www.reuters.com/technology/microsoft-maintenance",
        },
    ]
    risk_mix = get_risk_analysis("MSFT", mixed_news, "2023-09-19", data_mode="replay")
    assert risk_mix["status"] == "ok"
    assert risk_mix["risk_level"] == "high"
    assert risk_mix["time_precision"] == "mixed"
    assert risk_mix["input_news_timing_audit"]["all_verified"] is True
    assert risk_mix["input_news_timing_audit"]["member_a_accepted_news_count"] == 2

    dec_mix = replay_historical_decision("MSFT", "2023-09-19", enable_ai_safety=True, ai_risk_result=risk_mix)
    assert dec_mix["status"] == "ok"
    assert dec_mix["risk_level"] == "high"
    assert dec_mix["pit_check"]["passed"] is True
    assert dec_mix["pit_check"]["risk_time_violation"] is False

    # 11b. 真实成员 A：1 条合法 + 1 条 published_at 晚于 available_at -> 审计一致拦截
    conflict_two = [
        mixed_news[0],
        {
            "id": "msft_bad_pub",
            "title": "Another article",
            "text": "Causal conflict article",
            "available_at": "2023-09-19T14:00:00Z",
            "published_at": "2023-09-19T16:00:00Z",
            "source": "NewsWire",
        },
    ]
    risk_conf = get_risk_analysis("MSFT", conflict_two, "2023-09-19", data_mode="replay")
    assert risk_conf["input_news_timing_audit"]["all_verified"] is False
    assert risk_conf["input_news_timing_audit"]["rejected_news_count"] == 1
    dec_conf = replay_historical_decision("MSFT", "2023-09-19", enable_ai_safety=True, ai_risk_result=risk_conf)
    assert dec_conf["pit_check"]["passed"] is False
    assert dec_conf["risk_level"] == "unknown"

    # 11c. 区间 1：MSFT 2023-08-01..2023-10-31（65 交易日、16 有效评估、49 正常弃权、0 时间违规）
    bt_msft = get_backtest("MSFT", "2023-08-01", "2023-10-31", data_mode="replay")
    ra_msft = bt_msft["risk_audit"]
    assert bt_msft["status"] == "ok"
    assert ra_msft["total_days"] == 65
    assert ra_msft["valid_risk_days"] == 16
    assert ra_msft["abstained_days"] == 49
    assert ra_msft["time_violation_count"] == 0
    assert ra_msft["validation_rejected_days"] == 0
    assert ra_msft["formal_experiment_eligible"] is True
    assert ra_msft["actual_execution_impact_count"] == 0
    assert ra_msft["research_conclusion_status"] == "formal_zero_intervention_inconclusive"

    # 11d. 区间 2：NVDA 2025-10-01..2025-10-15（11 交易日、5 有效评估、6 正常弃权、0 时间违规）
    bt_nvda = get_backtest("NVDA", "2025-10-01", "2025-10-15", data_mode="replay")
    ra_nvda = bt_nvda["risk_audit"]
    assert bt_nvda["status"] == "ok"
    assert ra_nvda["total_days"] == 11
    assert ra_nvda["valid_risk_days"] == 5
    assert ra_nvda["abstained_days"] == 6
    assert ra_nvda["time_violation_count"] == 0
    assert ra_nvda["validation_rejected_days"] == 0
    assert ra_nvda["formal_experiment_eligible"] is True

    # 11e. 区间 3：META 2026-02-02..2026-02-13（10 交易日、5 有效评估、5 正常弃权、0 时间违规）
    bt_meta = get_backtest("META", "2026-02-02", "2026-02-13", data_mode="replay")
    ra_meta = bt_meta["risk_audit"]
    assert bt_meta["status"] == "ok"
    assert ra_meta["total_days"] == 10
    assert ra_meta["valid_risk_days"] == 5
    assert ra_meta["abstained_days"] == 5
    assert ra_meta["time_violation_count"] == 0
    assert ra_meta["validation_rejected_days"] == 0
    assert ra_meta["formal_experiment_eligible"] is True
    json.dumps([bt_msft, bt_nvda, bt_meta], allow_nan=False)
