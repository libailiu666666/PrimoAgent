"""Fundamental Expert: per-symbol wrapper of the frozen Gate 2 ``fundamental_only``.

The frozen Gate 2 rule is **not** a per-symbol absolute signal. It is a monthly,
cross-sectional, long-only ranking: on the first trading day of each month, the
top-K symbols by latest point-in-time ROA (NetIncomeLoss / Assets) are selected
for an equal-weight long; every other symbol gets weight 0 (flat, never short).

The ExpertSignal wrapper therefore reproduces exactly that rule:

- a decision is emitted **only on monthly rebalance dates** (the first trading
  day of each month, identical to ``BaselineStrategy.rebalance_indices``);
- ``signal=+1`` for a symbol in the top-K (selected for long);
- ``signal=0`` for a symbol that has a computable ROA but is NOT in the top-K
  (flat, no long — this is not a sell/short);
- ``available=false`` for a symbol with no computable ROA (excluded from the
  ranking) and for every non-rebalance date (no decision is made);
- ``signal=-1`` is never emitted, because the baseline never shorts.

No new ratios (PE/ROE/FCF), no test-return-selected quantile, and no BUY/HOLD/
SELL balancing are introduced.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

import pandas as pd

from ..experiments.strategies import _is_first_trading_day
from .signal import EXPERT_FUNDAMENTAL, ExpertSignal, feature_and_signal_time


def latest_roa(
    facts: pd.DataFrame,
    ni_c: str = "NetIncomeLoss",
    assets_c: str = "Assets",
) -> Tuple[Optional[float], List[str]]:
    """Latest PIT ROA from an as-of-filtered facts frame.

    Mirrors ``FundamentalStrategy._compute_roa``. Returns ``(roa, evidence_ids)``
    or ``(None, [])`` when the required concepts are absent or assets are zero.
    """
    if facts is None or facts.empty:
        return None, []

    ni = facts[(facts["concept"] == ni_c) & (facts["unit"].astype(str) == "USD")]
    assets = facts[(facts["concept"] == assets_c) & (facts["unit"].astype(str) == "USD")]
    if ni.empty or assets.empty:
        return None, []

    common_ends = set(ni["end"]) & set(assets["end"])
    if not common_ends:
        return None, []
    end = max(common_ends)

    ni_row = ni[ni["end"] == end].iloc[-1]
    assets_row = assets[assets["end"] == end].iloc[-1]
    ni_val = ni_row["val"]
    assets_val = assets_row["val"]
    if pd.isna(ni_val) or pd.isna(assets_val) or float(assets_val) == 0.0:
        return None, []

    roa = float(ni_val) / float(assets_val)
    evidence = [str(ni_row["accn"]), str(assets_row["accn"])]
    return roa, evidence


class FundamentalExpert:
    """Cross-sectional monthly top-K wrapper of the frozen Gate 2 fundamental rule.

    ``build`` takes the full universe (not a single symbol) because the rule is a
    cross-sectional ranking. ``store`` only needs ``get_fundamentals(symbol,
    as_of)`` (duck-typed).
    """

    def __init__(
        self,
        store,
        top_k: int = 10,
        ni_c: str = "NetIncomeLoss",
        assets_c: str = "Assets",
    ) -> None:
        self.store = store
        self.top_k = int(top_k)
        self.ni_c = ni_c
        self.assets_c = assets_c
        self.signal_version = f"fundamental_top{self.top_k}_ranking_v1"

    def build(self, symbols: List[str], dates: List[pd.Timestamp]) -> List[ExpertSignal]:
        symbols = sorted({s.upper() for s in symbols})
        rebalance_dates = {d for d in dates if _is_first_trading_day(d, dates)}

        out: List[ExpertSignal] = []
        for d in dates:
            feat, sig_time = feature_and_signal_time(d)
            if d not in rebalance_dates:
                for sym in symbols:
                    out.append(
                        ExpertSignal(
                            expert_id=EXPERT_FUNDAMENTAL,
                            symbol=sym,
                            date=d,
                            feature_as_of=feat,
                            signal_generated_at=sig_time,
                            signal=0,
                            available=False,
                            signal_version=self.signal_version,
                        )
                    )
                continue

            roas: dict[str, float] = {}
            evidence: dict[str, List[str]] = {}
            for sym in symbols:
                facts = self.store.get_fundamentals(sym, feat)
                roa, ev = latest_roa(facts, self.ni_c, self.assets_c)
                if roa is not None:
                    roas[sym] = roa
                    evidence[sym] = ev

            top = set(sorted(roas, key=roas.get, reverse=True)[: self.top_k])

            for sym in symbols:
                if sym in roas:
                    out.append(
                        ExpertSignal(
                            expert_id=EXPERT_FUNDAMENTAL,
                            symbol=sym,
                            date=d,
                            feature_as_of=feat,
                            signal_generated_at=sig_time,
                            signal=1 if sym in top else 0,
                            available=True,
                            signal_version=self.signal_version,
                            raw_score=roas[sym],
                            evidence_ids=evidence[sym],
                        )
                    )
                else:
                    out.append(
                        ExpertSignal(
                            expert_id=EXPERT_FUNDAMENTAL,
                            symbol=sym,
                            date=d,
                            feature_as_of=feat,
                            signal_generated_at=sig_time,
                            signal=0,
                            available=False,
                            signal_version=self.signal_version,
                        )
                    )
        return out
