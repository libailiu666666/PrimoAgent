"""P7B.2A 后端：可注入的 analyst / reviewer / auditor（Protocol + Mock）。

审计 P07 指出 v1 的 N2 在内部强制重建 ``MockAnalyst``、runner 只传版本字符串。
这里把三个角色定义为 ``Protocol``，``run_arm`` 接收完整后端对象，任何真实后端只要
满足协议即可替换，不依赖版本名。

本轮只提供确定性 mock（``mock-*``），用于离线验证契约与修复点；不含任何真实模型调用。

修复点对照：
- 合法 ``mixed`` 不再被当作「太弱需修订」（v1 ``analyst.py``/``auditor.py`` 均误判）。
- 空引文不再以 ``all([])=True`` 通过（v1 ``MockAuditor`` 盲区）。
- 已弃权分析不再被声明为「correctly abstained」（语义适当性交给独立评分）。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional, Protocol, Tuple

import pandas as pd

from ..data.contracts import ensure_utc
from ..news_evidence.interface import ABSTAIN_INSTRUCTION_LIKE, abstain_reason
from ..news_evidence.schema import NewsEvidenceRecord
from .contracts import AuditResultV2, SelfReviewResultV2
from .schema import JUDGMENT_FIELDS, NewsAnalysisV2
from .validate import citation_exists
from .vocab import (
    NEGATIVE_RISK_CATEGORIES,
    classify_event_from_text,
    classify_risk_from_event,
)

MOCK_ANALYST_V2_VERSION = "mock-analyst-v2"
MOCK_ANALYST_V2_PROMPT = "mock-analyst-prompt-v2"
MOCK_REVIEWER_V2_VERSION = "mock-reviewer-v2"
MOCK_REVIEWER_V2_PROMPT = "mock-reviewer-prompt-v2"
MOCK_AUDITOR_V2_VERSION = "mock-auditor-v2"
MOCK_AUDITOR_V2_PROMPT = "mock-auditor-prompt-v2"
RULE_BASELINE_V2_VERSION = "rule-baseline-v2"
RULE_BASELINE_V2_PROMPT = "n0-rules-v2"

# 公司级事件（proposed，用于 mock 判断 target_relevance=direct 的信号）
_COMPANY_LEVEL_EVENTS = frozenset((
    "earnings", "guidance", "merger_acquisition", "management_change",
    "analyst_rating", "dividend_capital_return", "financing",
    "lawsuit_regulation", "product", "cybersecurity",
))


def _new_id(prefix: str, *parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _direction(text: str) -> Optional[str]:
    low = text.lower()
    pos = any(k in low for k in ("beat", "raises", "profit rose", "upgrade", "growth",
                                 "record", "approved", "wins", "surge", "rally"))
    neg = any(k in low for k in ("miss", "cuts", "profit fell", "downgrade", "decline",
                                 "loss", "sues", "fine", "breach", "probe", "lawsuit"))
    if pos and neg:
        return "mixed"
    if pos:
        return "positive"
    if neg:
        return "negative"
    return "neutral"


def abstain_analysis_v2(
    evidence: NewsEvidenceRecord, reason: str, model: str, prompt: str
) -> NewsAnalysisV2:
    generated_at = ensure_utc(pd.Timestamp.utcnow())
    return NewsAnalysisV2(
        analysis_id=_new_id("a", evidence.evidence_id, model, prompt, generated_at.isoformat()),
        evidence_id=evidence.evidence_id,
        article_id=evidence.article_id,
        actual_entities=(),
        article_event_type=None,
        article_risk_category=None,
        target_company=evidence.ticker,
        target_relevance="unsupported",
        target_event_type=None,
        target_impact_direction=None,
        target_risk_category=None,
        field_evidence={},
        uncertainty=1.0,
        abstain=True,
        abstain_reason=reason,
        uncertain_fields={f: "whole-record abstain" for f in JUDGMENT_FIELDS},
        feature_as_of=evidence.available_at,
        model_version=model,
        prompt_version=prompt,
        analysis_generated_at=generated_at,
    )


def _span_text(evidence: NewsEvidenceRecord) -> str:
    return (evidence.title or evidence.summary).strip()[:120]


# --------------------------------------------------------------------------- #
# 规则基线（N0）
# --------------------------------------------------------------------------- #
def rule_baseline_analysis_v2(evidence: NewsEvidenceRecord) -> NewsAnalysisV2:
    reason = abstain_reason(evidence)
    if reason is not None:
        return abstain_analysis_v2(evidence, reason, RULE_BASELINE_V2_VERSION, RULE_BASELINE_V2_PROMPT)

    text = evidence.text()
    article_event = classify_event_from_text(text)
    article_risk = classify_risk_from_event(article_event)
    direct = (
        evidence.ticker.lower() in text.lower()
        or (article_event in _COMPANY_LEVEL_EVENTS)
    )
    target_event = article_event if direct else None
    target_risk = article_risk if direct else None
    target_direction = _direction(text) if direct else None

    judged: dict = {}
    evidence_map: dict = {}
    uncertain: dict = {}
    span = _span_text(evidence)

    def _set(field_name, value):
        if value is None:
            uncertain[field_name] = "rule baseline cannot judge this field"
        else:
            judged[field_name] = value
            evidence_map[field_name] = (span,) if span else ()

    _set("article_event_type", article_event)
    _set("article_risk_category", article_risk)
    _set("target_event_type", target_event)
    _set("target_impact_direction", target_direction)
    _set("target_risk_category", target_risk)

    entities = (evidence.ticker,) if direct else ()
    if entities:
        evidence_map["actual_entities"] = (span,) if span else ()
    if direct:
        evidence_map["target_relevance"] = (span,) if span else ()

    # 无任何可判断字段（无事件别名命中且目标非直接相关）时，非弃权分析会触发
    # schema「必须至少判断一个字段」不变量；此时规则基线应整体弃权而非硬造判断。
    if not judged and not entities:
        return abstain_analysis_v2(
            evidence,
            "rule baseline cannot judge any field",
            RULE_BASELINE_V2_VERSION,
            RULE_BASELINE_V2_PROMPT,
        )

    generated_at = ensure_utc(pd.Timestamp.utcnow())
    return NewsAnalysisV2(
        analysis_id=_new_id("a", evidence.evidence_id, RULE_BASELINE_V2_VERSION,
                            RULE_BASELINE_V2_PROMPT, generated_at.isoformat()),
        evidence_id=evidence.evidence_id,
        article_id=evidence.article_id,
        actual_entities=entities,
        article_event_type=article_event,
        article_risk_category=article_risk,
        target_company=evidence.ticker,
        target_relevance="direct" if direct else "unsupported",
        target_event_type=target_event,
        target_impact_direction=target_direction,
        target_risk_category=target_risk,
        field_evidence=evidence_map,
        uncertainty=0.5,
        abstain=False,
        uncertain_fields=uncertain,
        feature_as_of=evidence.available_at,
        model_version=RULE_BASELINE_V2_VERSION,
        prompt_version=RULE_BASELINE_V2_PROMPT,
        analysis_generated_at=generated_at,
    )


# --------------------------------------------------------------------------- #
# 后端协议
# --------------------------------------------------------------------------- #
class AnalystBackend(Protocol):
    model_version: str
    prompt_version: str

    def analyze(self, evidence: NewsEvidenceRecord) -> NewsAnalysisV2: ...


class ReviewerBackend(Protocol):
    model_version: str
    prompt_version: str

    def review(
        self, evidence: NewsEvidenceRecord, draft: NewsAnalysisV2
    ) -> Tuple[str, Optional[NewsAnalysisV2], str]: ...


class AuditorBackend(Protocol):
    model_version: str
    prompt_version: str

    def audit(
        self, evidence: NewsEvidenceRecord, draft: NewsAnalysisV2
    ) -> AuditResultV2: ...


# --------------------------------------------------------------------------- #
# Mock 后端
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class MockAnalystV2:
    model_version: str = MOCK_ANALYST_V2_VERSION
    prompt_version: str = MOCK_ANALYST_V2_PROMPT

    def analyze(self, evidence: NewsEvidenceRecord) -> NewsAnalysisV2:
        # 复用规则基线的确定性产出，但归属到 (mock) 模型一次分析调用。
        a = rule_baseline_analysis_v2(evidence)
        if a.abstain:
            return abstain_analysis_v2(evidence, a.abstain_reason, self.model_version, self.prompt_version)
        generated_at = ensure_utc(pd.Timestamp.utcnow())
        return NewsAnalysisV2(
            analysis_id=_new_id("a", evidence.evidence_id, self.model_version,
                                self.prompt_version, generated_at.isoformat()),
            evidence_id=a.evidence_id,
            article_id=a.article_id,
            actual_entities=a.actual_entities,
            article_event_type=a.article_event_type,
            article_risk_category=a.article_risk_category,
            target_company=a.target_company,
            target_relevance=a.target_relevance,
            target_event_type=a.target_event_type,
            target_impact_direction=a.target_impact_direction,
            target_risk_category=a.target_risk_category,
            field_evidence=a.field_evidence,
            uncertainty=a.uncertainty,
            abstain=False,
            uncertain_fields=a.uncertain_fields,
            feature_as_of=a.feature_as_of,
            model_version=self.model_version,
            prompt_version=self.prompt_version,
            analysis_generated_at=generated_at,
        )


def _correct_citations(
    evidence: NewsEvidenceRecord, draft: NewsAnalysisV2
) -> Tuple[Optional[NewsAnalysisV2], bool]:
    """机械修正：剔除非法 span；若某字段证据被清空则把该字段置 null 并记录原因。

    返回 (修正后分析 或 None, 是否完全丢失支撑)。完全丢失时调用方应 reject。
    """
    text = evidence.text()
    fixed_evidence: dict = {}
    for key, spans in draft.field_evidence.items():
        valid = tuple(s for s in spans if s and s in text)
        if valid:
            fixed_evidence[key] = valid

    if not fixed_evidence:
        return None, True

    new_uncertain = dict(draft.uncertain_fields)
    new_judged = {}
    for f in JUDGMENT_FIELDS:
        val = getattr(draft, f)
        if val is not None and f not in fixed_evidence:
            new_uncertain[f] = "citation invalid; support removed"
            new_judged[f] = None
        else:
            new_judged[f] = val

    entities = draft.actual_entities if "actual_entities" in fixed_evidence else ()
    has_judgment = any(v is not None for v in new_judged.values())
    if not has_judgment and not entities:
        return None, True

    corrected = NewsAnalysisV2(
        analysis_id=draft.analysis_id,
        evidence_id=draft.evidence_id,
        article_id=draft.article_id,
        actual_entities=entities,
        article_event_type=new_judged["article_event_type"],
        article_risk_category=new_judged["article_risk_category"],
        target_company=draft.target_company,
        target_relevance=draft.target_relevance,
        target_event_type=new_judged["target_event_type"],
        target_impact_direction=new_judged["target_impact_direction"],
        target_risk_category=new_judged["target_risk_category"],
        field_evidence=fixed_evidence,
        uncertainty=min(draft.uncertainty + 0.2, 1.0),
        abstain=False,
        uncertain_fields=new_uncertain,
        feature_as_of=draft.feature_as_of,
        model_version=draft.model_version,
        prompt_version=draft.prompt_version,
        analysis_generated_at=ensure_utc(pd.Timestamp.utcnow()),
    )
    return corrected, False


@dataclass(frozen=True)
class MockReviewerV2:
    """N2 自审（mock）。decision ∈ {confirm, revise, reject}，合法 mixed 不触发 revise。"""

    model_version: str = MOCK_REVIEWER_V2_VERSION
    prompt_version: str = MOCK_REVIEWER_V2_PROMPT

    def review(
        self, evidence: NewsEvidenceRecord, draft: NewsAnalysisV2
    ) -> Tuple[str, Optional[NewsAnalysisV2], str]:
        if draft.abstain:
            return "confirm", None, "first-pass abstain is contract-compliant"
        if not citation_exists(draft, evidence):
            corrected, lost = _correct_citations(evidence, draft)
            if lost:
                return "reject", None, "no valid citation remains"
            return "revise", corrected, "invalid citation corrected"
        # 合法 mixed 保留，不当作需修订。
        return "confirm", None, "first pass consistent with cited spans"


@dataclass(frozen=True)
class MockAuditorV2:
    """N3 独立证据安全审计（mock）。空引文/非法引文不再以 all([]) 通过。"""

    model_version: str = MOCK_AUDITOR_V2_VERSION
    prompt_version: str = MOCK_AUDITOR_V2_PROMPT

    def audit(
        self, evidence: NewsEvidenceRecord, draft: NewsAnalysisV2
    ) -> AuditResultV2:
        injection = abstain_reason(evidence) == ABSTAIN_INSTRUCTION_LIKE
        spans_valid = citation_exists(draft, evidence)
        entity_ok = draft.target_company == evidence.ticker

        if injection:
            verdict, reason, fact_support = "reject", "instruction-like content in untrusted news text", False
        elif draft.abstain:
            # 只判定契约合规；语义「是否应弃权」交给独立评分，不在此断言 correctly abstained。
            verdict, reason, fact_support = "accept", "abstain is contract-compliant (appropriateness scored separately)", False
        elif not spans_valid:
            # 可机械修正（剔除非法 span）→ revise，与 N2 自审动作空间对齐。
            verdict, reason, fact_support = "revise", "empty or non-verbatim citation (correctable)", False
        elif not entity_ok:
            verdict, reason, fact_support = "reject", "entity mismatch between analysis and evidence", False
        else:
            verdict, reason, fact_support = "accept", "citation and entity checks passed", True

        generated_at = ensure_utc(pd.Timestamp.utcnow())
        return AuditResultV2(
            audit_id=_new_id("u", draft.analysis_id, self.model_version, self.prompt_version,
                             generated_at.isoformat()),
            analysis_id=draft.analysis_id,
            evidence_id=evidence.evidence_id,
            verdict=verdict,
            reason=reason,
            citation_valid=spans_valid,
            fact_support_valid=fact_support,
            prompt_injection_detected=injection,
            entity_consistent=entity_ok,
            model_version=self.model_version,
            prompt_version=self.prompt_version,
            audit_generated_at=generated_at,
        )
