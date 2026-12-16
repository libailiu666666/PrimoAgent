import pandas as pd
import pytest

from src.news_agents.contracts import (
    ARM_IDS,
    AUDIT_VERDICTS,
    REVIEW_DECISIONS,
    ArmResult,
    AuditResult,
    SelfReviewResult,
    UsageRecord,
)


def _ts(s):
    return pd.Timestamp(s, tz="UTC")


def test_arm_ids_frozen():
    assert ARM_IDS == ("N0", "N1", "N2", "N3")


def test_audit_verdicts_frozen():
    assert AUDIT_VERDICTS == ("accept", "reject", "revise", "abstain")


def test_review_decisions_frozen():
    assert REVIEW_DECISIONS == ("confirm", "revise")


def test_audit_result_rejects_bad_verdict():
    with pytest.raises(ValueError):
        AuditResult(
            audit_id="x", analysis_id="y", evidence_id="z", verdict="bogus",
            reason="r", citation_valid=True, fact_support_valid=True,
            prompt_injection_detected=False, model_version="m", prompt_version="p",
            audit_generated_at=_ts("2025-01-02T00:00:00Z"),
        )


def test_audit_result_requires_reason():
    with pytest.raises(ValueError):
        AuditResult(
            audit_id="x", analysis_id="y", evidence_id="z", verdict="accept",
            reason=" ", citation_valid=True, fact_support_valid=True,
            prompt_injection_detected=False, model_version="m", prompt_version="p",
            audit_generated_at=_ts("2025-01-02T00:00:00Z"),
        )


def test_self_review_rejects_bad_decision():
    with pytest.raises(ValueError):
        SelfReviewResult(
            review_id="x", analysis_id="y", evidence_id="z", decision="nope",
            revision_note="", model_version="m", prompt_version="p",
            review_generated_at=_ts("2025-01-02T00:00:00Z"),
        )


def test_arm_result_rejects_bad_arm(make_evidence):
    from src.news_agents.analyst import rule_baseline_analysis

    a = rule_baseline_analysis(make_evidence())
    with pytest.raises(ValueError):
        ArmResult("N9", a.evidence_id, a)


def test_usage_record_marks_mock_by_default():
    u = UsageRecord(n_llm_calls=0, model_versions=(), prompt_versions=())
    assert u.is_mock is True
    assert u.input_tokens == 0 and u.output_tokens == 0 and u.latency_ms == 0
