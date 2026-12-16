"""Market regime detection (Gate 3A).

A deterministic, point-in-time-safe detector over SPY close / SMA50 / SMA200,
SPY 252-day rolling drawdown, and VIX. Does not call an LLM, does not read
test labels or future returns, and can be fully disabled (returning Neutral).
"""
from .detector import RegimeDetector

__all__ = ["RegimeDetector"]
