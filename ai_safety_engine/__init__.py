"""FinSentinel AI 安全风险识别与金融市场影响评估引擎。

对外统一暴露 ``analyze_ai_risk`` 接口，以及核心配置与评测工具。
"""
from __future__ import annotations

from .analyzer import analyze_ai_risk
from .config import EngineConfig, LLMConfig, SCHEMA_VERSION
from .schemas import validate_output_contract

__all__ = [
    "analyze_ai_risk",
    "EngineConfig",
    "LLMConfig",
    "SCHEMA_VERSION",
    "validate_output_contract",
]
