"""统一接口契约、参数校验与 JSON 安全序列化工具。"""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

SCHEMA_VERSION = "1.0"

VALID_SIGNALS: Tuple[str, ...] = ("BUY", "SELL", "HOLD")

VALID_RISK_LEVELS: Tuple[str, ...] = (
    "none",
    "low",
    "medium",
    "high",
    "critical",
    "unknown",
)

VALID_DATA_MODES: Tuple[str, ...] = ("mock", "scenario", "replay", "live")

DEFAULT_RISK_MULTIPLIERS: Dict[str, float] = {
    "none": 1.0,
    "low": 1.0,
    "medium": 0.7,
    "high": 0.3,
    "critical": 0.0,
}

# 交易决策与风险分析必填顶层字段（供自动化契约测试核验）
REQUIRED_TRADING_DECISION_KEYS: Tuple[str, ...] = (
    "schema_version",
    "status",
    "data_mode",
    "symbol",
    "analysis_date",
    "original_signal",
    "base_signal",
    "original_position",
    "base_position",
    "confidence",
    "risk_level",
    "final_signal",
    "final_position",
    "position_unit",
    "risk_adjusted",
    "reason",
    "agent_results",
    "market_data",
    "risk",
    "message",
)

REQUIRED_RISK_ANALYSIS_KEYS: Tuple[str, ...] = (
    "schema_version",
    "status",
    "data_mode",
    "symbol",
    "analysis_date",
    "risk_level",
    "evidence",
    "similar_events",
    "sample_count",
    "expected_car",
    "downside_probability",
    "volatility_change",
    "max_drawdown",
    "assessment",
    "message",
)

_SYMBOL_RE = re.compile(r"^[A-Za-z]{1,10}([.\-][A-Za-z]{1,4})?$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_symbol(symbol: Any) -> Tuple[Optional[str], Optional[str]]:
    """校验股票代码格式，合法返回 (大写代码, None)，否则返回 (None, 错误原因)。"""
    if not isinstance(symbol, str) or not symbol.strip():
        return None, "股票代码不能为空，且必须为字符串"
    cleaned = symbol.strip().upper()
    if not _SYMBOL_RE.match(cleaned):
        return None, f"非法股票代码格式: {symbol!r}"
    return cleaned, None


def validate_date(analysis_date: Any) -> Tuple[Optional[str], Optional[str]]:
    """校验 YYYY-MM-DD 格式的合法日历日期。"""
    if not isinstance(analysis_date, str) or not analysis_date.strip():
        return None, "分析日期不能为空，必须为 YYYY-MM-DD 字符串"
    cleaned = analysis_date.strip()
    if not _DATE_RE.match(cleaned):
        return None, f"非法日期格式: {analysis_date!r}，要求 YYYY-MM-DD"
    try:
        datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError:
        return None, f"无效日历日期: {analysis_date!r}"
    return cleaned, None


def validate_data_mode(data_mode: Any) -> Tuple[Optional[str], Optional[str]]:
    """校验数据模式是否在 {mock, scenario, replay, live} 闭集内。"""
    if not isinstance(data_mode, str) or not data_mode.strip():
        return None, f"数据模式不能为空，允许值: {', '.join(VALID_DATA_MODES)}"
    cleaned = data_mode.strip().lower()
    if cleaned not in VALID_DATA_MODES:
        return None, f"非法数据模式: {data_mode!r}，允许值: {', '.join(VALID_DATA_MODES)}"
    return cleaned, None


def normalize_risk_level(risk_level: Any) -> str:
    """将风险等级归一化到标准闭集，未知值统一映射为 'unknown'。"""
    if not isinstance(risk_level, str):
        return "unknown"
    cleaned = risk_level.strip().lower()
    return cleaned if cleaned in VALID_RISK_LEVELS else "unknown"


def normalize_signal(signal: Any) -> str:
    """将交易信号归一化到 {BUY, SELL, HOLD}，非法值保守归为 HOLD。"""
    if not isinstance(signal, str):
        return "HOLD"
    cleaned = signal.strip().upper()
    return cleaned if cleaned in VALID_SIGNALS else "HOLD"


def clamp_position(value: Any) -> float:
    """将仓位百分比裁剪到 [0.0, 100.0]。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(num) or math.isinf(num):
        return 0.0
    return round(max(0.0, min(100.0, num)), 2)


def clamp_confidence(value: Any) -> float:
    """将置信度裁剪到 [0.0, 1.0]。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(num) or math.isinf(num):
        return 0.0
    return round(max(0.0, min(1.0, num)), 4)


def to_json_safe(obj: Any) -> Any:
    """递归转换为严格可 JSON 序列化的基础 Python 类型（NaN/Inf 转 None）。"""
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        val = float(obj)
        if math.isnan(val) or math.isinf(val):
            return None
        return val
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.isoformat()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_json_safe(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [to_json_safe(v) for v in obj.tolist()]
    if pd.isna(obj) if not isinstance(obj, str) else False:
        return None
    return obj


def make_trading_error_response(
    *,
    status: str,
    data_mode: str,
    symbol: str,
    analysis_date: str,
    message: str,
    reasons: Optional[List[str]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构造结构完整的错误/不可用交易决策响应，保证前端字段不缺失。"""
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "data_mode": data_mode,
        "symbol": symbol,
        "analysis_date": analysis_date,
        "original_signal": "HOLD",
        "base_signal": "HOLD",
        "original_position": 0.0,
        "base_position": 0.0,
        "confidence": 0.0,
        "risk_level": "unknown",
        "final_signal": "HOLD",
        "final_position": 0.0,
        "position_unit": "available_cash_pct",
        "risk_adjusted": False,
        "reason": list(reasons) if reasons else [message],
        "agent_results": {},
        "market_data": {},
        "risk": {},
        "message": message,
    }
    if extra:
        payload.update(extra)
    return to_json_safe(payload)


def make_risk_error_response(
    *,
    status: str,
    data_mode: str,
    symbol: str,
    analysis_date: str,
    message: str,
    risk_level: str = "unknown",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构造结构完整的 AI 安全风险分析错误/不可用响应。"""
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "data_mode": data_mode,
        "symbol": symbol,
        "analysis_date": analysis_date,
        "risk_level": normalize_risk_level(risk_level),
        "evidence": [],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "assessment": message,
        "message": message,
    }
    if extra:
        payload.update(extra)
    return to_json_safe(payload)
