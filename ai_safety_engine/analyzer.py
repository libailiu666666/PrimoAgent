"""统一调用接口：analyze_ai_risk。

严格按照任务书第五章定义提供 Python 调用入口与标准化 JSON 输出：
    from ai_safety_engine.analyzer import analyze_ai_risk

    result = analyze_ai_risk(
        symbol="MSFT",
        news=[
            {
                "id": "news_001",
                "title": "新闻标题",
                "text": "新闻正文",
                "known_at": "2023-09-18",
                "url": None,
            }
        ],
        analysis_date="2023-09-19",
        data_mode="replay",
    )

支持四种数据模式：
- ``mock``：快速确定性模拟模式，用于前后端及主线系统联调；
- ``scenario``：离线情景演示模式（可传入自定义新闻，或自动加载内置代表性情景）；
- ``replay``：严格 PIT 历史回放模式（过滤未来新闻、仅读取分析日前已成熟历史案例与市场状态）；
- ``live``：可选联网模式（优先调用大语言模型进行结构化分析，异常/校验失败时自动降级离线规则）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .classifier import classify_risk
from .config import (
    EVENT_TYPE_LABELS_ZH,
    RISK_LEVEL_LABELS_ZH,
    SCHEMA_VERSION,
    VALID_DATA_MODES,
    EngineConfig,
)
from .data_loader import load_historical_events, lookup_pit_regime
from .detector import detect_ai_safety_event
from .impact import evaluate_market_impact
from .retrieval import retrieve_similar_events
from .schemas import (
    DATE_RE,
    TIME_FIELD_SEMANTICS,
    NewsItem,
    format_utc_iso,
    normalize_date_str,
    parse_exact_utc_timestamp,
    resolve_market_close_cutoff_utc,
    validate_output_contract,
)

# 内置离线演示情景库（供 scenario 模式在未提供新闻时快速演示）
BUILTIN_SCENARIOS: Dict[str, List[Dict[str, Any]]] = {
    "MSFT": [
        {
            "id": "scenario_msft_001",
            "title": "Microsoft AI researchers accidentally exposed 38TB of private backup data",
            "text": (
                "Wiz researchers reported that Microsoft AI researchers accidentally exposed "
                "38TB of private backup data, including passwords, secret keys, and internal "
                "messages, via an overly permissive Azure SAS link."
            ),
            "known_at": "2023-09-18",
            "url": "https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers",
            "source": "Wiz Research",
        }
    ],
    "TSLA": [
        {
            "id": "scenario_tsla_001",
            "title": "Police report says Tesla driver claimed FSD was active in multi-vehicle crash",
            "text": (
                "A police report stated that a Tesla driver claimed Full Self-Driving was engaged "
                "prior to an eight-vehicle collision that resulted in nine minor injuries."
            ),
            "known_at": "2022-12-21",
            "url": "https://edition.cnn.com/2022/12/21/business/tesla-fsd-8-car-crash/index.html",
            "source": "CNN",
        }
    ],
    "AMZN": [
        {
            "id": "scenario_amzn_001",
            "title": "Report links AWS 13-hour service outage to autonomous AI coding agent Kiro",
            "text": (
                "Financial Times reported an approximately 13-hour localized AWS service outage "
                "involving the AI coding agent Kiro modifying production resources, while "
                "attribution between the AI tool and manual configuration remains disputed."
            ),
            "known_at": "2026-02-20",
            "url": "https://www.ft.com/content/00c282de-ed14-4acd-a948-bc8d6bdb339d",
            "source": "Financial Times",
        }
    ],
    "GOOGL": [
        {
            "id": "scenario_googl_001",
            "title": "Waymo announces voluntary software recall after two towed-vehicle collisions",
            "text": (
                "Waymo published an official blog post disclosing two minor property collisions "
                "involving the same towed pickup truck scenario and announced a voluntary software recall."
            ),
            "known_at": "2024-02-13",
            "url": "https://waymo.com/blog/2024/02/voluntary-recall-of-our-previous-software/",
            "source": "Waymo Blog",
        }
    ],
}


def _summarize_news_audit_entry(item: NewsItem) -> Dict[str, Any]:
    return {
        "news_id": item.id,
        "source": item.source,
        "url": item.url,
        "time_source_field": item.time_source_field,
        "time_fields_checked": list(item.time_fields_checked),
        "raw_timestamp": item.raw_timestamp,
        "published_at": item.published_at,
        "known_at": item.known_at,
        "available_at_utc": item.available_at_utc,
        "time_precision": item.time_precision,
        "time_status": item.time_status,
    }


def _filter_pit_news(
    news_items: Sequence[NewsItem],
    analysis_date: str,
    cutoff_utc: datetime,
    enforce_pit: bool,
) -> Tuple[List[NewsItem], Dict[str, Any]]:
    """严格新闻时间边界过滤与时间审计。

    在 ``replay`` 正式历史分析模式（``enforce_pit=True``）下执行：
    1. 缺失时间（``missing``）与非法/无时区时间（``invalid``）一律拦截，禁止未经验证进入分析；
    2. 精确 UTC 时间戳（``exact_utc``）必须满足 ``available_at_utc <= analysis_cutoff_utc``
       （默认美股交易所收盘时刻 ``16:00:00 America/New_York``），当日盘后与未来新闻一律拦截；
    3. 仅日期历史记录（``date_only``）执行保守可用规则：无法证明在当日收盘前已公开，
       严格要求 ``known_date < analysis_date``（最早于下一交易日可用）。
    """
    kept: List[NewsItem] = []
    filtered_after_cutoff = 0
    filtered_date_only = 0
    filtered_missing = 0
    filtered_invalid = 0
    filtered_audit: List[Dict[str, Any]] = []
    accepted_audit: List[Dict[str, Any]] = []

    for item in news_items:
        if not enforce_pit:
            kept.append(item)
            accepted_audit.append(_summarize_news_audit_entry(item))
            continue

        if item.time_status == "missing":
            filtered_missing += 1
            entry = _summarize_news_audit_entry(item)
            entry["rejection_reason"] = "missing_timestamp"
            entry["detail"] = item.time_error or "缺失可用时间戳，replay 模式拒绝未经验证输入"
            filtered_audit.append(entry)
            continue

        if item.time_status == "invalid":
            filtered_invalid += 1
            entry = _summarize_news_audit_entry(item)
            entry["rejection_reason"] = "invalid_timestamp"
            entry["detail"] = item.time_error or "非法或缺少时区的时间戳，replay 模式拒绝未经验证输入"
            filtered_audit.append(entry)
            continue

        if item.time_precision == "exact_utc":
            item_utc = parse_exact_utc_timestamp(item.available_at_utc)
            if item_utc is None:
                filtered_invalid += 1
                entry = _summarize_news_audit_entry(item)
                entry["rejection_reason"] = "invalid_timestamp"
                entry["detail"] = "UTC 时间戳二次核验失败"
                filtered_audit.append(entry)
                continue
            if item_utc > cutoff_utc:
                filtered_after_cutoff += 1
                entry = _summarize_news_audit_entry(item)
                entry["rejection_reason"] = "after_exchange_close_cutoff"
                entry["detail"] = f"可用时刻 {item.available_at_utc} 晚于交易所收盘截断时刻"
                filtered_audit.append(entry)
                continue
            kept.append(item)
            accepted_audit.append(_summarize_news_audit_entry(item))
            continue

        # 仅日期历史记录（date_only）：遵循保守次日可用规则 known_at < analysis_date
        if not item.known_at or item.known_at >= analysis_date:
            filtered_date_only += 1
            entry = _summarize_news_audit_entry(item)
            entry["rejection_reason"] = "date_only_conservative_cutoff"
            entry["detail"] = (
                f"仅日期记录 {item.known_at!r} 无法证明在 {analysis_date} 收盘前公开，"
                "按保守次日可用规则须满足 known_at < analysis_date"
            )
            filtered_audit.append(entry)
            continue

        kept.append(item)
        accepted_audit.append(_summarize_news_audit_entry(item))

    total_filtered = filtered_after_cutoff + filtered_date_only + filtered_missing + filtered_invalid
    return kept, {
        "input_news_total": len(news_items),
        "accepted_news_count": len(kept),
        "filtered_future_news_count": total_filtered,
        "filtered_after_cutoff_count": filtered_after_cutoff,
        "filtered_date_only_same_or_future_count": filtered_date_only,
        "filtered_missing_time_count": filtered_missing,
        "filtered_invalid_time_count": filtered_invalid,
        "filtered_news_audit": filtered_audit,
        "accepted_news_audit": accepted_audit,
    }


def _collect_traceable_time_and_sources(
    pit_news: Sequence[NewsItem],
) -> Tuple[Optional[str], Optional[str], str, List[Dict[str, Any]]]:
    """汇总参与分析的新闻中最晚有效 ``known_at``（美东日期摘要）、``available_at_utc``（权威精确 UTC）、
    时间精度汇总 ``time_precision`` 与证据来源列表。
    """
    valid_dates = [n.known_at for n in pit_news if n.known_at]
    latest_known_at = max(valid_dates) if valid_dates else None

    valid_utc_dts: List[datetime] = []
    precisions: List[str] = []
    for n in pit_news:
        if n.available_at_utc:
            parsed_utc = parse_exact_utc_timestamp(n.available_at_utc)
            if parsed_utc is not None:
                valid_utc_dts.append(parsed_utc)
        if n.time_precision in ("exact_utc", "date_only"):
            precisions.append(n.time_precision)

    latest_available_utc = format_utc_iso(max(valid_utc_dts)) if valid_utc_dts else None
    unique_precisions = set(precisions)
    if not unique_precisions:
        summary_precision = "missing"
    elif len(unique_precisions) == 1:
        summary_precision = next(iter(unique_precisions))
    else:
        summary_precision = "mixed"

    sources: List[Dict[str, Any]] = []
    seen = set()
    for n in pit_news:
        key = (n.id, n.source, n.url, n.known_at, n.available_at_utc)
        if key in seen:
            continue
        seen.add(key)
        sources.append(
            {
                "news_id": n.id,
                "source": n.source,
                "url": n.url,
                "known_at": n.known_at,
                "available_at_utc": n.available_at_utc,
                "time_precision": n.time_precision,
                "time_source_field": n.time_source_field,
                "published_at": n.published_at,
            }
        )
    return latest_known_at, latest_available_utc, summary_precision, sources


def _build_assessment_text(
    *,
    is_ai_event: bool,
    event_type: Optional[str],
    event_status: Optional[str],
    risk_level: str,
    abstained: bool,
    abstain_reason: str,
    impact: Optional[Dict[str, Any]],
) -> str:
    """生成清晰、克制、区分历史经验统计与样本不足的中文综合评估结论。"""
    if abstained or risk_level == "unknown":
        return f"信息不足或存在冲突，系统主动弃权（risk_level=unknown）：{abstain_reason or '证据不足'}。"

    if not is_ai_event or risk_level == "none":
        return "当前新闻未发现直接针对目标标的的 AI 应用安全风险（risk_level=none）。"

    level_zh = RISK_LEVEL_LABELS_ZH.get(risk_level, risk_level)
    type_zh = EVENT_TYPE_LABELS_ZH.get(event_type or "", event_type or "AI安全风险")
    status_zh = "实际安全事件" if event_status == "incident" else "潜在安全隐患"

    if impact is None or not impact.get("sufficient_sample"):
        n = impact.get("sample_count", 0) if impact else 0
        return (
            f"存在{level_zh}{type_zh}（{status_zh}），"
            f"历史有效相似样本不足（N={n} < 3），已保留可追溯相似案例供参考，暂不输出汇总市场影响估计。"
        )

    n = impact["sample_count"]
    car = impact["expected_car"]
    p_neg = impact["downside_probability"]
    direction_map = {"negative": "偏负面", "positive": "偏正面", "uncertain": "不确定"}
    dir_zh = direction_map.get(impact.get("impact_direction", "uncertain"), "不确定")
    car_str = f"{car * 100:+.2f}%" if car is not None else "N/A"
    p_str = f"{p_neg * 100:.1f}%" if p_neg is not None else "N/A"

    return (
        f"存在{level_zh}{type_zh}（{status_zh}）；基于 {n} 条已成熟历史相似事件的经验统计，"
        f"短期窗口 {impact['primary_window']} 平均 CAR 为 {car_str}，负异常收益比例为 {p_str}，"
        f"潜在影响方向判定为【{dir_zh}】（注：历史经验统计不代表确定性未来收益预测）。"
    )


def _run_mock_mode(
    symbol: str,
    news_items: Sequence[NewsItem],
    analysis_date: str,
    cutoff_utc_iso: str,
    exchange_close_rule: str,
) -> Dict[str, Any]:
    """确定性 mock 模式，用于接口快速联调（不依赖外部数据或网络）。"""
    ev_list: List[Dict[str, Any]] = []
    if news_items:
        first = news_items[0]
        quote = first.text[:160] if first.text.strip() else first.title[:160]
        field_name = "text" if first.text.strip() else "title"
        if quote:
            ev_list.append(
                {
                    "news_id": first.id,
                    "field": field_name,
                    "quote": quote,
                    "url": first.url,
                    "source": first.source,
                    "known_at": first.known_at,
                    "available_at_utc": first.available_at_utc,
                    "time_precision": first.time_precision,
                }
            )
    latest_known_at, latest_available_utc, summary_precision, evidence_sources = _collect_traceable_time_and_sources(news_items)

    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "data_mode": "mock",
        "symbol": symbol,
        "analysis_date": analysis_date,
        "known_at": latest_known_at,
        "available_at_utc": latest_available_utc,
        "time_precision": summary_precision,
        "is_ai_event": True,
        "event_type": "privacy_data_leakage",
        "event_status": "incident",
        "relation": "direct",
        "severity": "high",
        "risk_level": "high",
        "evidence": ev_list,
        "evidence_sources": evidence_sources,
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "impact_direction": "uncertain",
        "assessment": "存在高风险安全事件，历史样本不足（mock 联调模式）",
        "method": "mock",
        "message": "mock 模式返回确定性示例结构，仅供接口联调。",
        "pit_audit": {
            "analysis_date": analysis_date,
            "analysis_cutoff_utc": cutoff_utc_iso,
            "exchange_close_rule": exchange_close_rule,
            "date_only_policy": "conservative_next_day (known_date < analysis_date)",
            "time_field_semantics": dict(TIME_FIELD_SEMANTICS),
            "input_news_total": len(news_items),
            "accepted_news_count": len(news_items),
            "filtered_future_news_count": 0,
            "filtered_after_cutoff_count": 0,
            "filtered_date_only_same_or_future_count": 0,
            "filtered_missing_time_count": 0,
            "filtered_invalid_time_count": 0,
            "filtered_news_audit": [],
            "accepted_news_audit": [_summarize_news_audit_entry(n) for n in news_items],
            "excluded_self_event_ids": [],
            "historical_cutoff_rule": "mock_mode_bypass",
            "regime_used": None,
            "regime_asof_date": None,
        },
    }
    return payload


def _error_response(
    symbol: str,
    analysis_date: str,
    data_mode: str,
    message: str,
) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "error",
        "data_mode": data_mode if data_mode in VALID_DATA_MODES else "replay",
        "symbol": str(symbol or "").upper(),
        "analysis_date": normalize_date_str(analysis_date) or "1970-01-01",
        "known_at": None,
        "available_at_utc": None,
        "time_precision": "missing",
        "is_ai_event": False,
        "event_type": None,
        "event_status": None,
        "relation": "unrelated",
        "severity": "unknown",
        "risk_level": "unknown",
        "evidence": [],
        "evidence_sources": [],
        "similar_events": [],
        "sample_count": 0,
        "expected_car": None,
        "downside_probability": None,
        "volatility_change": None,
        "max_drawdown": None,
        "impact_direction": "uncertain",
        "assessment": "输入参数校验失败，未执行风险分析。",
        "method": "validation_error",
        "message": message,
    }


def analyze_ai_risk(
    symbol: str,
    news: Sequence[Dict[str, Any]],
    analysis_date: str,
    data_mode: str = "replay",
    *,
    use_llm: Optional[bool] = None,
    window: str = "01",
    top_k: Optional[int] = None,
    regime: Optional[str] = None,
    exclude_event_ids: Optional[Sequence[str]] = None,
    analysis_cutoff_utc: Optional[str] = None,
    market_close_et: str = "16:00:00",
    config: Optional[EngineConfig] = None,
    llm_callable: Optional[Callable[[str, Sequence[NewsItem]], Any]] = None,
) -> Dict[str, Any]:
    """AI 安全风险识别与金融市场影响评估统一 Python 接口。

    参数：
        symbol: 目标美股股票代码，例如 ``"MSFT"``、``"TSLA"``。
        news: 金融新闻列表，每项为包含 ``id/title/text/available_at/known_at/published_at/source/url`` 等键的字典。
        analysis_date: 当前分析日期，格式必须为 ``YYYY-MM-DD``。
        data_mode: 数据模式，支持 ``"mock"``、``"scenario"``、``"replay"``、``"live"``。
        use_llm: 是否优先使用 LLM 分析（默认：``live`` 模式为 True，其余离线模式为 False）。
        window: 市场影响主观察窗口，默认 ``"01"``（2 个交易日），可选 ``"05"`` / ``"020"``。
        top_k: 最多返回的历史相似事件展示数量，默认取配置值 5。
        regime: 可选显式传入的市场状态（``Bull`` / ``Neutral`` / ``Bear``）；未传时按 PIT 自动读取。
        exclude_event_ids: 可选显式排除的历史事件 ID（回放防自泄漏）。
        analysis_cutoff_utc: 可选显式 UTC 截断时刻（ISO-8601 带时区）；未传时默认取当日美东收盘 ``16:00:00 ET``。
        market_close_et: 美东交易所收盘时刻（默认 ``"16:00:00"``）。
        config: 可选 ``EngineConfig`` 配置对象。
        llm_callable: 可选自定义 LLM 调用函数（主要用于单测与容错实验注入）。

    返回：
        可直接 ``json.dumps`` 序列化的标准化字典。
    """
    # 1. 输入参数校验
    if not symbol or not isinstance(symbol, str) or not symbol.strip():
        return _error_response("", analysis_date, data_mode, "symbol 不能为空。")
    sym_u = symbol.strip().upper()

    if not isinstance(analysis_date, str) or not DATE_RE.match(analysis_date.strip()):
        return _error_response(sym_u, str(analysis_date), data_mode, f"analysis_date 必须为 YYYY-MM-DD 格式，收到: {analysis_date!r}")
    norm_date = normalize_date_str(analysis_date.strip())
    if norm_date is None:
        return _error_response(sym_u, analysis_date, data_mode, f"analysis_date 非法日历日期，收到: {analysis_date!r}")

    mode = str(data_mode or "replay").strip().lower()
    if mode not in VALID_DATA_MODES:
        return _error_response(sym_u, norm_date, "replay", f"不支持的 data_mode: {data_mode!r}，可选值: {VALID_DATA_MODES}")

    try:
        cutoff_utc, cutoff_utc_iso, exchange_close_rule = resolve_market_close_cutoff_utc(
            norm_date,
            analysis_cutoff_utc=analysis_cutoff_utc,
            market_close_et=market_close_et,
        )
    except ValueError as exc:
        return _error_response(sym_u, norm_date, mode, str(exc))

    cfg = config or EngineConfig()
    effective_top_k = top_k if top_k is not None else cfg.default_top_k

    # 2. 规范化新闻输入（scenario 模式下若未传新闻则自动加载内置演示情景）
    raw_news_list = list(news or [])
    if mode == "scenario" and not raw_news_list:
        raw_news_list = list(BUILTIN_SCENARIOS.get(sym_u, BUILTIN_SCENARIOS["MSFT"]))

    try:
        parsed_news = [NewsItem.from_dict(item, idx) for idx, item in enumerate(raw_news_list)]
    except (TypeError, ValueError) as exc:
        return _error_response(sym_u, norm_date, mode, f"新闻格式非法: {exc}")

    # 3. mock 模式直接返回确定性联调结构
    if mode == "mock":
        mock_payload = _run_mock_mode(sym_u, parsed_news, norm_date, cutoff_utc_iso, exchange_close_rule)
        return mock_payload

    # 4. replay 模式强制 PIT 新闻时间边界过滤（精确 UTC 收盘截断 + 缺失/非法/冲突时间拦截 + 仅日期保守规则）
    enforce_pit_news = mode == "replay"
    pit_news, news_time_audit = _filter_pit_news(parsed_news, norm_date, cutoff_utc, enforce_pit_news)
    filtered_future_count = news_time_audit["filtered_future_news_count"]
    latest_known_at, latest_available_utc, summary_precision, evidence_sources = _collect_traceable_time_and_sources(pit_news)

    # 5. 确定是否启用 LLM
    if use_llm is None:
        should_use_llm = (mode == "live") or (mode == "replay" and cfg.enable_llm_in_replay)
    else:
        should_use_llm = bool(use_llm)

    # 6. 任务1 & 任务5：事件识别、原文证据核验、企业归因、冲突/传闻/注入防护
    detection = detect_ai_safety_event(
        sym_u,
        pit_news,
        use_llm=should_use_llm,
        llm_config=cfg.llm,
        llm_callable=llm_callable,
    )

    # 7. 任务2：六级风险分级与多因素理由
    classification = classify_risk(detection, pit_news)

    # 8. 市场状态读取（严格 PIT：仅查询 analysis_date 之前最近交易日收盘状态）
    if regime in ("Bull", "Neutral", "Bear"):
        used_regime: Optional[str] = regime
        regime_asof_date: Optional[str] = None
    else:
        used_regime, regime_asof_date = lookup_pit_regime(norm_date, cfg.regime_file)

    # 9. 任务3 & 任务4：仅在确认存在有效 AI 安全事件且未弃权时执行历史检索与市场影响评估
    similar_events: List[Dict[str, Any]] = []
    excluded_self_ids: List[str] = []
    impact_result: Optional[Dict[str, Any]] = None

    if detection.is_ai_event and not detection.abstained and classification.risk_level not in ("none", "unknown"):
        historical_events = load_historical_events(str(cfg.data_dir))
        input_dates = [n.known_at for n in pit_news if n.known_at]

        similar_events, matched_records, excluded_self_ids = retrieve_similar_events(
            historical_events,
            symbol=sym_u,
            event_type=detection.event_type,
            severity=classification.severity,
            event_status=detection.event_status,
            analysis_date=norm_date,
            regime=used_regime,
            window=window,
            top_k=effective_top_k,
            weights=cfg.similarity_weights,
            input_news_dates=input_dates,
            exclude_event_ids=exclude_event_ids,
            same_type_only=True,
        )

        impact_result = evaluate_market_impact(
            matched_records,
            all_historical_events=historical_events,
            analysis_date=norm_date,
            symbol=sym_u,
            event_type=detection.event_type,
            event_status=detection.event_status,
            severity=classification.severity,
            primary_window=window,
            min_samples=cfg.min_similar_samples,
            enable_exploratory_model=cfg.enable_exploratory_model,
            exclude_event_ids=excluded_self_ids,
        )

    # 10. 汇总状态与说明信息
    if detection.abstained or classification.risk_level == "unknown":
        status = "abstained"
    elif detection.fallback_used:
        status = "degraded"
    else:
        status = "ok"

    messages: List[str] = []
    if filtered_future_count > 0:
        reason_parts: List[str] = []
        if news_time_audit["filtered_after_cutoff_count"] > 0:
            reason_parts.append(f"晚于收盘截断 {news_time_audit['filtered_after_cutoff_count']} 条")
        if news_time_audit["filtered_date_only_same_or_future_count"] > 0:
            reason_parts.append(f"同日/未来仅日期记录 {news_time_audit['filtered_date_only_same_or_future_count']} 条")
        if news_time_audit["filtered_missing_time_count"] > 0:
            reason_parts.append(f"缺失时间 {news_time_audit['filtered_missing_time_count']} 条")
        if news_time_audit["filtered_invalid_time_count"] > 0:
            reason_parts.append(f"非法/无时区时间 {news_time_audit['filtered_invalid_time_count']} 条")
        messages.append(
            f"PIT 时间边界防护已拦截 {filtered_future_count} 条不合规范新闻（{'、'.join(reason_parts)}；截断时刻 {cutoff_utc_iso}）。"
        )
    if detection.fallback_used and detection.fallback_reason:
        messages.append(f"LLM 调用降级至离线规则引擎（{detection.fallback_reason}）。")
    if detection.injection_detected:
        messages.append(f"检测到并隔离了潜在提示注入干扰（{', '.join(detection.injection_patterns)}）。")
    if detection.abstained and detection.abstain_reason:
        messages.append(detection.abstain_reason)

    assessment = _build_assessment_text(
        is_ai_event=detection.is_ai_event,
        event_type=detection.event_type,
        event_status=detection.event_status,
        risk_level=classification.risk_level,
        abstained=detection.abstained,
        abstain_reason=detection.abstain_reason,
        impact=impact_result,
    )

    payload: Dict[str, Any] = {
        # --- 统一接口契约核心字段（与任务书第五章逐项对齐） ---
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "data_mode": mode,
        "symbol": sym_u,
        "analysis_date": norm_date,
        "is_ai_event": bool(detection.is_ai_event),
        "event_type": detection.event_type if detection.is_ai_event else None,
        "event_status": detection.event_status if detection.is_ai_event else None,
        "relation": detection.relation,
        "severity": classification.severity,
        "risk_level": classification.risk_level,
        "evidence": [ev.to_dict() for ev in detection.evidence],
        "similar_events": similar_events,
        "sample_count": int(impact_result["sample_count"]) if impact_result else 0,
        "expected_car": impact_result["expected_car"] if impact_result else None,
        "downside_probability": impact_result["downside_probability"] if impact_result else None,
        "volatility_change": impact_result["volatility_change"] if impact_result else None,
        "max_drawdown": impact_result["max_drawdown"] if impact_result else None,
        "assessment": assessment,
        "method": detection.method,
        "message": " ".join(messages).strip(),
        # --- 扩展研究与可追溯时间/来源审计字段（不破坏核心契约，供主线融合与交易层精确 PIT 校验使用） ---
        # known_at: 美东自然日日期摘要 (YYYY-MM-DD, America/New_York)，向后兼容按日口径
        # available_at_utc: 权威精确 UTC 可用时刻 (ISO-8601 Z)，交易层秒级 PIT 校验以此为准
        "known_at": latest_known_at,
        "available_at_utc": latest_available_utc,
        "time_precision": summary_precision,
        "evidence_sources": evidence_sources,
        "impact_direction": impact_result["impact_direction"] if impact_result else None,
        "rationale": classification.rationale,
        "risk_factors": classification.factors,
        "window_metrics": impact_result["window_metrics"] if impact_result else None,
        "exploratory_prediction": impact_result["exploratory_prediction"] if impact_result else None,
        "credibility": {
            "evidence_verified": len(detection.evidence) > 0,
            "entity_verified": detection.relation == "direct",
            "conflict_detected": detection.conflict_detected,
            "rumor_or_denial_detected": detection.rumor_or_denial_detected,
            "injection_detected": detection.injection_detected,
            "injection_patterns": detection.injection_patterns,
            "abstained": detection.abstained,
            "fallback_used": detection.fallback_used,
            "llm_schema_valid": detection.llm_schema_valid,
            "credibility_score": round(detection.credibility_score, 4),
        },
        "pit_audit": {
            "analysis_date": norm_date,
            "analysis_cutoff_utc": cutoff_utc_iso,
            "exchange_close_rule": exchange_close_rule,
            "date_only_policy": "conservative_next_day (known_date < analysis_date)",
            "time_field_semantics": dict(TIME_FIELD_SEMANTICS),
            **news_time_audit,
            "excluded_self_event_ids": excluded_self_ids,
            "historical_cutoff_rule": "known_at < analysis_date AND per-window event_end < analysis_date (immature window metrics masked to null)",
            "regime_used": used_regime,
            "regime_asof_date": regime_asof_date,
        },
    }

    ok, contract_errors = validate_output_contract(payload)
    if not ok:
        return _error_response(sym_u, norm_date, mode, "内部输出契约校验失败: " + "; ".join(contract_errors))

    return payload
