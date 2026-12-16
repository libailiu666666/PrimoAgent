"""P7B multi-agent experiment contracts: arms, audit verdict, review, usage.

The four experiment arms (N0/N1/N2/N3) share ONE output contract — the frozen
``LLMNewsAnalysis`` from ``src.news_evidence.schema``.  The arms differ only in
how many internal stages / independent reviewers produce that output, never in
the input evidence each arm may read.  In particular N3's auditor sees the SAME
input text the analyst saw; it is given no extra raw information.

Nothing here calls a model.  This round ships clearly-marked ``mock-*`` agents
only; the contracts are the thing under test, not any model effect.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import pandas as pd

from ..news_evidence.schema import LLMNewsAnalysis

ARM_IDS = ("N0", "N1", "N2", "N3")

# --- audit verdict (closed set, frozen before any experiment) ---
AUDIT_VERDICTS = ("accept", "reject", "revise", "abstain")

# --- self-review decision (N2) ---
REVIEW_DECISIONS = ("confirm", "revise")


@dataclass(frozen=True)
class AuditResult:
    """Independent Evidence & Safety Auditor verdict over one analysis.

    The auditor verifies citations, event/entity/impact text-support, out-of-
    article facts, and prompt injection.  It returns a verdict + reason; it does
    NOT emit a new analysis (audit is limited to one round).
    """

    audit_id: str
    analysis_id: str
    evidence_id: str
    verdict: str                       # accept | reject | revise | abstain
    reason: str
    citation_valid: bool               # every cited span is a verbatim substring
    fact_support_valid: bool           # event/entity/impact has text support
    prompt_injection_detected: bool
    model_version: str
    prompt_version: str
    audit_generated_at: pd.Timestamp

    def __post_init__(self) -> None:
        if self.verdict not in AUDIT_VERDICTS:
            raise ValueError(f"bad verdict: {self.verdict!r}")
        if not self.reason.strip():
            raise ValueError("audit result requires a non-empty reason")

    def to_record(self) -> dict:
        return {
            "audit_id": self.audit_id,
            "analysis_id": self.analysis_id,
            "evidence_id": self.evidence_id,
            "verdict": self.verdict,
            "reason": self.reason,
            "citation_valid": bool(self.citation_valid),
            "fact_support_valid": bool(self.fact_support_valid),
            "prompt_injection_detected": bool(self.prompt_injection_detected),
            "model_version": self.model_version,
            "prompt_version": self.prompt_version,
            "audit_generated_at": self.audit_generated_at,
        }


@dataclass(frozen=True)
class SelfReviewResult:
    """N2 two-stage self-review: the analyst reviews its own first pass."""

    review_id: str
    analysis_id: str                  # the pre-review analysis id
    evidence_id: str
    decision: str                     # confirm | revise
    revision_note: str
    model_version: str
    prompt_version: str
    review_generated_at: pd.Timestamp

    def __post_init__(self) -> None:
        if self.decision not in REVIEW_DECISIONS:
            raise ValueError(f"bad review decision: {self.decision!r}")

    def to_record(self) -> dict:
        return {
            "review_id": self.review_id,
            "analysis_id": self.analysis_id,
            "evidence_id": self.evidence_id,
            "decision": self.decision,
            "revision_note": self.revision_note,
            "model_version": self.model_version,
            "prompt_version": self.prompt_version,
            "review_generated_at": self.review_generated_at,
        }


@dataclass(frozen=True)
class UsageRecord:
    """Per-arm budget accounting (calls/tokens/latency).

    Mocks record call counts but zero tokens/latency and set ``is_mock=True`` so
    no fabricated model effect can be mistaken for a real measurement.
    """

    n_llm_calls: int
    model_versions: Tuple[str, ...]
    prompt_versions: Tuple[str, ...]
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    is_mock: bool = True

    def to_record(self) -> dict:
        return {
            "n_llm_calls": int(self.n_llm_calls),
            "model_versions": list(self.model_versions),
            "prompt_versions": list(self.prompt_versions),
            "input_tokens": int(self.input_tokens),
            "output_tokens": int(self.output_tokens),
            "latency_ms": int(self.latency_ms),
            "is_mock": bool(self.is_mock),
        }


@dataclass(frozen=True)
class ArmResult:
    """The evaluated output of one arm for one evidence record."""

    arm: str
    evidence_id: str
    analysis: LLMNewsAnalysis            # final analysis (the evaluated object)
    review: Optional[SelfReviewResult] = None
    audit: Optional[AuditResult] = None
    usage: Optional[UsageRecord] = None

    def __post_init__(self) -> None:
        if self.arm not in ARM_IDS:
            raise ValueError(f"bad arm: {self.arm!r}")
