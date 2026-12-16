import pandas as pd

from src.news_agents_v2.agents import (
    MockAuditorV2,
    MockReviewerV2,
    abstain_analysis_v2,
    rule_baseline_analysis_v2,
)
from src.news_agents_v2.schema import NewsAnalysisV2


def _draft(evidence, **overrides):
    kw = dict(
        analysis_id="d1",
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
        field_evidence={"target_impact_direction": ("Profit rose 20%.",)},
        uncertainty=0.5,
        abstain=False,
        uncertain_fields={},
        feature_as_of=evidence.available_at,
        model_version="m",
        prompt_version="p",
        analysis_generated_at=evidence.available_at,
    )
    kw.update(overrides)
    return NewsAnalysisV2(**kw)


def test_reviewer_legal_mixed_confirmed(make_evidence):
    e = make_evidence()
    d = _draft(e, target_impact_direction="mixed",
               field_evidence={"target_impact_direction": ("Profit rose 20%.",)})
    decision, revised, note = MockReviewerV2().review(e, d)
    assert decision == "confirm"
    assert revised is None


def test_reviewer_invalid_citation_revised(make_evidence):
    e = make_evidence()
    d = _draft(e, field_evidence={
        "target_impact_direction": ("Profit rose 20%.", "NOT IN TEXT"),
    })
    decision, revised, note = MockReviewerV2().review(e, d)
    assert decision == "revise"
    assert revised is not None
    # 修正后只保留逐字存在的 span。
    assert all(s in e.text() for spans in revised.field_evidence.values() for s in spans)


def test_reviewer_fully_invalid_citation_rejected(make_evidence):
    e = make_evidence()
    d = _draft(e, field_evidence={"target_impact_direction": ("NOT IN TEXT",)})
    decision, revised, note = MockReviewerV2().review(e, d)
    assert decision == "reject"
    assert revised is None


def test_auditor_legal_mixed_accepted(make_evidence):
    e = make_evidence()
    d = _draft(e, target_impact_direction="mixed",
               field_evidence={"target_impact_direction": ("Profit rose 20%.",)})
    r = MockAuditorV2().audit(e, d)
    assert r.verdict == "accept"


def test_auditor_abstain_not_claimed_correct(make_evidence):
    e = make_evidence()
    a = abstain_analysis_v2(e, "insufficient_evidence_no_text", "m", "p")
    r = MockAuditorV2().audit(e, a)
    assert r.verdict == "accept"
    assert r.fact_support_valid is False
    assert "appropriateness" in r.reason  # 不再声称 correctly abstained


def test_auditor_non_verbatim_revise_not_reject(make_evidence):
    e = make_evidence()
    d = _draft(e, field_evidence={"target_impact_direction": ("NOT IN TEXT",)})
    r = MockAuditorV2().audit(e, d)
    assert r.verdict == "revise"


def test_auditor_entity_mismatch_reject(make_evidence):
    e = make_evidence()
    d = _draft(e, target_company="MSFT")
    r = MockAuditorV2().audit(e, d)
    assert r.verdict == "reject"
    assert r.entity_consistent is False


def test_rule_baseline_abstains_when_nothing_judgable(make_evidence):
    """边界回归：无事件别名命中且 ticker 不在文本 → 规则基线整体弃权而非硬造非弃权分析。"""
    e = make_evidence(
        title="Neighborhood picnic scheduled",
        summary="Residents gather for a weekend outdoor event.",
        ticker="XYZ",
    )
    a = rule_baseline_analysis_v2(e)
    assert a.abstain is True
    assert a.abstain_reason == "rule baseline cannot judge any field"


def test_rule_baseline_judges_normal_event(make_evidence):
    """回归：有事件别名且 ticker 直接相关时不弃权，正常判断。"""
    e = make_evidence()  # "AAPL beats earnings" / "Profit rose 20%."
    a = rule_baseline_analysis_v2(e)
    assert a.abstain is False
    assert a.article_event_type == "earnings"
