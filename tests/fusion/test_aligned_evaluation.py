"""Aligned expert evaluation layer tests (P2).

Covers: output columns, non-overlapping windows, identical benchmark for both
experts, credit/hit math, cash vs unavailable, missing-price failure, tolerance
at the zero boundary, maturity timing, determinism, and no-lookahead.
"""
from __future__ import annotations

import math

import pandas as pd
import pytest

from src.data.contracts import close_time_utc, open_time_utc
from src.fusion.aligned_evaluation import (
    EVALUATION_COLUMNS,
    TOLERANCE,
    build_aligned_evaluation,
    build_pairs,
    expert_target_weights,
    expert_targets_at,
)


def _build(dates, make_flat_prices, make_states, symbols=("A", "B", "C", "D"), ret=None, **state_kw):
    prices = make_flat_prices(dates, list(symbols), ret or {})
    states = make_states(dates, list(symbols), **state_kw)
    return build_aligned_evaluation(dates, prices, states)


def test_columns_and_anchor_count(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(dates, make_flat_prices, make_states)
    assert list(ev.columns) == EVALUATION_COLUMNS
    # 40 dates, step 5, horizon 5 -> anchors at 0,5,...,30 (7 anchors) x 2 experts
    assert ev["anchor_id"].nunique() == 7
    assert len(ev) == 14


def test_non_overlapping_windows(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(dates, make_flat_prices, make_states)
    tech = ev[ev["expert_id"] == "technical"].sort_values("anchor_id")
    for k, row in tech.iterrows():
        anchor_idx = int(row["anchor_id"]) * 5
        assert row["anchor_date"] == dates[anchor_idx]
        assert row["execution_at"] == open_time_utc(dates[anchor_idx + 1])
        assert row["outcome_end_at"] == close_time_utc(dates[anchor_idx + 5])
        assert row["feature_as_of"] == close_time_utc(dates[anchor_idx])
    # next anchor's date == previous anchor's exit date (adjacent, non-overlapping)
    anchor_dates = sorted(tech["anchor_date"].tolist())
    assert anchor_dates[1] == dates[5]


def test_same_benchmark_both_experts(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(dates, make_flat_prices, make_states, ret={"A": 0.10, "B": 0.0, "C": 0.0, "D": 0.0})
    a = ev[ev["anchor_id"] == 0]
    tech = a[a["expert_id"] == "technical"].iloc[0]
    fund = a[a["expert_id"] == "fundamental"].iloc[0]
    assert tech["benchmark_symbols"] == fund["benchmark_symbols"] == ["A", "B", "C", "D"]
    assert tech["benchmark_gross_return"] == fund["benchmark_gross_return"]


def test_credit_and_hit(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(
        dates,
        make_flat_prices,
        make_states,
        ret={"A": 0.10, "B": 0.0, "C": 0.0, "D": 0.0},
        tech_long=("A",),
        fund_long=("B",),
    )
    a = ev[ev["anchor_id"] == 0]
    benchmark = (0.10 + 0.0 + 0.0 + 0.0) / 4  # 0.025
    tech = a[a["expert_id"] == "technical"].iloc[0]
    fund = a[a["expert_id"] == "fundamental"].iloc[0]
    assert tech["expert_gross_return"] == pytest.approx(0.10)
    assert tech["credit"] == pytest.approx(0.10 - benchmark)
    assert tech["hit"] == 1.0
    assert fund["expert_gross_return"] == pytest.approx(0.0)
    assert fund["credit"] == pytest.approx(0.0 - benchmark)
    assert fund["hit"] == 0.0


def test_cash_target_when_no_selection(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(dates, make_flat_prices, make_states, ret={"A": 0.10, "B": 0.0, "C": 0.0, "D": 0.0}, tech_long=(), fund_long=("B",))
    a = ev[ev["anchor_id"] == 0]
    tech = a[a["expert_id"] == "technical"].iloc[0]
    assert bool(tech["available"]) is True
    assert bool(tech["cash_target"]) is True
    assert tech["selected_symbols"] == []
    assert tech["expert_gross_return"] == 0.0
    assert tech["credit"] == pytest.approx(-0.025)


def test_unavailable_when_all_unavailable(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(dates, make_flat_prices, make_states, tech_available=False, fund_long=("B",))
    a = ev[ev["anchor_id"] == 0]
    tech = a[a["expert_id"] == "technical"].iloc[0]
    assert bool(tech["available"]) is False
    assert bool(tech["cash_target"]) is False
    assert math.isnan(tech["credit"])
    assert math.isnan(tech["hit"])
    # anchor is not a valid pair (technical unavailable)
    pairs = build_pairs(ev)
    assert 0 not in set(pairs["anchor_id"])


def test_missing_price_fails_anchor(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    prices = make_flat_prices(dates, ["A", "B", "C", "D"], {"A": 0.10})
    # remove the exit bar for symbol A at the first anchor's exit date
    prices["A"] = prices["A"].drop(dates[5])
    states = make_states(dates, ["A", "B", "C", "D"], tech_long=("A",), fund_long=("B",))
    ev = build_aligned_evaluation(dates, prices, states)
    a = ev[ev["anchor_id"] == 0]
    assert all(a["failure_reason"].str.startswith("missing_price:"))
    assert all(pd.isna(a["credit"]))
    # a failed anchor is not a valid pair
    assert 0 not in set(build_pairs(ev)["anchor_id"])


def test_hit_zero_when_credit_exactly_zero(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    # flat universe -> every expert gross == benchmark == 0 -> credit exactly 0
    ev = _build(dates, make_flat_prices, make_states, ret={}, tech_long=("A",), fund_long=("B",))
    a = ev[ev["anchor_id"] == 0]
    for expert in ("technical", "fundamental"):
        r = a[a["expert_id"] == expert].iloc[0]
        assert r["credit"] == 0.0
        assert r["hit"] == 0.0  # tolerance: exact zero is not a positive excess


def test_outcome_available_at_and_maturity(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(dates, make_flat_prices, make_states)
    a = ev[ev["anchor_id"] == 0]
    row = a[a["expert_id"] == "technical"].iloc[0]
    assert row["outcome_available_at"] == close_time_utc(dates[5])
    # mature exactly at the next anchor's feature time
    next_anchor = ev[ev["anchor_id"] == 1]["feature_as_of"].iloc[0]
    assert row["outcome_available_at"] == next_anchor


def test_deterministic(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    a = _build(dates, make_flat_prices, make_states, ret={"A": 0.10})
    b = _build(dates, make_flat_prices, make_states, ret={"A": 0.10})
    pd.testing.assert_frame_equal(a, b)


def test_future_bars_do_not_change_past_anchors(make_dates, make_flat_prices, make_states):
    dates = make_dates(60)
    full = _build(dates, make_flat_prices, make_states, ret={"A": 0.10, "B": 0.0})
    truncated = _build(dates[:45], make_flat_prices, make_states, ret={"A": 0.10, "B": 0.0})
    # anchors fully within the truncated window (0..7) must be identical
    common = full[full["anchor_id"] <= 7]
    pd.testing.assert_frame_equal(
        common.reset_index(drop=True), truncated.reset_index(drop=True)
    )


def test_expert_targets_at_reconstructs_equal_weight(make_dates, make_flat_prices, make_states):
    dates = make_dates(40)
    ev = _build(dates, make_flat_prices, make_states, ret={"A": 0.10, "B": 0.0}, tech_long=("A", "B"), fund_long=("B",))
    targets = expert_targets_at(ev, 0)
    assert targets["technical"] == {"A": 0.5, "B": 0.5}
    assert targets["fundamental"] == {"B": 1.0}
