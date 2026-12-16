"""Technical Expert: SMA20/SMA50 trend, mirroring Gate 2 ``technical_only``.

The frozen Gate 2 rule is a single long filter — ``SMA20 > SMA50`` — with no
extra indicators. Here the same two moving averages are turned into a per-day
directional signal: +1 above, -1 below, 0 on exact equality. ``raw_score`` is
the SMA20 - SMA50 spread (price units) for audit only; it does not change the
sign.
"""
from __future__ import annotations

from typing import List

import pandas as pd

from .signal import EXPERT_TECHNICAL, ExpertSignal, feature_and_signal_time


class TechnicalExpert:
    def __init__(self, sma_fast: int = 20, sma_slow: int = 50) -> None:
        self.sma_fast = int(sma_fast)
        self.sma_slow = int(sma_slow)
        if self.sma_fast >= self.sma_slow:
            raise ValueError("sma_fast must be < sma_slow")
        self.signal_version = f"technical_sma{self.sma_fast}_{self.sma_slow}_v1"

    def build(self, symbol: str, prices: pd.DataFrame, dates: List[pd.Timestamp]) -> List[ExpertSignal]:
        """Label ``dates`` for one symbol using only trailing SMA values.

        Rolling means are computed on the full series then indexed by date, so a
        trailing window at any date draws on pre-date history only (no lookahead).
        """
        close = prices["close"]
        fast = close.rolling(self.sma_fast).mean()
        slow = close.rolling(self.sma_slow).mean()

        out: List[ExpertSignal] = []
        for d in dates:
            if d not in close.index:
                continue
            f = fast.loc[d]
            s = slow.loc[d]
            feat, sig_time = feature_and_signal_time(d)

            if pd.isna(f) or pd.isna(s):
                out.append(
                    ExpertSignal(
                        expert_id=EXPERT_TECHNICAL,
                        symbol=symbol,
                        date=d,
                        feature_as_of=feat,
                        signal_generated_at=sig_time,
                        signal=0,
                        available=False,
                        signal_version=self.signal_version,
                    )
                )
                continue

            diff = float(f) - float(s)
            signal = 1 if diff > 0 else (-1 if diff < 0 else 0)
            out.append(
                ExpertSignal(
                    expert_id=EXPERT_TECHNICAL,
                    symbol=symbol,
                    date=d,
                    feature_as_of=feat,
                    signal_generated_at=sig_time,
                    signal=signal,
                    available=True,
                    signal_version=self.signal_version,
                    raw_score=diff,
                    evidence_ids=[f"market:{symbol}:{d.date().isoformat()}"],
                )
            )
        return out
