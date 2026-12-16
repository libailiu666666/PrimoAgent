"""Fundamental expert tests (Gate 3B-1).

The corrected Fundamental Expert is a cross-sectional monthly top-K wrapper of
the frozen Gate 2 ``fundamental_only`` rule. These tests verify: (1) parity of
the ROA formula with Gate 2, (2) exact equivalence of the selection set with
``FundamentalStrategy`` under identical date/universe input, (3) that top-K maps
to +1, unselected-but-computable maps to 0, no-ROA and non-rebalance dates are
``available=False``, and (4) no -1/SELL is ever emitted.
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from src.experts.fundamental import FundamentalExpert, latest_roa
from src.experts.signal import EXPERT_FUNDAMENTAL
from src.experts.signal import feature_and_signal_time
from src.experiments import strategies as strat_mod
from src.experiments.strategies import FundamentalStrategy, _is_first_trading_day


@pytest.fixture(autouse=True)
def _clear_roa_cache():
    strat_mod._ROA_CACHE.clear()
    yield
    strat_mod._ROA_CACHE.clear()


def _facts(rows):
    cols = ["concept", "unit", "end", "val", "accn"]
    return pd.DataFrame(rows, columns=cols)


def _store_returning(facts):
    class _Store:
        def get_fundamentals(self, symbol, as_of):
            return facts

    return _Store()


def _store_with_roas(roas):
    """Duck-typed store whose ROA per symbol equals ``roas[sym]`` (Assets=1000)."""

    class _Store:
        def get_fundamentals(self, symbol, as_of):
            sym = str(symbol).upper()
            if sym not in roas:
                return pd.DataFrame()
            return _facts(
                [
                    {"concept": "NetIncomeLoss", "unit": "USD", "end": "2024-12-31", "val": roas[sym] * 1000.0, "accn": f"ni-{sym}"},
                    {"concept": "Assets", "unit": "USD", "end": "2024-12-31", "val": 1000.0, "accn": f"as-{sym}"},
                ]
            )

    return _Store()


def _two_concept_facts():
    return _facts(
        [
            {"concept": "NetIncomeLoss", "unit": "USD", "end": "2024-12-31", "val": 120.0, "accn": "ni2"},
            {"concept": "NetIncomeLoss", "unit": "USD", "end": "2023-12-31", "val": 100.0, "accn": "ni1"},
            {"concept": "Assets", "unit": "USD", "end": "2024-12-31", "val": 1100.0, "accn": "as2"},
            {"concept": "Assets", "unit": "USD", "end": "2023-12-31", "val": 1000.0, "accn": "as1"},
        ]
    )


# ---- ROA formula parity (unchanged low-level helper) ----


def test_latest_roa_uses_max_common_end():
    roa, evidence = latest_roa(_two_concept_facts())
    assert roa == pytest.approx(120.0 / 1100.0)
    assert set(evidence) == {"ni2", "as2"}


def test_parity_with_gate2_formula():
    facts = _two_concept_facts()
    strategy = FundamentalStrategy(params={}, store=_store_returning(facts))
    strategy_roa = strategy._compute_roa("AAPL", pd.Timestamp("2025-01-02"), "NetIncomeLoss", "Assets")

    roa, _ = latest_roa(facts)
    assert roa == pytest.approx(strategy_roa)


def test_missing_concept_returns_none():
    facts = _facts([{"concept": "Assets", "unit": "USD", "end": "2024-12-31", "val": 100.0, "accn": "as"}])
    assert latest_roa(facts) == (None, [])


def test_zero_assets_returns_none():
    facts = _facts(
        [
            {"concept": "NetIncomeLoss", "unit": "USD", "end": "2024-12-31", "val": 120.0, "accn": "ni"},
            {"concept": "Assets", "unit": "USD", "end": "2024-12-31", "val": 0.0, "accn": "as"},
        ]
    )
    assert latest_roa(facts) == (None, [])


def test_empty_facts_returns_none():
    assert latest_roa(pd.DataFrame()) == (None, [])
    assert latest_roa(None) == (None, [])


# ---- corrected cross-sectional top-K wrapper ----


def test_top_k_selection_and_no_short():
    roas = {"AAPL": 0.10, "MSFT": 0.20, "GOOG": 0.05, "AMZN": 0.30, "TSLA": -0.01}
    store = _store_with_roas(roas)
    dates = list(pd.bdate_range("2025-01-02", periods=10))
    expert = FundamentalExpert(store, top_k=3)
    sigs = expert.build(list(roas), dates)

    rb = dates[0]  # first trading day of January -> monthly rebalance date
    by_sym = {s.symbol: s for s in sigs if s.date == rb}

    assert by_sym["AMZN"].signal == 1 and by_sym["AMZN"].raw_score == pytest.approx(0.30)
    assert by_sym["MSFT"].signal == 1
    assert by_sym["AAPL"].signal == 1
    # unselected but computable ROA -> flat (0), NOT a sell
    assert by_sym["GOOG"].signal == 0
    assert by_sym["TSLA"].signal == 0  # negative ROA still maps to 0, not -1
    assert all(s.signal != -1 for s in sigs)
    assert all(s.available for s in sigs if s.date == rb)


def test_non_rebalance_dates_are_unavailable():
    roas = {"AAPL": 0.10, "MSFT": 0.20}
    store = _store_with_roas(roas)
    dates = list(pd.bdate_range("2025-01-02", periods=10))
    expert = FundamentalExpert(store, top_k=1)
    sigs = expert.build(list(roas), dates)
    for s in sigs:
        if s.date != dates[0]:
            assert s.available is False
            assert s.signal == 0


def test_no_roa_symbol_is_unavailable_on_rebalance():
    store = _store_with_roas({"AAPL": 0.10})
    dates = list(pd.bdate_range("2025-01-02", periods=10))
    expert = FundamentalExpert(store, top_k=1)
    sigs = expert.build(["AAPL", "MSFT"], dates)

    rb = dates[0]
    by_sym = {s.symbol: s for s in sigs if s.date == rb}
    assert by_sym["AAPL"].available is True and by_sym["AAPL"].signal == 1
    assert by_sym["MSFT"].available is False and by_sym["MSFT"].signal == 0


def test_unavailable_when_store_empty():
    expert = FundamentalExpert(_store_with_roas({}), top_k=3)
    sigs = expert.build(["AAPL", "MSFT"], list(pd.bdate_range("2025-01-02", periods=10)))
    assert all(s.available is False and s.signal == 0 for s in sigs)


def test_evidence_ids_are_accessions():
    store = _store_with_roas({"AAPL": 0.10})
    dates = list(pd.bdate_range("2025-01-02", periods=10))
    expert = FundamentalExpert(store, top_k=1)
    sigs = expert.build(["AAPL"], dates)
    s = next(s for s in sigs if s.date == dates[0])
    assert set(s.evidence_ids) == {"ni-AAPL", "as-AAPL"}


def test_equivalence_with_gate2_fundamental_strategy():
    """The Expert's top-K selection set must equal Gate 2 ``FundamentalStrategy``."""
    roas = {"AAPL": 0.10, "MSFT": 0.20, "GOOG": 0.05, "AMZN": 0.30, "TSLA": -0.01}
    store = _store_with_roas(roas)
    dates = list(pd.bdate_range("2025-01-02", periods=45))

    strategy = FundamentalStrategy(params={"top_k": 3}, store=store)
    expert = FundamentalExpert(store, top_k=3)
    sigs = expert.build(list(roas), dates)

    selected_by_date = {}
    for s in sigs:
        if s.available and s.signal == 1:
            selected_by_date.setdefault(s.date, set()).add(s.symbol)

    for d in dates:
        if not _is_first_trading_day(d, dates):
            continue
        # Gate 2 and the Expert must query the same PIT cut, not midnight T.
        view = SimpleNamespace(as_of=feature_and_signal_time(d)[0], prices={s: None for s in roas})
        weights = strategy.target_weights(d, view)
        gate2_selected = set(weights.keys())
        expert_selected = selected_by_date.get(d, set())
        assert expert_selected == gate2_selected, f"selection mismatch on {d.date()}"
