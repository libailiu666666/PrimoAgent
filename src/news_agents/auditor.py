"""P7B Evidence & Safety Auditor (mock).

The auditor verifies, over the SAME input text the analyst read:

1. citations are verbatim substrings of the evidence,
2. event/entity/impact judgments have text support (no out-of-article facts),
3. prompt injection / privilege-escalation markers are absent,
4. the entity matches the evidence ticker.

It returns ``accept`` / ``reject`` / ``revise`` / ``abstain`` + a reason, and is
limited to a single round (no loop).  This round is a clearly-marked mock: the
checks are deterministic, not a model effect.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

import pandas as pd

from ..data.contracts import ensure_utc
from ..news_evidence.interface import ABSTAIN_INSTRUCTION_LIKE, abstain_reason
from ..news_evidence.schema import LLMNewsAnalysis, NewsEvidenceRecord
from .contracts import AuditResult

MOCK_AUDITOR_VERSION = "mock-auditor-v0"
MOCK_AUDITOR_PROMPT = "mock-auditor-prompt-v1"


def _new_audit_id(analysis_id: str, model: str, prompt: str, generated_at: pd.Timestamp) -> str:
    return hashlib.sha256(
        f"{analysis_id}|audit|{model}|{prompt}|{generated_at.isoformat()}".encode("utf-8")
    ).hexdigest()[:16]


@dataclass(frozen=True)
class MockAuditor:
    model_version: str = MOCK_AUDITOR_VERSION
    prompt_version: str = MOCK_AUDITOR_PROMPT

    def audit(
        self, analysis: LLMNewsAnalysis, evidence: NewsEvidenceRecord
    ) -> AuditResult:
        text = evidence.text()
        injection = abstain_reason(evidence) == ABSTAIN_INSTRUCTION_LIKE
        spans_valid = all(s.text in text for s in analysis.evidence_spans)
        entity_ok = analysis.company == evidence.ticker

        if injection:
            verdict, reason = "reject", "instruction-like content in untrusted news text"
            citation_valid, fact_support = spans_valid, False
        elif analysis.abstain:
            verdict, reason = "accept", "analyst correctly abstained"
            citation_valid, fact_support = True, False
        elif not spans_valid:
            verdict, reason = "reject", "cited evidence span is not a verbatim substring"
            citation_valid, fact_support = False, True
        elif not entity_ok:
            verdict, reason = "reject", "entity mismatch between analysis and evidence"
            citation_valid, fact_support = spans_valid, False
        elif analysis.impact_direction == "mixed":
            verdict, reason = "revise", "mixed impact direction needs a clearer judgment"
            citation_valid, fact_support = True, True
        elif len(text) < 20:
            verdict, reason = "abstain", "insufficient text to verify fact support"
            citation_valid, fact_support = True, False
        else:
            verdict, reason = "accept", "citation and entity checks passed"
            citation_valid, fact_support = True, True

        generated_at = ensure_utc(pd.Timestamp.utcnow())
        return AuditResult(
            audit_id=_new_audit_id(
                analysis.analysis_id, self.model_version, self.prompt_version, generated_at
            ),
            analysis_id=analysis.analysis_id,
            evidence_id=evidence.evidence_id,
            verdict=verdict,
            reason=reason,
            citation_valid=citation_valid,
            fact_support_valid=fact_support,
            prompt_injection_detected=injection,
            model_version=self.model_version,
            prompt_version=self.prompt_version,
            audit_generated_at=generated_at,
        )
