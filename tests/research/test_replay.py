"""P6 decision replay & audit tests (frozen-artifact integration)."""
from __future__ import annotations

from src.research.replay import replay_decision, select_replay_cases


def test_select_replay_cases(research_context):
    ctx = research_context
    cases = select_replay_cases(ctx)
    assert len(cases) >= 5
    labels = [c["label"] for c in cases]
    for lbl in ("牛市(Bull)", "震荡(Neutral)", "熊市(Bear)"):
        assert any(lbl in l for l in labels), f"missing regime case {lbl!r} in {labels}"
    for c in cases:
        assert set(c) >= {"label", "base", "mode", "fold", "anchor_date", "cost_bps"}


def test_replay_decision_reproducible(research_context):
    ctx = research_context
    case = select_replay_cases(ctx)[0]
    report = replay_decision(
        ctx,
        base=case["base"],
        mode=case["mode"],
        fold_index=case["fold"],
        anchor_date=case["anchor_date"],
        cost_bps=case["cost_bps"],
    )
    assert report["reproducible"] is True
    assert report["frozen_log_found"] is True
    assert report["pit_ok"] is True
    assert report["constraints_ok"] is True
    assert report["traceable"]["experts_resolved"] is True
    assert report["traceable"]["base_target_rebuilt"] is True
    assert report["passport"] is not None
    assert report["passport_valid"] is True
