"""T1 统一业务服务入口（供成员 B 前端与系统集成直接导入调用）。

强制支持的导入方式：
    from integration.service import (
        get_trading_decision,
        get_risk_analysis,
        get_backtest,
    )

支持的统一数据模式：
  - mock     : 固定模拟联调数据（默认使用统一演示案例 MSFT 2023-09-19）
  - scenario : 预设多档风险场景，用于功能演示
  - replay   : 真实历史数据与历史决策回放（严禁静默降级为 mock）
  - live     : 预留在线模式，本轮未启用外部付费 API，返回受控 unavailable
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from trading_engine.backtest import (
    BacktestConfig,
    _TrustedInternalRiskRunner,
    run_three_strategy_backtest,
)
from trading_engine.data_provider import HistoricalDataProvider
from trading_engine.replay import replay_historical_decision
from trading_engine.risk_fusion import RiskFusionConfig, fuse_ai_safety_risk
from trading_engine.schemas import (
    SCHEMA_VERSION,
    make_risk_error_response,
    make_trading_error_response,
    to_json_safe,
    validate_data_mode,
    validate_date,
    validate_symbol,
)

from .adapters import (
    build_simulated_backtest_risk_schedule,
    call_ai_safety_adapter,
    call_trusted_member_a_replay,
    check_integration_readiness,
    load_msft_demo_fixture,
    load_preset_scenarios,
)

_SHARED_PROVIDER: Optional[HistoricalDataProvider] = None


def _get_provider(provider: Optional[HistoricalDataProvider] = None) -> HistoricalDataProvider:
    global _SHARED_PROVIDER
    if provider is not None:
        return provider
    if _SHARED_PROVIDER is None:
        _SHARED_PROVIDER = HistoricalDataProvider()
    return _SHARED_PROVIDER


# =====================================================================
# 接口 1：AI 安全风险分析接口
# =====================================================================


def get_risk_analysis(
    symbol: str,
    news: Any = None,
    analysis_date: Optional[str] = None,
    data_mode: str = "mock",
    *,
    scenario_id: Optional[str] = None,
    ai_risk_override: Optional[Dict[str, Any]] = None,
    member_a_fn: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """获取指定股票与日期的 AI 安全风险分析结果（通过适配层隔离成员 A 模块）。"""
    mode, mode_err = validate_data_mode(data_mode)
    sym, sym_err = validate_symbol(symbol)
    eff_date = analysis_date if analysis_date is not None else "2023-09-19"
    dt, dt_err = validate_date(eff_date)

    if mode_err or not mode:
        return make_risk_error_response(
            status="error",
            data_mode=str(data_mode),
            symbol=sym or str(symbol),
            analysis_date=dt or str(eff_date),
            message=mode_err or "非法数据模式",
        )
    if sym_err or not sym:
        return make_risk_error_response(
            status="error",
            data_mode=mode,
            symbol=str(symbol),
            analysis_date=dt or str(eff_date),
            message=sym_err or "非法股票代码",
        )
    if dt_err or not dt:
        return make_risk_error_response(
            status="error",
            data_mode=mode,
            symbol=sym,
            analysis_date=str(eff_date),
            message=dt_err or "非法分析日期",
        )

    return call_ai_safety_adapter(
        symbol=sym,
        news=news,
        analysis_date=dt,
        data_mode=mode,
        scenario_id=scenario_id,
        ai_risk_override=ai_risk_override,
        member_a_fn=member_a_fn,
    )


# =====================================================================
# 接口 2：统一交易决策接口
# =====================================================================


def get_trading_decision(
    symbol: str,
    analysis_date: str,
    enable_ai_safety: bool = True,
    data_mode: str = "mock",
    *,
    scenario_id: Optional[str] = None,
    prefer_legacy_csv: bool = False,
    ai_risk_override: Optional[Dict[str, Any]] = None,
    member_a_fn: Optional[Callable[..., Any]] = None,
    provider: Optional[HistoricalDataProvider] = None,
    fusion_config: Optional[RiskFusionConfig] = None,
) -> Dict[str, Any]:
    """获取完整多智能体交易决策（含原始、传统风控后、AI 安全风险融合后三阶段）。"""
    mode, mode_err = validate_data_mode(data_mode)
    sym, sym_err = validate_symbol(symbol)
    dt, dt_err = validate_date(analysis_date)

    if mode_err or not mode:
        return make_trading_error_response(
            status="error",
            data_mode=str(data_mode),
            symbol=sym or str(symbol),
            analysis_date=dt or str(analysis_date),
            message=mode_err or "非法数据模式",
        )
    if sym_err or not sym:
        return make_trading_error_response(
            status="error",
            data_mode=mode,
            symbol=str(symbol),
            analysis_date=dt or str(analysis_date),
            message=sym_err or "非法股票代码",
        )
    if dt_err or not dt:
        return make_trading_error_response(
            status="error",
            data_mode=mode,
            symbol=sym,
            analysis_date=str(analysis_date),
            message=dt_err or "非法分析日期",
        )

    # live 模式：本轮不调用收费 API，受控返回 unavailable
    if mode == "live":
        return make_trading_error_response(
            status="unavailable",
            data_mode="live",
            symbol=sym,
            analysis_date=dt,
            message="live 在线模式本轮未启用（不调用收费 API / 外部 LLM），请使用 replay / scenario / mock 模式。",
            extra={"decision_origin": "live_disabled"},
        )

    # ------------------------------------------------------------------ mock 模式
    if mode == "mock":
        fixture = load_msft_demo_fixture()
        risk_payload = get_risk_analysis(
            sym,
            news=fixture.get("news_sample", []),
            analysis_date=dt,
            data_mode="mock",
            ai_risk_override=ai_risk_override,
            member_a_fn=member_a_fn,
        )
        fusion = fuse_ai_safety_risk(
            original_signal=fixture["original_signal"],
            base_signal=fixture["base_signal"],
            original_position=fixture["original_position"],
            base_position=fixture["base_position"],
            risk_level=risk_payload["risk_level"],
            ai_risk_analysis=risk_payload,
            enable_ai_safety=enable_ai_safety,
            config=fusion_config,
        )
        reasons = [
            f"【模拟联调数据 mock】基础信号 {fusion['base_signal']}，原计划买入仓位 {fusion['base_position']:.1f}%。",
            *fusion["reason"],
        ]
        market_data = dict(fixture["market_data"])
        market_data["date"] = dt
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "ok",
                "data_mode": "mock",
                "decision_origin": "mock_fixture",
                "symbol": sym,
                "analysis_date": dt,
                "original_signal": fusion["original_signal"],
                "base_signal": fusion["base_signal"],
                "original_position": fusion["original_position"],
                "base_position": fusion["base_position"],
                "confidence": float(fixture["confidence"]),
                "risk_level": fusion["risk_level"],
                "final_signal": fusion["final_signal"],
                "final_position": fusion["final_position"],
                "position_unit": fusion["position_unit"],
                "risk_adjusted": fusion["risk_adjusted"],
                "ai_safety_enabled": fusion["ai_safety_enabled"],
                "ai_risk_adjusted": fusion["ai_risk_adjusted"],
                "reason": reasons,
                "warnings": fusion["warnings"],
                "agent_results": fixture["agent_results"],
                "market_data": market_data,
                "risk": {
                    "traditional_risk": fixture["agent_results"]["risk_manager_agent"]["result"],
                    "ai_safety": risk_payload,
                    "fusion": {
                        "multiplier": fusion["multiplier"],
                        "ai_safety_enabled": fusion["ai_safety_enabled"],
                        "ai_risk_adjusted": fusion["ai_risk_adjusted"],
                        "policy_note": fusion["policy_note"],
                    },
                },
                "message": "模拟联调模式（mock）：返回统一演示案例 MSFT 2023-09-19 固定联调数据。",
            }
        )

    # ------------------------------------------------------------------ scenario 模式
    if mode == "scenario":
        sc_data = load_preset_scenarios()
        scenarios = sc_data["scenarios"]
        chosen_key = scenario_id or sc_data["default_scenario"]
        if chosen_key not in scenarios:
            return make_trading_error_response(
                status="error",
                data_mode="scenario",
                symbol=sym,
                analysis_date=dt,
                message=f"未找到预设场景 {chosen_key!r}，可用场景：{', '.join(sorted(scenarios.keys()))}",
                extra={"decision_origin": "preset_scenario"},
            )
        sc = scenarios[chosen_key]
        # 始终传入明确的 scenario_id，防止外部成员 A 模块用默认 MSFT 事件覆盖本地预设场景
        risk_payload = get_risk_analysis(
            sym,
            news=[],
            analysis_date=dt,
            data_mode="scenario",
            scenario_id=chosen_key,
            ai_risk_override=ai_risk_override,
            member_a_fn=member_a_fn,
        )
        fusion = fuse_ai_safety_risk(
            original_signal=sc["original_signal"],
            base_signal=sc["base_signal"],
            original_position=sc["original_position"],
            base_position=sc["base_position"],
            risk_level=risk_payload["risk_level"],
            ai_risk_analysis=risk_payload,
            enable_ai_safety=enable_ai_safety,
            config=fusion_config,
        )
        reasons = [
            f"【预设演示场景 scenario={chosen_key}】{sc['title']}",
            *fusion["reason"],
        ]
        # 仅作展示用：尝试附带本地真实收盘价（若该日不存在则仅返回场景元信息）
        dp = _get_provider(provider)
        mkt_probe = dp.get_ohlcv_window(sym, dt, lookback_days=5, require_exact_date=True)
        mkt_data = mkt_probe["bar"] if mkt_probe["available"] else {
            "date": dt,
            "note": "预设场景模式，未强制要求本地行情",
        }
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "ok",
                "data_mode": "scenario",
                "decision_origin": "preset_scenario",
                "scenario_id": chosen_key,
                "symbol": sym,
                "analysis_date": dt,
                "original_signal": fusion["original_signal"],
                "base_signal": fusion["base_signal"],
                "original_position": fusion["original_position"],
                "base_position": fusion["base_position"],
                "confidence": float(sc["confidence"]),
                "risk_level": fusion["risk_level"],
                "final_signal": fusion["final_signal"],
                "final_position": fusion["final_position"],
                "position_unit": fusion["position_unit"],
                "risk_adjusted": fusion["risk_adjusted"],
                "ai_safety_enabled": fusion["ai_safety_enabled"],
                "ai_risk_adjusted": fusion["ai_risk_adjusted"],
                "reason": reasons,
                "warnings": fusion["warnings"],
                "agent_results": {
                    "scenario_preset": {
                        "agent_name": "scenario_preset",
                        "status": "ok",
                        "execution_mode": "preset_scenario",
                        "is_real_execution": False,
                        "is_real_llm": False,
                        "data_source": f"integration/fixtures/scenarios.json#{chosen_key}",
                        "input_summary": {"scenario_id": chosen_key, "symbol": sym, "analysis_date": dt},
                        "result": sc,
                        "reasoning": [sc["title"], sc["assessment"]],
                    }
                },
                "market_data": mkt_data,
                "risk": {
                    "traditional_risk": {
                        "action": "validated",
                        "base_signal": fusion["base_signal"],
                        "base_position": fusion["base_position"],
                    },
                    "ai_safety": risk_payload,
                    "fusion": {
                        "multiplier": fusion["multiplier"],
                        "ai_safety_enabled": fusion["ai_safety_enabled"],
                        "ai_risk_adjusted": fusion["ai_risk_adjusted"],
                        "policy_note": fusion["policy_note"],
                    },
                },
                "message": f"预设场景模式（scenario={chosen_key}）：{sc['title']}",
            }
        )

    # ------------------------------------------------------------------ replay 模式（严格真实历史，绝不静默降级）
    dp = _get_provider(provider)
    pit_news = dp.get_pit_news(sym, dt, lookback_days=7, limit=20)
    if ai_risk_override is None and member_a_fn is None:
        risk_payload, trusted_runtime, trusted_news_pit = call_trusted_member_a_replay(
            sym,
            pit_news.get("items", []),
            dt,
        )
    else:
        risk_payload = get_risk_analysis(
            sym,
            news=pit_news.get("items", []),
            analysis_date=dt,
            data_mode="replay",
            ai_risk_override=ai_risk_override,
            member_a_fn=member_a_fn,
        )
        trusted_runtime = False
        trusted_news_pit = False

    return replay_historical_decision(
        sym,
        dt,
        enable_ai_safety=enable_ai_safety,
        ai_risk_result=risk_payload,
        prefer_legacy_csv=prefer_legacy_csv,
        provider=dp,
        fusion_config=fusion_config,
        trusted_member_a_runtime=trusted_runtime,
        trusted_input_news_pit_ok=trusted_news_pit,
    )


# =====================================================================
# 接口 3：三组策略对照回测接口
# =====================================================================


def get_backtest(
    symbol: str = "MSFT",
    start_date: str = "2023-08-01",
    end_date: str = "2023-10-31",
    data_mode: str = "mock",
    *,
    initial_cash: float = 100_000.0,
    commission_rate: float = 0.001,
    slippage_rate: float = 0.001,
    stop_loss_pct: float = 0.08,
    prefer_legacy_csv: bool = False,
    ai_risk_schedule: Optional[Dict[str, Dict[str, Any]]] = None,
    ai_risk_resolver: Optional[Callable[[str, str], Dict[str, Any]]] = None,
    ai_safety_risk_source: Optional[str] = None,
    is_formal_ai_safety_experiment: bool = False,
    provider: Optional[HistoricalDataProvider] = None,
    fusion_config: Optional[RiskFusionConfig] = None,
) -> Dict[str, Any]:
    """统一三组策略对照回测入口（策略 A 原始 / 策略 B +传统风控 / 策略 C +AI安全风控）。

    数据模式语义：
      - mock / scenario：在真实历史行情上注入明确标注的模拟风险序列（用于接口联调/功能演示，
        严格标注 is_formal_ai_safety_experiment=False，绝不冒充正式真实 AI 安全实验）。
      - replay：绝不自动注入模拟风险序列！仅当外部显式传入可追溯 PIT `ai_risk_schedule` /
        `ai_risk_resolver` 或成员 A 的 `ai_safety_engine` 已就绪时触发 C 组真实干预；
        若成员 A 未就绪且未注入，则 C 组风险等级按 `unknown` 处理并明确提示当前为阻塞状态。
      - live：本轮未启用，返回 unavailable。
    """
    mode, mode_err = validate_data_mode(data_mode)
    sym, sym_err = validate_symbol(symbol)
    s_dt, s_err = validate_date(start_date)
    e_dt, e_err = validate_date(end_date)

    if mode_err or not mode:
        return to_json_safe(
            {"schema_version": SCHEMA_VERSION, "status": "error", "data_mode": str(data_mode), "message": mode_err}
        )
    if sym_err or not sym:
        return to_json_safe(
            {"schema_version": SCHEMA_VERSION, "status": "error", "data_mode": mode, "message": sym_err}
        )
    if s_err or e_err or not s_dt or not e_dt:
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "error",
                "data_mode": mode,
                "symbol": sym,
                "message": s_err or e_err,
            }
        )
    if mode == "live":
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "unavailable",
                "data_mode": "live",
                "symbol": sym,
                "message": "live 在线模式本轮未启用，请使用 replay / scenario / mock 模式。",
            }
        )

    dp = _get_provider(provider)
    cfg = BacktestConfig(
        initial_cash=float(initial_cash),
        commission_rate=float(commission_rate),
        slippage_rate=float(slippage_rate),
        stop_loss_pct=float(stop_loss_pct),
        prefer_legacy_csv=bool(prefer_legacy_csv),
    )

    eff_schedule = ai_risk_schedule
    eff_resolver = ai_risk_resolver
    eff_source = ai_safety_risk_source
    eff_formal = bool(is_formal_ai_safety_experiment)
    internal_runner: Optional[_TrustedInternalRiskRunner] = None

    if mode in ("mock", "scenario"):
        if eff_schedule is None and eff_resolver is None:
            eff_schedule = build_simulated_backtest_risk_schedule(sym)
            eff_source = eff_source or f"simulated_risk_series_{mode}"
        else:
            eff_source = eff_source or f"custom_injected_{mode}"
        # mock / scenario 无条件禁止标记为正式实验
        eff_formal = False
    else:
        # replay 模式：严格按调用路径隔离外部测试注入与程序内部真实成员 A 调用路径
        if eff_schedule is None and eff_resolver is None:
            readiness = check_integration_readiness(dp)
            if readiness["member_a_ai_safety_engine"]["analyze_ai_risk_available"]:
                internal_runner = _TrustedInternalRiskRunner(
                    lambda s, d: call_trusted_member_a_replay(
                        s,
                        dp.get_pit_news(s, d, lookback_days=7, limit=20).get("items", []),
                        d,
                    )
                )
                eff_source = eff_source or "member_a_ai_safety_engine"
            else:
                eff_resolver = lambda s, d: {
                    "status": "unavailable",
                    "risk_level": "unknown",
                    "assessment": "成员 A 的 ai_safety_engine 尚未合并，replay 模式不注入模拟风险。",
                }
                eff_source = eff_source or "ai_safety_engine_unavailable_replay_no_fallback"
        else:
            eff_source = eff_source or "external_pit_risk_series"

    return run_three_strategy_backtest(
        sym,
        s_dt,
        e_dt,
        provider=dp,
        config=cfg,
        fusion_config=fusion_config,
        ai_risk_schedule=eff_schedule,
        ai_risk_resolver=eff_resolver,
        ai_safety_risk_source=eff_source,
        is_formal_ai_safety_experiment=eff_formal,
        data_mode=mode,
        _trusted_internal_runner=internal_runner,
    )


__all__ = [
    "get_trading_decision",
    "get_risk_analysis",
    "get_backtest",
    "check_integration_readiness",
]
