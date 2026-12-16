"""AI安全风险分析统一数据结构与输出校验器。

保证所有输出字段严格符合统一 Python/JSON 接口契约：
- 风险等级使用小写英文；
- 收益率及概率使用小数（例如 0.15 表示 15%）；
- 未知数值使用 None（序列化为 JSON null）；
- 日期格式为 YYYY-MM-DD；
- 原文证据必须为原始输入字段的逐字子串，不允许伪造引用。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import (
    ENTITY_RELATIONS,
    EVENT_STATUSES,
    EVENT_TYPES,
    RISK_LEVELS,
    SCHEMA_VERSION,
    VALID_DATA_MODES,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 统一接口必须包含的顶层键（与任务书第五章逐项对齐）
REQUIRED_OUTPUT_KEYS: Tuple[str, ...] = (
    "schema_version",
    "status",
    "data_mode",
    "symbol",
    "analysis_date",
    "is_ai_event",
    "event_type",
    "event_status",
    "relation",
    "severity",
    "risk_level",
    "evidence",
    "similar_events",
    "sample_count",
    "expected_car",
    "downside_probability",
    "volatility_change",
    "max_drawdown",
    "assessment",
    "method",
    "message",
)

VALID_STATUSES: Tuple[str, ...] = ("ok", "abstained", "degraded", "error")


def normalize_date_str(value: Optional[str]) -> Optional[str]:
    """将日期或 ISO 时间戳规范化为 YYYY-MM-DD；非法格式返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    candidate = text[:10]
    if not DATE_RE.match(candidate):
        return None
    try:
        date.fromisoformat(candidate)
    except ValueError:
        return None
    return candidate


def parse_iso_date(value: str) -> date:
    """严格解析 YYYY-MM-DD 格式日期，非法时抛出 ValueError。"""
    norm = normalize_date_str(value)
    if norm is None:
        raise ValueError(f"日期必须为 YYYY-MM-DD 格式，当前收到: {value!r}")
    return date.fromisoformat(norm)


def clean_float(value: Any, ndigits: int = 6) -> Optional[float]:
    """清洗浮点数，过滤 NaN/Inf 并保留固定小数位。"""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return round(num, ndigits)


@dataclass(frozen=True)
class NewsItem:
    """单篇输入金融新闻。"""

    id: str
    title: str
    text: str
    known_at: Optional[str] = None
    url: Optional[str] = None
    source: Optional[str] = None
    published_at: Optional[str] = None

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], index: int = 0) -> "NewsItem":
        """兼容多种字段别名（text/summary/content、known_at/published_at）。"""
        if not isinstance(raw, dict):
            raise TypeError(f"单篇新闻必须为 dict，收到 {type(raw).__name__}")
        news_id = str(raw.get("id") or f"news_{index + 1:03d}")
        title = str(raw.get("title") or "")
        text = str(
            raw.get("text")
            if raw.get("text") is not None
            else (raw.get("summary") or raw.get("content") or "")
        )
        known_raw = raw.get("known_at") or raw.get("published_at")
        known_at = normalize_date_str(known_raw) if known_raw else None
        published_at = str(raw.get("published_at")) if raw.get("published_at") else None
        url = str(raw["url"]) if raw.get("url") else None
        source = str(raw["source"]) if raw.get("source") else None
        return cls(
            id=news_id,
            title=title,
            text=text,
            known_at=known_at,
            url=url,
            source=source,
            published_at=published_at,
        )

    def field_value(self, field_name: str) -> str:
        if field_name == "title":
            return self.title
        if field_name == "text":
            return self.text
        return ""


@dataclass(frozen=True)
class EvidenceQuote:
    """可逐字追溯至原始新闻的证据片段。"""

    news_id: str
    field: str  # "title" | "text"
    quote: str
    url: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "news_id": self.news_id,
            "field": self.field,
            "quote": self.quote,
            "url": self.url,
        }


def verify_verbatim_evidence(
    evidence_list: Sequence[EvidenceQuote],
    news_items: Sequence[NewsItem],
) -> Tuple[List[EvidenceQuote], List[str]]:
    """逐字校验所有引用证据是否真实存在于对应新闻字段中。

    返回 ``(合法证据列表, 校验错误列表)``；绝不篡改或伪造原文。
    """
    news_map = {item.id: item for item in news_items}
    valid: List[EvidenceQuote] = []
    errors: List[str] = []
    seen = set()

    for ev in evidence_list:
        if ev.field not in ("title", "text"):
            errors.append(f"非法证据字段: {ev.field!r}")
            continue
        if not ev.quote or not ev.quote.strip():
            errors.append(f"证据引用为空: news_id={ev.news_id}")
            continue
        item = news_map.get(ev.news_id)
        if item is None:
            errors.append(f"证据指向不存在的新闻 ID: {ev.news_id!r}")
            continue
        source_text = item.field_value(ev.field)
        if ev.quote not in source_text:
            errors.append(
                f"证据非原文逐字子串: news_id={ev.news_id}, field={ev.field}, quote={ev.quote[:40]!r}"
            )
            continue
        key = (ev.news_id, ev.field, ev.quote)
        if key not in seen:
            seen.add(key)
            valid.append(
                EvidenceQuote(
                    news_id=ev.news_id,
                    field=ev.field,
                    quote=ev.quote,
                    url=item.url if ev.url is None else ev.url,
                )
            )
    return valid, errors


@dataclass
class DetectionResult:
    """任务1（AI安全事件识别）与任务5（可信性核验）的中间结果。"""

    is_ai_event: bool
    event_type: Optional[str]
    event_status: Optional[str]
    relation: str
    evidence: List[EvidenceQuote] = field(default_factory=list)
    method: str = "rule_offline"
    ai_related: bool = False
    actual_harm_detected: bool = False
    potential_hazard_detected: bool = False
    harm_signals: List[str] = field(default_factory=list)
    scope_signals: List[str] = field(default_factory=list)
    economic_signals: List[str] = field(default_factory=list)
    regulatory_signals: List[str] = field(default_factory=list)
    corroboration_signals: List[str] = field(default_factory=list)
    rumor_or_denial_detected: bool = False
    conflict_detected: bool = False
    injection_detected: bool = False
    injection_patterns: List[str] = field(default_factory=list)
    abstained: bool = False
    abstain_reason: str = ""
    fallback_used: bool = False
    fallback_reason: str = ""
    llm_schema_valid: Optional[bool] = None
    summary_reason: str = ""
    llm_suggested_severity: Optional[str] = None
    credibility_score: float = 1.0


@dataclass
class ClassificationResult:
    """任务2（风险分级与多因素评估）结果。"""

    severity: str
    risk_level: str
    score: Optional[float]
    factors: Dict[str, Any]
    rationale: List[str]


@dataclass
class HistoricalEventRecord:
    """统一后的 31 条历史黄金 AI 安全事件 + 事件研究指标记录。"""

    event_id: str
    source_candidate_number: Optional[int]
    ticker: str
    company: str
    title: str
    asof_facts: str
    known_at: str
    t0: str
    event_status: str
    event_type: str
    severity: str
    autonomous_driving: bool
    sector: str
    subsector: str
    regime: Optional[str]
    source_url: Optional[str]
    # [0,+1] 短期2个交易日窗口
    car_01: Optional[float]
    event_end_01: Optional[str]
    # [0,+5] 6个交易日窗口
    car_05: Optional[float]
    vol_change_05_pp: Optional[float]
    mdd_05: Optional[float]
    event_end_05: Optional[str]
    # [0,+20] 21个交易日窗口
    car_020: Optional[float]
    vol_change_020_pp: Optional[float]
    mdd_020: Optional[float]
    event_end_020: Optional[str]
    # 依赖关系元数据
    overlapping_event_window_count: int = 0
    same_company_event_count: int = 0


def validate_output_contract(payload: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """校验 ``analyze_ai_risk`` 返回字典是否严格满足接口契约。"""
    errors: List[str] = []

    if not isinstance(payload, dict):
        return False, ["输出必须为 dict"]

    for key in REQUIRED_OUTPUT_KEYS:
        if key not in payload:
            errors.append(f"缺少必填字段: {key}")

    if payload.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version 应为 {SCHEMA_VERSION!r}")

    if payload.get("status") not in VALID_STATUSES:
        errors.append(f"非法 status: {payload.get('status')!r}")

    if payload.get("data_mode") not in VALID_DATA_MODES:
        errors.append(f"非法 data_mode: {payload.get('data_mode')!r}")

    if not isinstance(payload.get("is_ai_event"), bool):
        errors.append("is_ai_event 必须为 bool")

    ev_type = payload.get("event_type")
    if ev_type is not None and ev_type not in EVENT_TYPES:
        errors.append(f"非法 event_type: {ev_type!r}")

    ev_status = payload.get("event_status")
    if ev_status is not None and ev_status not in EVENT_STATUSES:
        errors.append(f"非法 event_status: {ev_status!r}")

    rel = payload.get("relation")
    if rel is not None and rel not in ENTITY_RELATIONS:
        errors.append(f"非法 relation: {rel!r}")

    for lvl_field in ("severity", "risk_level"):
        val = payload.get(lvl_field)
        if val is not None and val not in RISK_LEVELS:
            errors.append(f"非法 {lvl_field}: {val!r}")
        if isinstance(val, str) and val != val.lower():
            errors.append(f"{lvl_field} 必须为小写英文: {val!r}")

    ad = payload.get("analysis_date")
    if ad is not None and normalize_date_str(ad) != ad:
        errors.append(f"analysis_date 必须为 YYYY-MM-DD: {ad!r}")

    prob = payload.get("downside_probability")
    if prob is not None:
        if not isinstance(prob, (int, float)) or not (0.0 <= float(prob) <= 1.0):
            errors.append(f"downside_probability 必须在 [0, 1] 小数范围内: {prob!r}")

    if not isinstance(payload.get("sample_count"), int) or payload["sample_count"] < 0:
        errors.append(f"sample_count 必须为非负整数: {payload.get('sample_count')!r}")

    if not isinstance(payload.get("evidence"), list):
        errors.append("evidence 必须为列表")

    if not isinstance(payload.get("similar_events"), list):
        errors.append("similar_events 必须为列表")

    # 校验 JSON 直接可序列化
    try:
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        errors.append(f"输出无法直接转换为合法 JSON: {exc}")

    return len(errors) == 0, errors
