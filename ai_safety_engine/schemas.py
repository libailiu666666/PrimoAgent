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
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

from .config import (
    ENTITY_RELATIONS,
    EVENT_STATUSES,
    EVENT_TYPES,
    RISK_LEVELS,
    SCHEMA_VERSION,
    VALID_DATA_MODES,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_HM_RE = re.compile(r"^(\d{2}):(\d{2})(?::(\d{2}))?$")
EXACT_ISO_TZ_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:[Zz]|[+-]\d{2}:?\d{2}|[+-]\d{2})$"
)
NAIVE_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?$"
)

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
AVAILABILITY_TIME_FIELDS: Tuple[str, ...] = ("available_at", "available_at_utc", "known_at")
NEWS_TIME_FIELD_PRIORITY: Tuple[str, ...] = ("available_at", "available_at_utc", "known_at", "published_at")
TIME_FIELD_SEMANTICS: Dict[str, str] = {
    "known_at": "美东交易所自然日日期摘要 (YYYY-MM-DD, America/New_York)，用于向后兼容与按日展示，不替代盘中/盘后秒级 PIT 校验",
    "available_at_utc": "权威精确 UTC 可用时刻 (ISO-8601 Z)，交易层精确 PIT 校验应以 available_at_utc <= analysis_cutoff_utc 为准；date_only 记录按保守次日规则折算为美东当日 23:59:59 ET 对应 UTC",
    "time_precision": "可用时间精度标识：exact_utc（真实精确带时区时间戳）| date_only（仅日期保守折算）| mixed（多条新闻混合）| missing（无有效新闻）",
}


def _fallback_us_eastern_offset(local_dt: datetime) -> timezone:
    """无系统 tzdata 时的美东夏令时（2007+ US DST）纯标准库兜底换算。"""
    y = local_dt.year
    # 3 月第二个周日 02:00 切换至 EDT (UTC-4)
    mar1 = date(y, 3, 1)
    first_sun_mar = 1 + (6 - mar1.weekday()) % 7
    dst_start = datetime(y, 3, first_sun_mar + 7, 2, 0, 0)
    # 11 月第一个周日 02:00 切换回 EST (UTC-5)
    nov1 = date(y, 11, 1)
    first_sun_nov = 1 + (6 - nov1.weekday()) % 7
    dst_end = datetime(y, 11, first_sun_nov, 2, 0, 0)
    naive = local_dt.replace(tzinfo=None)
    if dst_start <= naive < dst_end:
        return timezone(timedelta(hours=-4))
    return timezone(timedelta(hours=-5))


def get_us_eastern_tz(ref_dt: Optional[datetime] = None) -> tzinfo:
    """获取美东交易所时区 ``America/New_York``（若缺少 tzdata 则自动回退标准库 DST）。"""
    if ZoneInfo is not None:
        try:
            return ZoneInfo("America/New_York")
        except Exception:  # noqa: BLE001
            pass
    return _fallback_us_eastern_offset(ref_dt or datetime(2024, 1, 1))


def format_utc_iso(dt: datetime) -> str:
    """将任意带时区的 ``datetime`` 规范化为标准 UTC ISO-8601 字符串（末尾 ``Z``）。

    保留非零亚秒精度（避免收盘后亚秒被截断放行），整秒时刻不输出冗余小数位。
    """
    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.microsecond == 0:
        return utc_dt.isoformat().replace("+00:00", "Z")
    base = utc_dt.replace(microsecond=0).isoformat().replace("+00:00", "")
    frac = f"{utc_dt.microsecond:06d}".rstrip("0")
    return f"{base}.{frac}Z"


def parse_exact_utc_timestamp(value: Any) -> Optional[datetime]:
    """严格解析带明确时区（``Z`` 或 ``±HH:MM``）的 ISO-8601 精确时间戳为 UTC ``datetime``。

    明确拒绝：
    - 无时区偏移的裸精确时间戳（naive datetime，如 ``2023-09-19T15:00:00``）；
    - 仅日期或无时分秒的畸形时间戳（如 ``2023-09-19``、``2023-09-19Z``）；
    - 任意非法日期时间格式。
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or DATE_RE.match(text):
        return None
    if not EXACT_ISO_TZ_RE.match(text):
        return None
    # 规范化时区后缀：Z/z -> +00:00，±HH -> ±HH:00，±HHMM -> ±HH:MM
    if text.endswith(("Z", "z")):
        iso_text = text[:-1] + "+00:00"
    elif re.search(r"[+-]\d{2}$", text):
        iso_text = text + ":00"
    elif re.search(r"[+-]\d{4}$", text):
        iso_text = text[:-2] + ":" + text[-2:]
    else:
        iso_text = text
    try:
        parsed = datetime.fromisoformat(iso_text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def parse_news_timestamp(value: Any) -> Dict[str, Any]:
    """解析新闻可用时间，严格区分精确 UTC 时间戳、仅日期记录、缺失时间与非法时间。

    规则：
    - ``None`` 或空白字符串 -> ``time_status="missing"``；
    - 纯 ``YYYY-MM-DD`` -> ``time_status="ok", time_precision="date_only"``，
      按保守可用规则折算参考可用时刻为该美东自然日收盘后（23:59:59 ET 转 UTC），
      在 ``replay`` 正式历史回放中仅允许在 ``analysis_date > known_date`` 的下一交易日及之后使用；
    - 带明确时区的 ISO-8601 时间戳 -> ``time_status="ok", time_precision="exact_utc"``，
      转换为精确 UTC 时间戳并与美股收盘时间边界进行秒级比较；
    - 无时区的日期时间字符串、乱码或非法日期 -> ``time_status="invalid"``，
      不得未经验证进入正式历史分析。
    """
    if value is None:
        return {
            "status": "missing",
            "precision": "missing",
            "date": None,
            "utc_dt": None,
            "utc_iso": None,
            "raw": None,
            "error": "缺失新闻可用时间戳（available_at / known_at / published_at）",
        }
    if not isinstance(value, str):
        return {
            "status": "invalid",
            "precision": "invalid",
            "date": None,
            "utc_dt": None,
            "utc_iso": None,
            "raw": str(value),
            "error": f"时间戳类型非法: {type(value).__name__}",
        }

    text = value.strip()
    if not text:
        return {
            "status": "missing",
            "precision": "missing",
            "date": None,
            "utc_dt": None,
            "utc_iso": None,
            "raw": "",
            "error": "新闻可用时间戳为空字符串",
        }

    # 1. 仅有日期 YYYY-MM-DD（采用保守可用时间规则）
    if DATE_RE.match(text):
        try:
            parsed_d = date.fromisoformat(text)
        except ValueError:
            return {
                "status": "invalid",
                "precision": "invalid",
                "date": None,
                "utc_dt": None,
                "utc_iso": None,
                "raw": text,
                "error": f"非法日历日期: {text!r}",
            }
        # 保守规则：仅日期记录无法证明在当日美股 16:00 ET 收盘前公开，
        # 参考可用时刻记为该美东日 23:59:59 ET（对应下一交易日才可用）
        local_eod = datetime(parsed_d.year, parsed_d.month, parsed_d.day, 23, 59, 59)
        et_tz = get_us_eastern_tz(local_eod)
        utc_eod = local_eod.replace(tzinfo=et_tz).astimezone(timezone.utc)
        return {
            "status": "ok",
            "precision": "date_only",
            "date": parsed_d.isoformat(),
            "utc_date": parsed_d.isoformat(),
            "utc_dt": utc_eod,
            "utc_iso": format_utc_iso(utc_eod),
            "raw": text,
            "error": None,
        }

    # 2. 精确 ISO-8601 带时区时间戳
    utc_dt = parse_exact_utc_timestamp(text)
    if utc_dt is not None:
        et_tz = get_us_eastern_tz(utc_dt.replace(tzinfo=None))
        et_date = utc_dt.astimezone(et_tz).date().isoformat()
        return {
            "status": "ok",
            "precision": "exact_utc",
            "date": et_date,
            "utc_date": utc_dt.date().isoformat(),
            "utc_dt": utc_dt,
            "utc_iso": format_utc_iso(utc_dt),
            "raw": text,
            "error": None,
        }

    # 3. 明确拒绝无时区的精确时间戳（naive datetime）
    if NAIVE_DATETIME_RE.match(text):
        return {
            "status": "invalid",
            "precision": "invalid",
            "date": None,
            "utc_date": None,
            "utc_dt": None,
            "utc_iso": None,
            "raw": text,
            "error": f"拒绝无时区的精确时间戳（必须包含 Z 或 ±HH:MM 时区偏移）: {text!r}",
        }
    try:
        naive_dt = datetime.fromisoformat(text)
        if naive_dt.tzinfo is None:
            return {
                "status": "invalid",
                "precision": "invalid",
                "date": None,
                "utc_date": None,
                "utc_dt": None,
                "utc_iso": None,
                "raw": text,
                "error": f"拒绝无时区的精确时间戳（必须包含 Z 或 ±HH:MM 时区偏移）: {text!r}",
            }
    except ValueError:
        pass

    return {
        "status": "invalid",
        "precision": "invalid",
        "date": None,
        "utc_date": None,
        "utc_dt": None,
        "utc_iso": None,
        "raw": text,
        "error": f"非法时间戳格式: {text!r}",
    }


def resolve_market_close_cutoff_utc(
    analysis_date: str,
    *,
    analysis_cutoff_utc: Optional[str] = None,
    market_close_et: str = "16:00:00",
) -> Tuple[datetime, str, str]:
    """计算分析日对应的交易所收盘精确 UTC 截断时刻。

    默认采用美股常规收盘时间 ``16:00:00 America/New_York``（自动处理夏令时 EDT UTC-4 /
    冬令时 EST UTC-5）；若显式传入 ``analysis_cutoff_utc``，则严格按该 UTC 时刻截断。
    """
    if analysis_cutoff_utc is not None:
        explicit_dt = parse_exact_utc_timestamp(analysis_cutoff_utc)
        if explicit_dt is None:
            raise ValueError(
                f"analysis_cutoff_utc 必须为带时区的合法 ISO-8601 时间戳（如 2023-09-19T20:00:00Z），收到: {analysis_cutoff_utc!r}"
            )
        return explicit_dt, format_utc_iso(explicit_dt), "explicit_utc_cutoff"

    d = parse_iso_date(analysis_date)
    m = TIME_HM_RE.match(str(market_close_et or "16:00:00").strip())
    if not m:
        raise ValueError(f"market_close_et 格式非法（应为 HH:MM 或 HH:MM:SS），收到: {market_close_et!r}")
    hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    local_close = datetime.combine(d, time(hh, mm, ss))
    et_tz = get_us_eastern_tz(local_close)
    cutoff_utc = local_close.replace(tzinfo=et_tz).astimezone(timezone.utc)
    return cutoff_utc, format_utc_iso(cutoff_utc), f"US_EQUITY_{hh:02d}:{mm:02d}:{ss:02d}_America/New_York"


def normalize_date_str(value: Optional[str]) -> Optional[str]:
    """将纯 ``YYYY-MM-DD`` 日期或合法带时区 ISO 时间戳规范化为 ``YYYY-MM-DD``；非法格式返回 None。

    不再粗暴截取前 10 位，杜绝非法后缀或无时区脏时间戳蒙混过关。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if DATE_RE.match(text):
        try:
            date.fromisoformat(text)
            return text
        except ValueError:
            return None
    parsed_utc = parse_exact_utc_timestamp(text)
    if parsed_utc is not None:
        et_tz = get_us_eastern_tz(parsed_utc.replace(tzinfo=None))
        return parsed_utc.astimezone(et_tz).date().isoformat()
    return None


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
    """单篇输入金融新闻（支持精确 UTC 时间戳与时间边界审计）。"""

    id: str
    title: str
    text: str
    known_at: Optional[str] = None
    url: Optional[str] = None
    source: Optional[str] = None
    published_at: Optional[str] = None
    available_at: Optional[str] = None
    available_at_utc: Optional[str] = None
    time_precision: str = "missing"  # "exact_utc" | "date_only" | "missing" | "invalid"
    time_status: str = "missing"     # "ok" | "missing" | "invalid"
    time_source_field: Optional[str] = None
    raw_timestamp: Optional[str] = None
    time_error: Optional[str] = None
    time_fields_checked: Tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], index: int = 0) -> "NewsItem":
        """解析输入新闻字典并执行全时间字段一致性与因果校验。

        严格规则（彻底消除单字段短路忽略未来时间的隐患）：
        1. 全字段解析：对同时出现的 ``available_at``、``available_at_utc``、``known_at``、
           ``published_at`` 逐一校验；任意字段格式非法或为无时区精确时间戳，整条新闻判 ``invalid``；
        2. 可用时间一致性（``available_at`` / ``available_at_utc`` / ``known_at``）：
           - 多个精确 UTC 字段归一化至秒后必须完全一致，禁止通过较早字段忽略较晚或未来时间；
           - 多个仅日期字段日期必须完全一致；
           - 精确 UTC 与仅日期字段混用时，仅日期字段必须与精确时刻的美东或 UTC 自然日一致，
             且最终可用时间保留精确 UTC 时刻（杜绝按日期放行盘后或忽略未来时间）；
        3. 发布时间因果一致性（``published_at`` vs 实际可用时间）：
           - ``published_at`` 不得晚于实际可用时间（精确秒级比较或日期边界比较），违背因果一律判 ``invalid``；
           - 若可用时间仅为 ``date_only`` 而 ``published_at`` 为精确时间，不放宽可用时间的保守 ``date_only`` 边界；
        4. 若所有可用时间字段均未提供，则回退以 ``published_at`` 作为可用时间。
        """
        if not isinstance(raw, dict):
            raise TypeError(f"单篇新闻必须为 dict，收到 {type(raw).__name__}")
        news_id = str(raw.get("id") or f"news_{index + 1:03d}")
        title = str(raw.get("title") or "")
        text = str(
            raw.get("text")
            if raw.get("text") is not None
            else (raw.get("summary") or raw.get("content") or "")
        )
        available_at = str(raw["available_at"]) if raw.get("available_at") is not None else None
        published_at = str(raw["published_at"]) if raw.get("published_at") is not None else None
        url = str(raw["url"]) if raw.get("url") else None
        source = str(raw["source"]) if raw.get("source") else None

        def _make_invalid(
            *,
            source_field: Optional[str],
            raw_val: Optional[str],
            error_msg: str,
            checked_fields: Tuple[str, ...],
        ) -> "NewsItem":
            return cls(
                id=news_id,
                title=title,
                text=text,
                known_at=None,
                url=url,
                source=source,
                published_at=published_at,
                available_at=available_at,
                available_at_utc=None,
                time_precision="invalid",
                time_status="invalid",
                time_source_field=source_field,
                raw_timestamp=raw_val,
                time_error=error_msg,
                time_fields_checked=checked_fields,
            )

        # 1. 解析全部非空时间字段（严禁短路忽略任何字段）
        parsed_fields: Dict[str, Dict[str, Any]] = {}
        for fname in NEWS_TIME_FIELD_PRIORITY:
            if fname not in raw or raw[fname] is None:
                continue
            val = raw[fname]
            if isinstance(val, str) and val.strip() == "":
                continue
            parsed_fields[fname] = parse_news_timestamp(val)

        checked_tuple = tuple(parsed_fields.keys())
        if not parsed_fields:
            missing_ts = parse_news_timestamp(None)
            return cls(
                id=news_id,
                title=title,
                text=text,
                known_at=None,
                url=url,
                source=source,
                published_at=published_at,
                available_at=available_at,
                available_at_utc=None,
                time_precision=missing_ts["precision"],
                time_status=missing_ts["status"],
                time_source_field=None,
                raw_timestamp=None,
                time_error=missing_ts["error"],
                time_fields_checked=(),
            )

        # 1b. 任一字段格式非法或缺少时区偏移，立即拒绝整条记录
        for fname in NEWS_TIME_FIELD_PRIORITY:
            if fname in parsed_fields and parsed_fields[fname]["status"] == "invalid":
                bad = parsed_fields[fname]
                return _make_invalid(
                    source_field=fname,
                    raw_val=bad["raw"],
                    error_msg=f"字段 {fname} 时间戳非法: {bad['error']}",
                    checked_fields=checked_tuple,
                )

        # 2. 可用时间字段组（available_at / available_at_utc / known_at）一致性检查
        avail_fields: Dict[str, Dict[str, Any]] = {
            fname: parsed_fields[fname]
            for fname in AVAILABILITY_TIME_FIELDS
            if fname in parsed_fields
        }

        selected_field: str
        resolved_ts: Dict[str, Any]

        if avail_fields:
            exact_entries = [
                (fname, p) for fname, p in avail_fields.items() if p["precision"] == "exact_utc"
            ]
            date_entries = [
                (fname, p) for fname, p in avail_fields.items() if p["precision"] == "date_only"
            ]

            # 2a. 多个精确 UTC 可用时间必须完全一致（秒级），禁止用较早字段屏蔽未来时间
            if len(exact_entries) > 1:
                unique_utcs = {p["utc_iso"] for _, p in exact_entries}
                if len(unique_utcs) > 1:
                    detail = ", ".join(f"{f}={p['utc_iso']}" for f, p in exact_entries)
                    return _make_invalid(
                        source_field=exact_entries[0][0],
                        raw_val=detail,
                        error_msg=f"可用时间字段存在冲突（禁止忽略较晚或未来时间）: {detail}",
                        checked_fields=checked_tuple,
                    )

            # 2b. 多个仅日期可用时间必须完全一致
            if len(date_entries) > 1:
                unique_dates = {p["date"] for _, p in date_entries}
                if len(unique_dates) > 1:
                    detail = ", ".join(f"{f}={p['date']}" for f, p in date_entries)
                    return _make_invalid(
                        source_field=date_entries[0][0],
                        raw_val=detail,
                        error_msg=f"可用日期字段存在冲突（禁止忽略较晚或未来日期）: {detail}",
                        checked_fields=checked_tuple,
                    )

            # 2c. 精确 UTC 与仅日期字段混用时，日期必须与该时刻的美东自然日或 UTC 自然日一致
            if exact_entries and date_entries:
                exact_field, exact_p = exact_entries[0]
                only_date = date_entries[0][1]["date"]
                exact_et_date = exact_p["date"]
                exact_utc_date = exact_p.get("utc_date") or exact_p["utc_dt"].date().isoformat()
                if only_date not in (exact_et_date, exact_utc_date):
                    date_detail = ", ".join(f"{f}={p['date']}" for f, p in date_entries)
                    return _make_invalid(
                        source_field=exact_field,
                        raw_val=f"{exact_field}={exact_p['utc_iso']}; {date_detail}",
                        error_msg=(
                            f"可用时间字段日期冲突（禁止忽略不一致日期）: "
                            f"{exact_field}={exact_p['utc_iso']} (ET={exact_et_date}, UTC={exact_utc_date}) "
                            f"与 {date_detail} 不一致"
                        ),
                        checked_fields=checked_tuple,
                    )

            # 2d. 在全部可用字段一致的前提下，优先保留精确 UTC 时刻（按 AVAILABILITY_TIME_FIELDS 顺序）
            if exact_entries:
                selected_field, resolved_ts = exact_entries[0]
            else:
                selected_field, resolved_ts = date_entries[0]
        else:
            # 仅提供了 published_at 时回退作为可用时间
            selected_field = "published_at"
            resolved_ts = parsed_fields["published_at"]

        # 3. published_at 与实际可用时间的因果/逻辑一致性检查（发布时间不得晚于可用时间）
        if "published_at" in parsed_fields and avail_fields:
            pub = parsed_fields["published_at"]
            if pub["precision"] == "exact_utc" and resolved_ts["precision"] == "exact_utc":
                if pub["utc_dt"] > resolved_ts["utc_dt"]:
                    return _make_invalid(
                        source_field="published_at",
                        raw_val=f"published_at={pub['utc_iso']}; {selected_field}={resolved_ts['utc_iso']}",
                        error_msg=(
                            f"published_at ({pub['utc_iso']}) 晚于实际可用时间 "
                            f"{selected_field} ({resolved_ts['utc_iso']})，违背时间因果一致性"
                        ),
                        checked_fields=checked_tuple,
                    )
            elif pub["precision"] == "date_only" and resolved_ts["precision"] == "exact_utc":
                avail_max_date = max(
                    resolved_ts["date"],
                    resolved_ts.get("utc_date") or resolved_ts["utc_dt"].date().isoformat(),
                )
                if pub["date"] > avail_max_date:
                    return _make_invalid(
                        source_field="published_at",
                        raw_val=f"published_at={pub['date']}; {selected_field}={resolved_ts['utc_iso']}",
                        error_msg=(
                            f"published_at ({pub['date']}) 晚于实际可用时间 "
                            f"{selected_field} ({resolved_ts['utc_iso']})，违背时间因果一致性"
                        ),
                        checked_fields=checked_tuple,
                    )
            elif pub["precision"] == "exact_utc" and resolved_ts["precision"] == "date_only":
                if pub["utc_dt"] > resolved_ts["utc_dt"]:
                    return _make_invalid(
                        source_field="published_at",
                        raw_val=f"published_at={pub['utc_iso']}; {selected_field}={resolved_ts['date']}",
                        error_msg=(
                            f"published_at ({pub['utc_iso']}) 晚于实际可用日期 "
                            f"{selected_field} ({resolved_ts['date']})，违背时间因果一致性"
                        ),
                        checked_fields=checked_tuple,
                    )
            elif pub["precision"] == "date_only" and resolved_ts["precision"] == "date_only":
                if pub["date"] > resolved_ts["date"]:
                    return _make_invalid(
                        source_field="published_at",
                        raw_val=f"published_at={pub['date']}; {selected_field}={resolved_ts['date']}",
                        error_msg=(
                            f"published_at ({pub['date']}) 晚于实际可用日期 "
                            f"{selected_field} ({resolved_ts['date']})，违背时间因果一致性"
                        ),
                        checked_fields=checked_tuple,
                    )

        return cls(
            id=news_id,
            title=title,
            text=text,
            known_at=resolved_ts["date"],
            url=url,
            source=source,
            published_at=published_at,
            available_at=available_at,
            available_at_utc=resolved_ts["utc_iso"],
            time_precision=resolved_ts["precision"],
            time_status=resolved_ts["status"],
            time_source_field=selected_field,
            raw_timestamp=resolved_ts["raw"],
            time_error=resolved_ts["error"],
            time_fields_checked=checked_tuple,
        )

    def field_value(self, field_name: str) -> str:
        if field_name == "title":
            return self.title
        if field_name == "text":
            return self.text
        return ""


@dataclass(frozen=True)
class EvidenceQuote:
    """可逐字追溯至原始新闻的证据片段（含来源与可用时间追溯字段）。"""

    news_id: str
    field: str  # "title" | "text"
    quote: str
    url: Optional[str] = None
    source: Optional[str] = None
    known_at: Optional[str] = None
    available_at_utc: Optional[str] = None
    time_precision: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "news_id": self.news_id,
            "field": self.field,
            "quote": self.quote,
            "url": self.url,
            "source": self.source,
            "known_at": self.known_at,
            "available_at_utc": self.available_at_utc,
            "time_precision": self.time_precision,
        }


def verify_verbatim_evidence(
    evidence_list: Sequence[EvidenceQuote],
    news_items: Sequence[NewsItem],
) -> Tuple[List[EvidenceQuote], List[str]]:
    """逐字校验所有引用证据是否真实存在于对应新闻字段中，并自动补齐来源与时间追溯字段。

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
                    source=item.source if ev.source is None else ev.source,
                    known_at=item.known_at if ev.known_at is None else ev.known_at,
                    available_at_utc=item.available_at_utc if ev.available_at_utc is None else ev.available_at_utc,
                    time_precision=item.time_precision if ev.time_precision is None else ev.time_precision,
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

    top_known = payload.get("known_at")
    if top_known is not None and (not isinstance(top_known, str) or not DATE_RE.match(top_known) or normalize_date_str(top_known) != top_known):
        errors.append(f"known_at 必须为 YYYY-MM-DD 日期摘要: {top_known!r}")

    top_utc = payload.get("available_at_utc")
    if top_utc is not None and (not isinstance(top_utc, str) or not top_utc.endswith("Z") or parse_exact_utc_timestamp(top_utc) is None):
        errors.append(f"available_at_utc 必须为标准 UTC ISO-8601 (Z) 时间戳: {top_utc!r}")

    prob = payload.get("downside_probability")
    if prob is not None:
        if not isinstance(prob, (int, float)) or not (0.0 <= float(prob) <= 1.0):
            errors.append(f"downside_probability 必须在 [0, 1] 小数范围内: {prob!r}")

    if not isinstance(payload.get("sample_count"), int) or payload["sample_count"] < 0:
        errors.append(f"sample_count 必须为非负整数: {payload.get('sample_count')!r}")

    if not isinstance(payload.get("evidence"), list):
        errors.append("evidence 必须为列表")
    else:
        for idx, ev in enumerate(payload["evidence"]):
            if not isinstance(ev, dict):
                errors.append(f"evidence[{idx}] 必须为 dict")
                continue
            ev_known = ev.get("known_at")
            if ev_known is not None and (not isinstance(ev_known, str) or not DATE_RE.match(ev_known) or normalize_date_str(ev_known) != ev_known):
                errors.append(f"evidence[{idx}].known_at 必须为 YYYY-MM-DD 日期摘要: {ev_known!r}")
            ev_utc = ev.get("available_at_utc")
            if ev_utc is not None and (not isinstance(ev_utc, str) or not ev_utc.endswith("Z") or parse_exact_utc_timestamp(ev_utc) is None):
                errors.append(f"evidence[{idx}].available_at_utc 必须为标准 UTC ISO-8601 (Z) 时间戳: {ev_utc!r}")

    if not isinstance(payload.get("similar_events"), list):
        errors.append("similar_events 必须为列表")

    # 校验 JSON 直接可序列化
    try:
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        errors.append(f"输出无法直接转换为合法 JSON: {exc}")

    return len(errors) == 0, errors
