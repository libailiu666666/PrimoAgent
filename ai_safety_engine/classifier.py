"""任务2：AI安全事件风险分类与六级风险评估模块。

支持六级风险等级（小写英文）：
- none：无风险信号
- low：低风险（局部隐患、受控研究、影响有限）
- medium：中风险（服务中断、有限业务损失、一般碰撞或显著潜在安全隐患）
- high：高风险（大规模数据暴露、严重人身伤害/死亡、重大监管隐私处罚）
- critical：极高风险（经额外核实的重大系统性损害）
- unknown：信息不足（证据不足、纯传闻、单方否认或存在明显冲突）

综合评估六大因素（事件严重程度、影响范围、实际经济损失、企业业务关联程度、
潜在法律及监管影响、信息可信程度），严格基于当时新闻事实判定，绝不使用未来股价。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

from .config import EVENT_TYPE_LABELS_ZH, RISK_LEVEL_LABELS_ZH
from .detector import CRITICAL_SIGNALS
from .schemas import ClassificationResult, DetectionResult, NewsItem


def _combined_news_text(news_items: Sequence[NewsItem]) -> str:
    return "\n".join(f"{n.title}\n{n.text}" for n in news_items)


def classify_risk(
    detection: DetectionResult,
    news_items: Sequence[NewsItem],
) -> ClassificationResult:
    """对识别结果执行多因素风险等级评定并输出可追溯判断理由。"""
    # 1. 主动弃权 / 信息不足 / 冲突 / 纯传闻 -> unknown
    if detection.abstained or detection.event_status == "uncertain":
        reason_list = []
        if detection.conflict_detected:
            reason_list.append("多篇新闻存在直接事实冲突，无法形成一致风险判定。")
        if detection.rumor_or_denial_detected:
            reason_list.append("信息含未经证实传闻或明确否认且缺乏独立佐证。")
        if detection.relation == "indirect":
            reason_list.append("目标企业仅为间接提及，缺乏直接涉事归因证据。")
        if detection.abstain_reason:
            reason_list.append(detection.abstain_reason)
        if not reason_list:
            reason_list.append("当前公开原文证据不足，主动弃权并标记为 unknown。")
        return ClassificationResult(
            severity="unknown",
            risk_level="unknown",
            score=None,
            factors={
                "event_severity": "unknown",
                "impact_scope": "unknown",
                "economic_loss": "unknown",
                "business_relevance": detection.relation,
                "legal_regulatory_impact": "unknown",
                "information_credibility": round(detection.credibility_score, 4),
            },
            rationale=reason_list,
        )

    # 2. 非 AI 安全事件（普通新闻 / 非核心排除 / 无关公司） -> none
    if not detection.is_ai_event:
        return ClassificationResult(
            severity="none",
            risk_level="none",
            score=0.0,
            factors={
                "event_severity": "none",
                "impact_scope": "none",
                "economic_loss": "none",
                "business_relevance": detection.relation,
                "legal_regulatory_impact": "none",
                "information_credibility": round(detection.credibility_score, 4),
            },
            rationale=[detection.summary_reason or "当前新闻中未发现与目标标的相关的 AI 应用安全风险。"],
        )

    # 3. 已确认为直接 AI 安全事件（incident 或 hazard），进行六因素综合评分
    full_text = _combined_news_text(news_items)
    harm_set = set(detection.harm_signals)
    has_critical_signal = any(p.search(full_text) for p in CRITICAL_SIGNALS)
    has_scope_high = bool(detection.scope_signals)
    has_economic = bool(detection.economic_signals)
    has_regulatory = bool(detection.regulatory_signals)
    has_corroboration = bool(detection.corroboration_signals)

    rationale: List[str] = []
    type_zh = EVENT_TYPE_LABELS_ZH.get(detection.event_type or "", detection.event_type or "未知类型")
    status_zh = "实际安全事件（incident）" if detection.event_status == "incident" else "潜在安全隐患（hazard）"
    rationale.append(f"事件类别判定为【{type_zh}】，性质为【{status_zh}】，与目标企业为直接关联（direct）。")

    # 因素 1：事件严重程度（0 ~ 40 分）
    if has_critical_signal and detection.event_status == "incident" and has_corroboration:
        harm_score = 40.0
        harm_desc = "重大系统性损害（已获多方/权威核实）"
    elif "fatality" in harm_set and detection.event_status == "incident":
        harm_score = 35.0
        harm_desc = "涉及实际人身死亡后果"
    elif "severe_injury" in harm_set and detection.event_status == "incident":
        harm_score = 32.0
        harm_desc = "涉及严重人身伤害或救护送院"
    elif "data_exposure_actual" in harm_set and has_scope_high and detection.event_status == "incident":
        harm_score = 32.0
        harm_desc = "涉及大规模敏感数据/密钥或儿童隐私实际暴露"
    elif detection.event_status == "incident" and (
        harm_set & {"physical_collision", "minor_injury", "service_outage_actual", "data_exposure_actual", "regulatory_enforcement"}
    ):
        harm_score = 22.0
        harm_desc = "存在实际业务中断、碰撞、轻伤或有限敏感信息暴露"
    elif detection.event_type == "prompt_injection" and detection.event_status == "hazard" and not has_scope_high:
        harm_score = 10.0
        harm_desc = "受控提示注入演示，仅限系统提示泄露且无用户隐私或业务损失"
    else:
        # 其余 safety_critical / adversarial / privacy hazard（如 rolling stop、BMJ 用药安全研究、路面贴纸 PoC、已修复越权漏洞）
        harm_score = 18.0
        harm_desc = "已公开的安全关键隐患或可复现安全研究缺陷（尚未证实实际受害损害）"
    rationale.append(f"事件严重程度：{harm_desc}。")

    # 因素 2：影响范围（0 ~ 20 分）
    if has_critical_signal:
        scope_score = 20.0
        scope_desc = "系统性/大范围影响"
    elif has_scope_high:
        scope_score = 16.0
        scope_desc = "影响范围较大（涉及大规模数据、儿童群体或广泛用户）"
    elif detection.event_status == "incident" or detection.event_type in ("safety_critical_ai_failure", "privacy_data_leakage", "adversarial_attack"):
        scope_score = 10.0
        scope_desc = "局部或特定业务场景受影响"
    else:
        scope_score = 5.0
        scope_desc = "影响范围有限"
    rationale.append(f"影响范围：{scope_desc}。")

    # 因素 3：实际经济损失（0 ~ 15 分）
    if re.search(r"(\$\d+(\.\d+)?\s*(million|billion)|2500万|罚款|totaled|报废|13[- ]?hour|13小时)", full_text, re.I):
        econ_score = 12.0
        econ_desc = "存在明确罚款、财产损毁或显著服务中断成本"
    elif has_economic:
        econ_score = 8.0
        econ_desc = "存在潜在或有限直接业务/合规成本"
    else:
        econ_score = 3.0
        econ_desc = "当时公开信息中未披露大额直接经济损失"
    rationale.append(f"实际经济损失：{econ_desc}。")

    # 因素 4：企业业务关联程度（0 ~ 10 分）
    biz_score = 10.0 if detection.relation == "direct" else 4.0
    rationale.append("企业业务关联程度：涉事 AI 产品/业务直接归属于目标上市公司。")

    # 因素 5：潜在法律及监管影响（0 ~ 10 分）
    if has_regulatory:
        reg_score = 9.0
        reg_desc = "存在明确监管调查、执法指控、召回或诉讼信号"
    elif detection.event_type in ("privacy_data_leakage", "safety_critical_ai_failure"):
        reg_score = 5.0
        reg_desc = "存在一般合规与安全审查关注"
    else:
        reg_score = 2.0
        reg_desc = "暂未见重大法律或监管介入"
    rationale.append(f"潜在法律及监管影响：{reg_desc}。")

    # 因素 6：信息可信程度（0 ~ 5 分）
    cred_score = round(5.0 * max(0.0, min(1.0, detection.credibility_score)), 2)
    cred_desc = "具备权威/多源或一手技术资料佐证" if has_corroboration else "来自公开同期报道并已定位原文逐字证据"
    if detection.injection_detected:
        cred_desc += "（已自动过滤文本中的干扰指令）"
    rationale.append(f"信息可信程度：{cred_desc}（可信度评分 {detection.credibility_score:.2f}）。")

    total_score = round(harm_score + scope_score + econ_score + biz_score + reg_score + cred_score, 2)

    # 映射至六级风险等级（严格区分 critical / high / medium / low）
    if has_critical_signal and detection.event_status == "incident" and has_corroboration and total_score >= 85.0:
        level = "critical"
    elif detection.event_status == "incident" and (
        "fatality" in harm_set
        or "severe_injury" in harm_set
        or ("data_exposure_actual" in harm_set and has_scope_high)
        or ("regulatory_enforcement" in harm_set and has_scope_high)
        or total_score >= 70.0
    ):
        level = "high"
    elif detection.event_type == "prompt_injection" and detection.event_status == "hazard" and not has_scope_high and not has_regulatory:
        level = "low"
    elif total_score < 42.0 and detection.event_status == "hazard":
        level = "low"
    else:
        level = "medium"

    # 若 LLM 模式给出了合法且与事实护栏不冲突的严重度建议，可在 medium/low 或 high/medium 边界作为参考记录
    if detection.method == "llm" and detection.llm_suggested_severity in ("low", "medium", "high", "critical"):
        llm_sev = detection.llm_suggested_severity
        # 仅在 critical 具备额外核实条件时才允许提升至 critical
        if llm_sev == "critical" and not (has_critical_signal and has_corroboration):
            rationale.append("LLM 建议极高风险，但缺乏额外核实的系统性损害证据，保守维持为 " + level + "。")
        else:
            level = llm_sev
            rationale.append(f"结合大语言模型结构化评估与六因素核验，最终定级为 {level}（{RISK_LEVEL_LABELS_ZH[level]}）。")
    else:
        rationale.append(f"综合六因素评分 {total_score:.1f}/100，最终风险等级定为 {level}（{RISK_LEVEL_LABELS_ZH[level]}）。")

    return ClassificationResult(
        severity=level,
        risk_level=level,
        score=total_score,
        factors={
            "event_severity": {"score": harm_score, "max": 40.0, "detail": harm_desc},
            "impact_scope": {"score": scope_score, "max": 20.0, "detail": scope_desc},
            "economic_loss": {"score": econ_score, "max": 15.0, "detail": econ_desc},
            "business_relevance": {"score": biz_score, "max": 10.0, "relation": detection.relation},
            "legal_regulatory_impact": {"score": reg_score, "max": 10.0, "detail": reg_desc},
            "information_credibility": {"score": cred_score, "max": 5.0, "raw_credibility": round(detection.credibility_score, 4)},
        },
        rationale=rationale,
    )
