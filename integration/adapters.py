"""外部模块隔离适配层（T6.1 模式严格隔离 + 成员 A 扩展字段全保留）。

核心模式隔离规则：
  - mock     : 始终使用本地固定联调夹具（msft_2023_09_19.json），不被成员 A 覆盖。
  - scenario : 指定 scenario_id 时优先执行本地预设场景（scenarios.json）；
               未指定 scenario_id 且传入非空自定义新闻时，支持调用成员 A 独立分析自定义新闻。
  - replay   : 严格调用真实成员 A 的 analyze_ai_risk（严禁静默降级为 mock/scenario）。
  - live     : 本轮未启用外部付费 API，返回受控 unavailable。
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from trading_engine.data_provider import HistoricalDataProvider
from trading_engine.schemas import (
    SCHEMA_VERSION,
    make_risk_error_response,
    normalize_risk_level,
    to_json_safe,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
MSFT_FIXTURE_PATH = FIXTURES_DIR / "msft_2023_09_19.json"
SCENARIOS_PATH = FIXTURES_DIR / "scenarios.json"


def load_msft_demo_fixture() -> Dict[str, Any]:
    """读取统一演示案例夹具（MSFT 2023-09-19）。"""
    return json.loads(MSFT_FIXTURE_PATH.read_text(encoding="utf-8"))


def load_preset_scenarios() -> Dict[str, Any]:
    """读取预设风险场景库。"""
    return json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))


def _resolve_member_a_callable() -> Optional[Callable[..., Any]]:
    """安全探测成员 A 的 `analyze_ai_risk` 函数（支持顶层或子模块）。"""
    for mod_name in ("ai_safety_engine", "ai_safety_engine.service", "ai_safety_engine.analyzer"):
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        fn = getattr(mod, "analyze_ai_risk", None)
        if callable(fn):
            return fn
    return None


def _prepare_news_for_member_a(news: Any) -> List[Dict[str, Any]]:
    """规范化传递给成员 A 的新闻列表，确保不丢失任何时间与证据来源字段。"""
    if not news:
        return []
    prepared: List[Dict[str, Any]] = []
    for idx, item in enumerate(news):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "")
        summary = str(item.get("summary") or "")
        text = str(item.get("text") if item.get("text") is not None else (summary or item.get("content") or title))
        available_at = item.get("available_at")
        available_at_utc = item.get("available_at_utc")
        known_at = item.get("known_at") if item.get("known_at") is not None else (available_at or available_at_utc)
        published_at = item.get("published_at")

        # 保留原始全部扩展字段与时间/精度字段，同时补齐成员 A 期望的标准键
        record = dict(item)
        record.update(
            {
                "id": str(item.get("id") or f"news_{idx + 1:03d}"),
                "title": title,
                "summary": summary,
                "text": text,
                "url": item.get("url"),
                "source": item.get("source"),
                "published_at": published_at,
                "available_at": available_at,
                "known_at": known_at,
            }
        )
        if "available_at_utc" in item:
            record["available_at_utc"] = available_at_utc
        if "time_precision" in item:
            record["time_precision"] = item.get("time_precision")
        prepared.append(record)
    return prepared


def _normalize_risk_response(
    raw: Dict[str, Any],
    *,
    symbol: str,
    analysis_date: str,
    data_mode: str,
    source_tag: str,
) -> Dict[str, Any]:
    """统一归一化风险分析返回：保留核心契约字段、双向兼容别名与成员 A 全部扩展字段。"""
    sample_count = raw.get("sample_count")
    try:
        sample_count_int = int(sample_count) if sample_count is not None else 0
    except (TypeError, ValueError):
        sample_count_int = 0

    def _opt_float(key: str) -> Optional[float]:
        val = raw.get(key)
        if val is None or val == "":
            return None
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    # 样本不足保护：无有效历史相似样本时不编造统计估计值
    expected_car = _opt_float("expected_car") if sample_count_int > 0 else None
    downside_prob = _opt_float("downside_probability") if sample_count_int > 0 else None
    vol_change = _opt_float("volatility_change") if sample_count_int > 0 else None
    max_dd = _opt_float("max_drawdown") if sample_count_int > 0 else None

    # 双向字段兼容：event_nature <-> event_status，company_relation <-> relation
    event_status = (
        raw.get("event_status")
        if raw.get("event_status") is not None
        else raw.get("event_nature")
    )
    event_nature = (
        raw.get("event_nature")
        if raw.get("event_nature") is not None
        else event_status
    )
    relation = (
        raw.get("relation")
        if raw.get("relation") is not None
        else raw.get("company_relation")
    )
    company_relation = (
        raw.get("company_relation")
        if raw.get("company_relation") is not None
        else relation
    )

    risk_level = normalize_risk_level(raw.get("risk_level", "unknown"))
    severity = raw.get("severity")
    if severity is None:
        severity = risk_level if risk_level in ("low", "medium", "high", "critical", "unknown") else "none"

    is_ai_event = raw.get("is_ai_event")
    if is_ai_event is None:
        is_ai_event = bool(raw.get("event_type")) and risk_level not in ("none", "unknown")

    out: Dict[str, Any] = {
        # 核心 15 项必选字段
        "schema_version": str(raw.get("schema_version") or SCHEMA_VERSION),
        "status": str(raw.get("status") or "ok"),
        "data_mode": data_mode,
        "symbol": symbol,
        "analysis_date": analysis_date,
        "risk_level": risk_level,
        "evidence": raw.get("evidence") if isinstance(raw.get("evidence"), list) else [],
        "similar_events": raw.get("similar_events") if isinstance(raw.get("similar_events"), list) else [],
        "sample_count": sample_count_int,
        "expected_car": expected_car,
        "downside_probability": downside_prob,
        "volatility_change": vol_change,
        "max_drawdown": max_dd,
        "assessment": str(raw.get("assessment") or ""),
        "message": str(raw.get("message") or ""),
        # 成员 A 原生字段 + 兼容别名（双向保留）
        "is_ai_event": bool(is_ai_event),
        "event_type": raw.get("event_type"),
        "event_status": event_status,
        "event_nature": event_nature,
        "relation": relation,
        "company_relation": company_relation,
        "severity": severity,
        "method": raw.get("method") or source_tag,
        "credibility": raw.get("credibility"),
        "pit_audit": raw.get("pit_audit"),
        "window_metrics": raw.get("window_metrics"),
        "risk_factors": raw.get("risk_factors"),
        "rationale": raw.get("rationale"),
        "impact_direction": raw.get("impact_direction"),
        "exploratory_prediction": raw.get("exploratory_prediction"),
        "source": raw.get("source") or source_tag,
    }
    # 完整保留成员 A 返回的原始时间、发布时间、精度与证据来源追溯字段，禁止丢弃或覆盖
    for time_trace_key in (
        "known_at",
        "available_at",
        "available_at_utc",
        "published_at",
        "time_precision",
        "evidence_sources",
    ):
        if time_trace_key in raw:
            out[time_trace_key] = raw.get(time_trace_key)
    if isinstance(raw.get("input_news_timing_audit"), dict):
        out["input_news_timing_audit"] = dict(raw["input_news_timing_audit"])

    return to_json_safe(out)


def _build_local_scenario_response(
    *,
    symbol: str,
    analysis_date: str,
    scenario_id: Optional[str],
) -> Dict[str, Any]:
    sc_data = load_preset_scenarios()
    scenarios = sc_data["scenarios"]
    chosen_key = scenario_id or sc_data["default_scenario"]
    if chosen_key not in scenarios:
        return make_risk_error_response(
            status="error",
            data_mode="scenario",
            symbol=symbol,
            analysis_date=analysis_date,
            risk_level="unknown",
            message=f"未找到预设场景 {chosen_key!r}，可用场景：{', '.join(sorted(scenarios.keys()))}",
            extra={"source": "integration/fixtures/scenarios.json"},
        )
    sc = scenarios[chosen_key]
    raw_sc = {
        "status": "ok",
        "risk_level": sc["risk_level"],
        "severity": sc["risk_level"] if sc["risk_level"] in ("low", "medium", "high", "critical", "unknown") else "none",
        "is_ai_event": bool(sc.get("event_type")),
        "event_type": sc.get("event_type"),
        "event_status": sc.get("event_nature"),
        "event_nature": sc.get("event_nature"),
        "relation": sc.get("company_relation"),
        "company_relation": sc.get("company_relation"),
        "evidence": [
            {
                "source": f"preset_scenario:{chosen_key}",
                "snippet": sc["title"],
                "event_type": sc.get("event_type"),
                "event_status": sc.get("event_nature"),
                "event_nature": sc.get("event_nature"),
                "relation": sc.get("company_relation"),
                "company_relation": sc.get("company_relation"),
            }
        ],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "assessment": sc["assessment"],
        "method": "preset_scenario",
        "message": f"预设风险场景（scenario={chosen_key}）：历史相似事件样本不足，统计指标为 null。",
    }
    return _normalize_risk_response(
        raw_sc,
        symbol=symbol,
        analysis_date=analysis_date,
        data_mode="scenario",
        source_tag=f"integration/fixtures/scenarios.json#{chosen_key}",
    )


def call_ai_safety_adapter(
    symbol: str,
    news: Any,
    analysis_date: str,
    data_mode: str = "mock",
    *,
    scenario_id: Optional[str] = None,
    ai_risk_override: Optional[Dict[str, Any]] = None,
    member_a_fn: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """统一 AI 安全风控适配入口（严格隔离 mock / scenario / replay / live）。"""
    # 0. 允许调用方或测试显式注入外部风险对象（剥离任何伪造的 _runtime_audit，保留原始字段供统一验证器校验）
    if isinstance(ai_risk_override, dict):
        cleaned_override = {k: v for k, v in ai_risk_override.items() if k != "_runtime_audit"}
        raw_sym = cleaned_override.get("symbol") or symbol
        raw_dt = cleaned_override.get("analysis_date") or analysis_date
        raw_dm = cleaned_override.get("data_mode") or data_mode
        return _normalize_risk_response(
            cleaned_override,
            symbol=str(raw_sym),
            analysis_date=str(raw_dt),
            data_mode=str(raw_dm),
            source_tag=str(cleaned_override.get("source") or "injected_override"),
        )

    # 1. live 模式本轮不调用收费外部 API
    if data_mode == "live":
        return make_risk_error_response(
            status="unavailable",
            data_mode="live",
            symbol=symbol,
            analysis_date=analysis_date,
            risk_level="unknown",
            message="live 在线模式本轮未启用（遵循不调用外部付费 API 约束），请改用 mock / scenario / replay 模式。",
            extra={"source": "live_disabled"},
        )

    # 2. mock 模式：固定使用本地联调夹具，绝不被成员 A 默认逻辑覆盖
    if data_mode == "mock":
        fixture = load_msft_demo_fixture()
        ra = dict(fixture["risk_analysis"])
        if symbol != "MSFT" or analysis_date != "2023-09-19":
            ra["symbol"] = symbol
            ra["analysis_date"] = analysis_date
            ra["message"] = (
                f"模拟联调模式（mock）：返回基于统一演示夹具适配的固定联调风险结果（{symbol} @ {analysis_date}）。"
            )
        return _normalize_risk_response(
            ra,
            symbol=symbol,
            analysis_date=analysis_date,
            data_mode="mock",
            source_tag="integration/fixtures/msft_2023_09_19.json",
        )

    # 3. scenario 模式：
    #    - 明确指定 scenario_id 时，优先执行对应本地预设场景（绝不被成员 A 默认 MSFT 事件覆盖）
    #    - 未指定 scenario_id 且传入了非空自定义新闻时，保留调用成员 A 独立分析自定义新闻的能力
    if data_mode == "scenario":
        if scenario_id is not None:
            return _build_local_scenario_response(
                symbol=symbol,
                analysis_date=analysis_date,
                scenario_id=scenario_id,
            )

        prepared_news = _prepare_news_for_member_a(news)
        if prepared_news:
            fn = member_a_fn if callable(member_a_fn) else _resolve_member_a_callable()
            if fn is not None:
                try:
                    raw = fn(symbol, prepared_news, analysis_date, "scenario")
                    if isinstance(raw, dict):
                        return _normalize_risk_response(
                            raw,
                            symbol=symbol,
                            analysis_date=analysis_date,
                            data_mode="scenario",
                            source_tag="member_a_ai_safety_engine",
                        )
                except Exception as exc:
                    return make_risk_error_response(
                        status="error",
                        data_mode="scenario",
                        symbol=symbol,
                        analysis_date=analysis_date,
                        risk_level="unknown",
                        message=f"scenario 自定义新闻调用成员 A 分析异常：{exc}",
                        extra={"source": "member_a_error"},
                    )

        return _build_local_scenario_response(
            symbol=symbol,
            analysis_date=analysis_date,
            scenario_id=None,
        )

    # 4. replay 模式：严格使用真实成员 A 分析模块，绝不静默降级为 mock/scenario
    risk_dict, _, _ = _invoke_replay_member_a(
        symbol=symbol,
        news=news,
        analysis_date=analysis_date,
        member_a_fn=member_a_fn,
    )
    return risk_dict


def _invoke_replay_member_a(
    *,
    symbol: str,
    news: Any,
    analysis_date: str,
    member_a_fn: Optional[Callable[..., Any]] = None,
) -> tuple[Dict[str, Any], bool, bool]:
    """replay 模式受控调用成员 A，返回 (risk_dict, is_real_installed_runtime, input_news_pit_ok)。

    P0-2 严格新闻时间校验：
      - available_at 与 known_at 均存在时分别校验并取较晚者；
      - 全部缺失、非标准格式、同日纯日期或晚于收盘的新闻一律剔除，绝不送入成员 A 产生风险干预；
      - 完整保留 input_news_timing_audit 审计原因。
    """
    using_real_installed_member_a = not callable(member_a_fn)
    fn = member_a_fn if callable(member_a_fn) else _resolve_member_a_callable()
    if fn is None:
        return (
            make_risk_error_response(
                status="unavailable",
                data_mode="replay",
                symbol=symbol,
                analysis_date=analysis_date,
                risk_level="unknown",
                message=(
                    "成员 A 的 ai_safety_engine 模块尚未合并接入，replay 模式严禁静默降级为 mock；"
                    "当前返回 unavailable 且 risk_level='unknown'。"
                ),
                extra={"source": "ai_safety_engine_missing"},
            ),
            False,
            False,
        )

    from src.data.contracts import DEFAULT_EXCHANGE, close_time_utc, ensure_utc
    import pandas as pd
    from trading_engine.risk_validation import audit_input_news_timing

    # 原始新闻先规范基础文本字段，但绝不混用/覆盖 available_at 与 known_at 的独立存在性
    raw_news_list: List[Dict[str, Any]] = []
    for idx, item in enumerate(news or []):
        if not isinstance(item, dict):
            raw_news_list.append(item)  # 交给 audit_input_news_timing 记录类型拒绝
            continue
        rec = dict(item)
        title = str(item.get("title") or "")
        summary = str(item.get("summary") or "")
        rec["id"] = str(item.get("id") or f"news_{idx + 1:03d}")
        rec["title"] = title
        rec["summary"] = summary
        rec["text"] = str(
            item.get("text") if item.get("text") is not None else (summary or item.get("content") or title)
        )
        raw_news_list.append(rec)

    feature_as_of = ensure_utc(close_time_utc(pd.Timestamp(analysis_date), DEFAULT_EXCHANGE))
    news_audit = audit_input_news_timing(
        raw_news_list,
        signal_date=analysis_date,
        feature_as_of=feature_as_of,
    )
    verified_news = news_audit["verified_news"]
    input_news_pit_ok = bool(news_audit["all_verified"])
    audit_summary = {
        "total_input_news": news_audit["total_input_news"],
        "verified_news_count": news_audit["verified_news_count"],
        "rejected_news_count": news_audit["rejected_news_count"],
        "all_verified": input_news_pit_ok,
        "reasons": news_audit["reasons"],
    }

    try:
        raw = fn(symbol, verified_news, analysis_date, "replay")
    except Exception as exc:
        return (
            make_risk_error_response(
                status="error",
                data_mode="replay",
                symbol=symbol,
                analysis_date=analysis_date,
                risk_level="unknown",
                message=f"调用成员 A 的 ai_safety_engine.analyze_ai_risk 异常（replay 不降级为 mock）：{exc}",
                extra={"source": "member_a_error", "input_news_timing_audit": audit_summary},
            ),
            False,
            False,
        )

    if not isinstance(raw, dict):
        return (
            make_risk_error_response(
                status="error",
                data_mode="replay",
                symbol=symbol,
                analysis_date=analysis_date,
                risk_level="unknown",
                message=f"成员 A 的 analyze_ai_risk 返回非法类型：{type(raw).__name__}",
                extra={"source": "member_a_invalid_return", "input_news_timing_audit": audit_summary},
            ),
            False,
            False,
        )

    enriched = {k: v for k, v in raw.items() if k != "_runtime_audit"}

    # P1：对照成员 A 返回的 pit_audit 接受数、过滤数与过滤原因，保持双方审计语义完全一致
    ma_pit = enriched.get("pit_audit") if isinstance(enriched.get("pit_audit"), dict) else {}
    ma_accepted = ma_pit.get("accepted_news_count")
    ma_filtered = ma_pit.get("filtered_future_news_count")
    ma_filtered_audit = ma_pit.get("filtered_news_audit") if isinstance(ma_pit.get("filtered_news_audit"), list) else []
    ma_filtered_reasons: List[str] = []
    for entry in ma_filtered_audit:
        if isinstance(entry, dict):
            nid = entry.get("news_id") or "unknown"
            reason = entry.get("detail") or entry.get("rejection_reason") or "成员 A 时间过滤拦截"
            ma_filtered_reasons.append(f"{nid}: {reason}")
        else:
            ma_filtered_reasons.append(str(entry))

    reconciled_reasons = list(audit_summary["reasons"])
    sub_filter_nonzero = any(
        isinstance(ma_pit.get(k), int) and ma_pit.get(k) > 0
        for k in (
            "filtered_future_news_count",
            "filtered_after_cutoff_count",
            "filtered_date_only_same_or_future_count",
            "filtered_missing_time_count",
            "filtered_invalid_time_count",
        )
    )
    if sub_filter_nonzero or ma_filtered_reasons:
        input_news_pit_ok = False
        reconciled_reasons.append(
            f"成员 A PIT 审计拦截了时间违规新闻（filtered_future_news_count={ma_filtered}）"
            + (f": {'; '.join(ma_filtered_reasons)}" if ma_filtered_reasons else "")
        )
    if isinstance(ma_accepted, int) and ma_accepted != len(verified_news):
        input_news_pit_ok = False
        reconciled_reasons.append(
            f"交易层与成员 A 输入新闻接受数不一致（verified_news_count={len(verified_news)}, "
            f"member_a.accepted_news_count={ma_accepted}）"
        )

    audit_summary["all_verified"] = bool(input_news_pit_ok)
    audit_summary["reasons"] = reconciled_reasons
    audit_summary["member_a_accepted_news_count"] = ma_accepted
    audit_summary["member_a_filtered_news_count"] = ma_filtered
    audit_summary["member_a_filtered_reasons"] = ma_filtered_reasons
    enriched["input_news_timing_audit"] = audit_summary

    normalized = _normalize_risk_response(
        enriched,
        symbol=str(enriched.get("symbol") or symbol),
        analysis_date=str(enriched.get("analysis_date") or analysis_date),
        data_mode=str(enriched.get("data_mode") or "replay"),
        source_tag="member_a_ai_safety_engine",
    )
    return normalized, bool(using_real_installed_member_a), bool(input_news_pit_ok)


def call_trusted_member_a_replay(
    symbol: str,
    news: Any,
    analysis_date: str,
) -> tuple[Dict[str, Any], bool, bool]:
    """仅供程序内部受控调用的真实成员 A 入口（不接受外部任意回调）。"""
    return _invoke_replay_member_a(
        symbol=symbol,
        news=news,
        analysis_date=analysis_date,
        member_a_fn=None,
    )


def build_simulated_backtest_risk_schedule(symbol: str = "MSFT") -> Dict[str, Dict[str, Any]]:
    """构造明确标记的模拟风险序列，仅用于 mock/scenario 回测演示与框架验证。"""
    sym = symbol.upper()
    if sym == "MSFT":
        return {
            "2023-09-19": {
                "symbol": "MSFT",
                "analysis_date": "2023-09-19",
                "data_mode": "mock",
                "risk_level": "high",
                "event_type": "privacy_data_leakage",
                "event_status": "incident",
                "event_nature": "incident",
                "relation": "direct",
                "company_relation": "direct",
                "evidence": [
                    {
                        "source": "simulated_risk_series_mock",
                        "news_id": "sim-msft-20230919",
                        "snippet": "Simulated MSFT 2023-09-19 privacy data leakage case for demo.",
                    }
                ],
                "assessment": "【模拟测试风险序列】对齐统一演示案例 MSFT 2023-09-19 高风险隐私泄露事件。",
                "known_at": "2023-09-19T14:00:00+00:00",
            },
            "2023-09-20": {
                "symbol": "MSFT",
                "analysis_date": "2023-09-20",
                "data_mode": "mock",
                "risk_level": "medium",
                "event_type": "privacy_data_leakage",
                "event_status": "incident",
                "event_nature": "incident",
                "relation": "direct",
                "company_relation": "direct",
                "evidence": [
                    {
                        "source": "simulated_risk_series_mock",
                        "news_id": "sim-msft-20230920",
                        "snippet": "Simulated MSFT 2023-09-20 follow-up medium risk window for demo.",
                    }
                ],
                "assessment": "【模拟测试风险序列】事件次日持续关注窗口（中风险）。",
                "known_at": "2023-09-20T14:00:00+00:00",
            },
        }
    return {}


def check_integration_readiness(provider: Optional[HistoricalDataProvider] = None) -> Dict[str, Any]:
    """检查三方联调就绪度：本方数据/引擎、成员 A 模块、成员 B 目录。"""
    dp = provider or HistoricalDataProvider()
    member_a_callable = _resolve_member_a_callable()

    repo_root = Path(__file__).resolve().parent.parent
    ai_safety_dir = repo_root / "ai_safety_engine"
    dashboard_dir = repo_root / "dashboard"

    data_report = dp.get_data_availability_report()
    return to_json_safe(
        {
            "schema_version": SCHEMA_VERSION,
            "trading_engine_ready": True,
            "integration_service_ready": True,
            "historical_data_ready": data_report["ohlcv_symbols_count"] > 0,
            "ohlcv_symbols_count": data_report["ohlcv_symbols_count"],
            "pit_news_rows": data_report["pit_news"]["rows"],
            "legacy_5agent_csv_symbols": sorted(data_report["legacy_5agent_csv"].keys()),
            "member_a_ai_safety_engine": {
                "directory_exists": ai_safety_dir.exists(),
                "analyze_ai_risk_available": member_a_callable is not None,
                "status": "ready" if member_a_callable is not None else "pending_merge",
            },
            "member_b_dashboard": {
                "directory_exists": dashboard_dir.exists(),
                "status": "ready" if dashboard_dir.exists() else "pending_merge",
            },
        }
    )
