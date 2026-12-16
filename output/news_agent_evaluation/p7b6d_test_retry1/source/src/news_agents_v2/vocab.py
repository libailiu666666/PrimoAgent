"""P7B.4 事件/风险词表（已冻结，GPT 批准）。

本模块定义「词表 + 同义词映射 + 单标签优先级」。P7B.4 起词表**已冻结**，闭集
经 ``tests/news_agents_v2/test_vocab_freeze.py`` 与 Codex 公开 ``task_schema.json`` /
``input_schema.json`` / ``manifest.json`` 的 enum/required 逐项对齐（集合与顺序一致），
未经 GPT 再次批准不得改动。

风险类别沿用 P7A 冻结九类；事件类型收敛为 16 类冻结闭集（顺序对齐 Codex v2
task_schema.json），并给出同义词映射与「多命中时取哪个」的优先级（审计 P02）。
"""
from __future__ import annotations

from typing import Dict, FrozenSet, Optional, Tuple

# --- 风险类别：P7A 冻结九类（不再改动） ---
RISK_CATEGORIES: Tuple[str, ...] = (
    "cybersecurity",       # 网络攻击 / 泄密 / 勒索 / 数据泄露
    "lawsuit_regulation",  # 诉讼 / 反垄断 / 罚款 / 调查 / 传票
    "fraud_accounting",    # 财务造假 / 重述 / 会计违规 / SEC 行动
    "operational",         # 召回 / 停产 / 供应链 / 运营事故
    "earnings",            # 财报 / 指引 / 营收
    "merger_acquisition",  # 并购
    "management_change",   # 高管变动
    "macro",               # 宏观
    "other",               # 其他
)

# --- 事件类型：冻结闭集（P7B.4，GPT 批准） ---
# 16 类，顺序对齐 Codex v2 task_schema.json 的 event enum（P7B.3A 统一词表）。
EVENT_TYPES: Tuple[str, ...] = (
    "earnings",
    "guidance",
    "merger_acquisition",
    "management_change",
    "analyst_rating",
    "dividend_capital_return",
    "financing",
    "lawsuit_regulation",
    "product",
    "cybersecurity",
    "macro",
    "operational",
    "workforce_change",
    "market_movement",
    "corporate_disclosure",
    "other",
)

# --- 同义词映射：别名 -> 规范类型（proposed） ---
# 键用小写；normalize 时对输入文本逐条匹配任一别名。
EVENT_ALIASES: Dict[str, str] = {
    # earnings
    "earnings": "earnings",
    "profit rose": "earnings",
    "profit fell": "earnings",
    "revenue": "earnings",
    "eps": "earnings",
    "quarterly results": "earnings",
    "q4 results": "earnings",
    "net income": "earnings",
    "beat estimates": "earnings",
    "miss estimates": "earnings",
    "beats estimates": "earnings",
    "misses estimates": "earnings",
    "loss": "earnings",
    # guidance
    "guidance": "guidance",
    "outlook": "guidance",
    "forecast": "guidance",
    "raises forecast": "guidance",
    "lowers guidance": "guidance",
    "full-year guidance": "guidance",
    # merger_acquisition
    "merger": "merger_acquisition",
    "acquisition": "merger_acquisition",
    "acquire": "merger_acquisition",
    "acquires": "merger_acquisition",
    "takeover": "merger_acquisition",
    "buyout": "merger_acquisition",
    "m&a": "merger_acquisition",
    "to buy": "merger_acquisition",
    "to acquire": "merger_acquisition",
    # management_change
    "ceo": "management_change",
    "cfo": "management_change",
    "appoints": "management_change",
    "appoint": "management_change",
    "resign": "management_change",
    "resigns": "management_change",
    "steps down": "management_change",
    "departs": "management_change",
    "executive": "management_change",
    # analyst_rating
    "upgrade": "analyst_rating",
    "downgrade": "analyst_rating",
    "price target": "analyst_rating",
    "rating": "analyst_rating",
    "initiates coverage": "analyst_rating",
    "initiates": "analyst_rating",
    "outperform": "analyst_rating",
    "underperform": "analyst_rating",
    "buy rating": "analyst_rating",
    "sell rating": "analyst_rating",
    # dividend_capital_return
    "dividend": "dividend_capital_return",
    "buyback": "dividend_capital_return",
    "repurchase": "dividend_capital_return",
    "share repurchase": "dividend_capital_return",
    "capital return": "dividend_capital_return",
    "increases dividend": "dividend_capital_return",
    # financing
    "offering": "financing",
    "raise capital": "financing",
    "debt": "financing",
    "bond": "financing",
    "ipo": "financing",
    "share sale": "financing",
    "stock sale": "financing",
    "notes offering": "financing",
    "convertible": "financing",
    # lawsuit_regulation
    "lawsuit": "lawsuit_regulation",
    "sues": "lawsuit_regulation",
    "sue": "lawsuit_regulation",
    "antitrust": "lawsuit_regulation",
    "fine": "lawsuit_regulation",
    "probe": "lawsuit_regulation",
    "subpoena": "lawsuit_regulation",
    "regulator": "lawsuit_regulation",
    "sec investigation": "lawsuit_regulation",
    "penalty": "lawsuit_regulation",
    "settlement": "lawsuit_regulation",
    # product
    "product": "product",
    "launch": "product",
    "launches": "product",
    "release": "product",
    "ships": "product",
    "unveils": "product",
    "new product": "product",
    "delivers": "product",
    "delivery": "product",
    # cybersecurity
    "breach": "cybersecurity",
    "hack": "cybersecurity",
    "ransomware": "cybersecurity",
    "data leak": "cybersecurity",
    "cyberattack": "cybersecurity",
    "security incident": "cybersecurity",
    # macro
    "fed": "macro",
    "inflation": "macro",
    "gdp": "macro",
    "rate cut": "macro",
    "rate hike": "macro",
    "interest rate": "macro",
    "jobs report": "macro",
    "cpi": "macro",
    "dow": "macro",
    "s&p": "macro",
    "nasdaq": "macro",
    "treasury": "macro",
    "tariff": "macro",
    "trade": "macro",
    "market rally": "macro",
    "index": "macro",
    # operational（新增）
    "recall": "operational",
    "recalls": "operational",
    "outage": "operational",
    "supply chain": "operational",
    "production halt": "operational",
    "shutdown": "operational",
    "operational": "operational",
    # workforce_change（新增）
    "layoff": "workforce_change",
    "layoffs": "workforce_change",
    "job cuts": "workforce_change",
    "workforce": "workforce_change",
    "headcount": "workforce_change",
    "hiring": "workforce_change",
    # market_movement（新增，目标个股股价变动）
    "stock fell": "market_movement",
    "stock rose": "market_movement",
    "shares fell": "market_movement",
    "shares rose": "market_movement",
    "shares drop": "market_movement",
    "shares jump": "market_movement",
    "stock price": "market_movement",
    "share price": "market_movement",
    "stock decline": "market_movement",
    "stock gain": "market_movement",
    "market cap": "market_movement",
    # corporate_disclosure（新增）
    "filing": "corporate_disclosure",
    "form 8-k": "corporate_disclosure",
    "10-q": "corporate_disclosure",
    "10-k": "corporate_disclosure",
    "annual report": "corporate_disclosure",
    "regulatory filing": "corporate_disclosure",
    "discloses": "corporate_disclosure",
    "disclosure": "corporate_disclosure",
}

# --- 事件类型单标签优先级（proposed）：多命中时取靠前者 ---
# 语义更具体的类型排前面，宏观/其他兜底。
EVENT_PRIORITY: Tuple[str, ...] = (
    "merger_acquisition",
    "cybersecurity",
    "lawsuit_regulation",
    "management_change",
    "workforce_change",
    "financing",
    "dividend_capital_return",
    "analyst_rating",
    "guidance",
    "earnings",
    "product",
    "operational",
    "market_movement",
    "corporate_disclosure",
    "macro",
    "other",
)

# --- 风险单标签优先级（九选一，proposed） ---
RISK_PRIORITY: Tuple[str, ...] = (
    "cybersecurity",
    "fraud_accounting",
    "lawsuit_regulation",
    "merger_acquisition",
    "management_change",
    "operational",
    "earnings",
    "macro",
    "other",
)

# --- 事件 -> 风险 的保守默认映射（proposed，仅规则基线内部使用） ---
EVENT_TO_RISK: Dict[str, str] = {
    "earnings": "earnings",
    "guidance": "earnings",
    "merger_acquisition": "merger_acquisition",
    "management_change": "management_change",
    "analyst_rating": "other",
    "dividend_capital_return": "other",
    "financing": "other",
    "lawsuit_regulation": "lawsuit_regulation",
    "product": "operational",
    "cybersecurity": "cybersecurity",
    "macro": "macro",
    "operational": "operational",
    "workforce_change": "operational",
    "market_movement": "other",
    "corporate_disclosure": "other",
    "other": "other",
}

# 风险类别中「本身偏负面」的集合（proposed，仅规则基线内部分方向用）
NEGATIVE_RISK_CATEGORIES: FrozenSet[str] = frozenset(
    ("cybersecurity", "lawsuit_regulation", "fraud_accounting")
)

# --- Codex v2 字段级元数据闭集（P7B.4 冻结；与 task_schema.json 对齐） ---
# 每条字段结果的声明来源/推理方式/不确定度等级。
CLAIM_STATUSES: Tuple[str, ...] = (
    "reported_fact",
    "third_party_opinion_or_forecast",
    "management_statement_or_forecast",
    "conditional_or_unverified_claim",
)

REASONING_TYPES: Tuple[str, ...] = (
    "extraction",
    "limited_text_based_inference",
    "scope_or_attribution_judgment",
)

UNCERTAINTY_LEVELS: Tuple[str, ...] = (
    "low",
    "moderate",
    "high",
)


def normalize_event_type(raw: Optional[str]) -> Optional[str]:
    """把任意字符串规范化到候选事件闭集。

    - 空 / None / 白名单外的自由文本 → 先查别名，再查全等，都失败返回 ``None``
      （表示「无法映射」，由调用方按弃权处理，绝不临时修补成 other）。
    - 已在闭集内的值原样返回。
    """
    if raw is None:
        return None
    value = str(raw).strip()
    if not value:
        return None
    lowered = value.lower()
    if lowered in EVENT_TYPES:
        return lowered
    if lowered in EVENT_ALIASES:
        return EVENT_ALIASES[lowered]
    return None


def classify_event_from_text(text: str) -> Optional[str]:
    """规则基线：从文本按别名 + 优先级返回单一事件类型（proposed，非 Gold）。"""
    lowered = text.lower()
    hits = [EVENT_ALIASES[a] for a in EVENT_ALIASES if a in lowered]
    if not hits:
        return None
    for canonical in EVENT_PRIORITY:
        if canonical in hits:
            return canonical
    return "other"


def classify_risk_from_event(event_type: Optional[str]) -> Optional[str]:
    """规则基线：由事件类型保守映射到风险类别（proposed，非 Gold）。"""
    if event_type is None:
        return None
    return EVENT_TO_RISK.get(event_type, "other")
