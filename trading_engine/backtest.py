"""T5/T6.3 三组策略对照回测引擎（调用路径来源资格 + 完整真实交易日历 + 统一风险校验 + 拆股/分红公司行动）。

三组公平对照策略（统一股票池、区间、初始资金、佣金、滑点、公司行动与基础信号源）：
  - 策略 A（strategy_a）：原始五智能体交易决策（无传统风控，无 AI 安全风控）
  - 策略 B（strategy_b）：原始多智能体 + 传统风险管理（Regime/VaR/回撤/止损）
  - 策略 C（strategy_c）：原始多智能体 + 传统风险管理 + AI 安全风险管理

T6.3 核心加固：
  - P0-1：正式实验来源资格严格按调用路径判定——调用方传入的 ai_risk_schedule 与
          ai_risk_resolver 统一视为外部测试来源（绝不信任字典中 _runtime_audit）；
          仅程序内部真实成员 A 调用路径（_TrustedInternalRiskRunner）可获正式科研资格；
  - P0-2：输入新闻双时间严格审计（available_at 与 known_at 分别校验并取保守时间）；
  - P0-3：完整交易日历由真实 OHLCV 行情决定；智能体单日执行失败绝不删除交易日，
          前一日待执行订单、拆股、分红、收盘估值及独立止损照常运行，失败日计入覆盖率分母并取消正式资格；
          缺少执行所需真实行情时返回明确 unavailable，绝不伪造成交或静默跨日；
  - P1：事件状态与可信性语义一致性检查（is_ai_event=False / abstained / unrelated 冲突降级 unknown）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .data_provider import HistoricalDataProvider
from .engine import run_five_agent_pipeline
from .risk_fusion import RiskFusionConfig, fuse_ai_safety_risk
from .risk_validation import validate_risk_record
from .schemas import (
    SCHEMA_VERSION,
    clamp_position,
    to_json_safe,
    validate_date,
    validate_symbol,
)


@dataclass(frozen=True)
class BacktestConfig:
    """统一回测实验协议参数（三组策略严格共享）。"""

    initial_cash: float = 100_000.0
    commission_rate: float = 0.001   # 单边 10 bps
    slippage_rate: float = 0.001     # 单边 10 bps
    stop_loss_pct: float = 0.08      # 策略 B/C 传统止损线（8%，相对拆股调整后的持仓均价）
    allow_fractional_shares: bool = False
    prefer_legacy_csv: bool = False
    lookback_days: int = 120
    news_lookback_days: int = 7


class _TrustedInternalRiskRunner:
    """程序内部真实成员 A 调用路径包装器（仅供 integration.service 内部构造）。

    调用方传入的外部 ai_risk_schedule / ai_risk_resolver 绝不经过此包装器，
    因此外部测试来源与程序内部真实成员 A 路径在调用链层面彻底隔离。
    """

    __slots__ = ("_fn",)

    def __init__(self, fn: Callable[[str, str], tuple[Dict[str, Any], bool, bool]]):
        self._fn = fn

    def run(self, symbol: str, analysis_date: str) -> tuple[Dict[str, Any], bool, bool]:
        return self._fn(symbol, analysis_date)


def _calc_buy_qty_and_notional(
    cash: float,
    pos_pct: float,
    open_px: float,
    config: BacktestConfig,
) -> tuple[float, float, float, float]:
    """按统一规则计算目标买入仓位在当日开盘的 (qty, notional, commission, slippage_cost)。"""
    if pos_pct <= 0.0 or cash <= 0.0 or open_px <= 0.0:
        return 0.0, 0.0, 0.0, 0.0
    exec_px = open_px * (1.0 + config.slippage_rate)
    target_budget = cash * (pos_pct / 100.0)
    max_notional = target_budget / (1.0 + config.commission_rate)
    if config.allow_fractional_shares:
        qty = max_notional / exec_px
    else:
        qty = float(int(max_notional // exec_px))
    if qty <= 0.0:
        return 0.0, 0.0, 0.0, 0.0
    notional = qty * exec_px
    commission = notional * config.commission_rate
    slippage_cost = qty * (exec_px - open_px)
    if notional + commission > cash + 1e-9:
        return 0.0, 0.0, 0.0, 0.0
    return qty, notional, commission, slippage_cost


def _compute_metrics(
    equity_curve: List[Dict[str, Any]],
    trades: List[Dict[str, Any]],
    corporate_actions: List[Dict[str, Any]],
    initial_cash: float,
    ai_stats: Dict[str, Any],
    position_adjustments: int,
) -> Dict[str, Any]:
    """根据每日净值序列、成交、公司行动与 AI 执行影响明细计算全部核心评价指标。"""
    total_dividends = sum(
        float(ca.get("cash_received", 0.0))
        for ca in corporate_actions
        if ca.get("type") == "dividend"
    )
    split_count = sum(1 for ca in corporate_actions if ca.get("type") == "split")

    ai_decision_adj = int(ai_stats["ai_decision_adjustments"])
    exec_opps = int(ai_stats["executable_ai_adjustments"])
    actual_exec_impacts = int(ai_stats["actual_execution_impact_count"])
    blocked_buys = int(ai_stats["blocked_planned_buys"])
    notional_reduction = round(float(ai_stats["buy_notional_reduction"]), 2)
    unexec_end = int(ai_stats["unexecuted_due_to_end_of_backtest"])
    unexec_sl = int(ai_stats["unexecuted_due_to_stop_loss"])
    unexec_cash = int(ai_stats["unexecuted_due_to_cash_constraint"])

    common_ai_fields = {
        "ai_safety_interventions": ai_decision_adj,  # 向后兼容字段（= 决策调整次数）
        "ai_decision_adjustments": ai_decision_adj,
        "executable_ai_adjustments": exec_opps,
        "actual_execution_impact_count": actual_exec_impacts,
        "blocked_planned_buys": blocked_buys,
        "buy_notional_reduction": notional_reduction,
        "unexecuted_due_to_end_of_backtest": unexec_end,
        "unexecuted_due_to_stop_loss": unexec_sl,
        "unexecuted_due_to_cash_constraint": unexec_cash,
        "position_adjustments": int(position_adjustments),
        "total_dividends_received": round(total_dividends, 2),
        "split_adjustments_applied": split_count,
    }

    if not equity_curve:
        return {
            "initial_cash": initial_cash,
            "final_equity": initial_cash,
            "cumulative_return": 0.0,
            "annualized_return": None,
            "max_drawdown": 0.0,
            "sharpe_ratio": None,
            "trade_count": 0,
            "buy_count": 0,
            "sell_count": 0,
            "total_traded_notional": 0.0,
            "avg_trade_size": 0.0,
            "total_commission": 0.0,
            "total_slippage_cost": 0.0,
            "n_trading_days": 0,
            **common_ai_fields,
        }

    equities = np.array([float(x["equity"]) for x in equity_curve], dtype=float)
    final_eq = float(equities[-1])
    cum_ret = (final_eq / initial_cash) - 1.0 if initial_cash > 0 else 0.0

    peaks = np.maximum.accumulate(equities)
    drawdowns = np.where(peaks > 0, equities / peaks - 1.0, 0.0)
    max_dd = float(np.min(drawdowns)) if len(drawdowns) else 0.0

    n_days = len(equities)
    ann_ret: Optional[float] = None
    sharpe: Optional[float] = None
    if n_days >= 2:
        daily_rets = equities[1:] / np.maximum(equities[:-1], 1e-12) - 1.0
        if n_days >= 20 and final_eq > 0 and initial_cash > 0:
            ann_ret = float((final_eq / initial_cash) ** (252.0 / (n_days - 1)) - 1.0)
        std = float(np.std(daily_rets, ddof=1)) if len(daily_rets) >= 2 else 0.0
        if std > 1e-12:
            sharpe = float((np.mean(daily_rets) / std) * math.sqrt(252.0))
        else:
            sharpe = 0.0

    buy_trades = [t for t in trades if t["side"] == "BUY"]
    sell_trades = [t for t in trades if t["side"] == "SELL"]
    total_notional = sum(float(t["notional"]) for t in trades)
    avg_size = total_notional / len(trades) if trades else 0.0
    total_comm = sum(float(t["commission"]) for t in trades)
    total_slip = sum(float(t["slippage_cost"]) for t in trades)

    return {
        "initial_cash": round(initial_cash, 2),
        "final_equity": round(final_eq, 2),
        "cumulative_return": round(cum_ret, 6),
        "annualized_return": round(ann_ret, 6) if ann_ret is not None else None,
        "max_drawdown": round(max_dd, 6),
        "sharpe_ratio": round(sharpe, 4) if sharpe is not None else None,
        "trade_count": len(trades),
        "buy_count": len(buy_trades),
        "sell_count": len(sell_trades),
        "total_traded_notional": round(total_notional, 2),
        "avg_trade_size": round(avg_size, 2),
        "total_commission": round(total_comm, 2),
        "total_slippage_cost": round(total_slip, 2),
        "n_trading_days": int(n_days),
        **common_ai_fields,
    }


def _simulate_single_strategy(
    *,
    strategy_id: str,
    strategy_name: str,
    symbol: str,
    bars: List[Dict[str, Any]],
    daily_decisions: List[Dict[str, Any]],
    config: BacktestConfig,
    enable_stop_loss: bool,
) -> Dict[str, Any]:
    """单股确定性逐日回测引擎（开盘前公司行动 → T+1 开盘成交与执行影响核算 → 收盘估值 → 收盘信号）。"""
    cash = float(config.initial_cash)
    shares = 0.0
    avg_cost = 0.0
    peak_equity = float(config.initial_cash)

    pending_order: Optional[Dict[str, Any]] = None
    pending_ai_impact_check: Optional[Dict[str, Any]] = None
    equity_curve: List[Dict[str, Any]] = []
    trades: List[Dict[str, Any]] = []
    corporate_actions: List[Dict[str, Any]] = []

    ai_stats: Dict[str, Any] = {
        "ai_decision_adjustments": 0,
        "executable_ai_adjustments": 0,
        "actual_execution_impact_count": 0,
        "blocked_planned_buys": 0,
        "buy_notional_reduction": 0.0,
        "unexecuted_due_to_end_of_backtest": 0,
        "unexecuted_due_to_stop_loss": 0,
        "unexecuted_due_to_cash_constraint": 0,
    }
    position_adjustments = 0

    dec_by_date = {d["signal_date"]: d for d in daily_decisions}
    n_bars = len(bars)

    for idx, bar in enumerate(bars):
        dt = bar["date"]
        open_px = float(bar["open"])
        close_px = float(bar["close"])
        split_factor = float(bar.get("split_factor", 1.0) or 1.0)
        div_cash = float(bar.get("div_cash", 0.0) or 0.0)

        # 0a. 开盘前公司行动：股票拆分（调整拆股前已有持仓股数与平均持仓成本）
        if split_factor > 0.0 and abs(split_factor - 1.0) > 1e-12 and shares > 0.0:
            shares_before = shares
            avg_cost_before = avg_cost
            shares = shares * split_factor
            avg_cost = avg_cost / split_factor if avg_cost > 0.0 else 0.0
            corporate_actions.append(
                {
                    "type": "split",
                    "symbol": symbol,
                    "date": dt,
                    "split_factor": round(split_factor, 6),
                    "shares_before": round(shares_before, 6),
                    "shares_after": round(shares, 6),
                    "avg_cost_before": round(avg_cost_before, 6),
                    "avg_cost_after": round(avg_cost, 6),
                }
            )

        # 0b. 开盘前公司行动：除息日现金分红计入现金账户
        if div_cash > 0.0 and shares > 0.0:
            cash_received = shares * div_cash
            cash += cash_received
            corporate_actions.append(
                {
                    "type": "dividend",
                    "symbol": symbol,
                    "date": dt,
                    "div_cash": round(div_cash, 6),
                    "shares": round(shares, 6),
                    "cash_received": round(cash_received, 4),
                }
            )

        # 0c. 核算上一交易日 AI 调整在当日开盘的假设基础买入规模（供 P1-4 精确区分实际执行影响）
        hypothetical_base_notional = 0.0
        if pending_ai_impact_check is not None and open_px > 0:
            if (
                pending_ai_impact_check["base_signal"] == "BUY"
                and pending_ai_impact_check["base_position"] > 0
            ):
                _, hypothetical_base_notional, _, _ = _calc_buy_qty_and_notional(
                    cash,
                    pending_ai_impact_check["base_position"],
                    open_px,
                    config,
                )

        # 1. T+1 开盘执行上一交易日收盘后生成的待执行订单
        actual_buy_notional_today = 0.0
        if pending_order is not None and open_px > 0:
            side = pending_order["signal"]
            pos_pct = clamp_position(pending_order["position"])
            signal_date = pending_order["signal_date"]
            assert signal_date < dt, f"PIT 执行顺序违规: signal_date={signal_date} >= exec_date={dt}"

            if side == "BUY" and pos_pct > 0 and cash > 0:
                qty, notional, commission, slippage_cost = _calc_buy_qty_and_notional(
                    cash, pos_pct, open_px, config
                )
                if qty > 0:
                    exec_px = open_px * (1.0 + config.slippage_rate)
                    new_total_shares = shares + qty
                    avg_cost = (
                        (shares * avg_cost + notional) / new_total_shares
                        if new_total_shares > 0
                        else exec_px
                    )
                    shares = new_total_shares
                    cash = max(0.0, cash - (notional + commission))
                    actual_buy_notional_today = notional
                    trades.append(
                        {
                            "symbol": symbol,
                            "signal_date": signal_date,
                            "execution_date": dt,
                            "side": "BUY",
                            "qty": round(qty, 4),
                            "open_price": round(open_px, 4),
                            "execution_price": round(exec_px, 4),
                            "notional": round(notional, 2),
                            "commission": round(commission, 2),
                            "slippage_cost": round(slippage_cost, 2),
                            "planned_position_pct": round(pos_pct, 2),
                            "base_position_pct": round(pending_order["base_position"], 2),
                            "original_position_pct": round(pending_order["original_position"], 2),
                            "risk_level": pending_order["risk_level"],
                            "ai_risk_adjusted": pending_order["ai_risk_adjusted"],
                            "is_stop_loss": pending_order["is_stop_loss"],
                            "reason": pending_order["reason"],
                        }
                    )

            elif side == "SELL" and pos_pct > 0 and shares > 0:
                exec_px = open_px * (1.0 - config.slippage_rate)
                frac = 1.0 if pending_order["is_stop_loss"] else (pos_pct / 100.0)
                if config.allow_fractional_shares:
                    qty = min(shares, shares * frac)
                else:
                    if frac >= 1.0 - 1e-9:
                        qty = shares
                    else:
                        qty = float(min(int(shares), max(1, int(round(shares * frac)))))

                if qty > 0:
                    notional = qty * exec_px
                    commission = notional * config.commission_rate
                    slippage_cost = qty * (open_px - exec_px)
                    cash += max(0.0, notional - commission)
                    shares = max(0.0, shares - qty)
                    if shares <= 1e-9:
                        shares = 0.0
                        avg_cost = 0.0
                    trades.append(
                        {
                            "symbol": symbol,
                            "signal_date": signal_date,
                            "execution_date": dt,
                            "side": "SELL",
                            "qty": round(qty, 4),
                            "open_price": round(open_px, 4),
                            "execution_price": round(exec_px, 4),
                            "notional": round(notional, 2),
                            "commission": round(commission, 2),
                            "slippage_cost": round(slippage_cost, 2),
                            "planned_position_pct": round(100.0 if pending_order["is_stop_loss"] else pos_pct, 2),
                            "base_position_pct": round(pending_order["base_position"], 2),
                            "original_position_pct": round(pending_order["original_position"], 2),
                            "risk_level": pending_order["risk_level"],
                            "ai_risk_adjusted": pending_order["ai_risk_adjusted"],
                            "is_stop_loss": pending_order["is_stop_loss"],
                            "reason": pending_order["reason"],
                        }
                    )

            pending_order = None

        # 1b. 完成对上一交易日 AI 调整在当日开盘的实际执行影响归因
        if pending_ai_impact_check is not None:
            chk = pending_ai_impact_check
            if hypothetical_base_notional > 0.0:
                if chk["final_signal"] != "BUY" or chk["final_position"] <= 0.0:
                    ai_stats["blocked_planned_buys"] += 1
                    ai_stats["actual_execution_impact_count"] += 1
                    ai_stats["buy_notional_reduction"] += hypothetical_base_notional
                elif actual_buy_notional_today < hypothetical_base_notional - 1e-6:
                    ai_stats["actual_execution_impact_count"] += 1
                    ai_stats["buy_notional_reduction"] += (
                        hypothetical_base_notional - actual_buy_notional_today
                    )
                else:
                    ai_stats["unexecuted_due_to_cash_constraint"] += 1
            else:
                ai_stats["unexecuted_due_to_cash_constraint"] += 1
            pending_ai_impact_check = None

        # 2. 当日收盘市值估值
        position_value = shares * close_px
        equity = cash + position_value
        if equity > peak_equity:
            peak_equity = equity
        dd = (equity / peak_equity - 1.0) if peak_equity > 0 else 0.0
        equity_curve.append(
            {
                "date": dt,
                "close": round(close_px, 4),
                "split_factor": round(split_factor, 6),
                "div_cash": round(div_cash, 6),
                "cash": round(cash, 2),
                "shares": round(shares, 4),
                "avg_cost": round(avg_cost, 4),
                "position_value": round(position_value, 2),
                "equity": round(equity, 2),
                "nav": round(equity / config.initial_cash, 6),
                "drawdown": round(dd, 6),
            }
        )

        # 3. 当日收盘后形成下一交易日开盘待执行订单（含止损独立检查与可执行性统计）
        dec = dec_by_date.get(dt)
        if dec is not None:
            sig = dec["final_signal"]
            pos = float(dec["final_position"])
            ai_adj = bool(dec.get("ai_risk_adjusted", False))
            is_sl = False
            reason = dec.get("summary_reason", "")
            has_next_day = idx < (n_bars - 1)

            if enable_stop_loss and shares > 0 and avg_cost > 0:
                unrealized_ret = (close_px - avg_cost) / avg_cost
                if unrealized_ret <= -abs(config.stop_loss_pct):
                    sig = "SELL"
                    pos = 100.0
                    is_sl = True
                    reason = (
                        f"触发传统止损线（浮亏 {unrealized_ret*100:.2f}% <= -{config.stop_loss_pct*100:.1f}%），"
                        "止损卖出独立执行，不受 AI 安全风险阻断。"
                    )

            if ai_adj:
                ai_stats["ai_decision_adjustments"] += 1
                if is_sl:
                    ai_stats["unexecuted_due_to_stop_loss"] += 1
                elif not has_next_day:
                    ai_stats["unexecuted_due_to_end_of_backtest"] += 1
                else:
                    ai_stats["executable_ai_adjustments"] += 1
                    pending_ai_impact_check = {
                        "signal_date": dt,
                        "base_signal": dec.get("base_signal", "BUY"),
                        "base_position": float(dec.get("base_position", pos)),
                        "final_signal": sig,
                        "final_position": pos,
                    }

            if dec.get("position_adjusted"):
                position_adjustments += 1

            if sig in ("BUY", "SELL") and pos > 0 and has_next_day:
                pending_order = {
                    "signal_date": dt,
                    "signal": sig,
                    "position": pos,
                    "base_position": float(dec.get("base_position", pos)),
                    "original_position": float(dec.get("original_position", pos)),
                    "risk_level": dec.get("risk_level", "none"),
                    "ai_risk_adjusted": ai_adj and not is_sl,
                    "is_stop_loss": is_sl,
                    "reason": reason,
                }

    metrics = _compute_metrics(
        equity_curve,
        trades,
        corporate_actions,
        config.initial_cash,
        ai_stats,
        position_adjustments,
    )
    return {
        "strategy_id": strategy_id,
        "strategy_name": strategy_name,
        "metrics": metrics,
        "equity_curve": equity_curve,
        "trades": trades,
        "corporate_actions": corporate_actions,
    }


def _compare_pair(target: Dict[str, Any], baseline: Dict[str, Any]) -> Dict[str, Any]:
    tm = target["metrics"]
    bm = baseline["metrics"]

    def _diff(k: str) -> Optional[float]:
        tv, bv = tm.get(k), bm.get(k)
        if tv is None or bv is None:
            return None
        return round(float(tv) - float(bv), 6)

    base_notional = float(bm.get("total_traded_notional") or 0.0)
    targ_notional = float(tm.get("total_traded_notional") or 0.0)
    notional_pct = (
        round((targ_notional - base_notional) / base_notional, 6)
        if base_notional > 0
        else None
    )

    return {
        "delta_cumulative_return": _diff("cumulative_return"),
        "delta_annualized_return": _diff("annualized_return"),
        "delta_max_drawdown": _diff("max_drawdown"),
        "delta_sharpe_ratio": _diff("sharpe_ratio"),
        "delta_trade_count": int(tm["trade_count"]) - int(bm["trade_count"]),
        "delta_total_traded_notional": round(targ_notional - base_notional, 2),
        "traded_notional_change_pct": notional_pct,
        "delta_avg_trade_size": round(
            float(tm["avg_trade_size"]) - float(bm["avg_trade_size"]), 2
        ),
        "ai_safety_interventions": int(tm["ai_safety_interventions"]),
        "ai_decision_adjustments": int(tm["ai_decision_adjustments"]),
        "executable_ai_adjustments": int(tm["executable_ai_adjustments"]),
        "actual_execution_impact_count": int(tm["actual_execution_impact_count"]),
        "blocked_planned_buys": int(tm["blocked_planned_buys"]),
        "buy_notional_reduction": float(tm["buy_notional_reduction"]),
    }


def run_three_strategy_backtest(
    symbol: str,
    start_date: str,
    end_date: str,
    *,
    provider: Optional[HistoricalDataProvider] = None,
    config: Optional[BacktestConfig] = None,
    fusion_config: Optional[RiskFusionConfig] = None,
    ai_risk_schedule: Optional[Dict[str, Dict[str, Any]]] = None,
    ai_risk_resolver: Optional[Callable[[str, str], Dict[str, Any]]] = None,
    ai_safety_risk_source: str = "unconfigured",
    is_formal_ai_safety_experiment: bool = False,  # 仅保留参数兼容，禁止调用方借此绕过资质审核
    data_mode: str = "replay",
    _trusted_internal_runner: Optional[_TrustedInternalRiskRunner] = None,
) -> Dict[str, Any]:
    """在统一条件下执行 A / B / C 三组策略对照回测，并与 replay.py 共用统一风险校验器。"""
    cfg = config or BacktestConfig()
    dp = provider or HistoricalDataProvider()

    sym, sym_err = validate_symbol(symbol)
    if sym_err or not sym:
        return to_json_safe(
            {"schema_version": SCHEMA_VERSION, "status": "error", "data_mode": data_mode, "message": sym_err}
        )
    s_dt, s_err = validate_date(start_date)
    e_dt, e_err = validate_date(end_date)
    if s_err or e_err or not s_dt or not e_dt or s_dt >= e_dt:
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "error",
                "data_mode": data_mode,
                "symbol": sym,
                "message": s_err or e_err or f"回测区间非法：{start_date} .. {end_date}",
            }
        )

    dates = dp.list_available_dates(sym, start_date=s_dt, end_date=e_dt)
    if len(dates) < 5:
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "unavailable",
                "data_mode": data_mode,
                "symbol": sym,
                "start_date": s_dt,
                "end_date": e_dt,
                "message": f"{sym} 在 {s_dt}..{e_dt} 可用交易日不足（仅 {len(dates)} 天，至少需要 5 天）。",
            }
        )

    # P0-3：交易日历严格由真实 OHLCV 行情决定；缺失或异常执行行情直接返回 unavailable，拒绝伪造成交或静默跨日
    bars: List[Dict[str, Any]] = []
    missing_market_dates: List[str] = []
    for dt in dates:
        ohlcv_probe = dp.get_ohlcv_window(sym, dt, lookback_days=1, require_exact_date=True)
        if not ohlcv_probe.get("available") or not isinstance(ohlcv_probe.get("bar"), dict):
            missing_market_dates.append(dt)
            continue
        bar_raw = ohlcv_probe["bar"]
        try:
            open_v = float(bar_raw["open"])
            close_v = float(bar_raw["close"])
            high_v = float(bar_raw.get("high", close_v))
            low_v = float(bar_raw.get("low", close_v))
        except (KeyError, TypeError, ValueError):
            missing_market_dates.append(dt)
            continue
        if (
            not math.isfinite(open_v)
            or not math.isfinite(close_v)
            or open_v <= 0.0
            or close_v <= 0.0
        ):
            missing_market_dates.append(dt)
            continue
        bars.append(
            {
                "date": dt,
                "open": open_v,
                "high": high_v if math.isfinite(high_v) else close_v,
                "low": low_v if math.isfinite(low_v) else close_v,
                "close": close_v,
                "volume": int(bar_raw.get("volume", 0) or 0),
                "split_factor": float(bar_raw.get("split_factor", 1.0) or 1.0),
                "div_cash": float(bar_raw.get("div_cash", 0.0) or 0.0),
            }
        )

    if missing_market_dates:
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "unavailable",
                "data_mode": data_mode,
                "symbol": sym,
                "start_date": s_dt,
                "end_date": e_dt,
                "missing_market_dates": missing_market_dates,
                "message": (
                    f"{sym} 在 {s_dt}..{e_dt} 缺少执行所需的真实 OHLC 行情"
                    f"（缺失/异常 {len(missing_market_dates)} 天：{', '.join(missing_market_dates[:5])}），"
                    "拒绝伪造成交或静默跨日。"
                ),
            }
        )

    # P0-1：按实际调用路径判定风险来源（外部传入 schedule/resolver 统一视为外部测试来源，绝不获正式科研资格）
    if ai_risk_resolver is not None:
        risk_provenance = "external_resolver"
        use_internal_runner = False
    elif ai_risk_schedule is not None:
        risk_provenance = "external_schedule"
        use_internal_runner = False
    elif isinstance(_trusted_internal_runner, _TrustedInternalRiskRunner):
        risk_provenance = "internal_member_a_runtime"
        use_internal_runner = True
    else:
        risk_provenance = "unconfigured"
        use_internal_runner = False

    decisions_a: List[Dict[str, Any]] = []
    decisions_b: List[Dict[str, Any]] = []
    decisions_c: List[Dict[str, Any]] = []
    pipeline_failures: List[Dict[str, str]] = []

    market_and_news_pit_verified = True
    validation_violations: List[str] = []
    time_violations: List[str] = []
    time_proof_limitations: List[str] = []

    valid_risk_days = 0
    actionable_risk_days = 0
    none_days = 0
    unknown_days = 0
    abstained_days = 0
    unavailable_or_error_days = 0
    uncovered_days = 0
    validation_rejected_days = 0
    formal_source_days = 0

    for bar in bars:
        dt = bar["date"]
        try:
            pipe = run_five_agent_pipeline(
                sym,
                dt,
                provider=dp,
                enable_traditional_risk=True,
                prefer_legacy_csv=cfg.prefer_legacy_csv,
                lookback_days=cfg.lookback_days,
                news_lookback_days=cfg.news_lookback_days,
            )
        except Exception as exc:
            pipe = {
                "status": "error",
                "message": f"五智能体执行异常: {exc}",
            }

        if not isinstance(pipe, dict) or pipe.get("status") != "ok":
            fail_reason = (
                str(pipe.get("message") or f"status={pipe.get('status')!r}")
                if isinstance(pipe, dict)
                else f"非字典返回 ({type(pipe).__name__})"
            )
            pipeline_failures.append({"date": dt, "reason": fail_reason})
            # P0-3：智能体执行失败不删除真实交易日，保留在完整交易日历中；
            # 当日保守暂停新开仓（HOLD 0%），前一日待执行订单/拆股/分红/收盘估值/独立止损均照常执行；
            # 失败日期计入覆盖率分母并取消正式实验资格。
            uncovered_days += 1
            unknown_days += 1
            fail_summary = f"五智能体执行失败（{fail_reason}），保守暂停当日新订单（独立止损照常保留）"
            for target_list in (decisions_a, decisions_b, decisions_c):
                target_list.append(
                    {
                        "signal_date": dt,
                        "final_signal": "HOLD",
                        "final_position": 0.0,
                        "original_position": 0.0,
                        "base_signal": "HOLD",
                        "base_position": 0.0,
                        "risk_level": "unknown",
                        "ai_risk_adjusted": False,
                        "position_adjusted": False,
                        "pipeline_failed": True,
                        "summary_reason": fail_summary,
                    }
                )
            continue

        if not (pipe.get("pit_check") or {}).get("passed", False):
            market_and_news_pit_verified = False

        orig_sig = pipe["original_signal"]
        orig_pos = float(pipe["original_position"])
        base_sig = pipe["base_signal"]
        base_pos = float(pipe["base_position"])
        trad_adj = bool(pipe["traditional_risk_adjusted"])

        decisions_a.append(
            {
                "signal_date": dt,
                "final_signal": orig_sig,
                "final_position": orig_pos,
                "original_position": orig_pos,
                "base_signal": orig_sig,
                "base_position": orig_pos,
                "risk_level": "none",
                "ai_risk_adjusted": False,
                "position_adjusted": False,
                "summary_reason": f"策略 A 原始决策：{orig_sig} ({orig_pos:.1f}%)",
            }
        )

        decisions_b.append(
            {
                "signal_date": dt,
                "final_signal": base_sig,
                "final_position": base_pos,
                "original_position": orig_pos,
                "base_signal": base_sig,
                "base_position": base_pos,
                "risk_level": "none",
                "ai_risk_adjusted": False,
                "position_adjusted": trad_adj,
                "summary_reason": f"策略 B 传统风控后：{base_sig} ({base_pos:.1f}%)",
            }
        )

        # 策略 C：获取当日原始风险并经统一验证器严格校验（缺失日期传 None -> uncovered）
        raw_risk_item: Optional[Dict[str, Any]] = None
        trusted_runtime_day = False
        trusted_news_pit_day = False
        if use_internal_runner and _trusted_internal_runner is not None:
            try:
                raw_risk_item, trusted_runtime_day, trusted_news_pit_day = _trusted_internal_runner.run(sym, dt)
            except Exception as exc:
                raw_risk_item = {
                    "status": "error",
                    "risk_level": "unknown",
                    "symbol": sym,
                    "analysis_date": dt,
                    "data_mode": data_mode,
                    "message": f"内部成员 A 风险分析器异常: {exc}",
                }
                trusted_runtime_day = False
                trusted_news_pit_day = False
        elif ai_risk_resolver is not None:
            try:
                raw_risk_item = ai_risk_resolver(sym, dt)
            except Exception as exc:
                raw_risk_item = {
                    "status": "error",
                    "risk_level": "unknown",
                    "symbol": sym,
                    "analysis_date": dt,
                    "data_mode": data_mode,
                    "message": f"风险分析器异常: {exc}",
                }
        elif ai_risk_schedule is not None and dt in ai_risk_schedule:
            raw_risk_item = ai_risk_schedule[dt]

        feat_as_of = dp.get_feature_as_of(dt)
        val = validate_risk_record(
            raw_risk_item,
            expected_symbol=sym,
            signal_date=dt,
            feature_as_of=feat_as_of,
            expected_data_mode=data_mode,
            trusted_member_a_runtime=trusted_runtime_day,
            trusted_input_news_pit_ok=trusted_news_pit_day,
        )

        cat = val["category"]
        if cat == "uncovered":
            uncovered_days += 1
            unknown_days += 1
        elif cat == "valid_actionable":
            valid_risk_days += 1
            actionable_risk_days += 1
        elif cat == "valid_none":
            valid_risk_days += 1
            none_days += 1
        elif cat == "abstained":
            abstained_days += 1
            unknown_days += 1
        elif cat == "unavailable_or_error":
            unavailable_or_error_days += 1
            unknown_days += 1
        elif cat == "validation_rejected":
            validation_rejected_days += 1
            unknown_days += 1
        else:
            unknown_days += 1

        if val["formal_source_verified"]:
            formal_source_days += 1
        if val["violations"]:
            validation_violations.extend(val["violations"])
        if val.get("time_violations"):
            time_violations.extend(val["time_violations"])
        elif val["time_violation"]:
            time_violations.extend(val["violations"])
        if val["time_proof_limitations"]:
            time_proof_limitations.extend(val["time_proof_limitations"])

        fused = fuse_ai_safety_risk(
            original_signal=orig_sig,
            base_signal=base_sig,
            original_position=orig_pos,
            base_position=base_pos,
            risk_level=val["effective_risk_level"],
            ai_risk_analysis=val["adopted_risk_item"],
            enable_ai_safety=True,
            is_stop_loss=bool(pipe.get("is_stop_loss", False)),
            config=fusion_config,
        )
        decisions_c.append(
            {
                "signal_date": dt,
                "final_signal": fused["final_signal"],
                "final_position": fused["final_position"],
                "original_position": orig_pos,
                "base_signal": base_sig,
                "base_position": base_pos,
                "risk_level": fused["risk_level"],
                "ai_risk_adjusted": fused["ai_risk_adjusted"],
                "position_adjusted": fused["risk_adjusted"],
                "summary_reason": "; ".join(fused["reason"][:2]),
            }
        )

    if len(bars) < 2:
        return to_json_safe(
            {
                "schema_version": SCHEMA_VERSION,
                "status": "unavailable",
                "data_mode": data_mode,
                "symbol": sym,
                "start_date": s_dt,
                "end_date": e_dt,
                "message": f"{sym} 有效可回测交易日不足（仅 {len(bars)} 天）。",
            }
        )

    res_a = _simulate_single_strategy(
        strategy_id="strategy_a",
        strategy_name="策略A：原始多智能体交易",
        symbol=sym,
        bars=bars,
        daily_decisions=decisions_a,
        config=cfg,
        enable_stop_loss=False,
    )
    res_b = _simulate_single_strategy(
        strategy_id="strategy_b",
        strategy_name="策略B：原始多智能体 + 传统风险管理",
        symbol=sym,
        bars=bars,
        daily_decisions=decisions_b,
        config=cfg,
        enable_stop_loss=True,
    )
    res_c = _simulate_single_strategy(
        strategy_id="strategy_c",
        strategy_name="策略C：原始多智能体 + 传统风险管理 + AI安全风险管理",
        symbol=sym,
        bars=bars,
        daily_decisions=decisions_c,
        config=cfg,
        enable_stop_loss=True,
    )

    comparisons = {
        "b_vs_a": _compare_pair(res_b, res_a),
        "c_vs_b": _compare_pair(res_c, res_b),
        "c_vs_a": _compare_pair(res_c, res_a),
    }

    total_days = len(bars)
    pipeline_failure_days = len(pipeline_failures)
    assessed_days = total_days - uncovered_days
    validation_violation_count = len(validation_violations)
    time_violation_count = len(time_violations)

    # 清晰分离三种覆盖率（绝不把未覆盖缺失日期或决策失败日算成已验证无风险）
    risk_coverage_rate = round(valid_risk_days / total_days, 6) if total_days > 0 else 0.0
    assessment_coverage_rate = round(assessed_days / total_days, 6) if total_days > 0 else 0.0
    event_coverage_rate = round(actionable_risk_days / total_days, 6) if total_days > 0 else 0.0

    cm = res_c["metrics"]
    c_decision_adj = int(cm["ai_decision_adjustments"])
    c_exec_opps = int(cm["executable_ai_adjustments"])
    c_actual_exec_impacts = int(cm["actual_execution_impact_count"])

    # PIT 严格反映行情、新闻与全部风险校验结果
    pit_no_lookahead = bool(
        market_and_news_pit_verified
        and validation_violation_count == 0
        and time_violation_count == 0
    )

    # 正式科研实验资格硬准入条件（严格按调用路径判定，不信任外部字典标记或布尔参数）
    disqualifiers: List[str] = []
    if data_mode != "replay":
        disqualifiers.append(f"当前数据模式为 {data_mode!r}（mock/scenario 无条件禁止标记为正式实验）。")
    if risk_provenance != "internal_member_a_runtime":
        disqualifiers.append(
            f"风险来源路径为 {risk_provenance!r}（调用方传入的 ai_risk_schedule / ai_risk_resolver "
            "统一视为外部测试来源，仅程序内部真实成员 A 调用路径可获正式科研资格）。"
        )
    if formal_source_days != total_days:
        disqualifiers.append(
            f"风险来源未经全区间真实成员 A 运行时核验（已核验真实来源 {formal_source_days}/{total_days} 天）。"
        )
    if pipeline_failure_days > 0:
        disqualifiers.append(
            f"存在 {pipeline_failure_days}/{total_days} 个交易日五智能体决策失败（失败日期已保留在完整交易日历并纳入覆盖率分母），不得获得正式实验资格。"
        )
    if not market_and_news_pit_verified:
        disqualifiers.append("行情或新闻 PIT 校验未通过。")
    if validation_violation_count > 0 or time_violation_count > 0:
        disqualifiers.append(
            f"存在 {validation_violation_count} 项风险校验违规（其中时间边界违规 {time_violation_count} 项），已拦截降级为 unknown，不具备正式实验资格。"
        )
    if uncovered_days > 0:
        disqualifiers.append(
            f"存在 {uncovered_days}/{total_days} 个交易日缺少风险评估记录（空风险序列、稀疏事件序列或决策失败日不得代表完整连续风险评估覆盖）。"
        )
    if valid_risk_days == 0:
        disqualifiers.append("区间内有效已验证风险评估日数为 0（risk_coverage_rate=0）。")
    if unavailable_or_error_days > 0:
        disqualifiers.append(f"区间内有 {unavailable_or_error_days} 天 AI 安全风险分析不可用或报错。")

    formal_eligible = len(disqualifiers) == 0

    if not formal_eligible:
        conclusion_status = "not_formal_experiment"
    elif c_actual_exec_impacts == 0:
        conclusion_status = (
            "formal_zero_intervention_inconclusive"
            if c_decision_adj == 0
            else "formal_zero_execution_impact_inconclusive"
        )
    else:
        conclusion_status = "formal_with_execution_impact"

    risk_audit = {
        "total_days": total_days,
        "assessed_days": assessed_days,
        "uncovered_days": uncovered_days,
        "pipeline_failure_days": pipeline_failure_days,
        "pipeline_failures": pipeline_failures,
        "risk_provenance": risk_provenance,
        "valid_risk_days": valid_risk_days,
        "actionable_risk_days": actionable_risk_days,
        "none_days": none_days,
        "unknown_days": unknown_days,
        "abstained_days": abstained_days,
        "unavailable_or_error_days": unavailable_or_error_days,
        "validation_rejected_days": validation_rejected_days,
        "formal_source_days": formal_source_days,
        "validation_violation_count": validation_violation_count,
        "time_violation_count": time_violation_count,
        "risk_coverage_rate": risk_coverage_rate,
        "assessment_coverage_rate": assessment_coverage_rate,
        "event_coverage_rate": event_coverage_rate,
        # P1-4：明确区分决策调整与实际执行影响
        "ai_safety_interventions": c_decision_adj,
        "ai_decision_adjustments": c_decision_adj,
        "executable_ai_adjustments": c_exec_opps,
        "actual_execution_impact_count": c_actual_exec_impacts,
        "blocked_planned_buys": int(cm["blocked_planned_buys"]),
        "buy_notional_reduction": float(cm["buy_notional_reduction"]),
        "unexecuted_due_to_end_of_backtest": int(cm["unexecuted_due_to_end_of_backtest"]),
        "unexecuted_due_to_stop_loss": int(cm["unexecuted_due_to_stop_loss"]),
        "unexecuted_due_to_cash_constraint": int(cm["unexecuted_due_to_cash_constraint"]),
        # 正式资格与结论有效性分离
        "formal_experiment_eligible": formal_eligible,
        "formal_experiment_disqualifiers": disqualifiers,
        "research_conclusion_status": conclusion_status,
        "time_proof_limitations": time_proof_limitations,
        "validation_violations": validation_violations,
        "time_violations": time_violations,
    }

    caveats: List[str] = []
    if not formal_eligible:
        caveats.append("本回测不具备正式 AI 安全实验资格：" + " ".join(disqualifiers))
    elif c_actual_exec_impacts == 0:
        caveats.append(
            f"本回测满足正式实验时间与来源要求（有效风险覆盖率 {risk_coverage_rate*100:.1f}%），"
            f"但实际产生交易执行的 AI 安全影响次数为 0（决策调整 {c_decision_adj} 次，可执行 {c_exec_opps} 次）；"
            "零干预/零实际执行影响属于真实实验结果，不得据此宣称 AI 安全风控有效。"
        )
    if pipeline_failure_days > 0:
        caveats.append(
            f"存在 {pipeline_failure_days} 个交易日五智能体执行失败（已完整保留交易日历并正常执行前日订单与止损，当日暂停新单）。"
        )
    if uncovered_days > 0 and uncovered_days < total_days:
        caveats.append(
            f"本次回测为稀疏事件覆盖（已覆盖 {assessed_days}/{total_days} 天，未覆盖 {uncovered_days} 天，"
            f"事件覆盖率 {event_coverage_rate*100:.1f}%），不可等同于完整连续逐日风险评估。"
        )
    elif risk_coverage_rate < 0.5:
        caveats.append(
            f"历史新闻/风险覆盖偏低（有效风险评估 {valid_risk_days}/{total_days} 天，"
            f"unknown={unknown_days} 天，弃权={abstained_days} 天，未覆盖={uncovered_days} 天），结论受数据覆盖限制。"
        )
    if is_formal_ai_safety_experiment and not formal_eligible:
        caveats.append("调用方请求标记为正式实验已被系统拒绝（未满足正式实验硬性准入条件）。")
    if time_proof_limitations:
        caveats.append(f"存在 {len(time_proof_limitations)} 条风险时间证明限制（详见 risk_audit.time_proof_limitations）。")
    if not cfg.prefer_legacy_csv:
        caveats.append(
            "基础信号由离线确定性五智能体规则实时基于真实 PIT 历史行情与新闻生成（非在线 LLM 推理）。"
        )

    return to_json_safe(
        {
            "schema_version": SCHEMA_VERSION,
            "status": "ok",
            "data_mode": data_mode,
            "symbol": sym,
            "start_date": bars[0]["date"],
            "end_date": bars[-1]["date"],
            "n_trading_days": total_days,
            "protocol": {
                "initial_cash": cfg.initial_cash,
                "commission_rate": cfg.commission_rate,
                "slippage_rate": cfg.slippage_rate,
                "stop_loss_pct": cfg.stop_loss_pct,
                "execution_timing": "T_close_signal_to_T_plus_1_open_fill",
                "calendar_policy": "full_real_ohlcv_trading_calendar_no_day_drop",
                "price_and_corporate_action_policy": {
                    "execution_and_valuation_price": "raw_unadjusted_ohlc",
                    "indicator_and_regime_price": "pit_split_adjusted_as_of_analysis_date",
                    "split_policy": "adjust_pre_split_shares_and_avg_cost_before_open_on_ex_date",
                    "dividend_policy": "credit_cash_on_ex_date_before_open",
                },
                "base_signal_source": (
                    "legacy_5agent_csv_plus_offline_rule"
                    if cfg.prefer_legacy_csv
                    else "offline_five_agent_rule_on_real_pit_data"
                ),
                "market_data_source": f"output/cache/tiingo/{sym}_ohlcv.parquet",
                "news_data_source": "output/data/news/news_events_primary.parquet",
                "ai_safety_risk_source": ai_safety_risk_source,
                "risk_provenance": risk_provenance,
                "pipeline_failure_days": pipeline_failure_days,
                "is_formal_ai_safety_experiment": formal_eligible,
                "formal_experiment_eligible": formal_eligible,
                "research_conclusion_status": conclusion_status,
                "market_and_news_pit_verified": market_and_news_pit_verified,
                "pit_no_lookahead": pit_no_lookahead,
                "intercepted_future_risk_events": validation_violations,
            },
            "risk_audit": risk_audit,
            "strategies": {
                "strategy_a": res_a,
                "strategy_b": res_b,
                "strategy_c": res_c,
            },
            "comparisons": comparisons,
            "caveats": caveats,
            "message": "三组策略对照回测完成。",
        }
    )
