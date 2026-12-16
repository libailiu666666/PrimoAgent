"""P6 unified offline research entry tests (synthetic + frozen-artifact integration)."""
from __future__ import annotations

import pytest

from src.research.constants import (
    B1,
    B2,
    FIXED_EXPOSURE,
    R0,
    R1,
    W0,
    W1,
    resolve_validated_combos,
    validated_modes_for,
)
from src.research.entry import run_unified_research


def test_validated_modes_registry():
    assert R1 in validated_modes_for(B1)
    assert R0 in validated_modes_for(B2)
    assert R1 not in validated_modes_for(B2)
    assert FIXED_EXPOSURE in validated_modes_for(W0)
    assert R1 not in validated_modes_for(W1)


def test_resolve_validated_combos_expands():
    assert resolve_validated_combos([B1], [R0, R1]) == [(B1, R0), (B1, R1)]


def test_resolve_validated_combos_rejects_unvalidated():
    with pytest.raises(ValueError):
        resolve_validated_combos([B2], [R1])  # b2 only validated under r0
    with pytest.raises(ValueError):
        resolve_validated_combos(["nope"], [R0])  # unknown base
    with pytest.raises(ValueError):
        resolve_validated_combos([B1], ["nope"])  # unknown mode


def test_run_unified_research_issues_passports(research_context):
    ctx = research_context
    out = run_unified_research(
        ctx=ctx,
        bases=["b1"],
        modes=["r0"],
        folds=[0],
        cost_grid=(10.0,),
        emit_passports=True,
    )
    assert out["combos"] == [("b1", "r0")]
    assert out["n_passports"] > 0
    assert out["validation_problems"] == []
    assert len(out["passports"]) == out["n_passports"]
    p = out["passports"][0]
    assert p["passport_version"] == "decision_passport_v1"
    assert p["passport_id"]
    assert p["decision_body"]["base"] == "b1"
    # b1 is a single-expert-style base -> no fusion layer, but experts still resolved.
    assert p["decision_body"]["fusion"] is None
    assert set(p["decision_body"]["experts"]) == {"technical", "fundamental"}
