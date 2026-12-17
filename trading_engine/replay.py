"""T3/T6.2 历史数据查询与交易决策回放模块（与 backtest.py 共用统一风险校验）。

严格区分四种决策来源（decision_origin）：
  1. historical_decision_record  —— 原始真实历史落盘决策（output/csv/daily_analysis_{SYMBOL}.csv）
  2. historical_recomputed_rule  —— 基于真实 PIT 历史数据通过离线规则重算的决策
  3. preset_scenario             —— 预设风险场景（scenario 模式）
  4. mock_fixture                —— 固定模拟联调案例（mock 模式）

红线约束：
  - replay 模式绝不静默降级为 mock。
  - 与 backtest.py 调用同一个 validate_risk_record，防止未来/非法/弃权/冲突/空证据/错配风险影响决策。
  - 原始风险结果与实际采用风险结果分别保留；pit_check.passed 真实反映行情、新闻与风险三方校验结果。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .data_provider import HistoricalDataProvider
from .engine import run_five_agent_pipeline
from .risk_fusion import RiskFusionConfig, fuse_ai_safety_risk
from .risk_validation import validate_risk_record
from .schemas import (
    SCHEMA_VERSION,
    make_trading_error_response,
    to_json_safe,
    validate_date,
    validate_symbol,
)


def query_available_universe(
    provider: Optional[HistoricalDataProvider] = None,
) -> Dict[str, Any]:
    """查询本地可用的股票池、日期范围、历史决策记录覆盖与 PIT 新闻摘要。"""
    dp = provider or HistoricalDataProvider()
    return to_json_safe(dp.get_data_availability_report())


def replay_historical_decision(
    symbol: str,
    analysis_date: str,
    *,
    enable_ai_safety: bool = True,
    enable_traditional_risk: bool = True,
    ai_risk_result: Optional[Dict[str, Any]] = None,
    prefer_legacy_csv: bool = False,
    provider: Optional[HistoricalDataProvider] = None,
    fusion_config: Optional[RiskFusionConfig] = None,
    trusted_member_a_runtime: bool = False,
    trusted_input_news_pit_ok: bool = False,
) -> Dict[str, Any]:
    """在真实历史数据（replay 模式）下回放五智能体交易决策并经统一风险校验后融合 AI 安全风险。"""
    sym, sym_err = validate_symbol(symbol)
    if sym_err or not sym:
        return make_trading_error_response(
            status="error",
            data_mode="replay",
            symbol=str(symbol),
            analysis_date=str(analysis_date),
            message=sym_err or "非法股票代码",
        )

    dt, dt_err = validate_date(analysis_date)
    if dt_err or not dt:
        return make_trading_error_response(
            status="error",
            data_mode="replay",
            symbol=sym,
            analysis_date=str(analysis_date),
            message=dt_err or "非法日期",
        )

    dp = provider or HistoricalDataProvider()
    pipeline_out = run_five_agent_pipeline(
        sym,
        dt,
        provider=dp,
        enable_traditional_risk=enable_traditional_risk,
        prefer_legacy_csv=prefer_legacy_csv,
    )

    if pipeline_out.get("status") != "ok":
        return make_trading_error_response(
            status="unavailable",
            data_mode="replay",
            symbol=sym,
            analysis_date=dt,
            message=pipeline_out.get("message") or f"{sym} 在 {dt} 无可用历史数据",
            reasons=[pipeline_out.get("message") or "历史数据缺失，replay 模式不降级为 mock"],
            extra={
                "decision_origin": "unavailable",
                "agent_results": pipeline_out.get("agent_results", {}),
                "market_data": pipeline_out.get("market_data", {}),
                "pit_check": pipeline_out.get("pit_check", {}),
            },
        )

    raw_risk_payload = ai_risk_result if ai_risk_result is not None else {
        "schema_version": SCHEMA_VERSION,
        "status": "unavailable",
        "data_mode": "replay",
        "symbol": sym,
        "analysis_date": dt,
        "risk_level": "unknown",
        "evidence": [],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "assessment": "未提供该历史时点的真实 AI 安全风险分析结果，风险等级标记为 unknown。",
        "message": "AI 安全分析模块未接入或该日期无可用风险记录。",
    }

    # 统一风险校验（与 backtest.py 共享完全一致的时间/状态/元数据/证据/语义与来源路径准入规则）
    feature_as_of = dp.get_feature_as_of(dt)
    validation = validate_risk_record(
        raw_risk_payload,
        expected_symbol=sym,
        signal_date=dt,
        feature_as_of=feature_as_of,
        expected_data_mode="replay",
        trusted_member_a_runtime=bool(trusted_member_a_runtime),
        trusted_input_news_pit_ok=bool(trusted_input_news_pit_ok),
    )

    adopted_risk_level = validation["effective_risk_level"]
    adopted_risk_payload = validation["adopted_risk_item"]

    fusion = fuse_ai_safety_risk(
        original_signal=pipeline_out["original_signal"],
        base_signal=pipeline_out["base_signal"],
        original_position=pipeline_out["original_position"],
        base_position=pipeline_out["base_position"],
        risk_level=adopted_risk_level,
        ai_risk_analysis=adopted_risk_payload,
        enable_ai_safety=enable_ai_safety,
        is_stop_loss=bool(pipeline_out.get("is_stop_loss", False)),
        config=fusion_config,
    )

    # 汇总各阶段理由与校验警告
    reasons: List[str] = []
    pm_r = pipeline_out["agent_results"]["portfolio_manager_agent"].get("reasoning") or []
    rm_r = pipeline_out["agent_results"]["risk_manager_agent"].get("reasoning") or []
    reasons.extend(pm_r)
    reasons.extend(rm_r)
    if validation["violations"]:
        reasons.append("AI 安全风险校验拦截：" + "；".join(validation["violations"]))
    reasons.extend(fusion["reason"])

    warnings: List[str] = list(fusion["warnings"])
    warnings.extend(validation["violations"])
    warnings.extend(validation["time_proof_limitations"])

    # PIT 审计必须真实反映行情/新闻与 AI 风险验证的联合通过状态
    base_pit = dict(pipeline_out.get("pit_check") or {})
    market_news_pit_ok = bool(base_pit.get("passed", False))
    risk_pit_ok = bool(validation["pit_passed"])
    pit_check = {
        **base_pit,
        "market_and_news_pit_passed": market_news_pit_ok,
        "risk_validation_passed": risk_pit_ok,
        "risk_time_violation": bool(validation["time_violation"]),
        "risk_violations": validation["violations"],
        "passed": bool(market_news_pit_ok and risk_pit_ok),
    }

    origin_desc = (
        "原始历史落盘决策回放（来自 output/csv）"
        if pipeline_out["decision_origin"] == "historical_decision_record"
        else "基于真实 PIT 历史数据重算的离线规则决策（非在线 LLM）"
    )

    return to_json_safe(
        {
            "schema_version": SCHEMA_VERSION,
            "status": "ok",
            "data_mode": "replay",
            "decision_origin": pipeline_out["decision_origin"],
            "symbol": sym,
            "analysis_date": dt,
            "original_signal": fusion["original_signal"],
            "base_signal": fusion["base_signal"],
            "original_position": fusion["original_position"],
            "base_position": fusion["base_position"],
            "confidence": pipeline_out["confidence"],
            "risk_level": fusion["risk_level"],
            "raw_risk_level": validation["raw_risk_level"],
            "final_signal": fusion["final_signal"],
            "final_position": fusion["final_position"],
            "position_unit": fusion["position_unit"],
            "risk_adjusted": fusion["risk_adjusted"],
            "ai_safety_enabled": fusion["ai_safety_enabled"],
            "ai_risk_adjusted": fusion["ai_risk_adjusted"],
            "reason": reasons,
            "warnings": warnings,
            "agent_results": pipeline_out["agent_results"],
            "market_data": pipeline_out["market_data"],
            "pit_news_count": len(pipeline_out.get("pit_news") or []),
            "pit_check": pit_check,
            "risk": {
                "traditional_risk": pipeline_out["agent_results"]["risk_manager_agent"]["result"],
                "ai_safety": adopted_risk_payload,
                "raw_ai_safety": validation["raw_risk_item"],
                "adopted_ai_safety": adopted_risk_payload,
                "validation": {
                    "category": validation["category"],
                    "raw_status": validation["raw_status"],
                    "effective_status": validation["effective_status"],
                    "raw_risk_level": validation["raw_risk_level"],
                    "effective_risk_level": validation["effective_risk_level"],
                    "usable_for_trading": validation["usable_for_trading"],
                    "pit_passed": validation["pit_passed"],
                    "time_violation": validation["time_violation"],
                    "formal_source_verified": validation["formal_source_verified"],
                    "effective_available_at": validation["effective_available_at"],
                    "time_proof_limitations": validation["time_proof_limitations"],
                    "violations": validation["violations"],
                },
                "fusion": {
                    "multiplier": fusion["multiplier"],
                    "ai_safety_enabled": fusion["ai_safety_enabled"],
                    "ai_risk_adjusted": fusion["ai_risk_adjusted"],
                    "policy_note": fusion["policy_note"],
                },
            },
            "message": origin_desc,
        }
    )
