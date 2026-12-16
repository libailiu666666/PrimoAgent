"""P7B.2A 统一校验入口。

所有臂的最终输出在返回前都要经过 ``validate()``，它集中检查审计 P08 指出的缺口：

- ``evidence_id`` / ``article_id`` / ``target_company`` / ``feature_as_of`` 身份与
  时间必须与输入 evidence 完全一致（v1 只查了 evidence_id + company + feature_as_of，
  漏了 article_id）。
- 非弃权必须至少引用一条非空 span，且每条都是原文逐字子串；**空引文一律拒绝**
  （修复 v1 ``MockAuditor`` 的 ``all([])=True`` 盲区，审计 P10）。
- 字段级弃权原因完整；event_type 经词表规范化（无法映射视为契约不合规，不补 other）。

「引文存在」（逐字）与「语义支撑」（结论是否真的被原文蕴含）在此刻意分开：
本模块只做前者；后者由独立参考裁决在评分阶段判断，绝不使用 N3 的
``fact_support_valid`` 自评值（审计 P04）。
"""
from __future__ import annotations

from typing import List

from ..news_evidence.schema import NewsEvidenceRecord
from .schema import JUDGMENT_FIELDS, NewsAnalysisV2
from .vocab import normalize_event_type


def validate(analysis: NewsAnalysisV2, evidence: NewsEvidenceRecord) -> List[str]:
    """返回契约违规列表（空 = 通过全部确定性校验）。"""
    problems: List[str] = []

    # --- 身份与时间 ---
    if analysis.evidence_id != evidence.evidence_id:
        problems.append("analysis.evidence_id does not match input evidence")
    if analysis.article_id != evidence.article_id:
        problems.append("analysis.article_id does not match input evidence")
    if analysis.target_company != evidence.ticker:
        problems.append(f"target_company mismatch: {analysis.target_company} != {evidence.ticker}")
    if analysis.feature_as_of != evidence.available_at:
        problems.append("feature_as_of must equal the evidence available_at")

    text = evidence.text()

    # --- 事件类型规范化：无法映射 = 契约不合规（不临时补 other） ---
    for f in ("article_event_type", "target_event_type"):
        raw = getattr(analysis, f)
        if raw is not None and normalize_event_type(raw) is None:
            problems.append(f"{f} not in the canonical event vocabulary: {raw!r}")

    # --- 弃权规则 ---
    if analysis.abstain:
        if not analysis.abstain_reason:
            problems.append("abstain=True but no abstain_reason")
        if analysis.field_evidence:
            problems.append("abstain analysis must not cite evidence spans")
    else:
        # 非弃权：至少一条证据；逐条必须逐字存在。
        if not analysis.field_evidence:
            problems.append("non-abstain analysis must cite at least one evidence span")
        else:
            for key, spans in analysis.field_evidence.items():
                for span in spans:
                    if not span or span not in text:
                        problems.append(
                            f"evidence span not a verbatim substring (field={key!r}): {span[:40]!r}"
                        )

    # --- 字段级弃权原因完整 ---
    for f in JUDGMENT_FIELDS:
        if getattr(analysis, f) is None and f not in analysis.uncertain_fields:
            problems.append(f"null field {f!r} missing a reason in uncertain_fields")

    # --- 目标公司归因：若声称 direct 却没有任何目标级判断，视为可疑（警告级，非硬错） ---
    if analysis.target_relevance == "direct":
        if analysis.target_impact_direction is None and analysis.target_event_type is None:
            problems.append("target_relevance=direct but no target-level judgment")

    return problems


def citation_exists(analysis: NewsAnalysisV2, evidence: NewsEvidenceRecord) -> bool:
    """非弃权分析是否满足「至少一条非空且逐字存在」的引文存在性。"""
    if analysis.abstain:
        return True
    if not analysis.field_evidence:
        return False
    text = evidence.text()
    return all(
        span and span in text
        for spans in analysis.field_evidence.values()
        for span in spans
    )
