"""PrimoAgent D1.1 / D2 统一输入适配器与无分组泄漏模型载荷构造函数。

职责严格分层：
  1. 调度与 PIT 时间校验层（Scheduling / PIT Layer）：
     - 统一适配成员 A 解析器（ec3f017::NewsItem.from_dict）与交易引擎 T6.5.1（c88532d::audit_input_news_timing）；
     - 对 time_precision=='date_only' 的记录，传入成员 A 时自动省略合成的 available_at_utc，
       由成员 A 解析器原生识别为 date_only 并独立推导出一致的美东日终保守边界；
     - 对 time_precision=='exact_utc' 的记录，传入精确 UTC available_at_utc 与 published_at，
       保持盘前当日可用、盘后顺延至下一交易日的秒级 PIT 规则；
     - 在调用模型之前完成所有时间边界过滤，禁止将未到期新闻送入模型。

  2. 模型可见内容层（Model-Visible Payload Layer）：
     - 仅接收完成时间过滤后的记录，事件与对照使用完全相同的单一构造函数；
     - company_name 统一由同一张 30 股（+4 池外股）标准公司映射表生成，彻底消除 company_name==ticker 分组泄漏；
     - 从模型序列化载荷中彻底剥离 available_at_utc（含合成日终时刻）、time_precision、published_at、
       known_at、source、url、provider、质量评级、采样流与研究标签，仅保留匿名编号与统一新闻内容；
     - 支持 native（保留清洗正文，配合审计表文本粒度分层报告）与 matched_lead（统一标题+导语粒度）两种模式。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# 30 股核心交易池 + 4 只池外探索股的唯一标准公司名称映射表（事件与对照 100% 共享）
CANONICAL_COMPANY_NAMES: Dict[str, str] = {
    # 30-stock Tiingo universe
    "AAPL": "Apple Inc.",
    "AMD": "Advanced Micro Devices, Inc.",
    "AMZN": "Amazon.com, Inc.",
    "AVGO": "Broadcom Inc.",
    "BA": "The Boeing Company",
    "BAC": "Bank of America Corporation",
    "CAT": "Caterpillar Inc.",
    "COST": "Costco Wholesale Corporation",
    "CVX": "Chevron Corporation",
    "GOOGL": "Alphabet Inc.",
    "GS": "The Goldman Sachs Group, Inc.",
    "HD": "The Home Depot, Inc.",
    "JNJ": "Johnson & Johnson",
    "JPM": "JPMorgan Chase & Co.",
    "KO": "The Coca-Cola Company",
    "LLY": "Eli Lilly and Company",
    "MCD": "McDonald's Corporation",
    "META": "Meta Platforms, Inc.",
    "MSFT": "Microsoft Corporation",
    "NEE": "NextEra Energy, Inc.",
    "NFLX": "Netflix, Inc.",
    "NVDA": "NVIDIA Corporation",
    "ORCL": "Oracle Corporation",
    "PFE": "Pfizer Inc.",
    "PG": "The Procter & Gamble Company",
    "TSLA": "Tesla, Inc.",
    "UNH": "UnitedHealth Group Incorporated",
    "V": "Visa Inc.",
    "WMT": "Walmart Inc.",
    "XOM": "Exxon Mobil Corporation",
    # 4 out-of-universe exploratory stocks
    "BIDU": "Baidu, Inc.",
    "GM": "General Motors Company",
    "IBM": "International Business Machines Corporation",
    "XPEV": "XPeng Inc.",
}

MODEL_VISIBLE_BASE_KEYS: Tuple[str, ...] = (
    "anon_news_id",
    "ticker",
    "company_name",
    "title",
    "text",
    "language",
)

FORBIDDEN_MODEL_VISIBLE_KEYS = frozenset(
    (
        "news_id",
        "orig_d1_news_id",
        "available_at_utc",
        "available_at",
        "time_precision",
        "published_at",
        "known_at",
        "source",
        "url",
        "canonical_url",
        "provider",
        "sample_group",
        "event_cluster_id",
        "matched_event_cluster_id",
        "matched_event_cluster_ids",
        "evidence_quality",
        "evidence_quality_d1",
        "evidence_quality_d1_1",
        "stream_type",
        "control_category",
        "control_stream_type",
        "severity",
        "risk_level",
        "event_type",
        "event_status",
        "asof_facts",
    )
)


def canonical_company_name(ticker: str) -> str:
    """按统一公司映射表返回标准公司名，禁止按事件/对照分支返回不同值。"""
    tk = str(ticker or "").strip().upper()
    if tk not in CANONICAL_COMPANY_NAMES:
        raise KeyError(f"Ticker {tk!r} missing from CANONICAL_COMPANY_NAMES")
    return CANONICAL_COMPANY_NAMES[tk]


def _opt_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    try:
        # Handle pandas/numpy NaN without hard-requiring pandas
        if val != val:
            return None
    except Exception:
        pass
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "null", "nat"):
        return None
    return s


def _extract_matched_lead(text: str, *, max_chars: int = 360) -> str:
    """将任意长度正文统一规整为不超过 max_chars 字符的首段/首两句导语，用于正负样本同粒度实验。"""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= max_chars:
        return clean
    # 优先在句末标点处截断
    cut = clean[:max_chars]
    m = re.search(r"^(.{120,}?[.!?。！？])(?:\s|$)", cut)
    if m:
        return m.group(1).strip()
    # 次选在词边界截断
    sp = cut.rfind(" ")
    if sp >= 120:
        return cut[:sp].rstrip(" ,;:-") + "..."
    return cut.rstrip() + "..."


def adapt_row_for_member_a_pit(row: Mapping[str, Any], *, include_published_at: bool = True) -> Dict[str, Any]:
    """将交付表的一行转换为成员 A（ec3f017::NewsItem.from_dict）标准入参。

    关键语义：
      - 若 time_precision == 'date_only'：不传合成的 available_at_utc，仅传 known_at（YYYY-MM-DD），
        使 ec3f017 原生解析为 time_precision='date_only' 并独立合成保守美东日终 UTC；
      - 若 time_precision == 'exact_utc'：传精确 UTC available_at_utc + known_at + published_at，
        使 ec3f017 原生解析为 time_precision='exact_utc' 并校验 published_at <= available_at_utc。
    """
    anon_id = str(row["anon_news_id"])
    tp = str(row["time_precision"]).strip()
    known_at = _opt_str(row.get("known_at"))
    avail_utc = _opt_str(row.get("available_at_utc"))
    pub_at = _opt_str(row.get("published_at"))

    payload: Dict[str, Any] = {
        "id": anon_id,
        "title": str(row.get("title") or ""),
        "text": str(row.get("text") or ""),
        "source": _opt_str(row.get("source")),
        "url": _opt_str(row.get("url")),
    }
    if tp == "date_only":
        if not known_at:
            raise ValueError(f"date_only row {anon_id} missing known_at")
        payload["known_at"] = known_at
        if include_published_at and pub_at:
            payload["published_at"] = pub_at
    elif tp == "exact_utc":
        if not avail_utc:
            raise ValueError(f"exact_utc row {anon_id} missing available_at_utc")
        payload["available_at_utc"] = avail_utc
        if known_at:
            payload["known_at"] = known_at
        if include_published_at and pub_at:
            payload["published_at"] = pub_at
    else:
        raise ValueError(f"Unsupported time_precision {tp!r} on {anon_id}")
    return payload


def adapt_row_for_t651_pit(row: Mapping[str, Any]) -> Dict[str, Any]:
    """将交付表的一行转换为交易引擎 T6.5.1（c88532d::audit_input_news_timing）标准入参。"""
    probe: Dict[str, Any] = {
        "id": str(row["anon_news_id"]),
        "title": str(row.get("title") or ""),
        "source": _opt_str(row.get("source")),
        "url": _opt_str(row.get("url")),
        "known_at": _opt_str(row.get("known_at")),
        "available_at_utc": _opt_str(row.get("available_at_utc")),
        "time_precision": str(row["time_precision"]).strip(),
    }
    pub_at = _opt_str(row.get("published_at"))
    if pub_at:
        probe["published_at"] = pub_at
    return probe


def build_model_visible_item(
    filtered_row: Mapping[str, Any],
    *,
    granularity_mode: str = "native",
    lead_max_chars: int = 360,
    as_of_date: Optional[str] = None,
) -> Dict[str, Any]:
    """事件与对照共用的唯一模型可见输入构造函数（仅在完成独立时间过滤后调用）。

    严格剥离时间戳、时间精度、合成日终时间、来源域名、URL、渠道、事件号与标签，
    确保序列化给模型的 JSON 无法从任何结构字段还原 sample_group。
    """
    tk = str(filtered_row["ticker"]).strip().upper()
    text = str(filtered_row.get("text") or "")
    if granularity_mode == "matched_lead":
        text = _extract_matched_lead(text, max_chars=lead_max_chars)
    elif granularity_mode != "native":
        raise ValueError(f"Unknown granularity_mode: {granularity_mode!r}")

    item: Dict[str, Any] = {
        "anon_news_id": str(filtered_row["anon_news_id"]),
        "ticker": tk,
        "company_name": canonical_company_name(tk),
        "title": str(filtered_row.get("title") or ""),
        "text": text,
        "language": str(filtered_row.get("language") or "en"),
    }
    if as_of_date is not None:
        item["as_of_date"] = str(as_of_date)
    return item


def serialize_model_visible_batch(
    filtered_rows: Sequence[Mapping[str, Any]],
    *,
    granularity_mode: str = "native",
    lead_max_chars: int = 360,
    as_of_date: Optional[str] = None,
) -> str:
    """将完成时间过滤后的批次序列化为实际提交给模型的 JSON 文本。"""
    items = [
        build_model_visible_item(
            r,
            granularity_mode=granularity_mode,
            lead_max_chars=lead_max_chars,
            as_of_date=as_of_date,
        )
        for r in filtered_rows
    ]
    return json.dumps(items, ensure_ascii=False, indent=2)


def audit_model_visible_leakage(items: Sequence[Mapping[str, Any]]) -> List[str]:
    """红队检查实际提交给模型的可见载荷，确认零结构性分组信息泄漏。"""
    errors: List[str] = []
    seen_company_by_ticker: Dict[str, set[str]] = {}
    allowed_keys = set(MODEL_VISIBLE_BASE_KEYS) | {"as_of_date"}

    for idx, it in enumerate(items):
        keys = set(it.keys())
        bad_keys = keys & FORBIDDEN_MODEL_VISIBLE_KEYS
        if bad_keys:
            errors.append(f"Row {idx} contains forbidden model-visible keys: {sorted(bad_keys)}")
        extra_keys = keys - allowed_keys
        if extra_keys:
            errors.append(f"Row {idx} contains unexpected model-visible keys: {sorted(extra_keys)}")
        missing_keys = set(MODEL_VISIBLE_BASE_KEYS) - keys
        if missing_keys:
            errors.append(f"Row {idx} missing required model-visible keys: {sorted(missing_keys)}")

        aid = str(it.get("anon_news_id") or "")
        if not re.match(r"^news_[0-9a-f]{12}$", aid):
            errors.append(f"Row {idx} invalid anon_news_id: {aid!r}")

        tk = str(it.get("ticker") or "")
        cn = str(it.get("company_name") or "")
        if cn == tk:
            errors.append(f"Row {idx} company_name equals ticker ({tk!r})")
        if tk in CANONICAL_COMPANY_NAMES and cn != CANONICAL_COMPANY_NAMES[tk]:
            errors.append(f"Row {idx} company_name {cn!r} != canonical {CANONICAL_COMPANY_NAMES[tk]!r}")
        seen_company_by_ticker.setdefault(tk, set()).add(cn)

        # 检查序列化文本（除正文/标题自然语言外）不存在泄漏标记
        meta_blob = json.dumps({k: v for k, v in it.items() if k not in ("title", "text")}, ensure_ascii=False)
        for pat in (r"d1_gold_", r"d1_ctrl_", r"AIS-", r"date_only", r"exact_utc", r"03:59:59Z", r"04:59:59Z"):
            if re.search(pat, meta_blob):
                errors.append(f"Row {idx} metadata contains leak marker {pat!r}: {meta_blob}")

    for tk, names in seen_company_by_ticker.items():
        if len(names) > 1:
            errors.append(f"Ticker {tk} has multiple company_names in model-visible payload: {sorted(names)}")
    return errors
