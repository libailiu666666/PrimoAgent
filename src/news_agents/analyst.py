"""P7B analyst agents: N0 rule baseline, N1 single-pass, N2 two-stage self-review.

All model-bearing agents here are clearly-marked mocks (``mock-*`` version
strings, deterministic keyword output) that exist ONLY to exercise the arm
contracts offline.  There is no external LLM call and no real model effect.

N0 is a *deterministic rule baseline* — a fixed hand-written classifier, not a
model at all.  N1 is one analyst pass.  N2 is one analyst pass followed by a
self-review (same model/input/budget class) that may confirm or revise.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Tuple

import pandas as pd

from ..data.contracts import ensure_utc
from ..news_evidence.interface import abstain_reason
from ..news_evidence.schema import (
    RISK_CATEGORIES,
    EvidenceSpan,
    LLMNewsAnalysis,
    NewsEvidenceRecord,
)
from .contracts import SelfReviewResult, UsageRecord

MOCK_ANALYST_VERSION = "mock-analyst-v0"
MOCK_ANALYST_PROMPT = "mock-analyst-prompt-v1"
RULE_BASELINE_VERSION = "rule-baseline-v0"
RULE_BASELINE_PROMPT = "n0-rules-v1"


def _new_analysis_id(evidence_id: str, model: str, prompt: str, generated_at: pd.Timestamp) -> str:
    return hashlib.sha256(
        f"{evidence_id}|{model}|{prompt}|{generated_at.isoformat()}".encode("utf-8")
    ).hexdigest()[:16]


def _new_review_id(analysis_id: str, model: str, prompt: str, generated_at: pd.Timestamp) -> str:
    return hashlib.sha256(
        f"{analysis_id}|review|{model}|{prompt}|{generated_at.isoformat()}".encode("utf-8")
    ).hexdigest()[:16]


def abstain_analysis(
    evidence: NewsEvidenceRecord,
    reason: str,
    model: str,
    prompt: str,
) -> LLMNewsAnalysis:
    generated_at = ensure_utc(pd.Timestamp.utcnow())
    return LLMNewsAnalysis(
        analysis_id=_new_analysis_id(evidence.evidence_id, model, prompt, generated_at),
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
        model_version=model,
        prompt_version=prompt,
        analysis_generated_at=generated_at,
    )


def _keyword_event(text: str) -> Tuple[str, str]:
    """Shared deterministic keyword heuristic (used by N0 and the mock analyst)."""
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


def rule_baseline_analysis(evidence: NewsEvidenceRecord) -> LLMNewsAnalysis:
    """N0: deterministic rule baseline.  No model, no stochasticity."""
    reason = abstain_reason(evidence)
    if reason is not None:
        return abstain_analysis(evidence, reason, RULE_BASELINE_VERSION, RULE_BASELINE_PROMPT)
    event_type, direction = _keyword_event(evidence.text())
    span_text = (evidence.title or evidence.summary).strip()[:120]
    spans = [EvidenceSpan(text=span_text)] if span_text else []
    generated_at = ensure_utc(pd.Timestamp.utcnow())
    return LLMNewsAnalysis(
        analysis_id=_new_analysis_id(
            evidence.evidence_id, RULE_BASELINE_VERSION, RULE_BASELINE_PROMPT, generated_at
        ),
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
        model_version=RULE_BASELINE_VERSION,
        prompt_version=RULE_BASELINE_PROMPT,
        analysis_generated_at=generated_at,
    )


@dataclass(frozen=True)
class MockAnalyst:
    """N1 single-pass analyst (mock).  One analysis call per evidence."""

    model_version: str = MOCK_ANALYST_VERSION
    prompt_version: str = MOCK_ANALYST_PROMPT

    def analyze(self, evidence: NewsEvidenceRecord) -> LLMNewsAnalysis:
        # identical keyword logic to N0, but attributed to a (mock) model pass.
        reason = abstain_reason(evidence)
        if reason is not None:
            return abstain_analysis(evidence, reason, self.model_version, self.prompt_version)
        event_type, direction = _keyword_event(evidence.text())
        span_text = (evidence.title or evidence.summary).strip()[:120]
        spans = [EvidenceSpan(text=span_text)] if span_text else []
        generated_at = ensure_utc(pd.Timestamp.utcnow())
        return LLMNewsAnalysis(
            analysis_id=_new_analysis_id(
                evidence.evidence_id, self.model_version, self.prompt_version, generated_at
            ),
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
            model_version=self.model_version,
            prompt_version=self.prompt_version,
            analysis_generated_at=generated_at,
        )


def review_decision(
    first: LLMNewsAnalysis, evidence: NewsEvidenceRecord
) -> Tuple[str, str]:
    """Pure self-review decision for N2 (extracted for direct testing)."""
    text = evidence.text()
    spans_valid = all(s.text in text for s in first.evidence_spans)

    if first.abstain:
        return "confirm", "first-pass abstain is safe"
    if not spans_valid:
        return "revise", "cited span not a verbatim substring"
    if first.impact_direction == "mixed":
        return "revise", "mixed direction is too weak to rely on"
    return "confirm", "first pass consistent with cited spans"


@dataclass(frozen=True)
class SelfReviewAnalyst:
    """N2 two-stage analyst (mock): analyze then self-review, same model.

    Produces a final analysis plus a ``SelfReviewResult``; a revise decision
    rewrites the output (mock: downgrade to abstain when a citation is invalid,
    otherwise bump uncertainty for a weak/mixed direction).
    """

    model_version: str = MOCK_ANALYST_VERSION
    prompt_version: str = MOCK_ANALYST_PROMPT

    def run(
        self, evidence: NewsEvidenceRecord
    ) -> Tuple[LLMNewsAnalysis, SelfReviewResult]:
        first = MockAnalyst(self.model_version, self.prompt_version).analyze(evidence)

        generated_at = ensure_utc(pd.Timestamp.utcnow())
        review_id = _new_review_id(
            first.analysis_id, self.model_version, self.prompt_version, generated_at
        )

        decision, note = review_decision(first, evidence)

        review = SelfReviewResult(
            review_id=review_id,
            analysis_id=first.analysis_id,
            evidence_id=evidence.evidence_id,
            decision=decision,
            revision_note=note,
            model_version=self.model_version,
            prompt_version=self.prompt_version,
            review_generated_at=generated_at,
        )

        if decision == "revise":
            if not spans_valid:
                final = abstain_analysis(
                    evidence, "self_review: invalid citation", self.model_version, self.prompt_version
                )
            else:
                final = LLMNewsAnalysis(
                    analysis_id=_new_analysis_id(
                        evidence.evidence_id, self.model_version, self.prompt_version,
                        ensure_utc(pd.Timestamp.utcnow()),
                    ),
                    evidence_id=first.evidence_id,
                    article_id=first.article_id,
                    company=first.company,
                    event_type=first.event_type,
                    impact_direction=first.impact_direction,
                    risk_category=first.risk_category,
                    evidence_spans=first.evidence_spans,
                    uncertainty=0.9,
                    abstain=first.abstain,
                    feature_as_of=first.feature_as_of,
                    model_version=first.model_version,
                    prompt_version=first.prompt_version,
                    analysis_generated_at=ensure_utc(pd.Timestamp.utcnow()),
                )
        else:
            final = first

        return final, review
