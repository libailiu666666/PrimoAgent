"""FinSentinel 三方集成与统一业务接口包。"""
from __future__ import annotations

from .adapters import check_integration_readiness
from .service import get_backtest, get_risk_analysis, get_trading_decision

__all__ = [
    "get_trading_decision",
    "get_risk_analysis",
    "get_backtest",
    "check_integration_readiness",
]
