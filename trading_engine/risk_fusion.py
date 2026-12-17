"""T4 独立 AI 安全风险融合模块（启发式风险控制策略）。

输入三阶段清晰隔离：
  1. 原始决策（original_signal, original_position）
  2. 传统风控后决策（base_signal, base_position）
  3. AI 安全风控后最终决策（final_signal, final_position）

核心规则：
  - 买入仓位缩放：final_position = base_position * multiplier
    none=1.0, low=1.0, medium=0.7, high=0.3, critical=0.0
  - critical 禁止新增买入；BUY 仓位降至 0 时转为 HOLD
  - SELL 与止损信号独立执行，不被 AI 安全风控阻断或衰减
  - HOLD 不会自动变为 BUY
  - enable_ai_safety=False 时完整保留传统风控结果
  - unknown 默认保留基础决策并附明确警告
  - 防止重复衰减（以 base_position 为唯一锚点，并检测 already_applied 标记）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .schemas import (
    DEFAULT_RISK_MULTIPLIERS,
    clamp_position,
    normalize_risk_level,
    normalize_signal,
)


@dataclass(frozen=True)
class RiskFusionConfig:
    """可配置的 AI 安全风险融合参数。"""

    multipliers: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_RISK_MULTIPLIERS)
    )
    unknown_multiplier: float = 1.0
    position_decimals: int = 2

    def multiplier_for(self, risk_level: str) -> float:
        lvl = normalize_risk_level(risk_level)
        if lvl == "unknown":
            return float(self.unknown_multiplier)
        return float(self.multipliers.get(lvl, 1.0))


def fuse_ai_safety_risk(
    *,
    original_signal: str,
    base_signal: str,
    original_position: float,
    base_position: float,
    risk_level: str,
    ai_risk_analysis: Optional[Dict[str, Any]] = None,
    enable_ai_safety: bool = True,
    is_stop_loss: bool = False,
    already_applied: bool = False,
    config: Optional[RiskFusionConfig] = None,
) -> Dict[str, Any]:
    """根据 AI 安全风险评估结果，对传统风控后的交易决策执行确定性风险融合。"""
    cfg = config or RiskFusionConfig()

    orig_sig = normalize_signal(original_signal)
    b_sig = normalize_signal(base_signal)
    orig_pos = clamp_position(original_position)
    b_pos = clamp_position(base_position)
    lvl = normalize_risk_level(risk_level)

    reasons: List[str] = []
    warnings: List[str] = []
    ai_risk_adjusted = False
    multiplier = 1.0

    # 判定持仓单位语义
    def _position_unit_for(sig: str) -> str:
        if sig == "SELL":
            return "held_position_pct"
        return "available_cash_pct"

    # 规则 7：防止重复衰减
    if already_applied:
        msg = "检测到该决策已执行过 AI 安全风控衰减，禁止重复衰减，保持当前仓位不变。"
        reasons.append(msg)
        warnings.append(msg)
        return {
            "original_signal": orig_sig,
            "base_signal": b_sig,
            "original_position": orig_pos,
            "base_position": b_pos,
            "risk_level": lvl,
            "multiplier": 1.0,
            "final_signal": b_sig,
            "final_position": b_pos,
            "position_unit": _position_unit_for(b_sig),
            "ai_safety_enabled": bool(enable_ai_safety),
            "ai_safety_applied": True,
            "ai_risk_adjusted": False,
            "risk_adjusted": (b_sig != orig_sig or abs(b_pos - orig_pos) > 1e-9),
            "is_stop_loss": bool(is_stop_loss),
            "reason": reasons,
            "warnings": warnings,
            "policy_note": "heuristic_risk_fusion_v1",
        }

    # 规则 5：关闭 AI 安全风控时，完整保留传统风控结果
    if not enable_ai_safety:
        reasons.append("AI 安全风险融合已关闭（enable_ai_safety=False），完整保留传统风控后决策。")
        traditional_changed = (b_sig != orig_sig) or (abs(b_pos - orig_pos) > 1e-9)
        return {
            "original_signal": orig_sig,
            "base_signal": b_sig,
            "original_position": orig_pos,
            "base_position": b_pos,
            "risk_level": lvl,
            "multiplier": 1.0,
            "final_signal": b_sig,
            "final_position": b_pos,
            "position_unit": _position_unit_for(b_sig),
            "ai_safety_enabled": False,
            "ai_safety_applied": False,
            "ai_risk_adjusted": False,
            "risk_adjusted": traditional_changed,
            "is_stop_loss": bool(is_stop_loss),
            "reason": reasons,
            "warnings": warnings,
            "policy_note": "heuristic_risk_fusion_v1",
        }

    # 规则 3：SELL 和止损信号独立执行，不受 AI 安全买入缩放限制
    if b_sig == "SELL" or is_stop_loss:
        final_sig = "SELL" if b_sig == "SELL" else b_sig
        final_pos = b_pos
        if is_stop_loss:
            reasons.append(
                f"止损信号独立执行（当前 AI 风险等级={lvl}），不因 AI 安全风险融合被阻断或衰减。"
            )
        else:
            reasons.append(
                f"卖出信号 SELL 独立执行（卖出持仓比例={final_pos:.2f}%，当前 AI 风险等级={lvl}），不受 AI 买入缩放规则限制。"
            )
        traditional_changed = (b_sig != orig_sig) or (abs(b_pos - orig_pos) > 1e-9)
        return {
            "original_signal": orig_sig,
            "base_signal": b_sig,
            "original_position": orig_pos,
            "base_position": b_pos,
            "risk_level": lvl,
            "multiplier": 1.0,
            "final_signal": final_sig,
            "final_position": final_pos,
            "position_unit": _position_unit_for(final_sig),
            "ai_safety_enabled": True,
            "ai_safety_applied": True,
            "ai_risk_adjusted": False,
            "risk_adjusted": traditional_changed,
            "is_stop_loss": bool(is_stop_loss),
            "reason": reasons,
            "warnings": warnings,
            "policy_note": "heuristic_risk_fusion_v1",
        }

    # 规则 4：HOLD 不能自动变为 BUY
    if b_sig == "HOLD":
        reasons.append(
            f"基础决策为 HOLD（AI 风险等级={lvl}），保持观望，HOLD 不会自动转换为 BUY。"
        )
        if lvl == "unknown":
            warn = "AI 安全风险等级为 unknown，无法评估 AI 安全风险，保持原有 HOLD 决策。"
            warnings.append(warn)
            reasons.append(warn)
        traditional_changed = (b_sig != orig_sig) or (abs(b_pos - orig_pos) > 1e-9)
        return {
            "original_signal": orig_sig,
            "base_signal": "HOLD",
            "original_position": orig_pos,
            "base_position": b_pos,
            "risk_level": lvl,
            "multiplier": 1.0,
            "final_signal": "HOLD",
            "final_position": 0.0 if b_pos == 0.0 else b_pos,
            "position_unit": "available_cash_pct",
            "ai_safety_enabled": True,
            "ai_safety_applied": True,
            "ai_risk_adjusted": False,
            "risk_adjusted": traditional_changed,
            "is_stop_loss": False,
            "reason": reasons,
            "warnings": warnings,
            "policy_note": "heuristic_risk_fusion_v1",
        }

    # 此处 b_sig == "BUY"
    # 规则 6：unknown 默认保留基础决策并明确警告
    if lvl == "unknown":
        multiplier = cfg.multiplier_for("unknown")
        final_pos = round(b_pos * multiplier, cfg.position_decimals)
        final_sig = "HOLD" if final_pos <= 0.0 else "BUY"
        warn = (
            "警告：AI 安全风险等级为 unknown（可能因 AI 安全模块不可用或缺少有效事件数据），"
            f"默认保留基础决策（{b_sig}, 仓位 {final_pos:.2f}%）。"
        )
        warnings.append(warn)
        reasons.append(warn)
        ai_risk_adjusted = (final_sig != b_sig) or (abs(final_pos - b_pos) > 1e-9)
        traditional_changed = (b_sig != orig_sig) or (abs(b_pos - orig_pos) > 1e-9)
        return {
            "original_signal": orig_sig,
            "base_signal": b_sig,
            "original_position": orig_pos,
            "base_position": b_pos,
            "risk_level": lvl,
            "multiplier": multiplier,
            "final_signal": final_sig,
            "final_position": final_pos,
            "position_unit": "available_cash_pct",
            "ai_safety_enabled": True,
            "ai_safety_applied": True,
            "ai_risk_adjusted": ai_risk_adjusted,
            "risk_adjusted": traditional_changed or ai_risk_adjusted,
            "is_stop_loss": False,
            "reason": reasons,
            "warnings": warnings,
            "policy_note": "heuristic_risk_fusion_v1",
        }

    # 规则 1 & 2：买入风险调整 final_position = base_position * multiplier
    multiplier = cfg.multiplier_for(lvl)
    final_pos = round(b_pos * multiplier, cfg.position_decimals)

    if lvl == "critical":
        final_pos = 0.0
        final_sig = "HOLD"
        ai_risk_adjusted = True
        reasons.append(
            f"检测到 critical 级 AI 安全风险（保留比例 {multiplier:.2f}），禁止新增买入，"
            f"买入仓位由 {b_pos:.2f}% 降至 0.00%，信号由 BUY 转换为 HOLD。"
        )
    elif final_pos <= 0.0:
        final_pos = 0.0
        final_sig = "HOLD"
        ai_risk_adjusted = (b_sig != "HOLD") or (b_pos > 0.0)
        reasons.append(
            f"AI 安全风险等级={lvl}（保留比例 {multiplier:.2f}），"
            f"买入仓位由 {b_pos:.2f}% 调整为 0.00%，信号由 BUY 转换为 HOLD。"
        )
    else:
        final_sig = "BUY"
        ai_risk_adjusted = abs(final_pos - b_pos) > 1e-9
        if ai_risk_adjusted:
            reasons.append(
                f"AI 安全风险等级={lvl}（保留比例 {multiplier:.2f}），"
                f"买入仓位由基础计划 {b_pos:.2f}% 调整为 {final_pos:.2f}%（可用现金百分比）。"
            )
        else:
            reasons.append(
                f"AI 安全风险等级={lvl}（保留比例 {multiplier:.2f}），"
                f"维持原计划买入仓位 {final_pos:.2f}%。"
            )

    # 若外部传入了 AI 风险摘要信息，附加可读依据
    if isinstance(ai_risk_analysis, dict):
        event_type = ai_risk_analysis.get("event_type")
        assessment = ai_risk_analysis.get("assessment")
        if event_type:
            reasons.append(f"关联 AI 安全事件类型：{event_type}")
        if assessment and lvl in ("medium", "high", "critical"):
            reasons.append(f"AI 安全评估摘要：{assessment}")

    traditional_changed = (b_sig != orig_sig) or (abs(b_pos - orig_pos) > 1e-9)
    return {
        "original_signal": orig_sig,
        "base_signal": b_sig,
        "original_position": orig_pos,
        "base_position": b_pos,
        "risk_level": lvl,
        "multiplier": multiplier,
        "final_signal": final_sig,
        "final_position": final_pos,
        "position_unit": "available_cash_pct",
        "ai_safety_enabled": True,
        "ai_safety_applied": True,
        "ai_risk_adjusted": ai_risk_adjusted,
        "risk_adjusted": traditional_changed or ai_risk_adjusted,
        "is_stop_loss": False,
        "reason": reasons,
        "warnings": warnings,
        "policy_note": "heuristic_risk_fusion_v1",
    }
