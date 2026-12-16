import pytest

from src.config.paths import NEWS_DATA_DIR
from src.news_evidence.subset import (
    TRACK_A_30,
    TRACK_B_8,
    build_trusted_subset,
    coverage_stats,
)
from src.news_evidence.validate import validate

PRIMARY = NEWS_DATA_DIR / "news_events_primary.parquet"

pytestmark = pytest.mark.skipif(
    not PRIMARY.exists(), reason="frozen news_events_primary.parquet missing"
)


def test_limited_subset_tier_a_b_only():
    ev = build_trusted_subset(strict=False)
    assert set(ev["source_quality"].unique()).issubset({2, 3})
    assert set(ev["ticker"].unique()).issubset(set(TRACK_A_30))
    assert ev["evidence_id"].nunique() == len(ev)
    assert validate(ev)["problems"] == []


def test_strict_subset_tier_a_only():
    ev = build_trusted_subset(strict=True)
    assert set(ev["source_quality"].unique()) == {3}
    assert set(ev["provider"].unique()) == {"sec"}


def test_coverage_stats_shape():
    ev = build_trusted_subset(strict=False)
    cov = coverage_stats(ev)
    assert cov["n_evidence"] == len(ev)
    assert cov["n_tickers"] == ev["ticker"].nunique()
    assert "by_ticker_year" in cov and "by_year" in cov


def test_track_b_is_subset_of_track_a():
    assert set(TRACK_B_8).issubset(set(TRACK_A_30))
