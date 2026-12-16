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
        result = getattr(import_module("integration.service"), name)(**kwargs)
    except (ImportError, AttributeError) as exc:
        raise DashboardError("当前版本缺少对应的 Python 联调接口。可切换到本地交付数据。") from exc
    except Exception as exc:
        raise DashboardError(f"分析服务调用失败（{type(exc).__name__}），请重试。") from exc
    if not isinstance(result, dict) or str(result.get("schema_version")) != "1.0":
        raise DashboardError("分析服务返回了无法识别的数据版本。")
    if result.get("status") not in {"ok", "no_data", "insufficient_data", "no_match"}:
        raise DashboardError(result.get("message") or "分析服务未能完成请求。")
    result = dict(result)
    result["source"] = {"mock": "开发样例", "scenario": "模拟情景"}.get(result.get("data_mode"), "后端接口")
    return result


def case_for(symbol, day):
    return next((c for c in cases() if c["input_request"]["symbol"] == symbol
                 and c["input_request"]["analysis_date"] == day), None)


def available_dates(symbol):
    frame = market(symbol)
    return frame["date"].tolist() if "date" in frame else []


def chart_data(symbol, day, result=None):
    if result and result.get("market_data"):
        frame = pd.DataFrame(result["market_data"])
        if {"date", "close"}.issubset(frame.columns):
            frame["date"] = frame["date"].astype(str).str[:10]
            return frame.loc[frame["date"] <= day].sort_values("date"), pd.DataFrame()
    frame = market(symbol)
    price = frame.loc[frame["date"] <= day] if not frame.empty else frame
    marks = local.signals(symbol)
    if not marks.empty:
        marks = marks.loc[marks["date"] <= day]
    return price, marks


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
                                "来源": "Tiingo 交付行情" if "open" in day else "旧版日分析 CSV"}
        agents["technical"] = {"状态": "本地计算", "RSI": day.get("rsi"), "MACD": day.get("macd"),
                               "20 日趋势": ("收盘高于均线" if day.get("adjClose", day["close"]) > day["sma20"]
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
        if case:
            reduction = 18 if archived["risk_level"] == "high" else 36
            result.update(risk_level=archived["risk_level"], final_position=reduction,
                          reason=f"将案例风险用于假设交易，模拟新增买入比例从 60% 降至 {reduction}%。")
        else:
            agents["safety"] = {"状态": "模拟情景", "等级": "高", "依据": "答辩示例假设"}
        agents["portfolio"] = {"状态": "模拟情景", "原始信号": "BUY", "原始比例": "60%"}
        agents["risk_manager"] = {"状态": "模拟情景", "原因": result["reason"]}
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
            return {**case["analysis_result"], "source": "真实历史 · 冻结案例回放",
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


def get_backtest(symbol, start_date, end_date, data_mode="replay", *, cost_bps=10, case=None, source="local"):
    if start_date >= end_date:
        raise DashboardError("结束日期必须晚于开始日期。")
    if source == "live":
        from inspect import signature

        try:
            service = import_module("integration.service").get_backtest
        except (ImportError, AttributeError) as exc:
            raise DashboardError("当前版本缺少回测联调接口。") from exc
        extra = {"cost_bps": cost_bps} if "cost_bps" in signature(service).parameters else {}
        result = live_call("get_backtest", symbol=symbol, start_date=start_date,
                           end_date=end_date, data_mode=data_mode, **extra)
        for arm in result.get("series", []):
            arm["points"] = pd.DataFrame(arm.get("points", []))
            if "drawdown" not in arm["points"] and "nav" in arm["points"]:
                nav = arm["points"]["nav"]
                arm["points"]["drawdown"] = nav / nav.cummax() - 1
        return result
    if data_mode == "scenario":
        return backtesting.simulate(symbol, start_date, end_date, cost_bps, case)
    if symbol == "PORTFOLIO":
        return backtesting.frozen(start_date, end_date)
    return {"status": "no_data", "series": [], "matched_events": 0, "source": "真实历史 · 单股",
            "message": "当前交付没有该单股、区间和成本下可直接比较的 A/B/C 历史净值。请选择组合研究或模拟压力测试。"}
