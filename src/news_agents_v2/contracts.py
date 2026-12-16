"""P7B.2A 实验契约：四臂、第二轮决策、审计/自审结果、预算与臂结果。

与 v1 的关键差异（审计 P09/P05）：

- **N2 与 N3 的第二轮动作空间对齐**为一个共享闭集 ``{confirm, revise, reject}``，
  二者都「读同一原文 + 同一初稿 + 同核心规则」，第二轮只改变角色框架：
  N2 是自审（self-review），N3 是独立审计（independent audit）。
- ``confirm`` 保留初稿；``revise`` 由第二轮直接返回修订后的分析（不再是 N3 一律
  降级弃权）；``reject`` 才降级为整条弃权（指令式内容 / 无法安全回答）。
- 后端（analyst / reviewer / auditor）以完整对象注入，不再只传版本字符串。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple

import pandas as pd

from ..news_evidence.schema import NewsEvidenceRecord
from .schema import NewsAnalysisV2

ARM_IDS = ("N0", "N1", "N2", "N3")

# --- 第二轮共享动作空间（冻结） ---
SECOND_PASS_DECISIONS = ("confirm", "revise", "reject")

# --- N3 审计结论（保留 v1 verdict 语义，映射到共享动作空间） ---
AUDIT_VERDICTS = ("accept", "reject", "revise", "abstain")

# audit verdict -> shared second-pass decision
AUDIT_TO_DECISION = {
    "accept": "confirm",
    "revise": "revise",
    "reject": "reject",
    "abstain": "reject",
}


@dataclass(frozen=True)
class AuditResultV2:
    """N3 独立证据安全审计结果（verdict + 分项布尔 + 理由）。"""

    audit_id: str
    analysis_id: str
    evidence_id: str
    verdict: str                       # accept | reject | revise | abstain
    reason: str
    citation_valid: bool
    fact_support_valid: bool
    prompt_injection_detected: bool
    entity_consistent: bool
    model_version: str
    prompt_version: str
    audit_generated_at: pd.Timestamp

    def __post_init__(self) -> None:
        if self.verdict not in AUDIT_VERDICTS:
            raise ValueError(f"bad verdict: {self.verdict!r}")
        if not self.reason.strip():
            raise ValueError("audit result requires a non-empty reason")

    @property
    def decision(self) -> str:
        return AUDIT_TO_DECISION[self.verdict]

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
            "entity_consistent": bool(self.entity_consistent),
            "model_version": self.model_version,
            "prompt_version": self.prompt_version,
            "audit_generated_at": self.audit_generated_at,
        }

    @classmethod
    def from_record(cls, d: dict) -> "AuditResultV2":
        ts = d["audit_generated_at"]
        if isinstance(ts, str):
            ts = pd.Timestamp(ts)
        return cls(
            audit_id=d["audit_id"],
            analysis_id=d["analysis_id"],
            evidence_id=d["evidence_id"],
            verdict=d["verdict"],
            reason=d["reason"],
            citation_valid=bool(d["citation_valid"]),
            fact_support_valid=bool(d["fact_support_valid"]),
            prompt_injection_detected=bool(d["prompt_injection_detected"]),
            entity_consistent=bool(d["entity_consistent"]),
            model_version=d["model_version"],
            prompt_version=d["prompt_version"],
            audit_generated_at=ts,
        )


@dataclass(frozen=True)
class SelfReviewResultV2:
    """N2 自审结果（decision 复用共享动作空间 confirm/revise/reject）。"""

    review_id: str
    analysis_id: str
    evidence_id: str
    decision: str                      # confirm | revise | reject
    revision_note: str
    model_version: str
    prompt_version: str
    review_generated_at: pd.Timestamp

    def __post_init__(self) -> None:
        if self.decision not in SECOND_PASS_DECISIONS:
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
class UsageRecordV2:
    """每臂预算记账（调用/token/延迟；mock 时 token/latency=0）。"""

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
class ArmResultV2:
    """一个臂对一条 evidence 的最终输出（含可选自审/审计/预算 + 校验信息）。"""

    arm: str
    evidence_id: str
    analysis: NewsAnalysisV2                # 最终（已统一校验）分析
    review: Optional[SelfReviewResultV2] = None
    audit: Optional[AuditResultV2] = None
    usage: Optional[UsageRecordV2] = None
    validation_problems: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.arm not in ARM_IDS:
            raise ValueError(f"bad arm: {self.arm!r}")

    @property
    def contract_valid(self) -> bool:
        return not self.validation_problems
