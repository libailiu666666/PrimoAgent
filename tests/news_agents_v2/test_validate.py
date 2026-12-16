from src.news_agents_v2.schema import NewsAnalysisV2
from src.news_agents_v2.validate import citation_exists, validate


def _analysis(evidence, **overrides):
    kw = dict(
        analysis_id="a1",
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


def test_validate_clean(make_evidence):
    e = make_evidence()
    assert validate(_analysis(e), e) == []


def test_validate_article_id_mismatch(make_evidence):
    e = make_evidence()
    a = _analysis(e, article_id="b" * 16)
    problems = validate(a, e)
    assert any("article_id" in p for p in problems)


def test_validate_evidence_id_mismatch(make_evidence):
    e = make_evidence()
    a = _analysis(e, evidence_id="f" * 16)
    assert any("evidence_id" in p for p in validate(a, e))


def test_validate_target_company_mismatch(make_evidence):
    e = make_evidence()
    a = _analysis(e, target_company="MSFT")
    assert any("target_company" in p for p in validate(a, e))


def test_validate_feature_as_of_mismatch(make_evidence):
    import pandas as pd
    e = make_evidence()
    a = _analysis(e, feature_as_of=pd.Timestamp("2020-01-01", tz="UTC"))
    assert any("feature_as_of" in p for p in validate(a, e))


def test_validate_non_verbatim_span(make_evidence):
    e = make_evidence()
    a = _analysis(e, field_evidence={"target_impact_direction": ("NOT IN TEXT",)})
    assert any("verbatim" in p for p in validate(a, e))


def test_citation_exists_non_verbatim_is_false(make_evidence):
    e = make_evidence()
    a = _analysis(e, field_evidence={"target_impact_direction": ("NOT IN TEXT",)})
    assert citation_exists(a, e) is False


def test_citation_exists_verbatim_is_true(make_evidence):
    e = make_evidence()
    a = _analysis(e, field_evidence={"target_impact_direction": ("Profit rose 20%.",)})
    assert citation_exists(a, e) is True


def test_validate_unknown_event_vocab(make_evidence):
    e = make_evidence()
    a = _analysis(e, article_event_type="bogus-event")
    assert any("vocabulary" in p for p in validate(a, e))
