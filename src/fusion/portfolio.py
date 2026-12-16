"""Fused target-portfolio construction (P2).

``x = w_technical * x_technical + w_fundamental * x_fundamental`` where each
expert target is long-only equal weight and the fused vector carries an explicit
cash component. No position is negative and the whole vector sums to 1.
"""
from __future__ import annotations

from .aligned_evaluation import CASH_KEY


def fused_target_weights(expert_weights, expert_targets, *, cash_key: str = CASH_KEY):
    """Combine expert target portfolios by their portfolio-level weights.

    ``expert_weights`` maps each *available* expert to a weight (summing to 1).
    ``expert_targets`` maps each available expert to ``{symbol: weight}`` (a cash
    expert has an empty dict). Returns ``{symbol: weight, cash_key: cash_weight}``
    summing to 1; when no expert is available it returns 100% cash.
    """
    if not expert_weights:
        return {cash_key: 1.0}

    out = {}
    cash = 0.0
    for expert, w in expert_weights.items():
        targets = expert_targets.get(expert, {})
        for sym, sw in targets.items():
            out[sym] = out.get(sym, 0.0) + w * sw
        cash += w * (1.0 - sum(targets.values()))
    out[cash_key] = cash
    return out
