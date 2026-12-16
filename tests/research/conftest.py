"""Shared fixtures for P6 research-layer tests."""
from __future__ import annotations

import pandas as pd
import pytest


@pytest.fixture(scope="session")
def research_context():
    """Load the frozen research context once (skips if artifacts are absent)."""
    from src.research.context import load_context

    try:
        return load_context()
    except Exception as exc:  # pragma: no cover - environment without artifacts
        pytest.skip(f"frozen artifacts unavailable: {exc}")


@pytest.fixture
def make_decision():
    """A minimal synthetic risk-decision dict matching _decision_record shape."""

    def _make(mode="r1", **overrides):
        base = {
            "mode": mode,
            "original_weights": {"A": 0.5, "B": 0.5},
            "final_weights": {"A": 0.4, "B": 0.4},
            "final_stock_exposure": 0.8,
            "estimated_vol": 0.1875,
            "vol_scale_k": 0.8,
            "n_returns": 60,
            "vol_reason": "",
            "risk_adjusted_weights": {"A": 0.4, "B": 0.4},
            "turnover": None,
            "turnover_eta": None,
            "turnover_controlled": False,
            "first_build": False,
            "fixed_exposure": None,
            "flags": [],
            "anchor_date": "2024-01-03",
            "base_stock_exposure": 1.0,
            "missing_symbols": [],
        }
        base.update(overrides)
        return base

    return _make


class StubContext:
    """Minimal stand-in for the pieces of ResearchContext the passport needs."""

    def __init__(self, data_version="abc123", config_hash="def456"):
        self.data_version = data_version
        self.config_hash = config_hash
        self.dates = [
            pd.Timestamp("2024-01-02"),
            pd.Timestamp("2024-01-03"),
            pd.Timestamp("2024-01-04"),
        ]

    def next_trading_date(self, d):
        d = pd.Timestamp(d).normalize()
        if d not in self.dates:
            return None
        i = self.dates.index(d)
        return self.dates[i + 1] if i + 1 < len(self.dates) else None


@pytest.fixture
def stub_context():
    return StubContext()
