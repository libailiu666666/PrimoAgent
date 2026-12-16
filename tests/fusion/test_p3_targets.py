"""P3 target-portfolio reconstruction tests.

Covers: equal-weight B1, single-expert B2/B3, fused W0-W3, unavailable-expert
handling (100% cash), and decision-log metadata.
"""
from __future__ import annotations

import pandas as pd

from src.fusion.p3_targets import (
    build_expert_target_index,
    build_weight_index,
    decision_record,
    target_weights_for,
)

SYMBOLS = ["A", "B", "C", "D"]


def _evaluation():
    rows = [
        {"anchor_id": 10, "expert_id": "technical", "selected_symbols": ["A", "B"],
         "available": True, "cash_target": False},
        {"anchor_id": 10, "expert_id": "fundamental", "selected_symbols": ["B", "C"],
         "available": True, "cash_target": False},
        {"anchor_id": 11, "expert_id": "technical", "selected_symbols": [],
         "available": False, "cash_target": False},
        {"anchor_id": 11, "expert_id": "fundamental", "selected_symbols": [],
         "available": False, "cash_target": False},
    ]
    return pd.DataFrame(rows)


def _weights():
    rows = [
        {"fold_id": 0, "anchor_id": 10, "method": "w0",
         "w_technical": 0.5, "w_fundamental": 0.5, "n_global": 0, "n_regime": 0,
         "fallback_to": "", "regime": "Bull"},
        {"fold_id": 0, "anchor_id": 10, "method": "w3",
         "w_technical": 0.6, "w_fundamental": 0.4, "n_global": 23, "n_regime": 12,
         "fallback_to": "", "regime": "Bull"},
    ]
    return pd.DataFrame(rows)


def _indexes():
    return build_expert_target_index(_evaluation()), build_weight_index(_weights())


def test_b1_equal_weight():
    expert_idx, weight_idx = _indexes()
    w = target_weights_for("b1", 0, 10, SYMBOLS, expert_idx, weight_idx)
    assert w == {s: 0.25 for s in SYMBOLS}


def test_b2_technical_target():
    expert_idx, weight_idx = _indexes()
    w = target_weights_for("b2", 0, 10, SYMBOLS, expert_idx, weight_idx)
    assert w == {"A": 0.5, "B": 0.5}


def test_b3_fundamental_target():
    expert_idx, weight_idx = _indexes()
    w = target_weights_for("b3", 0, 10, SYMBOLS, expert_idx, weight_idx)
    assert w == {"B": 0.5, "C": 0.5}


def test_w0_equal_fusion():
    expert_idx, weight_idx = _indexes()
    w = target_weights_for("w0", 0, 10, SYMBOLS, expert_idx, weight_idx)
    # tech {A:0.5,B:0.5} * 0.5 + fund {B:0.5,C:0.5} * 0.5
    assert w == {"A": 0.25, "B": 0.5, "C": 0.25}


def test_w3_weighted_fusion():
    expert_idx, weight_idx = _indexes()
    w = target_weights_for("w3", 0, 10, SYMBOLS, expert_idx, weight_idx)
    # tech * 0.6 + fund * 0.4
    assert abs(w["A"] - 0.3) < 1e-12
    assert abs(w["B"] - 0.5) < 1e-12
    assert abs(w["C"] - 0.2) < 1e-12


def test_unavailable_experts_empty_target():
    expert_idx, weight_idx = _indexes()
    for s in ("b2", "b3", "w0", "w3"):
        w = target_weights_for(s, 0, 11, SYMBOLS, expert_idx, weight_idx)
        assert w == {}


def test_missing_weight_key_returns_empty():
    expert_idx, weight_idx = _indexes()
    # fold 1 has no weight rows -> empty fused target
    w = target_weights_for("w0", 1, 10, SYMBOLS, expert_idx, weight_idx)
    assert w == {}


def test_decision_record_fields():
    expert_idx, weight_idx = _indexes()
    rec = decision_record("w3", 0, 10, pd.Timestamp("2022-01-05"), SYMBOLS, expert_idx, weight_idx)
    assert rec["strategy"] == "w3"
    assert rec["fold_id"] == 0
    assert rec["anchor_id"] == 10
    assert rec["w_technical"] == 0.6
    assert rec["w_fundamental"] == 0.4
    assert rec["regime"] == "Bull"
    assert abs(rec["cash_weight"]) < 1e-12
    assert set(rec["selected_symbols"]) == {"A", "B", "C"}
