"""Structured Expert Signal contract (Gate 3B-1).

One immutable value object produced independently by each expert. The signal is
the only field that carries directional opinion; ``raw_score`` / ``raw_confidence``
are recorded for audit only and must not feed any weighting or fusion yet.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import pandas as pd

from ..data.contracts import close_time_utc

EXPERT_TECHNICAL = "technical"
EXPERT_FUNDAMENTAL = "fundamental"
EXPERT_NEWS = "news"
EXPERT_IDS = (EXPERT_TECHNICAL, EXPERT_FUNDAMENTAL, EXPERT_NEWS)

UNKNOWN_REGIME = ""
UNKNOWN_REGIME_VERSION = ""

SIGNAL_COLUMNS = [
    "expert_id",
    "symbol",
    "date",
    "feature_as_of",
    "signal_generated_at",
    "signal",
    "raw_score",
    "raw_confidence",
    "available",
    "evidence_ids",
    "regime_at_signal",
    "regime_threshold_version",
    "signal_version",
]

# key that uniquely locates one signal record (append-only store contract)
KEY_COLUMNS = ["expert_id", "symbol", "date", "signal_version"]


@dataclass(frozen=True)
class ExpertSignal:
    """One expert's directional opinion for one (symbol, trading date)."""

    expert_id: str
    symbol: str
    date: pd.Timestamp
    feature_as_of: pd.Timestamp
    signal_generated_at: pd.Timestamp
    signal: int
    available: bool
    signal_version: str
    raw_score: Optional[float] = None
    raw_confidence: Optional[float] = None
    evidence_ids: List[str] = field(default_factory=list)
    regime_at_signal: str = UNKNOWN_REGIME
    regime_threshold_version: str = UNKNOWN_REGIME_VERSION

    def __post_init__(self) -> None:
        if self.expert_id not in EXPERT_IDS:
            raise ValueError(f"unknown expert_id: {self.expert_id!r}")
        if self.signal not in (-1, 0, 1):
            raise ValueError(f"signal must be -1/0/+1, got {self.signal!r}")
        if self.feature_as_of > self.signal_generated_at:
            raise ValueError(
                "feature_as_of must be <= signal_generated_at "
                f"(got {self.feature_as_of} > {self.signal_generated_at})"
            )
        if not self.available and self.signal != 0:
            raise ValueError("available=false requires signal=0 (no data != neutral)")

    def to_record(self) -> dict:
        """Flat dict matching SIGNAL_COLUMNS for the append-only store."""
        return {
            "expert_id": self.expert_id,
            "symbol": self.symbol,
            "date": self.date.date().isoformat(),
            "feature_as_of": self.feature_as_of,
            "signal_generated_at": self.signal_generated_at,
            "signal": int(self.signal),
            "raw_score": float(self.raw_score) if self.raw_score is not None else None,
            "raw_confidence": float(self.raw_confidence) if self.raw_confidence is not None else None,
            "available": bool(self.available),
            "evidence_ids": list(self.evidence_ids),
            "regime_at_signal": self.regime_at_signal,
            "regime_threshold_version": self.regime_threshold_version,
            "signal_version": self.signal_version,
        }


def feature_and_signal_time(date) -> tuple[pd.Timestamp, pd.Timestamp]:
    """T-close is both feature cut and signal time (feature_as_of <= signal_generated_at)."""
    t = close_time_utc(date)
    return t, t


def signals_to_frame(signals: List[ExpertSignal]) -> pd.DataFrame:
    if not signals:
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    df = pd.DataFrame([s.to_record() for s in signals])
    return df[SIGNAL_COLUMNS]
