"""P6 unified offline research entry — frozen registry and passport constants.

The registry below encodes *which* (base, risk-mode) combinations have been
experimentally validated by a frozen result set (P3 / P5B). It is the single
source of truth the unified entry consults; anything outside it is rejected by
default so an unvalidated combination is never presented as a validated result.
"""
from __future__ import annotations

from ..risk_optimizer.constants import (
    FIXED_EXPOSURE,
    R0,
    R1,
    R2,
    R3,
)

# Decision Passport schema version.
PASSPORT_VERSION = "decision_passport_v1"

# The seven five-trading-day base strategies validated by P3.
B1, B2, B3 = "b1", "b2", "b3"
W0, W1, W2, W3 = "w0", "w1", "w2", "w3"
BASES = (B1, B2, B3, W0, W1, W2, W3)

# The five risk-overlay modes (R0 passthrough through R3/fixed-exposure).
MODES = (R0, R1, R2, R3, FIXED_EXPOSURE)

# Validated base -> risk modes.
#
# P3 validated every base under R0 (raw portfolio). P5B validated B1 and W0
# under every risk mode. B2/B3/W1/W2/W3 have *not* been run under R1/R2/R3/
# fixed_exposure, so those combinations are excluded from the validated registry.
VALIDATED_MODES = {
    B1: (R0, R1, R2, R3, FIXED_EXPOSURE),
    B2: (R0,),
    B3: (R0,),
    W0: (R0, R1, R2, R3, FIXED_EXPOSURE),
    W1: (R0,),
    W2: (R0,),
    W3: (R0,),
}

# B0 (SPY buy-and-hold) is a single-asset market reference, not part of the
# 5-day anchor grid, so it is intentionally out of scope for the unified entry.


def validated_modes_for(base: str) -> tuple:
    """Return the validated risk modes for ``base`` (empty if unknown)."""
    return tuple(VALIDATED_MODES.get(base, ()))


def resolve_validated_combos(bases, modes) -> list:
    """Expand ``(bases, modes)`` into validated ``(base, mode)`` pairs.

    Raises ``ValueError`` when a requested combination is not in the validated
    registry (so an unvalidated arm is never silently run and reported as a
    validated result).
    """
    requested = [(b, m) for b in bases for m in modes]
    out: list = []
    for b, m in requested:
        if b not in VALIDATED_MODES:
            raise ValueError(f"unknown base strategy: {b!r}")
        if m not in MODES:
            raise ValueError(f"unknown risk mode: {m!r}")
        if m not in VALIDATED_MODES[b]:
            raise ValueError(
                f"unvalidated combination {b}_{m}: {b!r} has only been validated "
                f"under modes {VALIDATED_MODES[b]}; run P5B-style validation first "
                f"before claiming it as a validated result"
            )
        out.append((b, m))
    return out
