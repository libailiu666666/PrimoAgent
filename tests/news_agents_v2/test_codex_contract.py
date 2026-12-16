import pytest

from src.news_agents_v2.codex_contract import (
    CODEX_FIELDS,
    CLAIM_STATUSES,
    EVIDENCE_SOURCE_FIELDS,
    REASONING_TYPES,
    UNCERTAINTY_LEVELS,
    AnalysisV2Contract,
    EvidenceSpan,
    FieldResult,
    build_codex_schema,
    is_codex_schema_valid,
    validate_codex_contract,
)


def _span(field="title", text="Profit rose 20%."):
    return EvidenceSpan(field=field, start=0, end=len(text), text=text)


def _judged(value="positive", field="target_impact_direction"):
    return FieldResult(
        value=value, abstain=False, abstain_reason=None,
        evidence=(_span(),), claim_status="reported_fact",
        reasoning_type="extraction", uncertainty="low",
        needs_human_review=False, reason="from text",
    )


def _abstain():
    return FieldResult(
        value=None, abstain=True, abstain_reason="no text",
        evidence=(), claim_status=None, reasoning_type=None,
        uncertainty=None, needs_human_review=False, reason="no text",
    )


def _contract(fields=None):
    if fields is None:
        fields = {
            "article_subjects": FieldResult(value=("AAPL",), abstain=False, abstain_reason=None,
                                            evidence=(_span(),), claim_status="reported_fact",
                                            reasoning_type="extraction", uncertainty="low",
                                            needs_human_review=False, reason="subjects"),
            "article_event_type": _judged("earnings", "article_event_type"),
            "article_risk_category": _judged("earnings", "article_risk_category"),
            "target_relation": _judged("direct", "target_relation"),
            "target_impact_direction": _judged("positive", "target_impact_direction"),
        }
    return AnalysisV2Contract(sample_id="v2-" + "a" * 16, target_ticker="AAPL", fields=fields)


def test_closed_sets():
    assert len(CODEX_FIELDS) == 5
    assert set(CODEX_FIELDS) == {"article_subjects", "article_event_type",
                                 "article_risk_category", "target_relation",
                                 "target_impact_direction"}
    assert CLAIM_STATUSES == ("reported_fact", "third_party_opinion_or_forecast",
                              "management_statement_or_forecast", "conditional_or_unverified_claim")
    assert REASONING_TYPES == ("extraction", "limited_text_based_inference",
                               "scope_or_attribution_judgment")
    assert UNCERTAINTY_LEVELS == ("low", "moderate", "high")


def test_evidence_span_rejects_bad_field():
    with pytest.raises(ValueError):
        EvidenceSpan(field="event_type", start=0, end=5, text="hello")
    with pytest.raises(ValueError):
        EvidenceSpan(field="title", start=3, end=2, text="x")
    with pytest.raises(ValueError):
        EvidenceSpan(field="title", start=0, end=5, text="")


def test_field_result_abstain_rules():
    # abstain=true → value 必须 null、abstain_reason 非空
    with pytest.raises(ValueError):
        FieldResult(value="positive", abstain=True, abstain_reason="x", evidence=(),
                    claim_status=None, reasoning_type=None, uncertainty=None,
                    needs_human_review=False, reason="x")
    with pytest.raises(ValueError):
        FieldResult(value=None, abstain=True, abstain_reason="", evidence=(),
                    claim_status=None, reasoning_type=None, uncertainty=None,
                    needs_human_review=False, reason="x")


def test_field_result_non_abstain_requires_evidence_and_null_reason():
    with pytest.raises(ValueError):
        FieldResult(value="positive", abstain=False, abstain_reason=None, evidence=(),
                    claim_status=None, reasoning_type=None, uncertainty=None,
                    needs_human_review=False, reason="x")
    with pytest.raises(ValueError):
        FieldResult(value="positive", abstain=False, abstain_reason="why", evidence=(_span(),),
                    claim_status=None, reasoning_type=None, uncertainty=None,
                    needs_human_review=False, reason="x")


def test_field_result_rejects_bad_enum_metadata():
    with pytest.raises(ValueError):
        FieldResult(value="positive", abstain=False, abstain_reason=None, evidence=(_span(),),
                    claim_status="made_up", reasoning_type="extraction", uncertainty="low",
                    needs_human_review=False, reason="x")


def test_field_result_needs_human_review_is_evaluator_side():
    # 模型产出未裁决（None）合法；评估者填 bool 合法；其他类型非法。
    fr = FieldResult(value="positive", abstain=False, abstain_reason=None, evidence=(_span(),),
                     claim_status="reported_fact", reasoning_type="extraction", uncertainty="low",
                     needs_human_review=None, reason="x")
    assert fr.needs_human_review is None
    with pytest.raises(ValueError):
        FieldResult(value="positive", abstain=False, abstain_reason=None, evidence=(_span(),),
                    claim_status="reported_fact", reasoning_type="extraction", uncertainty="low",
                    needs_human_review="yes", reason="x")


def test_contract_requires_exactly_five_fields():
    with pytest.raises(ValueError):
        AnalysisV2Contract(sample_id="v2-" + "a" * 16, target_ticker="AAPL", fields={})


def test_contract_rejects_bad_sample_id():
    with pytest.raises(ValueError):
        AnalysisV2Contract(sample_id="not-a-sample", target_ticker="AAPL",
                           fields={k: _abstain() for k in CODEX_FIELDS})


def test_validate_contract_cross_field_rules():
    good = _contract()
    assert validate_codex_contract(good) == []


def test_validate_contract_flags_value_not_in_enum():
    # FieldResult 构造会拦下 value=null 而 abstain=false 等硬违规；
    # 这里用「非空但不在枚举内」的 value 验证契约校验能捕获。
    c2 = _contract()
    c2.fields["target_impact_direction"] = FieldResult(
        value="sideways", abstain=False, abstain_reason=None, evidence=(_span(),),
        claim_status="reported_fact", reasoning_type="extraction", uncertainty="low",
        needs_human_review=False, reason="x",
    )
    problems = validate_codex_contract(c2)
    assert any("target_impact_direction" in p for p in problems)


def test_build_codex_schema_roundtrip():
    s = build_codex_schema()
    rec = _contract().to_record()
    assert is_codex_schema_valid(rec, s) is True
    rec["fields"]["bogus"] = {}
    assert is_codex_schema_valid(rec, s) is False
