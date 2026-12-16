"""Structured expert signal layer (Gate 3B-1).

Three independently-evaluable experts (technical, fundamental, news) emit a
single frozen ``ExpertSignal`` value object, persisted to an append-only store.
"""
from .signal import EXPERT_IDS, ExpertSignal, SIGNAL_COLUMNS, signals_to_frame

__all__ = [
    "EXPERT_IDS",
    "ExpertSignal",
    "SIGNAL_COLUMNS",
    "signals_to_frame",
]
