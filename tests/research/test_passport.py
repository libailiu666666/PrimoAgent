"""Decision Passport v1 unit tests (synthetic, no frozen artifacts)."""
from __future__ import annotations

import pandas as pd
import pytest

from src.research.constants import PASSPORT_VERSION
from src.research.passport import (
    build_passport,
    issue_passport_id,
    validate_passport,
)

from .conftest import StubContext


def _expert_layer():
    return {
        "technical": {
            "expert_id": "technical",
            "signal_id": None,
            "state_id": None,
            "signal_version": "technical_sma20_50_v1",
            "state_version": "expert_active_state_v1_news5",
            "available": True,
            "signal_generated_at": "2024-01-03T20:00:00+00:00",
            "carried_forward": False,
            "n_carried_forward_symbols": 0,
            "target": {"A": 0.5, "B": 0.5},
            "evidence_ids": {},
        },
        "fundamental": {
            "expert_id": "fundamental",
            "signal_id": None,
            "state_id": None,
            "signal_version": "fundamental_top10_ranking_v1",
            "state_version": "expert_active_state_v1_news5",
            "available": True,
            "signal_generated_at": "2024-01-03T20:00:00+00:00",
            "carried_forward": False,
            "n_carried_forward_symbols": 0,
            "target": {"B": 1.0},
            "evidence_ids": {"B": ["0001-24-000001"]},
        },
    }


def test_passport_id_deterministic_and_unique():
    a = issue_passport_id(base="b1", mode="r1", fold_id=0, anchor_id=42, cost_bps=10.0, data_version="v1")
    b = issue_passport_id(base="b1", mode="r1", fold_id=0, anchor_id=42, cost_bps=10.0, data_version="v1")
    assert a == b
    assert len(a) == 16
    c = issue_passport_id(base="b1", mode="r1", fold_id=0, anchor_id=43, cost_bps=10.0, data_version="v1")
    assert a != c


def test_build_passport_structure_and_na_fields(make_decision, stub_context):
    ctx: StubContext = stub_context
    decision = make_decision("r1")
    p = build_passport(
        base="w0",
        mode="r1",
        fold_id=0,
        anchor_id=1,
        anchor_date=pd.Timestamp("2024-01-03"),
        decision=decision,
        fills=[],
        expert_layer=_expert_layer(),
        fusion_layer={"fusion_method": "w0", "expert_weights": {"technical": 0.5, "fundamental": 0.5}},
        ctx=ctx,
        cost_bps=10.0,
    )
    assert p["passport_version"] == PASSPORT_VERSION
    assert p["passport_id"]
    body = p["decision_body"]
    assert body["base"] == "w0"
    assert body["data_time"]["data_version"] == "abc123"
    assert body["data_time"]["input_evidence_hash"]
    assert body["experts"]["technical"]["signal_id"] is None  # NA marked, not fabricated
    assert body["fusion"]["fusion_method"] == "w0"
    assert body["risk"]["risk_method"] == "r1"
    assert body["risk"]["vol_scale_k"] == pytest.approx(0.8)
    assert body["risk"]["risk_target_not_reached"] is False
    assert p["execution"]["n_fills"] == 0
    assert p["execution"]["constraint_checks"]["no_leverage"] is True
    assert validate_passport(p) == []


def test_risk_target_not_reached_flag_recorded(make_decision, stub_context):
    decision = make_decision("r3", flags=["risk_target_not_reached"])
    p = build_passport(
        base="w0", mode="r3", fold_id=0, anchor_id=1,
        anchor_date=pd.Timestamp("2024-01-03"), decision=decision, fills=[],
        expert_layer=_expert_layer(), fusion_layer=None, ctx=stub_context, cost_bps=10.0,
    )
    assert p["decision_body"]["risk"]["risk_target_not_reached"] is True
    assert p["decision_body"]["fusion"] is None


def test_validate_passport_catches_problems(make_decision, stub_context):
    p = build_passport(
        base="b1", mode="r0", fold_id=0, anchor_id=1,
        anchor_date=pd.Timestamp("2024-01-03"), decision=make_decision("r0"),
        fills=[], expert_layer=_expert_layer(), fusion_layer=None,
        ctx=stub_context, cost_bps=0.0,
    )
    p["passport_version"] = "wrong"
    problems = validate_passport(p)
    assert any("passport_version" in prob for prob in problems)
