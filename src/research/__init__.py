"""P6 system-integration layer: unified offline entry + Decision Passport + replay.

Three surfaces, all read-only over the frozen P2/P3/P5B artifacts:

- ``entry.run_unified_research`` — run validated (base, mode) arms and issue
  one Decision Passport per rebalance decision.
- ``passport`` — the Decision Passport v1 schema, builder, and validator.
- ``replay`` — rebuild a historical decision from frozen inputs and audit it
  for reproducibility / point-in-time safety.

Historical mode is enabled by ``context.load_context`` (network guard on), so
no realtime data or external LLM is ever reachable from this layer.
"""
from __future__ import annotations

from .constants import (
    BASES,
    MODES,
    PASSPORT_VERSION,
    VALIDATED_MODES,
    resolve_validated_combos,
    validated_modes_for,
)
from .context import ResearchContext, load_context
from .entry import run_unified_research
from .passport import build_passport, validate_passport

__all__ = [
    "BASES",
    "MODES",
    "PASSPORT_VERSION",
    "ResearchContext",
    "VALIDATED_MODES",
    "build_passport",
    "load_context",
    "resolve_validated_combos",
    "run_unified_research",
    "validate_passport",
    "validated_modes_for",
]
