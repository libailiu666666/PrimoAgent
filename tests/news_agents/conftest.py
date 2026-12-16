import pandas as pd
import pytest

from src.news_evidence.schema import NewsEvidenceRecord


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
