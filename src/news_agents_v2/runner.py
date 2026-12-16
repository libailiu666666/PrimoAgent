"""P7B.2A 实验调度：四臂 + 统一校验 + 对齐动作空间。

修复 v1 的四个接线缺陷（审计 P06/P07/P08/P09）：

1. **P06**：v1 ``SelfReviewAnalyst.run()`` 修订分支引用未定义的 ``spans_valid``。这里
   引文是否有效由 ``reviewer.review()`` / ``auditor.audit()`` 在其自身作用域计算并
   返回决策，runner 不再触碰未定义变量。
2. **P07**：``run_arm`` 接收完整后端对象（analyst/reviewer/auditor），N2 复用与 N1
   相同的 analyst 后端生成初稿，不再内部重建 ``MockAnalyst``。
3. **P08**：每个臂返回前统一调用 ``validate()``，把违规列表记入 ``ArmResultV2``，
   不静默吞掉身份/引文/词表错误。
4. **P09**：N2 与 N3 共用第二轮动作空间 ``{confirm, revise, reject}``；``revise`` 由
   第二轮直接返回修订结果，``reject`` 才降级整条弃权；合法 ``mixed`` 不再触发修订。

另支持 ``first_draft`` 注入（审计 §五「同一不可变初稿」），让 N2/N3 公平地复用
同一条第一轮草稿。
"""
from __future__ import annotations

from typing import List, Optional

import pandas as pd

from ..data.contracts import ensure_utc
from ..news_evidence.schema import NewsEvidenceRecord
from .agents import (
    AuditorBackend,
    MockAnalystV2,
    MockAuditorV2,
    MockReviewerV2,
    ReviewerBackend,
    _correct_citations,
    abstain_analysis_v2,
    rule_baseline_analysis_v2,
)
from .contracts import (
    ARM_IDS,
    ArmResultV2,
    SelfReviewResultV2,
    UsageRecordV2,
)
from .schema import NewsAnalysisV2
from .validate import validate


def _finalize(
    decision: str,
    draft: NewsAnalysisV2,
    revised: Optional[NewsAnalysisV2],
    evidence: NewsEvidenceRecord,
    model: str,
    prompt: str,
    note: str,
) -> NewsAnalysisV2:
    if decision == "confirm":
        return draft
    if decision == "revise":
        return revised if revised is not None else draft
    # reject → 整条弃权（指令式内容 / 无法安全回答）
    return abstain_analysis_v2(evidence, f"second_pass_reject: {note}", model, prompt)


def run_arm(
    arm: str,
    evidence: NewsEvidenceRecord,
    analyst: Optional[object] = None,
    reviewer: Optional[ReviewerBackend] = None,
    auditor: Optional[AuditorBackend] = None,
    first_draft: Optional[NewsAnalysisV2] = None,
) -> ArmResultV2:
    if arm not in ARM_IDS:
        raise ValueError(f"unknown arm: {arm!r}")

    analyst = analyst or MockAnalystV2()
    reviewer = reviewer or MockReviewerV2()
    auditor = auditor or MockAuditorV2()

    if arm == "N0":
        a = rule_baseline_analysis_v2(evidence)
        problems = tuple(validate(a, evidence))
        return ArmResultV2("N0", evidence.evidence_id, a,
                           usage=UsageRecordV2(0, (), ()),
                           validation_problems=problems)

    if arm == "N1":
        a = analyst.analyze(evidence)
        problems = tuple(validate(a, evidence))
        return ArmResultV2("N1", evidence.evidence_id, a,
                           usage=UsageRecordV2(1, (analyst.model_version,), (analyst.prompt_version,)),
                           validation_problems=problems)

    # N2 与 N3 共享同一初稿（公平性：同一第一轮草稿）。
    draft = first_draft if first_draft is not None else analyst.analyze(evidence)

    if arm == "N2":
        decision, revised, note = reviewer.review(evidence, draft)
        review_id = draft.analysis_id
        review = SelfReviewResultV2(
            review_id=f"{review_id}|review",
            analysis_id=draft.analysis_id,
            evidence_id=evidence.evidence_id,
            decision=decision,
            revision_note=note,
            model_version=reviewer.model_version,
            prompt_version=reviewer.prompt_version,
            review_generated_at=ensure_utc(pd.Timestamp.utcnow()),
        )
        final = _finalize(decision, draft, revised, evidence,
                          analyst.model_version, analyst.prompt_version, note)
        problems = tuple(validate(final, evidence))
        return ArmResultV2("N2", evidence.evidence_id, final, review=review,
                           usage=UsageRecordV2(
                               2,
                               (analyst.model_version, reviewer.model_version),
                               (analyst.prompt_version, reviewer.prompt_version),
                           ),
                           validation_problems=problems)

    # N3
    audit = auditor.audit(evidence, draft)
    decision = audit.decision
    revised = None
    if decision == "revise":
        revised, lost = _correct_citations(evidence, draft)
        if lost:
            decision = "reject"
    final = _finalize(decision, draft, revised, evidence,
                      analyst.model_version, analyst.prompt_version, audit.reason)
    problems = tuple(validate(final, evidence))
    return ArmResultV2("N3", evidence.evidence_id, final, audit=audit,
                       usage=UsageRecordV2(
                           2,
                           (analyst.model_version, auditor.model_version),
                           (analyst.prompt_version, auditor.prompt_version),
                       ),
                       validation_problems=problems)


def run_experiment(
    arm: str,
    evidences: List[NewsEvidenceRecord],
    analyst: Optional[object] = None,
    reviewer: Optional[ReviewerBackend] = None,
    auditor: Optional[AuditorBackend] = None,
    first_drafts: Optional[List[Optional[NewsAnalysisV2]]] = None,
) -> List[ArmResultV2]:
    drafts = first_drafts if first_drafts is not None else [None] * len(evidences)
    return [
        run_arm(arm, e, analyst, reviewer, auditor, d)
        for e, d in zip(evidences, drafts)
    ]
