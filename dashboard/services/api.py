"""Data entry point for pages. Local artifacts work without a server or API key."""
from dataclasses import dataclass
from importlib import import_module
from uuid import uuid4

import pandas as pd

from dashboard.services import backtesting, local_data as local

AGENTS = {
    "collection": "数据采集", "technical": "技术分析", "news": "新闻情报",
    "safety": "AI 安全识别", "impact": "市场影响评估",
    "portfolio": "投资组合管理", "risk_manager": "风险管理",
}
ALIASES = {
    "data_collection_results": "collection", "technical_analysis_results": "technical",
    "news_intelligence_results": "news", "portfolio_manager_results": "portfolio",
    "risk_manager_results": "risk_manager", "ai_safety": "safety", "market_impact": "impact",
    "data_collection_agent": "collection", "technical_analysis_agent": "technical",
    "news_intelligence_agent": "news", "portfolio_manager_agent": "portfolio",
    "risk_manager_agent": "risk_manager",
}
EVENT_TYPES = {
    "privacy_data_leakage": "数据安全与隐私风险",
    "safety_critical_ai_failure": "AI 系统可靠性风险",
    "harmful_autonomous_agent_action": "智能体行为风险",
    "adversarial_ai_attack": "AI 对抗风险",
    "adversarial_attack": "AI 对抗风险",
    "prompt_injection": "提示注入风险",
}
RISK = {"none": "无风险信号", "low": "低", "medium": "中", "high": "高", "critical": "极高", "unknown": "未知"}
SIGNALS = {"BUY": "买入", "SELL": "卖出", "HOLD": "观望"}
POSITION_UNITS = {"available_cash_pct": "占可用现金比例", "portfolio_pct": "占组合比例",
                  "held_position_pct": "卖出占当前持仓的比例"}
RISK_MULTIPLIERS = {"none": 1.0, "low": 1.0, "medium": 0.7, "high": 0.3, "critical": 0.0}
RESULT_STATUSES = {
    "abstained": "主动弃权", "degraded": "降级完成", "unavailable": "暂不可用",
    "no_data": "数据不足", "insufficient_data": "数据不足", "no_match": "无匹配数据",
}
EXECUTION_MODES = {
    "offline_rule": "离线规则", "rule_offline": "离线规则", "historical_record": "历史落盘回放",
    "deterministic_real": "确定性计算", "pit_local_store": "本地时点数据",
    "mock_fixture": "开发样例", "preset_scenario": "假设风险冲击", "bypassed": "跳过",
}
PRIORITY = local.PRIORITY
COMPANIES = local.COMPANIES

symbols = local.symbols
cases = local.cases
events = local.events
case_studies = local.case_studies
passports = local.passports
paired_risk = local.paired_risk
market = local.market


@dataclass
class DashboardError(Exception):
    message: str

    def __str__(self):
        return self.message


def live_available():
    from importlib.util import find_spec

    return find_spec("integration") is not None and find_spec("integration.service") is not None


def live_call(name, **kwargs):
    try:
        service = getattr(import_module("integration.service"), name)
    except (ImportError, AttributeError) as exc:
        raise DashboardError("当前版本缺少对应的 Python 联调接口。可切换到归档浏览。") from exc
    try:
        result = service(**kwargs)
    except Exception as exc:
        raise DashboardError(f"分析服务调用失败（{type(exc).__name__}），请重试。") from exc
    if not isinstance(result, dict) or str(result.get("schema_version")) != "1.0":
        raise DashboardError("分析服务返回了无法识别的数据版本。")
    if result.get("status") not in {"ok", *RESULT_STATUSES}:
        raise DashboardError(result.get("message") or "分析服务未能完成请求。")
    result = dict(result)
    mode = result.get("data_mode") or kwargs.get("data_mode")
    result["data_mode"] = mode
    result["source"] = {"mock": "开发样例", "scenario": "压力测试", "replay": "真实历史回放"}.get(mode, "后端接口")
    return result


def case_for(symbol, day):
    return next((c for c in cases() if c["input_request"]["symbol"] == symbol
                 and c["input_request"]["analysis_date"] == day), None)


def available_dates(symbol):
    frame = market(symbol)
    return frame["date"].tolist() if "date" in frame else []


def dated_frame(records, required=()):
    frame = pd.DataFrame.from_records(records)
    if not {"date", *required}.issubset(frame.columns):
        return pd.DataFrame()
    days = frame["date"].astype("string").str.slice(0, 10)
    frame["date"] = pd.to_datetime(days, format="%Y-%m-%d", errors="coerce").dt.strftime("%Y-%m-%d")
    return frame.dropna(subset=["date", *required]).sort_values("date", kind="stable").drop_duplicates("date", keep="last")


def chart_data(symbol, day, result=None):
    payload = (result or {}).get("market_data")
    price = pd.DataFrame()
    if isinstance(payload, dict) and payload:
        price = dated_frame([{"date": day, **payload}], ("close",))
    elif isinstance(payload, list):
        price = dated_frame([row for row in payload if isinstance(row, dict)], ("close",))
    if not price.empty:
        price = price.loc[price["date"] <= day]
    if price.empty or isinstance(payload, dict):
        history = market(symbol)
        if not history.empty:
            history = history.loc[history["date"] <= day]
        if price.empty:
            price = history
        elif not history.empty:
            # Keep split metadata from both sources when attaching the back-end bar.
            current = price.set_index("date")
            prior = history.set_index("date")
            price = current.combine_first(prior).reset_index()
    if not price.empty:
        price = local.add_indicators(price, as_of=day)
    marks = local.signals(symbol)
    if not marks.empty:
        marks = marks.loc[marks["date"] <= day]
    return price, marks


def market_regime(result):
    labels = {"bull": "偏多", "bear": "偏空", "neutral": "中性"}
    traditional = (result.get("risk") or {}).get("traditional_risk") or {}
    metrics = traditional.get("risk_metrics") or {}
    for fields in (metrics, result):
        regime = str(fields.get("regime") or "").strip().casefold()
        if regime in labels:
            return labels[regime], pd.to_numeric(fields.get("regime_score"), errors="coerce")
    return "暂无记录", None


def normalized_agents(result):
    agents = {ALIASES.get(key, key): value for key, value in (result.get("agent_results") or {}).items()
              if isinstance(value, dict) and value}
    risk = result.get("risk") or {}
    safety = risk.get("ai_safety") or {}
    if safety:
        context = {"status": safety.get("status"), "execution_mode": safety.get("execution_mode") or safety.get("method"),
                   "data_source": safety.get("data_source") or safety.get("source"),
                   "is_real_llm": safety.get("is_real_llm")}
        agents.setdefault("safety", {**context, "result": {key: safety[key] for key in
                          ("is_ai_event", "event_type", "risk_level", "assessment", "evidence", "credibility") if key in safety},
                          "reasoning": safety.get("rationale") or safety.get("reason") or safety.get("message")})
        impact = safety.get("market_impact") or risk.get("market_impact") or {}
        if not impact:
            impact = {key: safety[key] for key in ("sample_count", "expected_car", "downside_probability",
                      "volatility_change", "max_drawdown", "impact_direction", "window_metrics",
                      "exploratory_prediction") if safety.get(key) is not None}
        if impact:
            impact_context = {key: value for key, value in impact.items() if key in
                              {"status", "execution_mode", "data_source", "is_real_llm"}}
            agents.setdefault("impact", {"status": context["status"], "data_source": context["data_source"],
                                         **impact_context, "result": impact,
                                         "reasoning": impact.get("reasoning") or safety.get("assessment")})
    return agents


def has_decision_pair(result):
    required = ("base_signal", "final_signal", "base_position", "final_position", "position_unit")
    return result.get("status", "ok") in {"ok", "degraded"} and all(result.get(key) is not None for key in required)


def selected_decision(result, enabled):
    """Project a saved analysis into the scheme currently selected by the user."""
    if result.get("status") in {"abstained", "unavailable", "insufficient_data", "no_match", "no_data"}:
        return {"label": RESULT_STATUSES[result["status"]], "signal": result.get("legacy_signal"),
                "position": result.get("legacy_position"), "ai_adjusted": None, "reason": result.get("reason")}
    if not has_decision_pair(result):
        return {"label": "历史或单一结果", "signal": result.get("legacy_signal") or result.get("final_signal"),
                "position": result.get("legacy_position", result.get("final_position")), "ai_adjusted": None,
                "reason": result.get("reason")}
    base = (result["base_signal"], result["base_position"])
    final = (result["final_signal"], result["final_position"])
    signal, position = final if enabled else base
    adjusted = result.get("ai_risk_adjusted")
    if adjusted is None:
        adjusted = final != base
    return {"label": "启用 AI 安全风控" if enabled else "仅传统风控", "signal": signal, "position": position,
            "ai_adjusted": bool(enabled and adjusted),
            "reason": result.get("reason") if enabled else "当前使用传统风控结果。"}


def scenario_position(signal, position, risk_level):
    multiplier = RISK_MULTIPLIERS.get(risk_level)
    if multiplier is None:
        return signal, position, "AI 安全风险未知，保留基础决策，需复核风险证据。"
    if signal != "BUY" or position <= 0:
        return signal, position, "卖出、止损与观望按基础决策执行。"
    final_position = round(position * multiplier, 8)
    return (signal if final_position else "HOLD"), final_position, None


def get_trading_decision(symbol, analysis_date, enable_ai_safety=True, data_mode="scenario", *, source="local"):
    if source == "live":
        result = live_call("get_trading_decision", symbol=symbol, analysis_date=analysis_date,
                           enable_ai_safety=enable_ai_safety, data_mode=data_mode)
        result.setdefault("decision_id", f"D-{uuid4().hex[:10]}")
        result.setdefault("symbol", symbol)
        result.setdefault("analysis_date", analysis_date)
        return result

    case = case_for(symbol, analysis_date)
    frame, marks = chart_data(symbol, analysis_date)
    day = frame.iloc[-1].dropna().to_dict() if not frame.empty and frame["date"].iloc[-1] == analysis_date else {}
    signal = marks.loc[marks["date"] == analysis_date] if not marks.empty else marks
    old = signal.iloc[0].dropna().to_dict() if not signal.empty else {}
    archived = case["analysis_result"] if case else {}
    regime = local.regimes().get(analysis_date)
    agents = {}
    if day:
        agents["collection"] = {"状态": "历史记录", "收盘": day.get("close"),
                                "成交量": day.get("volume"),
                                "来源": "Tiingo 历史行情" if "open" in day else "旧版日分析 CSV"}
        agents["technical"] = {"状态": "本地计算", "RSI": day.get("rsi"), "MACD": day.get("macd"),
                               "20 日趋势": ("收盘高于均线" if day["pit_close"] > day["sma20"]
                                            else "收盘低于或等于均线") if "sma20" in day else None}
    if old:
        agents["news"] = {"状态": "历史记录", "情绪编码": old.get("sentiment"),
                          "相关性编码": old.get("news_relevance"), "来源": "旧版日分析 CSV"}
        agents["risk_manager"] = {"状态": "历史记录", "最终信号": old.get("trading_signal"),
                                  "记录比例": old.get("position_size"), "来源": "旧版五智能体日分析 CSV"}
    if archived:
        agents["safety"] = {"状态": "历史回放", "等级": RISK.get(archived["risk_level"]),
                            "事件": case["gold_title_zh"], "依据": archived.get("rationale")}
        agents["impact"] = {"状态": "历史回放", "成熟样本": archived.get("sample_count"),
                            "评估": archived.get("assessment")}
    result = {
        "schema_version": "1.0", "decision_id": f"D-{uuid4().hex[:10]}", "symbol": symbol,
        "analysis_date": analysis_date, "data_mode": data_mode, "source": "历史记录",
        "status": "ok" if day else "no_data", "agent_results": agents, "regime": regime,
        "legacy_signal": old.get("trading_signal"), "legacy_position": old.get("position_size"),
        "confidence": old.get("confidence_level"),
        "risk_level": archived.get("risk_level", "unknown"), "case_index": case["case_index"] if case else None,
        "reason": "此日期的旧版记录仅保留风控后输出。" if old else "此日期暂无历史交易决策记录。",
    }
    if data_mode == "scenario" and (case or (symbol, analysis_date) == ("META", "2025-05-28")):
        demo = local.read_json(local.ROOT / "mock_data/trading.json")
        result.update({k: v for k, v in demo.items() if k not in {"symbol", "analysis_date", "decision_id"}})
        risk_level = archived.get("risk_level", "unknown") if case else result["risk_level"]
        base_signal, base_position = result["base_signal"], result["base_position"]
        final_signal, final_position, warning = scenario_position(base_signal, base_position, risk_level)
        adjusted = (final_signal, final_position) != (base_signal, base_position)
        result.update(risk_level=risk_level, final_signal=final_signal, final_position=final_position,
                      risk_adjusted=adjusted, ai_risk_adjusted=adjusted,
                      reason=(f"假设风险冲击下，新增买入比例从 {base_position:g}% 降至 {final_position:g}%。"
                              if adjusted else "压力测试下保留基础交易决策。"),
                      warnings=[warning] if warning else [])
        if not case:
            agents["safety"] = {"状态": "压力测试", "等级": "高", "依据": "假设高风险冲击"}
        agents["portfolio"] = {"状态": "压力测试", "原始信号": "BUY", "原始比例": "60%"}
        agents["risk_manager"] = {"状态": "压力测试", "原因": result["reason"]}
    elif data_mode == "scenario":
        result["message"] = "此标的和日期没有配套的模拟干预。可选择 META 演示或三个安全案例。"
    return result


def _normalized(text):
    return " ".join(text.casefold().split())


def get_risk_analysis(symbol, news, analysis_date, data_mode="replay", *, source="local"):
    if any(str(n["known_at"])[:10] >= analysis_date for n in news):
        raise DashboardError("日期精度为日。请选择晚于新闻公开日的分析日期。")
    if source == "live":
        return live_call("get_risk_analysis", symbol=symbol, news=news, analysis_date=analysis_date, data_mode=data_mode)

    case = case_for(symbol, analysis_date)
    if case and len(news) == 1:
        saved = case["input_request"]["news"][0]
        if all(_normalized(news[0].get(key, "")) == _normalized(saved.get(key, ""))
               for key in ("title", "text", "known_at")) and news[0].get("url") == saved.get("url"):
            return {**case["analysis_result"], "source": "历史归档 · 既有分析结果",
                    "case_index": case["case_index"], "actual": case["actual_market_performance_reference"]}

    article = news[0]
    lines = [s.strip() for s in article["text"].replace("。", "。\n").splitlines() if s.strip()]
    ai_terms = ("ai ", " ai", "人工智能", "智能体", "大模型", "autopilot", "自动驾驶", "自动辅助驾驶", "llm")
    categories = {
        "privacy_data_leakage": ("数据泄露", "隐私暴露", "data leak", "private data"),
        "safety_critical_ai_failure": ("碰撞", "撞车", "事故", "collision", "fatal crash"),
        "harmful_autonomous_agent_action": ("中断", "宕机", "outage", "service disruption"),
        "prompt_injection": ("提示注入", "prompt injection"),
        "adversarial_ai_attack": ("对抗攻击", "adversarial attack"),
    }
    combined = _normalized(article["title"] + " " + article["text"])
    found = next(((key, line) for key, terms in categories.items() for line in lines
                  if any(term in _normalized(line) for term in terms)), None)
    relevant = any(term in combined for term in ai_terms) and found is not None
    return {
        "status": "ok", "schema_version": "1.0", "source": "本地规则初筛", "data_mode": "screening",
        "symbol": symbol, "analysis_date": analysis_date, "is_ai_event": None,
        "event_type": found[0] if relevant else None, "severity": "unknown", "risk_level": "unknown",
        "event_status": None, "relation": "unknown", "sample_count": 0, "similar_events": [],
        "evidence": [{"quote": found[1], "url": article.get("url")}] if relevant else [],
        "assessment": "检测到 AI 安全相关表述，事件是否成立、公司关联和损害程度需要核实。"
                      if relevant else "本地规则未检出明确事件线索，当前信息不足以确认安全结论。",
        "rationale": ["规则只定位输入中的候选表述，未核验新闻来源或因果关系。"],
    }


def normalize_backtest(result):
    protocol = result.get("protocol") or {}
    strategies = result.get("strategies") or {}
    arms = result.get("series") or []
    if strategies:
        arms = [{"id": arm_id, **strategies[key]} for key, arm_id in
                (("strategy_a", "A"), ("strategy_b", "B"), ("strategy_c", "C"))
                if isinstance(strategies.get(key), dict)]
    series = []
    metric_fields = {"cumulative_return": "total_return", "max_drawdown": "max_drawdown",
                     "sharpe_ratio": "sharpe", "trade_count": "n_trades", "ai_safety_interventions": "interventions",
                     "buy_notional_reduction": "buy_notional_reduction"}
    for arm in arms:
        metrics = arm.get("metrics") or {}
        raw_points = arm.get("equity_curve", arm.get("points")) or []
        points = dated_frame(raw_points)
        if "nav" not in points and "equity" in points:
            cash = protocol.get("initial_cash") or metrics.get("initial_cash") or points["equity"].iloc[0]
            if cash > 0:
                points["nav"] = points["equity"] / cash
        if "nav" in points:
            nav = points["nav"]
            drawdown = nav / nav.cummax().where(nav.cummax() > 0) - 1
            points["drawdown"] = points["drawdown"].fillna(drawdown) if "drawdown" in points else drawdown
        fills = []
        for trade in arm.get("trades", arm.get("fills")) or []:
            execution_date = trade.get("execution_date") or trade.get("date")
            price = trade.get("execution_price", trade.get("price"))
            direction = str(trade.get("side") or trade.get("direction") or "").upper()
            if execution_date and price is not None and direction in {"BUY", "SELL"}:
                fills.append({**trade, "date": str(execution_date)[:10], "price": price, "direction": direction})
        arm_id = arm["id"]
        label = arm.get("label") or f"{arm_id} · {backtesting.ARM_LABELS.get(arm_id, arm_id)}"
        normalized_metrics = {target: metrics[field] for field, target in metric_fields.items() if field in metrics}
        series.append({**arm, **normalized_metrics, "points": points, "fills": fills, "label": label})
    costs = {}
    for field in ("commission", "slippage"):
        rate = protocol.get(f"{field}_rate", result.get(f"{field}_rate"))
        costs[f"{field}_bps"] = float(rate) * 10000 if rate is not None else result.get(f"{field}_bps")
    return {**result, **costs, "series": series}


def get_backtest(symbol, start_date, end_date, data_mode="replay", *, commission_bps=10, slippage_bps=0,
                 cost_bps=None, case=None, source="local"):
    if start_date >= end_date:
        raise DashboardError("结束日期必须晚于开始日期。")
    if cost_bps is not None:
        commission_bps = cost_bps
    if source == "live":
        result = live_call("get_backtest", symbol=symbol, start_date=start_date,
                           end_date=end_date, data_mode=data_mode,
                           commission_rate=commission_bps / 10000, slippage_rate=slippage_bps / 10000)
        return normalize_backtest(result)
    if data_mode == "scenario":
        return backtesting.simulate(symbol, start_date, end_date, commission_bps, case, slippage_bps=slippage_bps)
    if symbol == "PORTFOLIO":
        return backtesting.frozen(start_date, end_date)
    return {"status": "no_data", "series": [], "matched_events": 0, "source": "真实历史 · 单股",
            "message": "当前交付没有该单股、区间和成本下可直接比较的 A/B/C 历史净值。请选择组合研究或模拟压力测试。"}


def event_cases():
    """Use only the historical article and query dates as model inputs."""
    return sorted(cases(), key=lambda c: c["input_request"]["symbol"] != "TSLA")


def analyze_article(symbol, news, day):
    result = get_risk_analysis(symbol, news, day, data_mode="replay", source="live")
    result["source"] = "新闻文本分析 · 本机计算"
    return result


def event_decision(request, day):
    """Recompute the selected article. Do not import archive labels, outcomes or scores."""
    symbol = request["symbol"]
    articles = request["news"]
    risk = analyze_article(symbol, articles, day)
    if risk.get("status") != "ok":
        raise DashboardError(risk.get("message") or "当前报道证据不足，无法完成事件复盘。")
    result = live_call("get_trading_decision", symbol=symbol, analysis_date=day,
                       data_mode="replay", enable_ai_safety=True, ai_risk_override=risk)
    result.update(decision_id=f"D-{uuid4().hex[:10]}", source="事件复盘 · 历史行情与指定报道",
                  event_article=articles[0], event_analysis=risk)
    if result.get("status") == "ok":
        if not (result.get("pit_check") or {}).get("passed"):
            raise DashboardError("时点或证据核验未通过，已停止本次事件复盘。")
        result["message"] = None
    return result
