import pandas as pd
import pytest

from src.news_evidence.schema import (
    EvidenceSpan,
    LLMNewsAnalysis,
    NewsEvidenceRecord,
    make_evidence_id,
)


def _ts(s):
    return pd.Timestamp(s, tz="UTC")


def _evidence(**over):
    base = dict(
        evidence_id="e" * 16,
        article_id="a" * 16,
        ticker="AAPL",
        provider="finnhub",
        event_kind="news",
        title="AAPL beats earnings estimates",
        summary="Quarterly profit rose 20% on strong iPhone sales.",
        source="Reuters",
        url="https://example.com/a",
        published_at=_ts("2025-01-02T12:00:00Z"),
        available_at=_ts("2025-01-02T12:00:00Z"),
        retrieved_at=_ts("2026-09-14T03:31:54Z"),
        source_quality=2,
        event_type="earnings",
    )
    base.update(over)
    return NewsEvidenceRecord(**base)


def test_make_evidence_id_deterministic_and_unique():
    a = make_evidence_id("id1", "AAPL")
    b = make_evidence_id("id1", "AAPL")
    c = make_evidence_id("id1", "MSFT")
    assert a == b
    assert a != c
    assert len(a) == 16


def test_evidence_ticker_uppercased_and_has_body():
    e = _evidence(ticker="aapl")
    assert e.ticker == "AAPL"
    assert e.has_body is True
    assert "beats" in e.text()


def test_evidence_rejects_available_before_published():
    with pytest.raises(ValueError):
        _evidence(available_at=_ts("2025-01-01T00:00:00Z"))


def test_evidence_naive_timestamp_rejected():
    with pytest.raises(Exception):
        _evidence(published_at=pd.Timestamp("2025-01-02 12:00:00"))


def test_evidence_bad_source_quality_rejected():
    with pytest.raises(ValueError):
        _evidence(source_quality=9)


def test_analysis_abstain_requires_reason():
    with pytest.raises(ValueError):
        LLMNewsAnalysis(
            analysis_id="z" * 16,
            evidence_id="e" * 16,
            article_id="a" * 16,
            company="AAPL",
            event_type="",
            impact_direction="neutral",
            risk_category="other",
            evidence_spans=[],
            uncertainty=1.0,
            abstain=True,
            feature_as_of=_ts("2025-01-02T12:00:00Z"),
            model_version="mock",
            prompt_version="v1",
            analysis_generated_at=_ts("2026-12-10T00:00:00Z"),
        )


def test_analysis_abstain_rejects_spans():
    with pytest.raises(ValueError):
        LLMNewsAnalysis(
            analysis_id="z" * 16,
            evidence_id="e" * 16,
            article_id="a" * 16,
            company="AAPL",
            event_type="earnings",
            impact_direction="positive",
            risk_category="earnings",
            evidence_spans=[EvidenceSpan(text="beats")],
            uncertainty=0.5,
            abstain=True,
            abstain_reason="insufficient_evidence_no_text",
            feature_as_of=_ts("2025-01-02T12:00:00Z"),
            model_version="mock",
            prompt_version="v1",
            analysis_generated_at=_ts("2026-12-10T00:00:00Z"),
        )


def test_analysis_closed_sets_and_uncertainty():
    ev = _evidence()
    with pytest.raises(ValueError):
        LLMNewsAnalysis(
            analysis_id="z" * 16, evidence_id=ev.evidence_id, article_id=ev.article_id,
            company="AAPL", event_type="earnings", impact_direction="sideways",
            risk_category="earnings", evidence_spans=[EvidenceSpan(text="beats")],
            uncertainty=0.5, abstain=False, feature_as_of=ev.available_at,
            model_version="mock", prompt_version="v1",
            analysis_generated_at=_ts("2026-12-10T00:00:00Z"),
        )
    with pytest.raises(ValueError):
        LLMNewsAnalysis(
            analysis_id="z" * 16, evidence_id=ev.evidence_id, article_id=ev.article_id,
            company="AAPL", event_type="earnings", impact_direction="positive",
            risk_category="not_a_category", evidence_spans=[EvidenceSpan(text="beats")],
            uncertainty=0.5, abstain=False, feature_as_of=ev.available_at,
            model_version="mock", prompt_version="v1",
            analysis_generated_at=_ts("2026-12-10T00:00:00Z"),
        )
