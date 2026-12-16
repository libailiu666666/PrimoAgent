import pandas as pd
import pytest

from src.news_evidence.schema import NewsEvidenceRecord
from src.news_agents_v2.schema import NewsAnalysisV2


def _ts(s):
    return pd.Timestamp(s, tz="UTC")


@pytest.fixture
def make_evidence():
    def _make(title="AAPL beats earnings", summary="Profit rose 20%.", ticker="AAPL"):
        return NewsEvidenceRecord(
            evidence_id="e" * 16,
            article_id="a" * 16,
            ticker=ticker,
            provider="finnhub",
            event_kind="news",
            title=title,
            summary=summary,
            source="Reuters",
            url="https://example.com/a",
            published_at=_ts("2025-01-02T12:00:00Z"),
            available_at=_ts("2025-01-02T12:00:00Z"),
            retrieved_at=_ts("2026-09-14T03:31:54Z"),
            source_quality=2,
            event_type="earnings",
        )

    return _make


@pytest.fixture
def make_draft():
    """构造一条可注入第一轮草稿的分析；spans 可指定为非法以复现修订分支。"""
    def _make(evidence, spans=("Profit rose 20%.",)):
        return NewsAnalysisV2(
            analysis_id="draft123",
            evidence_id=evidence.evidence_id,
            article_id=evidence.article_id,
            actual_entities=(evidence.ticker,),
            article_event_type="earnings",
            article_risk_category="earnings",
            target_company=evidence.ticker,
            target_relevance="direct",
            target_event_type="earnings",
            target_impact_direction="positive",
            target_risk_category="earnings",
            field_evidence={"target_impact_direction": tuple(spans)},
            uncertainty=0.5,
            abstain=False,
            uncertain_fields={},
            feature_as_of=evidence.available_at,
            model_version="test-analyst",
            prompt_version="test-prompt",
            analysis_generated_at=_ts("2026-12-10T00:00:00Z"),
        )

    return _make
