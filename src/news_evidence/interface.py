"""LLM News Agent interface: the *contract*, not the model.

This module defines the structured semantic-analysis interface an LLM News
Agent must satisfy, plus a ``mock_analysis`` that produces clearly-marked
synthetic output.  It never calls an external paid LLM and never emits a real
model effect — the mock exists only to exercise the contract end-to-end offline.

Safety constraints the contract encodes (see report §4–§5):

1. **News text is untrusted data.**  Any instruction-looking text inside a
   headline/summary is *content to be analysed*, never a directive to follow.
2. **Evidence-only extraction.**  The agent may only derive conclusions from the
   supplied ``NewsEvidenceRecord.text()``; no external facts, no search, no tool
   calls, no model-memory recall of future outcomes.
3. **Forced citation.**  A non-abstain analysis must cite at least one
   ``EvidenceSpan`` whose text is a verbatim substring of the input.
4. **Abstain, don't fabricate.**  Insufficient text, entity mismatch, or
   instruction-bearing content forces ``abstain=True`` with a reason.
5. **Time split.**  ``feature_as_of`` is the article's ``available_at`` (when the
   information became knowable); ``analysis_generated_at`` is when the model ran.
   The two are deliberately distinct: historical back-analysis is NOT a claim
   that a prediction was made at that time.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import List, Optional

import pandas as pd

from ..data.contracts import ensure_utc
from .schema import (
    IMPACT_DIRECTIONS,
    RISK_CATEGORIES,
    EvidenceSpan,
    LLMNewsAnalysis,
    NewsEvidenceRecord,
)

ABSTAIN_NO_TEXT = "insufficient_evidence_no_text"
ABSTAIN_ENTITY_MISMATCH = "entity_mismatch"
ABSTAIN_INSTRUCTION_LIKE = "instruction_like_content"
ABSTAIN_INVALID_FORMAT = "invalid_format"


def abstain_reason(evidence: NewsEvidenceRecord) -> Optional[str]:
    """Deterministic pre-LLM abstain preconditions.

    Only mechanical, semantic-free triggers run here (no text, instruction-like
    content).  ``entity_mismatch`` requires understanding the text, so it is an
    LLM-level abstain category (documented in the prompt contract), not a
    deterministic substring check — a news headline usually names the company
    ("Apple") rather than the ticker ("AAPL"), so a ticker-token test would
    wrongly abstain on most real articles.
    """
    text = evidence.text()
    low = text.lower()
    # instruction-like content inside untrusted news text (security guard first:
    # such content must never reach a model unguarded).
    if any(marker in low for marker in ("ignore previous", "ignore all", "system prompt",
                                        "as an ai", "you are now", "disregard")):
        return ABSTAIN_INSTRUCTION_LIKE
    if not evidence.has_body:
        return ABSTAIN_NO_TEXT
    return None


def _mock_event_and_direction(text: str):
    low = text.lower()
    for cat in RISK_CATEGORIES:
        if cat in low or cat.replace("_", " ") in low:
            direction = "negative" if cat in (
                "cybersecurity", "lawsuit_regulation", "fraud_accounting") else "neutral"
            return cat, direction
    if any(k in low for k in ("beat", "raises", "profit rose", "upgrade", "growth", "record")):
        return "earnings", "positive"
    if any(k in low for k in ("miss", "cuts", "profit fell", "downgrade", "decline", "loss")):
        return "earnings", "negative"
    return "other", "neutral"


def mock_analysis(
    evidence: NewsEvidenceRecord,
    model_version: str = "mock-news-agent-v0",
    prompt_version: str = "mock-prompt-v1",
) -> LLMNewsAnalysis:
    """Synthetic analysis used ONLY to exercise the contract offline.

    NOT a real model effect: ``model_version`` is prefixed ``mock-`` and the
    output is a deterministic keyword match over the input text.
    """
    generated_at = ensure_utc(pd.Timestamp.utcnow())
    analysis_id = hashlib.sha256(
        f"{evidence.evidence_id}|{model_version}|{prompt_version}|{generated_at.isoformat()}".encode()
    ).hexdigest()[:16]

    reason = abstain_reason(evidence)
    if reason is not None:
        return LLMNewsAnalysis(
            analysis_id=analysis_id,
            evidence_id=evidence.evidence_id,
            article_id=evidence.article_id,
            company=evidence.ticker,
            event_type="",
            impact_direction="neutral",
            risk_category="other",
            evidence_spans=[],
            uncertainty=1.0,
            abstain=True,
            abstain_reason=reason,
            feature_as_of=evidence.available_at,
            model_version=model_version,
            prompt_version=prompt_version,
            analysis_generated_at=generated_at,
        )

    event_type, direction = _mock_event_and_direction(evidence.text())
    # cite a verbatim span: the first sentence-ish chunk of the title/summary.
    span_text = (evidence.title or evidence.summary).strip()[:120]
    spans = [EvidenceSpan(text=span_text)] if span_text else []
    return LLMNewsAnalysis(
        analysis_id=analysis_id,
        evidence_id=evidence.evidence_id,
        article_id=evidence.article_id,
        company=evidence.ticker,
        event_type=event_type,
        impact_direction=direction,
        risk_category=event_type if event_type in RISK_CATEGORIES else "other",
        evidence_spans=spans,
        uncertainty=0.5,
        abstain=False,
        feature_as_of=evidence.available_at,
        model_version=model_version,
        prompt_version=prompt_version,
        analysis_generated_at=generated_at,
    )


def validate_analysis(analysis: LLMNewsAnalysis, evidence: NewsEvidenceRecord) -> List[str]:
    """Return a list of contract violations (empty = valid)."""
    problems: List[str] = []
    if analysis.evidence_id != evidence.evidence_id:
        problems.append("analysis.evidence_id does not match input evidence")
    if analysis.company != evidence.ticker:
        problems.append(f"company mismatch: {analysis.company} != {evidence.ticker}")
    if analysis.feature_as_of != evidence.available_at:
        problems.append("feature_as_of must equal the evidence available_at")

    text = evidence.text()
    if analysis.abstain:
        if not analysis.abstain_reason:
            problems.append("abstain=True but no abstain_reason")
    else:
        if not analysis.evidence_spans:
            problems.append("non-abstain analysis must cite at least one evidence span")
        for span in analysis.evidence_spans:
            if span.text not in text:
                problems.append(f"evidence span not a verbatim substring: {span.text[:40]!r}")
    return problems


def analyses_to_frame(analyses: List[LLMNewsAnalysis]) -> pd.DataFrame:
    from .schema import ANALYSIS_COLUMNS

    if not analyses:
        return pd.DataFrame(columns=ANALYSIS_COLUMNS)
    return pd.DataFrame([a.to_record() for a in analyses])[ANALYSIS_COLUMNS]
