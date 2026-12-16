from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dashboard.services import api, backtesting


def test_meta_demo_is_paired():
    result = api.get_trading_decision("META", "2025-05-28")
    assert result["base_signal"] == result["final_signal"] == "BUY"
    assert (result["base_position"], result["final_position"]) == (60, 18)
    assert result["source"] == "模拟干预"
    replay = api.get_trading_decision("META", "2025-05-28", data_mode="replay")
    assert "final_position" not in replay
    assert replay["legacy_signal"] == "BUY"


def test_available_handoff_cases_preserve_counts_and_future_outcomes():
    cases = api.cases()
    if not cases:
        pytest.skip("Run import_handoff.py to verify delivered case snapshots.")
    assert len(api.events()) == 31
    assert [api.get_risk_analysis(**c["input_request"])["sample_count"] for c in cases] == [1, 17, 0]
    news = dict(cases[0]["input_request"]["news"][0], text="这是一篇与 AI 无关的新稿。")
    result = api.get_risk_analysis("MSFT", [news], "2023-09-19")
    assert result["source"] == "本地规则初筛" and "actual" not in result


def test_dated_news_must_be_public_before_analysis_date():
    with pytest.raises(api.DashboardError):
        api.get_risk_analysis("META", [{"known_at": "2025-01-01"}], "2025-01-01")


def test_pressure_test_rebalances_only_c_after_eligibility(monkeypatch):
    prices = pd.DataFrame({
        "date": ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"],
        "adjOpen": [100., 98., 97., 96.],
        "adjClose": [100., 98., 97., 96.],
    })
    monkeypatch.setattr(backtesting.local, "market", lambda _: prices)
    case = {"input_request": {"analysis_date": "2024-01-04"}}
    result = api.get_backtest("TSLA", "2024-01-01", "2024-01-05", "scenario", case=case)
    assert result["event_date"] == "2024-01-04"
    a, b, c = result["series"]
    assert a["n_trades"] == b["n_trades"] == 1
    assert c["fills"][-1]["date"] == result["event_date"]
    assert c["fills"][-1]["direction"] == "SELL"
    assert c["total_return"] > b["total_return"]
    assert api.get_backtest("TSLA", "2024-01-04", "2024-01-05", "scenario", case=case)["status"] == "no_data"
