"""P7B LLM News Agent multi-agent experiment layer (offline, mock-only).

Defines the four experiment arms (N0 rule baseline / N1 single-pass analyst /
N2 two-stage self-review / N3 analyst + independent auditor) over the frozen
P7A ``NewsEvidenceRecord`` contract.  All model-bearing agents are clearly-marked
mocks; no external LLM is called and no real model effect is produced this round.
"""
from .contracts import (
    ARM_IDS,
    AUDIT_VERDICTS,
    REVIEW_DECISIONS,
    ArmResult,
    AuditResult,
    SelfReviewResult,
    UsageRecord,
)
from .analyst import (
    MockAnalyst,
    SelfReviewAnalyst,
    abstain_analysis,
    rule_baseline_analysis,
)
from .auditor import MockAuditor
from .runner import run_arm, run_experiment

__all__ = [
    "ARM_IDS",
    "AUDIT_VERDICTS",
    "REVIEW_DECISIONS",
    "ArmResult",
    "AuditResult",
    "SelfReviewResult",
    "UsageRecord",
    "MockAnalyst",
    "SelfReviewAnalyst",
    "abstain_analysis",
    "rule_baseline_analysis",
    "MockAuditor",
    "run_arm",
    "run_experiment",
]
