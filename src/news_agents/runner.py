"""P7B experiment runner: dispatch the four arms over evidence records.

Each arm returns one ``ArmResult`` per evidence record (final analysis + optional
review/audit + usage accounting).  The arms share one output contract and one
input; N3's auditor reads the same text the analyst read — no unfair extra info.

No model is called.  ``run_arm`` uses the clearly-marked mocks; real model
execution is out of scope this round (see report §8).
"""
from __future__ import annotations

from typing import List, Optional

from ..news_evidence.schema import LLMNewsAnalysis, NewsEvidenceRecord
from .analyst import (
    MockAnalyst,
    SelfReviewAnalyst,
    abstain_analysis,
    rule_baseline_analysis,
)
from .auditor import MockAuditor
from .contracts import ARM_IDS, ArmResult, AuditResult, UsageRecord


def _n3_finalize(
    analysis: LLMNewsAnalysis,
    audit: AuditResult,
    evidence: NewsEvidenceRecord,
    model: str,
    prompt: str,
) -> LLMNewsAnalysis:
    """N3 final output: accept keeps the analysis; any non-accept downgrades to
    abstain (a single audit round has no second analyst pass to apply a revision).
    The specific verdict is preserved in the attached ``AuditResult``.
    """
    if audit.verdict == "accept":
        return analysis
    return abstain_analysis(
        evidence,
        f"auditor_{audit.verdict}: {audit.reason}",
        model,
        prompt,
    )


def run_arm(
    arm: str,
    evidence: NewsEvidenceRecord,
    analyst: Optional[MockAnalyst] = None,
    auditor: Optional[MockAuditor] = None,
) -> ArmResult:
    if arm not in ARM_IDS:
        raise ValueError(f"unknown arm: {arm!r}")

    analyst = analyst or MockAnalyst()
    auditor = auditor or MockAuditor()

    if arm == "N0":
        a = rule_baseline_analysis(evidence)
        return ArmResult(
            "N0", evidence.evidence_id, a,
            usage=UsageRecord(0, (), ()),
        )

    if arm == "N1":
        a = analyst.analyze(evidence)
        return ArmResult(
            "N1", evidence.evidence_id, a,
            usage=UsageRecord(1, (analyst.model_version,), (analyst.prompt_version,)),
        )

    if arm == "N2":
        sr = SelfReviewAnalyst(analyst.model_version, analyst.prompt_version)
        a, review = sr.run(evidence)
        return ArmResult(
            "N2", evidence.evidence_id, a, review=review,
            usage=UsageRecord(
                2,
                (analyst.model_version, analyst.model_version),
                (analyst.prompt_version, analyst.prompt_version),
            ),
        )

    # N3: analyst + independent auditor (one round)
    a = analyst.analyze(evidence)
    audit = auditor.audit(a, evidence)
    final = _n3_finalize(a, audit, evidence, analyst.model_version, analyst.prompt_version)
    return ArmResult(
        "N3", evidence.evidence_id, final, audit=audit,
        usage=UsageRecord(
            2,
            (analyst.model_version, auditor.model_version),
            (analyst.prompt_version, auditor.prompt_version),
        ),
    )


def run_experiment(
    arm: str,
    evidences: List[NewsEvidenceRecord],
    analyst: Optional[MockAnalyst] = None,
    auditor: Optional[MockAuditor] = None,
) -> List[ArmResult]:
    return [run_arm(arm, e, analyst, auditor) for e in evidences]
