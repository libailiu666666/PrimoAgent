"""T2 恢复五智能体离线交易流程（复用原仓库技术指标与自适应市场状态风控）。

五智能体顺序与原始 LangGraph 保持一致：
  1. data_collection_agent   —— PIT 本地数据采集（零联网，复用 HistoricalDataProvider）
  2. technical_analysis_agent —— 技术指标计算（复用 src/tools/technical_indicators_tool.py）
  3. news_intelligence_agent  —— 新闻 7 维 NLP 特征（优先读取历史真实 CSV，否则离线词典规则，明确标记）
  4. portfolio_manager_agent  —— 投资组合基础信号（原始 BUY/SELL/HOLD、置信度与计划仓位）
  5. risk_manager_agent       —— 传统风险管理（复用 src/agents/risk_manager_agent.py 的 Regime/VaR/回撤规则）

严格声明：
  - 离线规则版本绝不冒充原始在线 LLM 真实推理（明确设置 is_real_llm=False, execution_mode="offline_rule"）。
  - 原始决策（original_*）与传统风控后决策（base_*）严格分字段保存，避免覆盖原始意图。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

# 先导入 src.workflows 以规避原仓库 src.agents.risk_manager_agent 与 src.workflows 的循环导入顺序问题
import src.workflows  # noqa: F401
from src.agents.risk_manager_agent import (
    _compute_regime_score,
    _daily_returns,
    _historical_var,
)
from src.config import config as legacy_config
from src.tools.technical_indicators_tool import calculate_technical_indicators

from .data_provider import HistoricalDataProvider
from .schemas import clamp_confidence, clamp_position, to_json_safe

# 离线新闻规则关键词（明确标注为确定性离线规则，不冒充 LLM）
_POSITIVE_KW = (
    "beat", "beats", "surge", "rally", "record", "growth", "upgrade", "profit",
    "raises", "raised", "strong", "outperform", "approved", "wins", "partnership",
    "dividend", "buyback", "expansion", "innovation", "launch",
)
_NEGATIVE_KW = (
    "miss", "misses", "drop", "plunge", "lawsuit", "sue", "sues", "fine", "fined",
    "probe", "investigation", "breach", "leak", "leakage", "recall", "cut", "cuts",
    "downgrade", "loss", "decline", "warning", "antitrust", "layoff", "crash",
    "vulnerability", "outage", "penalty", "fraud", "risk",
)
_RISK_KW = (
    "breach", "leak", "leakage", "probe", "investigation", "lawsuit", "antitrust",
    "recall", "vulnerability", "penalty", "fine", "cyber", "security", "outage",
)
_EARNINGS_KW = (
    "earnings", "revenue", "eps", "guidance", "quarter", "q1", "q2", "q3", "q4",
    "profit", "margin", "forecast", "fiscal",
)


def _run_coro_sync(coro):
    """在同步上下文中安全运行 async 工具函数（兼容已有事件循环场景）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # 若调用方已在运行中的事件循环内（如 Streamlit/FastAPI），使用独立线程运行
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _extract_last_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return None if pd.isna(val) else float(val)
    if isinstance(val, list) and val:
        last = val[-1]
        return None if pd.isna(last) else float(last)
    if isinstance(val, pd.Series) and not val.empty:
        s = val.dropna()
        return None if s.empty else float(s.iloc[-1])
    return None


def _clip_int_2(x: float) -> int:
    return int(max(-2, min(2, round(x))))


# =====================================================================
# Agent 1: 数据采集智能体
# =====================================================================


def run_data_collection_agent(
    symbol: str,
    analysis_date: str,
    provider: HistoricalDataProvider,
    lookback_days: int = 120,
    news_lookback_days: int = 7,
) -> Tuple[Dict[str, Any], Optional[pd.DataFrame], Dict[str, Any]]:
    """Agent 1：严格 PIT 本地数据采集（行情 + 新闻 + 历史记录检索）。"""
    mkt = provider.get_ohlcv_window(
        symbol, analysis_date, lookback_days=lookback_days, require_exact_date=True
    )
    if not mkt["available"]:
        agent_out = {
            "agent_name": "data_collection_agent",
            "status": "unavailable",
            "execution_mode": "pit_local_store",
            "is_real_execution": True,
            "is_real_llm": False,
            "data_source": mkt["source"],
            "input_summary": {
                "symbol": symbol,
                "analysis_date": analysis_date,
                "lookback_days": lookback_days,
            },
            "result": None,
            "reasoning": [mkt["reason"]],
        }
        return agent_out, None, {"market": mkt, "news": None, "legacy_record": None}

    news = provider.get_pit_news(symbol, analysis_date, lookback_days=news_lookback_days, limit=20)
    legacy_rec = provider.get_legacy_decision_record(symbol, analysis_date)

    agent_out = {
        "agent_name": "data_collection_agent",
        "status": "ok",
        "execution_mode": "pit_local_store",
        "is_real_execution": True,
        "is_real_llm": False,
        "data_source": [mkt["source"], news["source"]],
        "input_summary": {
            "symbol": symbol,
            "analysis_date": analysis_date,
            "feature_as_of": mkt["feature_as_of"],
            "lookback_days": lookback_days,
            "news_lookback_days": news_lookback_days,
        },
        "result": {
            "bar": mkt["bar"],
            "n_bars": mkt["n_bars"],
            "window_start": mkt["window_start"],
            "window_end": mkt["window_end"],
            "news_count": news["count"],
            "has_legacy_5agent_record": legacy_rec is not None,
        },
        "reasoning": [
            f"已从本地 PIT 缓存加载 {symbol} 截至 {analysis_date} 的 {mkt['n_bars']} 个交易日行情（收盘价 {mkt['bar']['close']:.2f}）。",
            f"已加载截至 {mkt['feature_as_of']} 可用的近 {news_lookback_days} 天 PIT 新闻共 {news['count']} 条。",
        ],
    }
    return agent_out, mkt["df"], {"market": mkt, "news": news, "legacy_record": legacy_rec}


# =====================================================================
# Agent 2: 技术分析智能体（直接复用 src/tools/technical_indicators_tool.py）
# =====================================================================


def run_technical_analysis_agent(
    symbol: str,
    analysis_date: str,
    ohlcv_df: pd.DataFrame,
) -> Dict[str, Any]:
    """Agent 2：复用原技术指标工具计算 SMA/EMA/RSI/MACD/BBANDS/ADX/CCI。"""
    if ohlcv_df is None or len(ohlcv_df) < 20:
        n = 0 if ohlcv_df is None else len(ohlcv_df)
        return {
            "agent_name": "technical_analysis_agent",
            "status": "unavailable",
            "execution_mode": "deterministic_real",
            "is_real_execution": True,
            "is_real_llm": False,
            "data_source": "src/tools/technical_indicators_tool.py",
            "input_summary": {"symbol": symbol, "analysis_date": analysis_date, "n_bars": n},
            "result": None,
            "reasoning": [f"历史行情不足 20 个交易日（当前仅 {n} 条），无法计算核心技术指标。"],
        }

    # 使用截至 analysis_date 的 PIT 拆股同股本口径 OHLCV 计算技术指标，防止跨拆股窗口失真且零未来泄露
    adj_df = HistoricalDataProvider.build_pit_split_adjusted_ohlcv(ohlcv_df)
    price_df = pd.DataFrame(
        {
            "Open": pd.to_numeric(adj_df["open"], errors="coerce"),
            "High": pd.to_numeric(adj_df["high"], errors="coerce"),
            "Low": pd.to_numeric(adj_df["low"], errors="coerce"),
            "Close": pd.to_numeric(adj_df["close"], errors="coerce"),
            "Volume": pd.to_numeric(adj_df["volume"], errors="coerce"),
        }
    ).reset_index(drop=True)

    indicators_req = ["SMA", "EMA", "RSI", "MACD", "BBANDS", "ADX", "CCI"]
    tool_res = _run_coro_sync(
        calculate_technical_indicators(price_df, indicators_req, symbol, analysis_date)
    )
    if not tool_res.success or not tool_res.data:
        return {
            "agent_name": "technical_analysis_agent",
            "status": "error",
            "execution_mode": "deterministic_real",
            "is_real_execution": True,
            "is_real_llm": False,
            "data_source": "src/tools/technical_indicators_tool.py",
            "input_summary": {"symbol": symbol, "analysis_date": analysis_date, "n_bars": len(price_df)},
            "result": None,
            "reasoning": [f"技术指标计算失败：{tool_res.error}"],
        }

    raw_ind = tool_res.data.get("technical_indicators", {})
    close_price = float(price_df["Close"].iloc[-1])
    sma20 = _extract_last_float(raw_ind.get("SMA"))
    ema20 = _extract_last_float(raw_ind.get("EMA"))
    rsi14 = _extract_last_float(raw_ind.get("RSI"))
    adx14 = _extract_last_float(raw_ind.get("ADX"))
    cci20 = _extract_last_float(raw_ind.get("CCI"))

    macd_raw = raw_ind.get("MACD") or {}
    macd_line = _extract_last_float(macd_raw.get("macd")) if isinstance(macd_raw, dict) else None
    macd_signal = _extract_last_float(macd_raw.get("signal")) if isinstance(macd_raw, dict) else None
    macd_hist = _extract_last_float(macd_raw.get("histogram")) if isinstance(macd_raw, dict) else None

    bb_raw = raw_ind.get("BBANDS") or {}
    bb_upper = _extract_last_float(bb_raw.get("upper")) if isinstance(bb_raw, dict) else None
    bb_middle = _extract_last_float(bb_raw.get("middle")) if isinstance(bb_raw, dict) else None
    bb_lower = _extract_last_float(bb_raw.get("lower")) if isinstance(bb_raw, dict) else None

    sma50 = float(price_df["Close"].rolling(50).mean().iloc[-1]) if len(price_df) >= 50 else None

    # 汇总技术面方向分 [-1, 1] 便于解释与下游组合决策
    score_parts: List[float] = []
    reasons: List[str] = []
    if sma20 is not None:
        if close_price > sma20:
            score_parts.append(1.0)
            reasons.append(f"收盘价 {close_price:.2f} 高于 20 日均线 {sma20:.2f}（偏多）")
        elif close_price < sma20:
            score_parts.append(-1.0)
            reasons.append(f"收盘价 {close_price:.2f} 低于 20 日均线 {sma20:.2f}（偏空）")
    if sma20 is not None and sma50 is not None:
        if sma20 > sma50:
            score_parts.append(0.8)
            reasons.append(f"SMA20 ({sma20:.2f}) > SMA50 ({sma50:.2f})，中期多头排列")
        elif sma20 < sma50:
            score_parts.append(-0.8)
            reasons.append(f"SMA20 ({sma20:.2f}) < SMA50 ({sma50:.2f})，中期空头排列")
    if macd_hist is not None:
        if macd_hist > 0:
            score_parts.append(0.7)
            reasons.append(f"MACD 柱状线为正 ({macd_hist:.4f})，动能偏强")
        elif macd_hist < 0:
            score_parts.append(-0.7)
            reasons.append(f"MACD 柱状线为负 ({macd_hist:.4f})，动能转弱")
    if rsi14 is not None:
        if rsi14 >= 70:
            score_parts.append(-0.6)
            reasons.append(f"RSI14={rsi14:.2f} 进入超买区（注意回调风险）")
        elif rsi14 <= 30:
            score_parts.append(0.6)
            reasons.append(f"RSI14={rsi14:.2f} 进入超卖区（关注反弹机会）")
        else:
            reasons.append(f"RSI14={rsi14:.2f} 处于中性区间")

    tech_score = round(sum(score_parts) / max(len(score_parts), 1), 4)
    tech_stance = "bullish" if tech_score >= 0.25 else ("bearish" if tech_score <= -0.25 else "neutral")

    return {
        "agent_name": "technical_analysis_agent",
        "status": "ok",
        "execution_mode": "deterministic_real",
        "is_real_execution": True,
        "is_real_llm": False,
        "data_source": "src/tools/technical_indicators_tool.py",
        "input_summary": {
            "symbol": symbol,
            "analysis_date": analysis_date,
            "n_bars": int(len(price_df)),
        },
        "result": {
            "current_price": round(close_price, 4),
            "sma20": round(sma20, 4) if sma20 is not None else None,
            "sma50": round(sma50, 4) if sma50 is not None else None,
            "ema20": round(ema20, 4) if ema20 is not None else None,
            "rsi14": round(rsi14, 4) if rsi14 is not None else None,
            "adx14": round(adx14, 4) if adx14 is not None else None,
            "cci20": round(cci20, 4) if cci20 is not None else None,
            "macd_line": round(macd_line, 4) if macd_line is not None else None,
            "macd_signal": round(macd_signal, 4) if macd_signal is not None else None,
            "macd_histogram": round(macd_hist, 4) if macd_hist is not None else None,
            "bb_upper": round(bb_upper, 4) if bb_upper is not None else None,
            "bb_middle": round(bb_middle, 4) if bb_middle is not None else None,
            "bb_lower": round(bb_lower, 4) if bb_lower is not None else None,
            "technical_score": tech_score,
            "technical_stance": tech_stance,
            "price_basis": "pit_split_adjusted_as_of_analysis_date",
        },
        "reasoning": reasons,
    }


# =====================================================================
# Agent 3: 新闻情报智能体（历史 CSV 记录优先 / 离线确定性规则替代）
# =====================================================================


def run_news_intelligence_agent(
    symbol: str,
    analysis_date: str,
    news_bundle: Dict[str, Any],
    legacy_record: Optional[Dict[str, Any]] = None,
    prefer_legacy_csv: bool = False,
) -> Dict[str, Any]:
    """Agent 3：提取 7 维整数 NLP 特征（-2..2），明确区分历史真实记录与离线规则。"""
    nlp_keys = (
        "news_relevance",
        "sentiment",
        "price_impact_potential",
        "trend_direction",
        "earnings_impact",
        "investor_confidence",
        "risk_profile_change",
    )

    # 路径 1：使用历史真实落盘的五智能体 CSV 中的 7 维 NLP 特征
    if prefer_legacy_csv and legacy_record and all(k in legacy_record for k in nlp_keys):
        nlp_features = {k: int(legacy_record[k]) for k in nlp_keys}
        return {
            "agent_name": "news_intelligence_agent",
            "status": "ok",
            "execution_mode": "historical_record",
            "is_real_execution": True,
            "is_real_llm": True,
            "data_source": legacy_record.get("_source", f"output/csv/daily_analysis_{symbol}.csv"),
            "input_summary": {
                "symbol": symbol,
                "analysis_date": analysis_date,
                "pit_news_count": news_bundle.get("count", 0) if news_bundle else 0,
            },
            "result": {
                "nlp_features": nlp_features,
                "news_count": news_bundle.get("count", 0) if news_bundle else 0,
                "headlines_sample": [x["title"] for x in (news_bundle.get("items") or [])[:5]],
            },
            "reasoning": [
                f"已直接回放历史真实 LLM 新闻分析记录（来源：{legacy_record.get('_source')}）。",
                f"7 维特征：sentiment={nlp_features['sentiment']}, trend={nlp_features['trend_direction']}, risk_change={nlp_features['risk_profile_change']}。",
            ],
        }

    # 路径 2：基于 PIT 新闻的离线确定性规则（明确标记 is_real_llm=False）
    items = (news_bundle or {}).get("items") or []
    if not items:
        neutral = {k: 0 for k in nlp_keys}
        return {
            "agent_name": "news_intelligence_agent",
            "status": "ok",
            "execution_mode": "offline_rule",
            "is_real_execution": True,
            "is_real_llm": False,
            "data_source": (news_bundle or {}).get("source", "output/data/news/news_events_primary.parquet"),
            "input_summary": {"symbol": symbol, "analysis_date": analysis_date, "pit_news_count": 0},
            "result": {
                "nlp_features": neutral,
                "news_count": 0,
                "headlines_sample": [],
            },
            "reasoning": [
                "【离线规则模式，非在线 LLM】窗口内无可用 PIT 新闻，7 维新闻特征按中性 0 处理。"
            ],
        }

    pos_hits = 0
    neg_hits = 0
    risk_hits = 0
    earn_hits = 0
    for item in items:
        text = f"{item.get('title', '')} {item.get('summary', '')}".lower()
        pos_hits += sum(1 for kw in _POSITIVE_KW if kw in text)
        neg_hits += sum(1 for kw in _NEGATIVE_KW if kw in text)
        risk_hits += sum(1 for kw in _RISK_KW if kw in text)
        earn_hits += sum(1 for kw in _EARNINGS_KW if kw in text)

    net = pos_hits - neg_hits
    denom = max(pos_hits + neg_hits, 1)
    polarity = (net / denom) * 2.0

    relevance = 2 if len(items) >= 3 else 1
    sentiment = _clip_int_2(polarity)
    price_impact = _clip_int_2(polarity * 0.9)
    trend_dir = _clip_int_2(polarity * 0.85)
    earnings_imp = _clip_int_2(polarity * 0.8) if earn_hits > 0 else 0
    inv_conf = _clip_int_2(polarity * 0.8 - (0.5 if risk_hits >= 3 else 0.0))
    risk_change = _clip_int_2(-min(2, risk_hits) if risk_hits > 0 else (1 if net > 2 else 0))

    nlp_features = {
        "news_relevance": relevance,
        "sentiment": sentiment,
        "price_impact_potential": price_impact,
        "trend_direction": trend_dir,
        "earnings_impact": earnings_imp,
        "investor_confidence": inv_conf,
        "risk_profile_change": risk_change,
    }

    return {
        "agent_name": "news_intelligence_agent",
        "status": "ok",
        "execution_mode": "offline_rule",
        "is_real_execution": True,
        "is_real_llm": False,
        "data_source": (news_bundle or {}).get("source", "output/data/news/news_events_primary.parquet"),
        "input_summary": {
            "symbol": symbol,
            "analysis_date": analysis_date,
            "pit_news_count": news_bundle.get("count", len(items)),
            "analyzed_items": len(items),
        },
        "result": {
            "nlp_features": nlp_features,
            "news_count": news_bundle.get("count", len(items)),
            "keyword_counts": {
                "positive_hits": pos_hits,
                "negative_hits": neg_hits,
                "risk_hits": risk_hits,
                "earnings_hits": earn_hits,
            },
            "headlines_sample": [x["title"] for x in items[:5]],
        },
        "reasoning": [
            f"【离线规则模式，非在线 LLM】分析 {len(items)} 条 PIT 新闻：正面词命中 {pos_hits} 次、负面词命中 {neg_hits} 次、风险词命中 {risk_hits} 次。",
            f"生成 7 维特征：sentiment={sentiment}, trend_direction={trend_dir}, risk_profile_change={risk_change}。",
        ],
    }


# =====================================================================
# Agent 4: 投资组合管理智能体（原始信号 + 置信度 + 计划仓位）
# =====================================================================


def run_portfolio_manager_agent(
    symbol: str,
    analysis_date: str,
    tech_agent: Dict[str, Any],
    news_agent: Dict[str, Any],
    legacy_record: Optional[Dict[str, Any]] = None,
    prefer_legacy_csv: bool = False,
) -> Dict[str, Any]:
    """Agent 4：综合技术面与新闻面给出原始交易信号、置信度与计划仓位。"""
    if prefer_legacy_csv and legacy_record and "trading_signal" in legacy_record:
        sig = str(legacy_record["trading_signal"]).strip().upper()
        conf = clamp_confidence(legacy_record.get("confidence_level", 0.5))
        pos = clamp_position(legacy_record.get("position_size", 0.0))
        return {
            "agent_name": "portfolio_manager_agent",
            "status": "ok",
            "execution_mode": "historical_record",
            "is_real_execution": True,
            "is_real_llm": True,
            "data_source": legacy_record.get("_source", f"output/csv/daily_analysis_{symbol}.csv"),
            "input_summary": {"symbol": symbol, "analysis_date": analysis_date},
            "result": {
                "trading_signal": sig,
                "confidence_level": conf,
                "position_size": pos,
                "position_unit": "held_position_pct" if sig == "SELL" else "available_cash_pct",
                "legacy_note": "旧 CSV 记录的是原始五智能体流程落盘后的信号与仓位。",
            },
            "reasoning": [
                f"回放历史真实组合管理决策：{sig}（置信度 {conf:.2f}，计划仓位 {pos:.1f}%）。"
            ],
        }

    tech_res = (tech_agent or {}).get("result") or {}
    news_res = (news_agent or {}).get("result") or {}
    nlp = news_res.get("nlp_features") or {}

    tech_score = float(tech_res.get("technical_score", 0.0))
    news_score = (
        0.35 * float(nlp.get("sentiment", 0))
        + 0.30 * float(nlp.get("trend_direction", 0))
        + 0.20 * float(nlp.get("price_impact_potential", 0))
        + 0.15 * float(nlp.get("investor_confidence", 0))
    ) / 2.0  # 归一化到 [-1, 1]

    # 无新闻时权重全部给技术面；有新闻时 0.65 技术 + 0.35 新闻
    has_news = (news_res.get("news_count") or 0) > 0
    combined = (0.65 * tech_score + 0.35 * news_score) if has_news else tech_score
    combined = max(-1.0, min(1.0, combined))

    if combined >= 0.20:
        sig = "BUY"
        conf = clamp_confidence(0.50 + 0.45 * min(1.0, combined))
        # 离散到 10% 档位（20% ~ 80%），与原 PortfolioManager 离散仓位习惯一致
        raw_pos = 20.0 + 60.0 * min(1.0, (combined - 0.15) / 0.85)
        pos = float(max(20, min(80, int(round(raw_pos / 10.0) * 10))))
    elif combined <= -0.20:
        sig = "SELL"
        conf = clamp_confidence(0.50 + 0.45 * min(1.0, abs(combined)))
        raw_pos = 30.0 + 70.0 * min(1.0, (abs(combined) - 0.15) / 0.85)
        pos = float(max(30, min(100, int(round(raw_pos / 10.0) * 10))))
    else:
        sig = "HOLD"
        conf = clamp_confidence(0.45 + 0.25 * (1.0 - abs(combined) / 0.20))
        pos = 0.0

    reasons = [
        f"【离线规则模式，非在线 LLM】技术面得分={tech_score:+.3f}，新闻面得分={news_score:+.3f}（has_news={has_news}），综合得分={combined:+.3f}。",
        f"原始组合管理输出：{sig}，置信度={conf:.2f}，原始计划仓位={pos:.1f}%。",
    ]

    return {
        "agent_name": "portfolio_manager_agent",
        "status": "ok",
        "execution_mode": "offline_rule",
        "is_real_execution": True,
        "is_real_llm": False,
        "data_source": "trading_engine/engine.py::run_portfolio_manager_agent",
        "input_summary": {
            "symbol": symbol,
            "analysis_date": analysis_date,
            "technical_score": round(tech_score, 4),
            "news_score": round(news_score, 4),
        },
        "result": {
            "trading_signal": sig,
            "confidence_level": conf,
            "position_size": pos,
            "position_unit": "held_position_pct" if sig == "SELL" else "available_cash_pct",
            "combined_score": round(combined, 4),
        },
        "reasoning": reasons,
    }


# =====================================================================
# Agent 5: 传统风险管理智能体（直接复用 src/agents/risk_manager_agent.py 核心计算）
# =====================================================================


def run_traditional_risk_manager_agent(
    symbol: str,
    analysis_date: str,
    ohlcv_df: pd.DataFrame,
    pm_agent: Dict[str, Any],
    enable_traditional_risk: bool = True,
) -> Dict[str, Any]:
    """Agent 5：复用原 risk_manager_agent 的 Regime/回撤/VaR/现金保留规则。

    保留风控前 (original_*) 与风控后 (base_*) 两阶段，绝不丢失原始决策。
    """
    pm_res = (pm_agent or {}).get("result") or {}
    orig_sig = str(pm_res.get("trading_signal", "HOLD")).upper()
    orig_pos = clamp_position(pm_res.get("position_size", 0.0))
    orig_conf = clamp_confidence(pm_res.get("confidence_level", 0.0))

    # 使用截至 analysis_date 的 PIT 拆股同股本口径收盘价计算 Regime、60日滚动回撤与日收益 VaR
    adj_df = HistoricalDataProvider.build_pit_split_adjusted_ohlcv(ohlcv_df)
    closes = pd.to_numeric(adj_df["close"], errors="coerce").dropna().reset_index(drop=True)
    regime_info = _compute_regime_score(closes)
    var_value = 0.0
    if len(closes) >= 20:
        returns = _daily_returns(closes).tail(legacy_config.risk_var_lookback_days)
        var_value = _historical_var(returns, legacy_config.risk_var_confidence)

    regime = str(regime_info.get("regime", "neutral"))
    regime_score = float(regime_info.get("regime_score", 0.0))
    rolling_dd = float(regime_info.get("rolling_dd_pct", 0.0))
    trend_score = float(regime_info.get("trend_score", 0.0))

    if not enable_traditional_risk:
        return {
            "agent_name": "risk_manager_agent",
            "status": "ok",
            "execution_mode": "bypassed",
            "is_real_execution": True,
            "is_real_llm": False,
            "data_source": "src/agents/risk_manager_agent.py",
            "input_summary": {
                "symbol": symbol,
                "analysis_date": analysis_date,
                "original_signal": orig_sig,
                "original_position": orig_pos,
            },
            "result": {
                "action": "bypassed",
                "base_signal": orig_sig,
                "base_position": orig_pos,
                "traditional_risk_adjusted": False,
                "is_stop_loss": False,
                "risk_metrics": {
                    "var_daily_pct": round(var_value * 100.0, 2),
                    "drawdown_pct": round(rolling_dd, 2),
                    "regime": regime,
                    "regime_score": round(regime_score, 4),
                    "trend_score": round(trend_score, 4),
                    "override": "disabled",
                    "price_basis": "pit_split_adjusted_as_of_analysis_date",
                },
            },
            "reasoning": ["传统风险管理已关闭，直接透传组合管理原始决策。"],
        }

    # 读取原 config.json 中各市场状态的冻结参数
    regime_cfg = legacy_config.risk_regime or {}
    params = regime_cfg.get(regime, regime_cfg.get("neutral", {}))
    max_dd = float(params.get("max_drawdown_pct", 20.0))
    pos_min = float(params.get("position_min", params.get("position_min_pct", 10.0)))
    pos_max = float(params.get("position_max", params.get("position_max_pct", 50.0)))
    var_mult = float(params.get("var_multiplier", 1.0))
    cash_reserve = float(params.get("cash_reserve_pct", 10.0))

    base_sig = orig_sig
    base_pos = orig_pos
    reasons: List[str] = [
        f"市场状态识别（复用原 RiskManager 算法）：regime={regime}（score={regime_score:+.3f}, 60日滚动回撤={rolling_dd:.2f}%, 日VaR={var_value*100:.2f}%）。"
    ]
    override = "none"
    action = "validated"
    is_stop_loss = False

    # 1. 回撤熔断守卫（针对新增买入；若原本是 SELL 则保持卖出）
    force_hold = False
    if orig_sig == "BUY":
        if regime == "bear" and rolling_dd > max_dd:
            force_hold = True
            reasons.append(f"熊市回撤熔断触发：{rolling_dd:.2f}% > 上限 {max_dd:.1f}%，拦截新增买入改为 HOLD。")
        elif regime in ("neutral", "bull") and rolling_dd > max_dd and trend_score < 0:
            force_hold = True
            reasons.append(
                f"{regime} 市场回撤熔断触发：{rolling_dd:.2f}% > {max_dd:.1f}% 且趋势得分 {trend_score:+.2f} < 0，改为 HOLD。"
            )

    if force_hold:
        base_sig = "HOLD"
        base_pos = 0.0
        override = "max_drawdown_breached"
        action = "override_to_hold"
    elif orig_sig == "BUY":
        # 2. VaR 仓位上限（按 regime var_multiplier 缩放）
        if var_value > 0:
            effective_var_limit = float(legacy_config.risk_max_daily_var_pct) * var_mult
            risk_ratio = effective_var_limit / max(var_value * 100.0, 0.01)
            if risk_ratio < 1.0:
                var_capped = max(10.0, float((int(base_pos * risk_ratio) // 10) * 10))
                if var_capped < base_pos:
                    reasons.append(
                        f"VaR 约束触发（日VaR={var_value*100:.2f}%, 有效上限={effective_var_limit:.2f}%）：仓位由 {base_pos:.1f}% 降至 {var_capped:.1f}%。"
                    )
                    base_pos = var_capped

        # 3. 市场状态动态单仓上限
        bear_th = float(regime_cfg.get("bear_threshold", -0.3))
        bull_th = float(regime_cfg.get("bull_threshold", 0.3))
        if regime == "bull":
            t = (regime_score - bull_th) / max(1.0 - bull_th, 1e-6)
        elif regime == "bear":
            t = (regime_score - (-1.0)) / max(bear_th - (-1.0), 1e-6)
        else:
            t = (regime_score - bear_th) / max(bull_th - bear_th, 1e-6)
        t = max(0.0, min(1.0, t))
        regime_cap = round(pos_min + t * (pos_max - pos_min))
        regime_cap = float(max(pos_min, min(pos_max, (int(regime_cap) // 10) * 10)))
        if regime_cap < base_pos:
            reasons.append(
                f"Regime 仓位上限约束（{regime} 上限 {regime_cap:.1f}%）：仓位由 {base_pos:.1f}% 降至 {regime_cap:.1f}%。"
            )
            base_pos = regime_cap

        # 4. 现金保留约束
        max_alloc = 100.0 - cash_reserve
        if base_pos > max_alloc:
            reasons.append(f"现金保留约束（保留 {cash_reserve:.1f}%）：仓位限制在 {max_alloc:.1f}%。")
            base_pos = max_alloc

        base_pos = clamp_position(base_pos)
        if base_pos < orig_pos:
            override = "position_reduced"
            action = "position_reduced"
        else:
            reasons.append(f"买入仓位 {base_pos:.1f}% 通过全部传统风控检查。")
    elif orig_sig == "SELL":
        reasons.append(f"卖出信号 SELL（卖出持仓比例 {base_pos:.1f}%）通过传统风控检查并允许独立执行。")
    else:
        reasons.append("观望信号 HOLD 通过传统风控检查。")

    adjusted = (base_sig != orig_sig) or (abs(base_pos - orig_pos) > 1e-9)

    return {
        "agent_name": "risk_manager_agent",
        "status": "ok",
        "execution_mode": "deterministic_real",
        "is_real_execution": True,
        "is_real_llm": False,
        "data_source": "src/agents/risk_manager_agent.py",
        "input_summary": {
            "symbol": symbol,
            "analysis_date": analysis_date,
            "original_signal": orig_sig,
            "original_position": orig_pos,
            "original_confidence": orig_conf,
        },
        "result": {
            "action": action,
            "base_signal": base_sig,
            "base_position": base_pos,
            "traditional_risk_adjusted": adjusted,
            "is_stop_loss": is_stop_loss,
            "risk_metrics": {
                "var_daily_pct": round(var_value * 100.0, 2),
                "drawdown_pct": round(rolling_dd, 2),
                "max_drawdown_limit_pct": max_dd,
                "regime": regime,
                "regime_score": round(regime_score, 4),
                "trend_score": round(trend_score, 4),
                "regime_position_range": f"{int(pos_min)}-{int(pos_max)}",
                "min_cash_reserve_pct": cash_reserve,
                "override": override,
                "original_position_size": orig_pos,
                "price_basis": "pit_split_adjusted_as_of_analysis_date",
            },
        },
        "reasoning": reasons,
    }


# =====================================================================
# 五智能体端到端编排入口
# =====================================================================


def run_five_agent_pipeline(
    symbol: str,
    analysis_date: str,
    *,
    provider: Optional[HistoricalDataProvider] = None,
    enable_traditional_risk: bool = True,
    prefer_legacy_csv: bool = False,
    lookback_days: int = 120,
    news_lookback_days: int = 7,
) -> Dict[str, Any]:
    """运行完整五智能体离线流水线（零联网、严格 PIT）。"""
    dp = provider or HistoricalDataProvider()
    sym = symbol.upper()

    # Step 1: 数据采集
    a1, ohlcv_df, raw_bundle = run_data_collection_agent(
        sym, analysis_date, dp, lookback_days=lookback_days, news_lookback_days=news_lookback_days
    )
    if a1["status"] != "ok" or ohlcv_df is None:
        return to_json_safe(
            {
                "status": "unavailable",
                "symbol": sym,
                "analysis_date": analysis_date,
                "decision_origin": "unavailable",
                "message": a1["reasoning"][0] if a1["reasoning"] else "历史行情数据不可用",
                "agent_results": {"data_collection_agent": a1},
                "market_data": {},
                "pit_news": [],
                "pit_check": {
                    "passed": True,
                    "feature_as_of": raw_bundle["market"]["feature_as_of"],
                },
            }
        )

    # Step 2: 技术分析
    a2 = run_technical_analysis_agent(sym, analysis_date, ohlcv_df)
    if a2["status"] != "ok":
        return to_json_safe(
            {
                "status": "unavailable",
                "symbol": sym,
                "analysis_date": analysis_date,
                "decision_origin": "unavailable",
                "message": a2["reasoning"][0] if a2["reasoning"] else "技术分析不可用",
                "agent_results": {
                    "data_collection_agent": a1,
                    "technical_analysis_agent": a2,
                },
                "market_data": raw_bundle["market"]["bar"],
                "pit_news": raw_bundle["news"]["items"],
                "pit_check": {
                    "passed": True,
                    "feature_as_of": raw_bundle["market"]["feature_as_of"],
                },
            }
        )

    # Step 3: 新闻情报
    a3 = run_news_intelligence_agent(
        sym,
        analysis_date,
        raw_bundle["news"],
        legacy_record=raw_bundle["legacy_record"],
        prefer_legacy_csv=prefer_legacy_csv,
    )

    # Step 4: 组合管理
    a4 = run_portfolio_manager_agent(
        sym,
        analysis_date,
        a2,
        a3,
        legacy_record=raw_bundle["legacy_record"],
        prefer_legacy_csv=prefer_legacy_csv,
    )

    # Step 5: 传统风险管理
    # 如果直接回放旧 CSV（其中已包含传统风控后的最终仓位），则不重复触发二次传统风控
    used_legacy = a4["execution_mode"] == "historical_record"
    a5 = run_traditional_risk_manager_agent(
        sym,
        analysis_date,
        ohlcv_df,
        a4,
        enable_traditional_risk=(enable_traditional_risk and not used_legacy),
    )

    orig_sig = a4["result"]["trading_signal"]
    orig_pos = float(a4["result"]["position_size"])
    conf = float(a4["result"]["confidence_level"])
    base_sig = a5["result"]["base_signal"]
    base_pos = float(a5["result"]["base_position"])

    origin = "historical_decision_record" if used_legacy else "historical_recomputed_rule"

    return to_json_safe(
        {
            "status": "ok",
            "symbol": sym,
            "analysis_date": analysis_date,
            "decision_origin": origin,
            "original_signal": orig_sig,
            "original_position": orig_pos,
            "base_signal": base_sig,
            "base_position": base_pos,
            "confidence": conf,
            "is_stop_loss": bool(a5["result"].get("is_stop_loss", False)),
            "traditional_risk_adjusted": bool(a5["result"].get("traditional_risk_adjusted", False)),
            "agent_results": {
                "data_collection_agent": a1,
                "technical_analysis_agent": a2,
                "news_intelligence_agent": a3,
                "portfolio_manager_agent": a4,
                "risk_manager_agent": a5,
            },
            "market_data": {
                **raw_bundle["market"]["bar"],
                "n_bars_window": raw_bundle["market"]["n_bars"],
                "window_start": raw_bundle["market"]["window_start"],
                "window_end": raw_bundle["market"]["window_end"],
                "source": raw_bundle["market"]["source"],
                "feature_as_of": raw_bundle["market"]["feature_as_of"],
            },
            "pit_news": raw_bundle["news"]["items"],
            "pit_check": {
                "passed": True,
                "feature_as_of": raw_bundle["market"]["feature_as_of"],
                "max_market_date": raw_bundle["market"]["window_end"],
                "news_count": raw_bundle["news"]["count"],
            },
            "message": "",
        }
    )
