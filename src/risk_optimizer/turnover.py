"""R2 turnover control.

Limit the one-sided turnover of each rebalance toward a budget by blending the
target with the current holdings. The first build (no prior stock position) is
exempt from the budget — it jumps straight to the target; its real transaction
cost is still recorded downstream by the execution engine.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Mapping

from .constants import TURNOVER_BUDGET
from .weights import stock_only, stock_sum


def one_sided_turnover(
    target_full: Mapping[str, float], current_full: Mapping[str, float]
) -> float:
    """One-sided turnover ``0.5 * L1(target - current)`` (stocks + cash)."""
    keys = set(target_full) | set(current_full)
    return 0.5 * sum(
        abs(target_full.get(k, 0.0) - current_full.get(k, 0.0)) for k in keys
    )


def turnover_eta(turnover: float, budget: float = TURNOVER_BUDGET) -> float:
    """``eta = min(1, budget / turnover)`` (``1.0`` when turnover is zero)."""
    if turnover <= 0.0:
        return 1.0
    return min(1.0, budget / turnover)


def blend(
    current_full: Mapping[str, float], target_full: Mapping[str, float], eta: float
) -> Dict[str, float]:
    """``x_new = (1 - eta) * current + eta * target`` over the key union."""
    keys = set(current_full) | set(target_full)
    return {
        k: (1.0 - eta) * current_full.get(k, 0.0) + eta * target_full.get(k, 0.0)
        for k in keys
    }


@dataclass
class TurnoverResult:
    turnover: float
    eta: float
    controlled: bool
    first_build: bool
    final_weights: Dict[str, float]  # stock-only
    stock_exposure: float

    def as_dict(self) -> dict:
        return {
            "turnover": self.turnover,
            "eta": self.eta,
            "controlled": self.controlled,
            "first_build": self.first_build,
            "final_weights": dict(self.final_weights),
            "stock_exposure": self.stock_exposure,
        }


def apply_turnover_control(
    target_full: Mapping[str, float],
    current_full: Mapping[str, float],
    budget: float = TURNOVER_BUDGET,
) -> TurnoverResult:
    """Blend target toward current holdings if turnover exceeds ``budget``."""
    if stock_sum(current_full) <= 0.0:
        # First build: exempt from the budget, go straight to the target.
        return TurnoverResult(
            turnover=one_sided_turnover(target_full, current_full),
            eta=1.0,
            controlled=False,
            first_build=True,
            final_weights=stock_only(target_full),
            stock_exposure=stock_sum(target_full),
        )

    t = one_sided_turnover(target_full, current_full)
    eta = turnover_eta(t, budget)
    if eta >= 1.0:
        final = dict(target_full)
        controlled = False
    else:
        final = blend(current_full, target_full, eta)
        controlled = True
    return TurnoverResult(
        turnover=t,
        eta=eta,
        controlled=controlled,
        first_build=False,
        final_weights=stock_only(final),
        stock_exposure=stock_sum(final),
    )
