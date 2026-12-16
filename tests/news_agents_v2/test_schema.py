import pytest

from src.news_agents_v2.schema import (
    JUDGMENT_FIELDS,
    NewsAnalysisV2,
    build_json_schema,
    is_json_schema_valid,
)


def _base(**overrides):
    kw = dict(
        analysis_id="a1",
        evidence_id="e" * 16,
        article_id="a" * 16,
        actual_entities=("AAPL",),
        article_event_type="earnings",
        article_risk_category="earnings",
        target_company="AAPL",
        target_relevance="direct",
        target_event_type="earnings",
        target_impact_direction="positive",
        target_risk_category="earnings",
        field_evidence={"target_impact_direction": ("Profit rose 20%.",)},
        uncertainty=0.5,
        abstain=False,
        uncertain_fields={},
        feature_as_of="2025-01-02T12:00:00+00:00",
        model_version="m",
        prompt_version="p",
        analysis_generated_at="2026-12-10T00:00:00+00:00",
    )
    kw.update(overrides)
    return kw


def test_legal_mixed_direction_allowed():
    a = NewsAnalysisV2(**_base(target_impact_direction="mixed"))
    assert a.target_impact_direction == "mixed"


def test_field_level_null_requires_reason():
    with pytest.raises(ValueError):
        NewsAnalysisV2(**_base(target_impact_direction=None))


def test_empty_citation_rejected():
    with pytest.raises(ValueError):
        NewsAnalysisV2(**_base(field_evidence={}))


def test_abstain_forbids_evidence():
    with pytest.raises(ValueError):
        NewsAnalysisV2(**_base(abstain=True, abstain_reason="no text"))


def test_non_abstain_requires_judged_field():
    with pytest.raises(ValueError):
        NewsAnalysisV2(**_base(
            actual_entities=(), article_event_type=None, article_risk_category=None,
            target_event_type=None, target_impact_direction=None, target_risk_category=None,
            uncertain_fields={f: "x" for f in JUDGMENT_FIELDS},
        ))


def test_bad_target_relevance_rejected():
    with pytest.raises(ValueError):
        NewsAnalysisV2(**_base(target_relevance="maybe"))


def test_json_schema_typed_and_closed():
    s = build_json_schema()
    assert s["type"] == "object"
    assert s["additionalProperties"] is False
    assert "analysis_id" in s["required"]
    assert s["properties"]["target_relevance"]["enum"] == list(("direct", "indirect_or_reference", "unsupported"))


def test_is_json_schema_valid_roundtrip():
    s = build_json_schema()
    rec = NewsAnalysisV2(**_base()).to_record()
    assert is_json_schema_valid(rec, s) is True


def test_is_json_schema_valid_rejects_extra_key():
    s = build_json_schema()
    rec = NewsAnalysisV2(**_base()).to_record()
    rec["bogus"] = 1
    assert is_json_schema_valid(rec, s) is False
