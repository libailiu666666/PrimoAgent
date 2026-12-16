import pandas as pd
import pytest

from src.news_agents_v2.adapter import (
    CODEX_INPUT_KEYS,
    NULL_TIMESTAMP_SENTINEL,
    CodexInput,
    codex_input_from_payload,
    codex_to_internal,
    internal_to_codex,
    level_to_uncertainty,
    uncertainty_to_level,
)
from src.news_agents_v2.agents import rule_baseline_analysis_v2
from src.news_agents_v2.codex_contract import (
    CODEX_FIELDS,
    DERIVED_FIELDS,
    EVALUATOR_FIELDS,
    MODEL_OUTPUT_FIELDS,
    validate_codex_contract,
)
from src.news_agents_v2.schema import NewsAnalysisV2


def _payload(**overrides):
    p = {
        "sample_id": "v2-" + "a" * 16,
        "target_ticker": "AMZN",
        "title": "Amazon inching up on AWS profits",
        "summary": "AWS has become a $100 billion annual business.",
        "content": "",
        "source": "SiliconANGLE",
        "provider": "alpha_vantage",
        "published_at": "2024-04-30T14:26:53+00:00",
        "available_at": None,
        "quarter": None,
        "speaker": None,
        "speaker_title": None,
        "source_issuer": None,
    }
    p.update(overrides)
    return p


def test_codex_input_from_payload_validates_keys():
    inp = codex_input_from_payload(_payload())
    assert inp.sample_id == "v2-" + "a" * 16
    assert inp.target_ticker == "AMZN"
    with pytest.raises(ValueError):
        codex_input_from_payload({"sample_id": "v2-" + "a" * 16})  # missing keys
    bad = _payload()
    bad["bogus"] = 1
    with pytest.raises(ValueError):
        codex_input_from_payload(bad)


def test_codex_input_text_and_field_text():
    inp = codex_input_from_payload(_payload())
    assert inp.text() == "Amazon inching up on AWS profits\nAWS has become a $100 billion annual business."
    assert inp.field_text("title") == "Amazon inching up on AWS profits"
    assert inp.field_text("summary") == "AWS has become a $100 billion annual business."
    assert inp.field_text("content") == ""


def test_locate_returns_correct_field_and_offsets():
    inp = codex_input_from_payload(_payload())
    span = inp.locate("AWS profits")
    assert span is not None
    assert span.field == "title"
    assert span.text == "AWS profits"
    s2 = inp.locate("$100 billion")
    assert s2.field == "summary"
    assert inp.locate("does not exist") is None


def test_to_evidence_available_falls_back_to_published():
    inp = codex_input_from_payload(_payload())
    ev = inp.to_evidence()
    assert ev.ticker == "AMZN"
    # available_at null → 回退到 published_at（PIT 不变式 available >= published）
    assert ev.published_at == pd.Timestamp("2024-04-30T14:26:53+00:00")
    assert ev.available_at == ev.published_at
    # content 合并进 summary，不丢文本
    inp2 = codex_input_from_payload(_payload(content="transcript body here"))
    assert "transcript body here" in inp2.to_evidence().summary


def _analysis(inp, uncertainty=0.5):
    return NewsAnalysisV2(
        analysis_id="a1",
        evidence_id=inp.to_evidence().evidence_id,
        article_id=inp.to_evidence().article_id,
        actual_entities=("AMZN",),
        article_event_type="earnings",
        article_risk_category="earnings",
        target_company="AMZN",
        target_relevance="direct",
        target_event_type=None,
        target_impact_direction="positive",
        target_risk_category=None,
        field_evidence={
            "actual_entities": ("Amazon",),
            "article_event_type": ("AWS profits",),
            "article_risk_category": ("$100 billion",),
            "target_relevance": ("Amazon",),
            "target_impact_direction": ("inching up",),
        },
        uncertainty=uncertainty,
        abstain=False,
        uncertain_fields={"target_event_type": "no target event", "target_risk_category": "no target risk"},
        feature_as_of=inp.to_evidence().available_at,
        model_version="m",
        prompt_version="p",
        analysis_generated_at=pd.Timestamp("2026-12-10T00:00:00Z"),
    )


def test_internal_to_codex_preserves_five_fields():
    inp = codex_input_from_payload(_payload())
    a = _analysis(inp)
    c = internal_to_codex(a, inp)
    assert c.sample_id == inp.sample_id
    assert c.target_ticker == "AMZN"
    assert validate_codex_contract(c) == []
    assert tuple(c.fields["article_subjects"].value) == ("AMZN",)
    assert c.fields["article_event_type"].value == "earnings"
    assert c.fields["article_risk_category"].value == "earnings"
    assert c.fields["target_relation"].value == "direct"
    assert c.fields["target_impact_direction"].value == "positive"
    # 证据 span 定位到正确输入字段
    ev_fields = [e.field for e in c.fields["article_event_type"].evidence]
    assert "title" in ev_fields


def test_internal_to_codex_abstain():
    inp = codex_input_from_payload(_payload())
    a = _analysis(inp)
    abstain = NewsAnalysisV2(
        analysis_id="a2", evidence_id=a.evidence_id, article_id=a.article_id,
        actual_entities=(), article_event_type=None, article_risk_category=None,
        target_company="AMZN", target_relevance="unsupported", target_event_type=None,
        target_impact_direction=None, target_risk_category=None, field_evidence={},
        uncertainty=1.0, abstain=True, abstain_reason="no usable text",
        uncertain_fields={f: "whole-record abstain" for f in ("article_event_type", "article_risk_category", "target_event_type", "target_impact_direction", "target_risk_category")},
        feature_as_of=a.feature_as_of, model_version="m", prompt_version="p",
        analysis_generated_at=pd.Timestamp("2026-12-10T00:00:00Z"),
    )
    c = internal_to_codex(abstain, inp)
    assert validate_codex_contract(c) == []
    for name in CODEX_FIELDS:
        assert c.fields[name].abstain is True
        assert c.fields[name].value is None


def test_codex_to_internal_roundtrip_five_fields():
    inp = codex_input_from_payload(_payload())
    a = _analysis(inp, uncertainty=0.5)
    c = internal_to_codex(a, inp)
    back = codex_to_internal(c, inp, model_version="m", prompt_version="p")
    assert back.actual_entities == ("AMZN",)
    assert back.article_event_type == "earnings"
    assert back.article_risk_category == "earnings"
    assert back.target_relevance == "direct"
    assert back.target_impact_direction == "positive"
    # Codex 无目标层 event/risk → 恒 None（既定边界，非语义丢失）
    assert back.target_event_type is None
    assert back.target_risk_category is None
    # 证据 span 文本保留
    assert "AWS profits" in back.field_evidence["article_event_type"]


def test_uncertainty_level_mapping_order_preserving():
    assert uncertainty_to_level(0.1) == "low"
    assert uncertainty_to_level(0.5) == "moderate"
    assert uncertainty_to_level(0.9) == "high"
    assert level_to_uncertainty("moderate") == 0.5
    assert level_to_uncertainty(None) == 1.0
    # 顺序保持：低不确定度的浮点不会映射到高等级
    for u in (0.1, 0.33, 0.66, 0.99):
        lvl = uncertainty_to_level(u)
        assert level_to_uncertainty(lvl) in (0.17, 0.5, 0.83)


def test_transcript_content_and_null_time():
    p = _payload(
        title="CEO", summary="", content="Good morning. Our delivery business has now surpassed pickup.",
        provider="alpha_vantage_transcript", published_at=None, available_at=None,
        quarter="2025Q1", speaker="John Furner", speaker_title="CEO Walmart U.S.",
        source_issuer="WMT",
    )
    inp = codex_input_from_payload(p)
    ev = inp.to_evidence()
    assert "delivery business" in ev.summary
    assert ev.published_at == pd.Timestamp("1970-01-01", tz="UTC")
    # content 原文仍可通过 field_text 精确定位
    assert inp.locate("delivery business").field == "content"


# --------------------------------------------------------------------------- #
# P7B.4：适配层语义修复（哨兵/null 标记 + 不伪造元数据）
# --------------------------------------------------------------------------- #
def test_internal_to_codex_does_not_fabricate_metadata():
    inp = codex_input_from_payload(_payload())
    a = _analysis(inp)
    c = internal_to_codex(a, inp)
    for name in CODEX_FIELDS:
        fr = c.fields[name]
        assert fr.claim_status is None          # 不伪造 LLM 推理元数据
        assert fr.reasoning_type is None
        assert fr.needs_human_review is None    # 评估侧字段，模型不得决定


def test_codex_input_null_time_markers():
    # published 有值、available null → 非回顾性，仅 available 有 null 标记
    inp = codex_input_from_payload(_payload())
    assert inp.is_retrospective is False
    assert inp.time_null_fields == ("available_at",)
    # 两者皆 null → 回顾性（电话会议无时间）
    inp2 = codex_input_from_payload(_payload(published_at=None, available_at=None))
    assert inp2.is_retrospective is True
    assert set(inp2.time_null_fields) == {"published_at", "available_at"}


def test_to_payload_preserves_null_not_sentinel():
    import json
    p = _payload(published_at=None, available_at=None)
    inp = codex_input_from_payload(p)
    payload = inp.to_payload()
    assert payload["published_at"] is None
    assert payload["available_at"] is None
    # 哨兵绝不进入模型输入（null 保持 null）
    blob = json.dumps(payload, ensure_ascii=True)
    assert "1970-01-01" not in blob
    assert NULL_TIMESTAMP_SENTINEL.isoformat() not in blob


def test_roundtrip_preserves_per_field_evidence_and_uncertainty():
    inp = codex_input_from_payload(_payload())
    a = _analysis(inp, uncertainty=0.5)
    c = internal_to_codex(a, inp)
    back = codex_to_internal(c, inp, model_version="m", prompt_version="p")
    # 逐字段证据 span 文本保留
    assert "AWS profits" in back.field_evidence["article_event_type"]
    assert "Amazon" in back.field_evidence["actual_entities"]
    # 归因保留
    assert back.target_relevance == "direct"
    # 不确定度往返（0.5 -> moderate -> 0.5）
    assert abs(back.uncertainty - 0.5) < 1e-9
    assert back.abstain is False


def test_internal_to_codex_target_relation_abstains_when_no_evidence():
    """回归（P7B.6D 崩溃）：target_relevance 非空但 field_evidence 无 target_relevance
    键（unsupported 负向判断无逐字引文）时，契约 target_relation 须字段级弃权
    （value=None / abstain=True），而非崩溃（非弃权要求 >=1 证据 span）。"""
    inp = codex_input_from_payload(_payload())
    a = NewsAnalysisV2(
        analysis_id="a3", evidence_id=inp.to_evidence().evidence_id,
        article_id=inp.to_evidence().article_id,
        actual_entities=(), article_event_type="macro", article_risk_category="macro",
        target_company="AMZN", target_relevance="unsupported", target_event_type=None,
        target_impact_direction=None, target_risk_category=None,
        field_evidence={
            "article_event_type": ("AWS profits",),
            "article_risk_category": ("$100 billion",),
        },
        uncertainty=0.5, abstain=False,
        uncertain_fields={
            "target_event_type": "no target event",
            "target_impact_direction": "no impact",
            "target_risk_category": "no target risk",
        },
        feature_as_of=inp.to_evidence().available_at, model_version="m", prompt_version="p",
        analysis_generated_at=pd.Timestamp("2026-12-10T00:00:00Z"),
    )
    c = internal_to_codex(a, inp)
    assert validate_codex_contract(c) == []
    fr = c.fields["target_relation"]
    assert fr.abstain is True
    assert fr.value is None
    assert fr.abstain_reason
    # 内部判断未被改写：弃权是契约层表示，不与 unsupported 语义等价
    assert a.target_relevance == "unsupported"


def test_rule_baseline_macro_unsupported_target_relation_abstains():
    """回归（P7B.6D 崩溃端到端）：macro 事件 + ticker 不在文本 → direct=False →
    规则基线产出 target_relevance='unsupported' 且无逐字证据；internal_to_codex 对
    target_relation 字段级弃权，文章层字段仍正常判断。"""
    p = _payload(
        target_ticker="XYZ",
        title="Fed signals a rate cut",
        summary="Inflation is cooling across the board.",
    )
    inp = codex_input_from_payload(p)
    a = rule_baseline_analysis_v2(inp.to_evidence())
    assert a.abstain is False
    assert a.target_relevance == "unsupported"
    assert "target_relevance" not in a.field_evidence
    c = internal_to_codex(a, inp)
    assert validate_codex_contract(c) == []
    assert c.fields["target_relation"].abstain is True
    assert c.fields["target_relation"].value is None
    assert c.fields["article_event_type"].value == "macro"
    assert c.fields["article_event_type"].abstain is False


def test_field_categorization_constants():
    # needs_human_review 属评估侧，模型不得产出
    assert "needs_human_review" in EVALUATOR_FIELDS
    assert "needs_human_review" not in MODEL_OUTPUT_FIELDS
    # 模型输出字段与确定性派生字段边界
    assert "claim_status" in MODEL_OUTPUT_FIELDS
    assert "reasoning_type" in MODEL_OUTPUT_FIELDS
    assert "uncertainty" in MODEL_OUTPUT_FIELDS
    assert "uncertainty_float" in DERIVED_FIELDS
    assert "uncertainty_float" not in MODEL_OUTPUT_FIELDS
