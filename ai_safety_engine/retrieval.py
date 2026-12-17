"""任务3：历史相似安全事件检索模块。

基于冻结的 31 条 AI 安全事件及其事件研究结果，实现严格 PIT 约束的历史相似事件检索：
1. 仅使用分析日期之前已经公开且对应观察窗口已经结束的历史事件；
2. 自动排除当前正在分析的事件本身，杜绝任何自泄漏；
3. 采用任务书初始加权相似度公式：
       S = 0.4 * S_类型 + 0.3 * S_严重度 + 0.2 * S_行业 + 0.1 * S_市场状态
   当某些字段缺失（如 2022 年前缺少市场状态 Regime，或未知严重度/行业）时，
   自动对剩余有效维度的权重进行重新归一化（权重和严格为 1.0）；
4. 优先同类型事件检索，再按综合相似度与事件损害性质（incident/hazard）加权排序。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .config import (
    COMPANY_PROFILES,
    DEFAULT_SIMILARITY_WEIGHTS,
    SEVERITY_ORDINAL,
)
from .schemas import HistoricalEventRecord, clean_float, normalize_date_str

# 跨类别语义相近度矩阵（仅作次级参考，同类型精确匹配始终为 1.0）
RELATED_TYPE_SIMILARITY: Dict[Tuple[str, str], float] = {
    ("prompt_injection", "adversarial_attack"): 0.35,
    ("prompt_injection", "privacy_data_leakage"): 0.30,
    ("adversarial_attack", "safety_critical_ai_failure"): 0.30,
    ("harmful_autonomous_agent_action", "safety_critical_ai_failure"): 0.40,
    ("harmful_autonomous_agent_action", "privacy_data_leakage"): 0.25,
}

REGIME_ORDINAL: Dict[str, int] = {
    "Bear": 0,
    "Neutral": 1,
    "Bull": 2,
}


def _type_similarity(q_type: Optional[str], h_type: Optional[str]) -> Optional[float]:
    if not q_type or not h_type:
        return None
    if q_type == h_type:
        return 1.0
    if q_type == "other_ai_safety_risk" or h_type == "other_ai_safety_risk":
        return 0.25
    pair = (q_type, h_type)
    rev = (h_type, q_type)
    if pair in RELATED_TYPE_SIMILARITY:
        return RELATED_TYPE_SIMILARITY[pair]
    if rev in RELATED_TYPE_SIMILARITY:
        return RELATED_TYPE_SIMILARITY[rev]
    return 0.0


def _severity_similarity(q_sev: Optional[str], h_sev: Optional[str]) -> Optional[float]:
    if not q_sev or not h_sev:
        return None
    q_val = SEVERITY_ORDINAL.get(q_sev.lower())
    h_val = SEVERITY_ORDINAL.get(h_sev.lower())
    if q_val is None or h_val is None:
        return None
    return max(0.0, 1.0 - abs(q_val - h_val) / 3.0)


def _industry_similarity(
    q_symbol: Optional[str],
    q_sector: Optional[str],
    q_subsector: Optional[str],
    q_auto: Optional[bool],
    hist: HistoricalEventRecord,
) -> Optional[float]:
    if not q_symbol and (not q_sector or q_sector == "unknown"):
        return None
    if q_symbol and q_symbol.upper() == hist.ticker.upper():
        return 1.0
    if q_sector in (None, "", "unknown") or hist.sector in (None, "", "unknown"):
        return None
    if q_auto is not None and q_auto and hist.autonomous_driving:
        return 0.8
    if q_subsector and q_subsector == hist.subsector:
        return 0.8
    if q_sector == hist.sector:
        return 0.55
    return 0.15


def _regime_similarity(q_regime: Optional[str], h_regime: Optional[str]) -> Optional[float]:
    if not q_regime or not h_regime:
        return None
    qv = REGIME_ORDINAL.get(q_regime)
    hv = REGIME_ORDINAL.get(h_regime)
    if qv is None or hv is None:
        return None
    diff = abs(qv - hv)
    if diff == 0:
        return 1.0
    if diff == 1:
        return 0.5
    return 0.0


def compute_event_similarity(
    *,
    query_symbol: Optional[str],
    query_event_type: Optional[str],
    query_severity: Optional[str],
    query_regime: Optional[str],
    hist: HistoricalEventRecord,
    weights: Optional[Dict[str, float]] = None,
) -> Tuple[float, Dict[str, Any]]:
    """计算目标事件与单条历史事件的加权相似度（缺字段自动重新归一化）。"""
    base_weights = dict(DEFAULT_SIMILARITY_WEIGHTS)
    if weights:
        base_weights.update(weights)

    sym_u = query_symbol.upper().strip() if query_symbol else None
    profile = COMPANY_PROFILES.get(sym_u or "", {})
    q_sector = str(profile["sector"]) if "sector" in profile else None
    q_subsector = str(profile["subsector"]) if "subsector" in profile else None
    q_auto = bool(profile["autonomous_driving"]) if "autonomous_driving" in profile else None

    raw_components: Dict[str, Optional[float]] = {
        "event_type": _type_similarity(query_event_type, hist.event_type),
        "severity": _severity_similarity(query_severity, hist.severity),
        "industry": _industry_similarity(sym_u, q_sector, q_subsector, q_auto, hist),
        "regime": _regime_similarity(query_regime, hist.regime),
    }

    available_weight_sum = sum(
        float(base_weights[k])
        for k, v in raw_components.items()
        if v is not None and float(base_weights.get(k, 0.0)) > 0.0
    )

    if available_weight_sum <= 0.0:
        return 0.0, {
            "components": raw_components,
            "normalized_weights": {},
            "missing_fields": [k for k, v in raw_components.items() if v is None],
        }

    norm_weights: Dict[str, float] = {}
    total_sim = 0.0
    for k, val in raw_components.items():
        if val is not None and float(base_weights.get(k, 0.0)) > 0.0:
            w_norm = float(base_weights[k]) / available_weight_sum
            norm_weights[k] = round(w_norm, 6)
            total_sim += w_norm * val

    detail = {
        "components": {k: (round(v, 4) if v is not None else None) for k, v in raw_components.items()},
        "normalized_weights": norm_weights,
        "missing_fields": [k for k, v in raw_components.items() if v is None],
    }
    return round(total_sim, 6), detail


def _window_end_date(hist: HistoricalEventRecord, window: str) -> Optional[str]:
    if window == "01":
        return hist.event_end_01
    if window == "05":
        return hist.event_end_05
    if window == "020":
        return hist.event_end_020
    return hist.event_end_01


def filter_pit_eligible_events(
    historical_events: Sequence[HistoricalEventRecord],
    *,
    analysis_date: str,
    window: str = "01",
    query_symbol: Optional[str] = None,
    input_news_dates: Optional[Sequence[str]] = None,
    exclude_event_ids: Optional[Sequence[str]] = None,
) -> Tuple[List[HistoricalEventRecord], List[str]]:
    """严格 PIT 与自身排除过滤。

    规则：
    - 历史事件必须满足 ``known_at < analysis_date``；
    - 历史事件对应观察窗口结束日必须满足 ``event_end < analysis_date``；
    - 排除 ``exclude_event_ids`` 及与当前分析标的同日期/同 T0 的事件自身。
    返回 ``(可用历史事件列表, 被排除自身事件ID列表)``。
    """
    norm_analysis = normalize_date_str(analysis_date)
    if norm_analysis is None:
        return [], []

    exclude_set: Set[str] = set(exclude_event_ids or ())
    news_date_set: Set[str] = {
        d for d in (normalize_date_str(x) for x in (input_news_dates or ())) if d
    }
    sym_u = query_symbol.upper().strip() if query_symbol else None

    eligible: List[HistoricalEventRecord] = []
    excluded_self: List[str] = []

    for ev in historical_events:
        # 1. 排除自身
        is_self = False
        if ev.event_id in exclude_set:
            is_self = True
        elif sym_u and ev.ticker.upper() == sym_u:
            if ev.known_at == norm_analysis or ev.t0 == norm_analysis or ev.known_at in news_date_set:
                is_self = True
        if is_self:
            excluded_self.append(ev.event_id)
            continue

        # 2. 严格 PIT：必须在当前分析日期之前公开，且所选观察窗口已完全结束
        if not ev.known_at or ev.known_at >= norm_analysis:
            continue
        end_date = _window_end_date(ev, window)
        if not end_date or end_date >= norm_analysis:
            continue

        eligible.append(ev)

    return eligible, excluded_self


def _is_window_matured(end_date: Optional[str], analysis_date: Optional[str]) -> bool:
    """严格 PIT 窗口成熟度判定：仅当 ``end_date < analysis_date`` 时该窗口指标已完全成熟。"""
    norm_analysis = normalize_date_str(analysis_date) if analysis_date else None
    norm_end = normalize_date_str(end_date) if end_date else None
    if norm_analysis is None:
        return norm_end is not None
    if norm_end is None:
        return False
    return norm_end < norm_analysis


def format_similar_event(
    hist: HistoricalEventRecord,
    similarity: float,
    sim_detail: Dict[str, Any],
    same_type: bool,
    *,
    analysis_date: Optional[str] = None,
) -> Dict[str, Any]:
    """将命中的历史事件格式化为任务3要求的对外返回结构。

    严格按分析日期对 ``[0,+1]``、``[0,+5]``、``[0,+20]`` 三个窗口分别检查成熟度；
    任何尚未在 ``analysis_date`` 之前完全结束的观察窗口，其收益、波动率与回撤指标一律返回 ``None``，
    杜绝通过相似案例附带字段泄露未来市场表现。
    """
    matured_01 = _is_window_matured(hist.event_end_01, analysis_date)
    matured_05 = _is_window_matured(hist.event_end_05, analysis_date)
    matured_020 = _is_window_matured(hist.event_end_020, analysis_date)

    return {
        "event_id": hist.event_id,
        "company": hist.company,
        "symbol": hist.ticker,
        "event_date": hist.known_at,
        "t0": hist.t0,
        "description": hist.title,
        "asof_facts": hist.asof_facts,
        "event_type": hist.event_type,
        "event_status": hist.event_status,
        "risk_level": hist.severity,
        "regime": hist.regime,
        "similarity": round(similarity, 4),
        "same_type": same_type,
        "similarity_breakdown": sim_detail,
        "market_performance": {
            "car_01": clean_float(hist.car_01) if matured_01 else None,
            "car_05": clean_float(hist.car_05) if matured_05 else None,
            "car_020": clean_float(hist.car_020) if matured_020 else None,
            "vol_change_05": (
                clean_float(hist.vol_change_05_pp / 100.0 if hist.vol_change_05_pp is not None else None)
                if matured_05
                else None
            ),
            "vol_change_020": (
                clean_float(hist.vol_change_020_pp / 100.0 if hist.vol_change_020_pp is not None else None)
                if matured_020
                else None
            ),
            "vol_change_05_pp": clean_float(hist.vol_change_05_pp) if matured_05 else None,
            "vol_change_020_pp": clean_float(hist.vol_change_020_pp) if matured_020 else None,
            "mdd_05": clean_float(hist.mdd_05) if matured_05 else None,
            "mdd_020": clean_float(hist.mdd_020) if matured_020 else None,
            "event_end_01": hist.event_end_01,
            "event_end_05": hist.event_end_05,
            "event_end_020": hist.event_end_020,
            "window_maturity": {
                "01": matured_01,
                "05": matured_05,
                "020": matured_020,
            },
        },
        "source_url": hist.source_url,
    }


def retrieve_similar_events(
    historical_events: Sequence[HistoricalEventRecord],
    *,
    symbol: str,
    event_type: Optional[str],
    severity: Optional[str],
    event_status: Optional[str],
    analysis_date: str,
    regime: Optional[str] = None,
    window: str = "01",
    top_k: int = 5,
    weights: Optional[Dict[str, float]] = None,
    input_news_dates: Optional[Sequence[str]] = None,
    exclude_event_ids: Optional[Sequence[str]] = None,
    same_type_only: bool = True,
) -> Tuple[List[Dict[str, Any]], List[HistoricalEventRecord], List[str]]:
    """检索与当前事件最相似且满足 PIT 约束的历史安全事件。

    返回：
    - ``top_formatted``: 排序后取前 ``top_k`` 条的格式化字典列表（用于展示）；
    - ``all_matched_records``: 全部满足同类型/相似度门槛的可用历史事件（按相似度降序，供市场影响统计使用）；
    - ``excluded_self_ids``: 自动排除的自身事件 ID 列表（用于 PIT 审计）。
    """
    if not event_type:
        return [], [], []

    eligible, excluded_self = filter_pit_eligible_events(
        historical_events,
        analysis_date=analysis_date,
        window=window,
        query_symbol=symbol,
        input_news_dates=input_news_dates,
        exclude_event_ids=exclude_event_ids,
    )
    if not eligible:
        return [], [], excluded_self

    scored: List[Tuple[bool, float, bool, str, HistoricalEventRecord, Dict[str, Any]]] = []
    for ev in eligible:
        same_type = ev.event_type == event_type
        if same_type_only and event_type != "other_ai_safety_risk" and not same_type:
            continue
        sim, detail = compute_event_similarity(
            query_symbol=symbol,
            query_event_type=event_type,
            query_severity=severity,
            query_regime=regime,
            hist=ev,
            weights=weights,
        )
        same_status = (event_status is not None) and (ev.event_status == event_status)
        scored.append((same_type, sim, same_status, ev.known_at, ev, detail))

    # 排序：同类型优先 -> 综合相似度降序 -> 同事件性质（incident/hazard）优先 -> 日期较近优先
    scored.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)

    all_matched_records = [item[4] for item in scored]
    top_formatted = [
        format_similar_event(
            item[4],
            item[1],
            item[5],
            item[0],
            analysis_date=analysis_date,
        )
        for item in scored[: max(1, top_k)]
    ]
    return top_formatted, all_matched_records, excluded_self
