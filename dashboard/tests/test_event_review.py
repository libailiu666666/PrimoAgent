"""Real article checks for the integrated offline distribution."""
from importlib.util import find_spec
from unittest.mock import patch

import pytest

from dashboard.services import api

pytestmark = pytest.mark.skipif(
    not api.cases() or not api.live_available() or not find_spec("ai_safety_engine")
    or not (api.local.REPO / "output/data").is_dir(),
    reason="Needs the integrated historical dataset and analysis engine",
)


@pytest.mark.parametrize("ticker,level,n", [("TSLA", "high", 17), ("MSFT", "high", 1), ("AMZN", "medium", 0)])
def test_recompute_news(ticker, level, n):
    request = next(c["input_request"] for c in api.cases() if c["input_request"]["symbol"] == ticker)
    with patch("requests.sessions.Session.request", side_effect=RuntimeError("offline")) as net:
        result = api.analyze_article(ticker, request["news"], request["analysis_date"])
        net.assert_not_called()
    assert result["method"] == "rule_offline"
    assert result["risk_level"] == level and result["sample_count"] == n
    assert result["evidence"] and result["pit_audit"]["accepted_news_count"] == 1
    assert "actual" not in result


def test_decision_uses_article_and_history():
    q = next(c["input_request"] for c in api.cases() if c["input_request"]["symbol"] == "TSLA")
    early = api.event_decision(q, "2024-04-25")
    late = api.event_decision(q, "2024-05-01")
    assert early["base_signal"] == early["final_signal"] == "HOLD"
    assert late["base_signal"] == late["final_signal"] == "BUY"
    assert (late["base_position"], late["final_position"]) == (10, 3)
    assert late["pit_check"]["passed"]
    assert not late["risk"]["validation"]["formal_source_verified"]
    with pytest.raises(api.DashboardError):
        api.event_decision(q, "2024-04-24")


def test_changed_article_does_not_reuse_risk():
    q = next(c["input_request"] for c in api.cases() if c["input_request"]["symbol"] == "TSLA")
    news = dict(q["news"][0], title="Tesla publishes investor calendar",
                text="Tesla announced its next quarterly meeting date.")
    risk = api.analyze_article("TSLA", [news], "2024-04-25")
    assert risk["risk_level"] in {"none", "unknown"}
    assert not risk.get("is_ai_event")


def test_event_toggle_and_audit():
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    assert not app.exception and not app.error
    assert app.session_state["trade_result"]["event_analysis"]["method"] == "rule_offline"
    for enabled, expected in [(False, 10), (True, 3)]:
        app.toggle[0].set_value(enabled).run()
        assert next(v.value for v in app.metric if v.label == "当前交易比例") == f"{expected}%"
        app.switch_page("pages/audit.py").run()
        assert app.dataframe[0].value.iloc[0]["当前比例"] == expected
        app.switch_page("pages/trading.py").run()
        assert app.toggle[0].value is enabled
    assert len(app.session_state["decisions"]) == 1
