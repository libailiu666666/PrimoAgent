"""T6.5 统一 AI 安全风险验证、精确 UTC/mixed/missing 精度兼容与输入审计一致模块。

单日历史决策（replay.py）与三组对照回测（backtest.py）共用此模块：
  1. 元数据一致性校验：symbol、analysis_date、data_mode 必须与当前请求一致（replay 严禁混入 mock）。
  2. 统一严格时间校验（顶层、evidence、evidence_sources、输入新闻均独立校验）：
     - 统一处理 known_at、available_at、available_at_utc、published_at、time_precision；
     - 多个精确可用时间字段（available_at / available_at_utc / known_at）必须一致，禁止用较早字段掩盖冲突；
     - published_at 不得晚于实际可用时间（违背时间因果一致性一律拒绝）；
     - 拒绝未来时间（> 收盘截断时刻）、非法格式（如 2025/05/28）、无时区精确时间（naive timestamp）
       与互相矛盾的时间证明；
     - P0-1：仅在 12 项严格条件同时满足的真实受控零新闻弃权场景下接受顶层 time_precision="missing"，
       绝不将 missing 加入全局合法枚举，绝不把有新闻违规被拒伪装为正常零新闻弃权；
     - P0-2：顶层 time_precision="mixed" 时逐条验证 evidence 与 evidence_sources 的时间与来源，
       要求同时包含经验证的 exact_utc 与 date_only 项，按真实聚合语义核验顶层时间，不放行任何违规项；
     - P1：对照成员 A pit_audit 中的接受数、拒绝数与过滤审计记录，绝不将存在过滤违规的输入标为全部通过。
  3. 语义一致性校验（P1）：
     - status="abstained"/"unavailable"/"error"、is_ai_event=False、credibility.abstained=True、
       credibility.evidence_verified=False、relation="unrelated" 与有效风险等级冲突 -> 降级 unknown。
  4. 正式科研来源资格（P0-1）：
     - 仅由调用路径显式传入 trusted_member_a_runtime=True（绝不信任外部字典中的 _runtime_audit）。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from .schemas import normalize_risk_level, to_json_safe

# 严格区分：纯 ISO 日期 / 带明确时区的精确 ISO 时间戳 / 无时区裸时间戳（必须拒绝）
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_TZ_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:?\d{2}|[+-]\d{2})$"
)
_ISO_DATETIME_NAIVE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$"
)

_ACTIONABLE_LEVELS = ("low", "medium", "high", "critical")
_NON_REPLAY_METHODS = frozenset(("mock", "preset_scenario", "validation_error", "simulated"))
_TIME_FIELDS = ("known_at", "available_at", "available_at_utc")
# 仅单条记录可用的合法精度枚举（绝不把 missing 或 mixed 纳入全局放行枚举）
_VALID_ITEM_TIME_PRECISIONS = frozenset(("exact_utc", "date_only"))


def _exact_ts_calendar_dates(ts_utc: pd.Timestamp) -> set[str]:
    """返回精确 UTC 时间戳对应的 UTC 与美东交易所日历日期集合。"""
    utc_date = ts_utc.date().isoformat()
    try:
        et_date = ts_utc.tz_convert("America/New_York").date().isoformat()
    except Exception:
        et_date = utc_date
    return {utc_date, et_date}


def _date_only_conservative_eod_utc(date_str: str) -> pd.Timestamp:
    """将纯日期 YYYY-MM-DD 按美东自然日 23:59:59 ET 折算为保守 UTC 时刻（与成员 A 一致）。"""
    try:
        return (
            pd.Timestamp(f"{date_str} 23:59:59")
            .tz_localize("America/New_York")
            .tz_convert("UTC")
        )
    except Exception:
        return pd.Timestamp(date_str).tz_localize("UTC") + pd.Timedelta(hours=23, minutes=59, seconds=59)


def _has_traceable_source_id(obj: Dict[str, Any]) -> bool:
    """检查对象是否包含非空的可追溯来源标识（news_id/id/url/source/event_id）。"""
    for src_key in ("news_id", "id", "url", "source", "event_id"):
        raw_s = obj.get(src_key)
        if isinstance(raw_s, str) and raw_s.strip():
            return True
    return False


def _classify_timestamp_token(
    raw_value: Any,
    *,
    field_name: str,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Tuple[str, Optional[pd.Timestamp], Optional[str], Optional[str], Optional[str]]:
    """解析单个时间字段并返回 (kind, utc_ts, date_str, error_code, error_msg)。

    kind 取值：
      - "exact_tz"  : 合法带时区精确时间戳且 <= feature_as_of
      - "date_only" : 合法纯日期 YYYY-MM-DD 且 <= signal_date（同日合法性由上层联合上下文裁决）
      - "error"     : 缺失/空串/无时区/非标准格式/非法日历/未来时间
    """
    if raw_value is None:
        return "error", None, None, f"missing_{field_name}", f"{field_name} 缺失"

    if isinstance(raw_value, pd.Timestamp):
        if pd.isna(raw_value):
            return "error", None, None, f"invalid_{field_name}", f"{field_name} 为 NaT"
        if raw_value.tzinfo is None:
            return (
                "error",
                None,
                None,
                f"naive_timestamp_{field_name}",
                f"{field_name}={raw_value!r} 缺少明确时区偏移（拒绝无时区精确时间）",
            )
        ts = raw_value.tz_convert("UTC")
        if ts > feature_as_of:
            return (
                "error",
                ts,
                None,
                f"future_{field_name}",
                f"{field_name}={ts.isoformat()} 晚于分析日收盘 {feature_as_of.isoformat()}",
            )
        return "exact_tz", ts, None, None, None

    if not isinstance(raw_value, str):
        return (
            "error",
            None,
            None,
            f"invalid_{field_name}",
            f"{field_name} 类型非法 ({type(raw_value).__name__})",
        )

    text = raw_value.strip()
    if not text:
        return "error", None, None, f"missing_{field_name}", f"{field_name} 为空字符串"

    if _DATE_ONLY_RE.match(text):
        try:
            parsed = pd.Timestamp(text)
        except Exception:
            return "error", None, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 非有效日历日期"
        if pd.isna(parsed):
            return "error", None, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 解析为 NaT"
        if field_name.endswith("available_at_utc"):
            return (
                "error",
                None,
                None,
                f"date_only_not_allowed_{field_name}",
                f"{field_name}={raw_value!r} 必须为带时区的精确 UTC 时间戳，不能为纯日期",
            )
        if text > signal_date:
            return (
                "error",
                None,
                text,
                f"future_{field_name}",
                f"{field_name}={text} 晚于分析日期 {signal_date}",
            )
        return "date_only", None, text, None, None

    if _ISO_DATETIME_NAIVE_RE.match(text):
        return (
            "error",
            None,
            None,
            f"naive_timestamp_{field_name}",
            f"{field_name}={raw_value!r} 缺少明确时区偏移（须含 Z 或 ±HH:MM），拒绝无时区精确时间",
        )

    if not _ISO_DATETIME_TZ_RE.match(text):
        return (
            "error",
            None,
            None,
            f"nonstandard_format_{field_name}",
            f"{field_name}={raw_value!r} 非约定 ISO 日期/带时区时间戳格式（要求 YYYY-MM-DD 或带时区 ISO-8601）",
        )

    # 规范化 ±HH 短时区偏移以便 pandas 稳定解析
    parse_text = text + ":00" if re.search(r"[+-]\d{2}$", text) else text
    try:
        ts = pd.Timestamp(parse_text)
    except Exception:
        return "error", None, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 无法解析为合法时间戳"
    if pd.isna(ts) or ts.tzinfo is None:
        return (
            "error",
            None,
            None,
            f"naive_timestamp_{field_name}",
            f"{field_name}={raw_value!r} 缺少明确时区或解析为 NaT",
        )
    ts_utc = ts.tz_convert("UTC")
    if ts_utc > feature_as_of:
        return (
            "error",
            ts_utc,
            None,
            f"future_{field_name}",
            f"{field_name}={ts_utc.isoformat()} 晚于分析日收盘 {feature_as_of.isoformat()}",
        )
    return "exact_tz", ts_utc, None, None, None


def parse_and_validate_timestamp(
    raw_value: Any,
    *,
    field_name: str,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Tuple[bool, Optional[pd.Timestamp], Optional[str], Optional[str]]:
    """严格按约定格式校验单个时间字段（单字段入口，同日纯日期一律拒绝，无时区精确时间一律拒绝）。"""
    kind, ts_val, date_str, code, msg = _classify_timestamp_token(
        raw_value,
        field_name=field_name,
        signal_date=signal_date,
        feature_as_of=feature_as_of,
    )
    if kind == "error":
        return False, ts_val, code, msg
    if kind == "exact_tz" and ts_val is not None:
        return True, ts_val, None, None
    if kind == "date_only" and date_str is not None:
        if date_str == signal_date:
            return (
                False,
                None,
                f"date_only_same_day_{field_name}",
                f"{field_name}={date_str} 仅为日期精度且与分析日 {signal_date} 同日，不能默认认为当天收盘前已知",
            )
        ts = _date_only_conservative_eod_utc(date_str)
        return True, ts, None, None
    return False, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 时间校验失败"


def validate_time_fields_group(
    obj: Dict[str, Any],
    *,
    prefix: str,
    signal_date: str,
    feature_as_of: pd.Timestamp,
    source_verified_for_exact_same_day: bool,
) -> Dict[str, Any]:
    """统一校验单条对象上的全部时间字段（known_at / available_at / available_at_utc / published_at / time_precision）。

    核心原则：
      1. 逐一检查所有已提供的时间字段，绝不短路或忽略任何冲突字段；
      2. 多个精确可用时间字段（available_at / available_at_utc / known_at）必须一致（<=1s），
         多个纯日期可用时间字段日期必须一致；
      3. published_at 若存在，必须格式合法且不晚于实际可用时间（因果一致性）；
      4. 拒绝未来时间、非法格式、无时区精确时间与跨字段矛盾证明；
      5. 同日纯日期 known_at 仅当其为已验证精确 UTC 时间戳的对应日历日期、
         time_precision 非 date_only 且来源已验证时，方允许使用该精确 UTC 时间通过校验；
      6. 保守选取全部合法可用时间字段中的最晚可用时间。
    """
    violations: List[str] = []
    exact_ts: Dict[str, pd.Timestamp] = {}
    date_only_vals: Dict[str, str] = {}

    raw_tp = obj.get("time_precision")
    tp_norm: Optional[str] = None
    if raw_tp is not None:
        tp_norm = str(raw_tp).strip().lower()
        if not tp_norm or tp_norm not in _VALID_ITEM_TIME_PRECISIONS:
            violations.append(
                f"{prefix}time_precision={raw_tp!r} 非法或未通过时间核验（单条记录仅允许 exact_utc / date_only）"
            )

    present_count = 0
    for field in _TIME_FIELDS:
        if field not in obj or obj.get(field) is None:
            continue
        present_count += 1
        kind, ts_val, d_str, _, err_msg = _classify_timestamp_token(
            obj.get(field),
            field_name=f"{prefix}{field}",
            signal_date=signal_date,
            feature_as_of=feature_as_of,
        )
        if kind == "error":
            violations.append(err_msg or f"{prefix}{field} 时间校验失败")
        elif kind == "exact_tz" and ts_val is not None:
            exact_ts[field] = ts_val
        elif kind == "date_only" and d_str is not None:
            date_only_vals[field] = d_str

    # 1. time_precision 与实际提供的时间字段一致性检查
    if tp_norm == "exact_utc" and not exact_ts and not violations:
        violations.append(f"{prefix}time_precision='exact_utc' 但缺少合法带时区的精确时间戳")

    # 2a. 全部精确可用时间字段（available_at / available_at_utc / known_at）必须一致，禁止用较早字段掩盖冲突
    if len(exact_ts) > 1:
        ts_items = list(exact_ts.items())
        min_ts = min(v for _, v in ts_items)
        max_ts = max(v for _, v in ts_items)
        if abs((max_ts - min_ts).total_seconds()) > 1.0:
            detail = ", ".join(f"{k}={v.isoformat()}" for k, v in ts_items)
            violations.append(
                f"{prefix}可用精确时间字段存在冲突（禁止忽略较晚或不一致时刻）: {detail}"
            )

    # 2b. 多个纯日期可用时间字段日期必须一致
    if len(date_only_vals) > 1 and len(set(date_only_vals.values())) > 1:
        detail = ", ".join(f"{k}={v}" for k, v in date_only_vals.items())
        violations.append(f"{prefix}可用日期字段存在冲突: {detail}")

    # 3. 处理纯日期字段（严禁放宽无精确 UTC 支撑的同日纯日期）
    resolved_timestamps: List[pd.Timestamp] = list(exact_ts.values())
    anchor_exact_ts = exact_ts.get("available_at_utc") or exact_ts.get("available_at") or exact_ts.get("known_at")

    for field, d_str in date_only_vals.items():
        if field == "known_at":
            if anchor_exact_ts is not None:
                anchor_dates = _exact_ts_calendar_dates(anchor_exact_ts)
                if d_str not in anchor_dates:
                    violations.append(
                        f"{prefix}时间证明冲突：known_at={d_str} 与精确 UTC 时间 "
                        f"{anchor_exact_ts.isoformat()} 对应日期集合 {sorted(anchor_dates)} 不一致"
                    )
                    continue

                if d_str == signal_date:
                    if tp_norm == "date_only":
                        violations.append(
                            f"{prefix}known_at={d_str} 标记为 time_precision='date_only' 且与分析日同日，"
                            "禁止按当日盘前可用放行"
                        )
                    elif not source_verified_for_exact_same_day:
                        violations.append(
                            f"{prefix}known_at={d_str} 虽含精确 UTC 时间但缺少已验证证据来源，拒绝同日放行"
                        )
            else:
                if d_str == signal_date:
                    violations.append(
                        f"{prefix}known_at={d_str} 仅为日期精度且与分析日 {signal_date} 同日，不能默认认为当天收盘前已知"
                    )
                else:
                    resolved_timestamps.append(_date_only_conservative_eod_utc(d_str))
        else:
            if d_str == signal_date:
                violations.append(
                    f"{prefix}{field}={d_str} 仅为日期精度且与分析日 {signal_date} 同日，不能默认认为当天收盘前已知"
                )
            else:
                if anchor_exact_ts is not None:
                    anchor_dates = _exact_ts_calendar_dates(anchor_exact_ts)
                    if d_str not in anchor_dates:
                        violations.append(
                            f"{prefix}时间证明冲突：{field}={d_str} 与精确 UTC 时间 "
                            f"{anchor_exact_ts.isoformat()} 对应日期不一致"
                        )
                        continue
                resolved_timestamps.append(_date_only_conservative_eod_utc(d_str))

    # 4. published_at 格式与时间因果一致性校验（发布时间不得晚于实际可用时间）
    if "published_at" in obj and obj.get("published_at") is not None:
        raw_pub = obj.get("published_at")
        if not (isinstance(raw_pub, str) and raw_pub.strip() == ""):
            p_kind, p_ts, p_date, _, p_err = _classify_timestamp_token(
                raw_pub,
                field_name=f"{prefix}published_at",
                signal_date=signal_date,
                feature_as_of=feature_as_of,
            )
            if p_kind == "error":
                violations.append(p_err or f"{prefix}published_at 时间戳非法")
            elif not violations and resolved_timestamps:
                eff_avail_ts = max(resolved_timestamps)
                is_eff_exact = bool(exact_ts) and tp_norm != "date_only"
                eff_date_only_str = next(iter(date_only_vals.values())) if (not is_eff_exact and date_only_vals) else None
                if p_kind == "exact_tz" and p_ts is not None:
                    if p_ts > eff_avail_ts:
                        violations.append(
                            f"{prefix}时间因果冲突：published_at={p_ts.isoformat()} 晚于实际可用时间 "
                            f"{eff_avail_ts.isoformat()}"
                        )
                elif p_kind == "date_only" and p_date is not None:
                    if is_eff_exact:
                        avail_max_date = max(_exact_ts_calendar_dates(eff_avail_ts))
                        if p_date > avail_max_date:
                            violations.append(
                                f"{prefix}时间因果冲突：published_at={p_date} 晚于实际可用时间 "
                                f"{eff_avail_ts.isoformat()}"
                            )
                    elif eff_date_only_str is not None and p_date > eff_date_only_str:
                        violations.append(
                            f"{prefix}时间因果冲突：published_at={p_date} 晚于实际可用日期 {eff_date_only_str}"
                        )

    effective_ts = max(resolved_timestamps) if (resolved_timestamps and not violations) else None
    has_exact_utc = bool(exact_ts) and tp_norm != "date_only" and not violations
    inferred_precision: Optional[str] = None
    if not violations and present_count > 0:
        if tp_norm in _VALID_ITEM_TIME_PRECISIONS:
            inferred_precision = tp_norm
        elif has_exact_utc:
            inferred_precision = "exact_utc"
        elif date_only_vals:
            inferred_precision = "date_only"

    known_date_summary: Optional[str] = None
    if not violations:
        if "known_at" in date_only_vals:
            known_date_summary = date_only_vals["known_at"]
        elif effective_ts is not None:
            try:
                known_date_summary = effective_ts.tz_convert("America/New_York").date().isoformat()
            except Exception:
                known_date_summary = effective_ts.date().isoformat()
        elif date_only_vals:
            known_date_summary = max(date_only_vals.values())

    return {
        "present_count": present_count,
        "ok": len(violations) == 0,
        "violations": violations,
        "effective_ts": effective_ts,
        "has_exact_utc": has_exact_utc,
        "time_precision": tp_norm,
        "inferred_precision": inferred_precision,
        "known_date_summary": known_date_summary,
    }


def audit_input_news_timing(
    news_items: Sequence[Dict[str, Any]],
    *,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Dict[str, Any]:
    """严格审计输入给成员 A 的每条新闻的全部时间字段（known_at / available_at / available_at_utc / published_at / time_precision）。

    规则：
      - 可用时间字段（available_at / available_at_utc / known_at）全部缺失时拒绝；
      - 多个精确可用时间字段必须一致，published_at 不得晚于实际可用时间；
      - 拒绝未来时间、非法格式、无时区精确时间、无精确 UTC 支撑的同日纯日期及时间冲突；
      - 保留原始全部时间字段（绝不删除原始字段或掩盖冲突）。
    """
    verified_news: List[Dict[str, Any]] = []
    rejected_reasons: List[str] = []

    for idx, item in enumerate(news_items or []):
        if not isinstance(item, dict):
            rejected_reasons.append(f"news[{idx}]: 非字典对象，无法校验时间")
            continue

        news_id = str(item.get("id") or f"news_{idx + 1:03d}")
        has_any_time = any(
            field in item and item.get(field) is not None and str(item.get(field)).strip() != ""
            for field in _TIME_FIELDS
        )
        if not has_any_time:
            rejected_reasons.append(
                f"news[{idx}]({news_id}): available_at / available_at_utc / known_at 全部缺失，无法验证时间边界"
            )
            continue

        source_ok = _has_traceable_source_id(item)
        grp = validate_time_fields_group(
            item,
            prefix=f"news[{idx}]({news_id}).",
            signal_date=signal_date,
            feature_as_of=feature_as_of,
            source_verified_for_exact_same_day=source_ok,
        )
        if not grp["ok"] or grp["effective_ts"] is None:
            for r in grp["violations"] or [f"news[{idx}]({news_id}): 无法确定合法可用时间"]:
                rejected_reasons.append(r)
            continue

        conservative_ts: pd.Timestamp = grp["effective_ts"]
        if conservative_ts > feature_as_of:
            rejected_reasons.append(
                f"news[{idx}]({news_id}): 保守可用时间 {conservative_ts.isoformat()} 晚于收盘 {feature_as_of.isoformat()}"
            )
            continue

        # 完整保留原始时间字段（不删除原始字段），仅补齐缺失的兼容字段
        clean_item = dict(item)
        clean_item["effective_available_at"] = conservative_ts.isoformat()
        if "known_at" not in clean_item or clean_item.get("known_at") is None:
            clean_item["known_at"] = conservative_ts.isoformat()
        if grp["has_exact_utc"] and (
            "available_at_utc" not in clean_item or clean_item.get("available_at_utc") is None
        ):
            clean_item["available_at_utc"] = conservative_ts.isoformat().replace("+00:00", "Z")
        verified_news.append(clean_item)

    total = len(news_items or [])
    rejected_count = len(rejected_reasons)
    all_verified = rejected_count == 0
    return to_json_safe(
        {
            "total_input_news": total,
            "verified_news_count": len(verified_news),
            "rejected_news_count": total - len(verified_news),
            "all_verified": all_verified,
            "reasons": rejected_reasons,
            "verified_news": verified_news,
        }
    )


def validate_evidence_items(
    evidence: Any,
    *,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Tuple[bool, List[str], List[str], int]:
    """核验原文证据列表是否具备实质内容、可追溯来源，且证据内全部时间字段独立验证通过。"""
    violations: List[str] = []
    time_violations: List[str] = []
    if not isinstance(evidence, list) or len(evidence) == 0:
        return False, ["缺少原文证据列表（evidence 为空）"], [], 0

    valid_count = 0
    for idx, item in enumerate(evidence):
        if not isinstance(item, dict) or len(item) == 0:
            violations.append(f"evidence[{idx}] 为空对象或非字典")
            continue

        text_val = ""
        for text_key in ("quote", "snippet", "text", "title", "summary"):
            raw_t = item.get(text_key)
            if isinstance(raw_t, str) and raw_t.strip():
                text_val = raw_t.strip()
                break

        has_source = _has_traceable_source_id(item)

        grp = validate_time_fields_group(
            item,
            prefix=f"evidence[{idx}].",
            signal_date=signal_date,
            feature_as_of=feature_as_of,
            source_verified_for_exact_same_day=has_source,
        )
        item_time_ok = grp["ok"]
        if not item_time_ok:
            for m in grp["violations"]:
                violations.append(m)
                time_violations.append(m)

        if len(text_val) >= 3 and has_source and item_time_ok:
            valid_count += 1
        elif item_time_ok:
            violations.append(
                f"evidence[{idx}] 缺少实质性原文内容或可追溯来源标识（需含 quote/snippet 且含 news_id/url/source）"
            )

    return valid_count > 0 and len(violations) == 0, violations, time_violations, valid_count


def _has_complete_member_a_pit_audit(
    risk_item: Dict[str, Any],
    signal_date: str,
    *,
    allow_abstained: bool = False,
) -> Tuple[bool, List[str]]:
    """校验成员 A 风格的 pit_audit 结构是否完整。"""
    pit_audit = risk_item.get("pit_audit")
    if not isinstance(pit_audit, dict):
        return False, ["缺少 pit_audit 审计结构"]

    reasons: List[str] = []
    if str(pit_audit.get("analysis_date") or "") != signal_date:
        reasons.append(f"pit_audit.analysis_date={pit_audit.get('analysis_date')!r} 与 {signal_date} 不一致")
    if not isinstance(pit_audit.get("historical_cutoff_rule"), str) or not pit_audit["historical_cutoff_rule"].strip():
        reasons.append("pit_audit 缺少 historical_cutoff_rule")
    if not isinstance(pit_audit.get("filtered_future_news_count"), int) or pit_audit["filtered_future_news_count"] < 0:
        reasons.append("pit_audit 缺少合法的 filtered_future_news_count")
    if not isinstance(pit_audit.get("excluded_self_event_ids"), list):
        reasons.append("pit_audit 缺少 excluded_self_event_ids 列表")

    credibility = risk_item.get("credibility")
    if not isinstance(credibility, dict):
        reasons.append("缺少 credibility 可信性审计结构")
    elif not allow_abstained and credibility.get("abstained") is True:
        reasons.append("credibility.abstained=True 表示分析已弃权")

    method = str(risk_item.get("method") or "").strip().lower()
    if not method or method in _NON_REPLAY_METHODS:
        reasons.append(f"method={method!r} 非真实离线/在线分析方法")

    return len(reasons) == 0, reasons


def _check_member_a_pit_filter_violations(
    risk_item: Dict[str, Any],
    signal_date: str,
) -> List[str]:
    """P1：核对成员 A 返回的 pit_audit 过滤计数与过滤详情，防止输入存在时间违规却被标为全部通过。"""
    pit_audit = risk_item.get("pit_audit")
    if not isinstance(pit_audit, dict):
        return []

    msgs: List[str] = []
    sub_count_keys = (
        "filtered_future_news_count",
        "filtered_after_cutoff_count",
        "filtered_date_only_same_or_future_count",
        "filtered_missing_time_count",
        "filtered_invalid_time_count",
    )
    nonzero_counts: List[str] = []
    for k in sub_count_keys:
        val = pit_audit.get(k)
        if isinstance(val, int) and val > 0:
            nonzero_counts.append(f"{k}={val}")

    input_total = pit_audit.get("input_news_total")
    accepted_count = pit_audit.get("accepted_news_count")
    if isinstance(input_total, int) and isinstance(accepted_count, int) and accepted_count < input_total:
        nonzero_counts.append(f"accepted_news_count={accepted_count} < input_news_total={input_total}")

    filtered_audit = pit_audit.get("filtered_news_audit")
    if isinstance(filtered_audit, list) and len(filtered_audit) > 0:
        details = []
        for entry in filtered_audit[:5]:
            if isinstance(entry, dict):
                nid = entry.get("news_id") or "unknown"
                reason = entry.get("detail") or entry.get("rejection_reason") or "时间违规"
                details.append(f"{nid}: {reason}")
            else:
                details.append(str(entry))
        msgs.append(
            f"{signal_date}: 成员 A PIT 审计拦截了 {len(filtered_audit)} 条时间违规新闻（{'; '.join(details)}）"
        )
    elif nonzero_counts:
        msgs.append(
            f"{signal_date}: 成员 A PIT 审计存在时间过滤违规（{', '.join(nonzero_counts)}）"
        )

    # 若同时存在交易层 input_news_timing_audit，核验双方接受数是否一致
    input_audit = risk_item.get("input_news_timing_audit")
    if isinstance(input_audit, dict) and isinstance(accepted_count, int):
        verified_cnt = input_audit.get("verified_news_count")
        if isinstance(verified_cnt, int) and accepted_count != verified_cnt:
            msgs.append(
                f"{signal_date}: 交易层与成员 A 输入新闻审计计数不一致"
                f"（verified_news_count={verified_cnt}, member_a.accepted_news_count={accepted_count}）"
            )

    return msgs


def _is_valid_zero_news_missing_abstention(
    risk_item: Dict[str, Any],
    *,
    raw_status: str,
    raw_level: str,
    signal_date: str,
    trusted_member_a_runtime: bool,
    trusted_input_news_pit_ok: bool,
    existing_violations: Sequence[str],
) -> bool:
    """P0-1：严格校验 12 项条件全部同时满足时，方认定 time_precision='missing' 为正常无新闻弃权。"""
    if existing_violations:
        return False
    # 1. 必须来自程序内部真实受控成员 A 调用路径
    if not (trusted_member_a_runtime and trusted_input_news_pit_ok):
        return False
    # 2 & 3. 状态与风险等级必须明确为 abstained / unknown
    if raw_status != "abstained" or raw_level != "unknown":
        return False
    # 4. 顶层 time_precision 必须为 missing
    if str(risk_item.get("time_precision") or "").strip().lower() != "missing":
        return False
    # 5 & 6 & 7. 交易层输入新闻审计必须证实输入 0、通过 0、拒绝 0、无违规
    input_audit = risk_item.get("input_news_timing_audit")
    if not isinstance(input_audit, dict):
        return False
    if (
        input_audit.get("total_input_news") != 0
        or input_audit.get("verified_news_count") != 0
        or input_audit.get("rejected_news_count") != 0
        or input_audit.get("all_verified") is not True
        or bool(input_audit.get("reasons"))
    ):
        return False
    # 8 & 9. 成员 A pit_audit 合法且 input=0, accepted=0, 各类过滤计数均为 0
    pit_ok, _ = _has_complete_member_a_pit_audit(risk_item, signal_date, allow_abstained=True)
    if not pit_ok:
        return False
    pit_audit = risk_item["pit_audit"]
    if pit_audit.get("input_news_total") != 0 or pit_audit.get("accepted_news_count") != 0:
        return False
    for k in (
        "filtered_future_news_count",
        "filtered_after_cutoff_count",
        "filtered_date_only_same_or_future_count",
        "filtered_missing_time_count",
        "filtered_invalid_time_count",
    ):
        if k in pit_audit and pit_audit.get(k) != 0:
            return False
    if pit_audit.get("filtered_news_audit") or pit_audit.get("accepted_news_audit"):
        return False
    # 10. 无风险证据与证据来源
    if risk_item.get("evidence") or risk_item.get("evidence_sources"):
        return False
    # 11. 顶层不可携带任何可疑时间字段
    for tf in ("known_at", "available_at", "available_at_utc", "published_at"):
        if risk_item.get(tf) is not None:
            return False
    # 12. credibility 为合法弃权结构
    cred = risk_item.get("credibility")
    if not isinstance(cred, dict) or cred.get("abstained") is not True:
        return False
    return True


def _validate_mixed_top_level_time(
    risk_item: Dict[str, Any],
    *,
    signal_date: str,
    feature_as_of: pd.Timestamp,
    verified_precisions: set[str],
    verified_item_utcs: List[pd.Timestamp],
    verified_item_known_dates: List[str],
    verified_exact_source_dates: set[str],
    has_evidence_sources: bool,
) -> Tuple[bool, Optional[pd.Timestamp], List[str]]:
    """P0-2：基于各条已验证证据/来源的真实时间语义核验顶层 time_precision='mixed' 聚合时间。"""
    violations: List[str] = []

    # 1. mixed 必须由至少一条已验证 exact_utc 与至少一条已验证 date_only 共同构成（禁止伪造 mixed 白名单放行）
    if not ({"exact_utc", "date_only"}.issubset(verified_precisions)):
        violations.append(
            f"time_precision='mixed' 要求 evidence/evidence_sources 同时包含已验证的 exact_utc 与 date_only 记录，"
            f"实际仅验证到精度集合 {sorted(verified_precisions)}"
        )
        return False, None, violations

    if not verified_item_utcs:
        violations.append("time_precision='mixed' 缺少已验证的底层精确/保守可用时间支撑")
        return False, None, violations

    # 2. 解析并校验顶层时间字段本身（不把 mixed 直接喂给单条记录校验器）
    top_exact_ts: Dict[str, pd.Timestamp] = {}
    top_date_vals: Dict[str, str] = {}
    for field in _TIME_FIELDS:
        if field not in risk_item or risk_item.get(field) is None:
            continue
        kind, ts_val, d_str, _, err_msg = _classify_timestamp_token(
            risk_item.get(field),
            field_name=field,
            signal_date=signal_date,
            feature_as_of=feature_as_of,
        )
        if kind == "error":
            violations.append(err_msg or f"{field} 时间校验失败")
        elif kind == "exact_tz" and ts_val is not None:
            top_exact_ts[field] = ts_val
        elif kind == "date_only" and d_str is not None:
            top_date_vals[field] = d_str

    if len(top_exact_ts) > 1:
        ts_vals = list(top_exact_ts.values())
        if abs((max(ts_vals) - min(ts_vals)).total_seconds()) > 1.0:
            detail = ", ".join(f"{k}={v.isoformat()}" for k, v in top_exact_ts.items())
            violations.append(f"mixed 顶层精确时间字段冲突: {detail}")

    max_item_utc = max(verified_item_utcs)
    top_utc = top_exact_ts.get("available_at_utc") or top_exact_ts.get("available_at") or top_exact_ts.get("known_at")

    if top_utc is not None:
        if has_evidence_sources and abs((top_utc - max_item_utc).total_seconds()) > 1.0:
            violations.append(
                f"mixed 顶层可用时间 {top_utc.isoformat()} 与全部已验证证据来源最晚时间 "
                f"{max_item_utc.isoformat()} 不一致"
            )
        elif top_utc < max_item_utc - pd.Timedelta(seconds=1):
            violations.append(
                f"mixed 顶层可用时间 {top_utc.isoformat()} 早于证据最晚时间 {max_item_utc.isoformat()}"
            )

    if "known_at" in top_date_vals:
        top_known_date = top_date_vals["known_at"]
        if top_known_date == signal_date and signal_date not in verified_exact_source_dates:
            violations.append(
                f"mixed 顶层 known_at={top_known_date} 与分析日同日，但底层不存在当日已验证的 exact_utc 证据来源"
            )
        if verified_item_known_dates:
            max_item_date = max(verified_item_known_dates)
            if has_evidence_sources and top_known_date != max_item_date:
                violations.append(
                    f"mixed 顶层 known_at={top_known_date} 与证据来源最晚日期 {max_item_date} 不一致"
                )
            elif top_known_date < max_item_date:
                violations.append(
                    f"mixed 顶层 known_at={top_known_date} 早于证据最晚日期 {max_item_date}"
                )

    if "available_at" in top_date_vals and top_date_vals["available_at"] == signal_date:
        violations.append(f"mixed 顶层 available_at={signal_date} 不允许为同日纯日期")

    # 3. 顶层 published_at 因果与收盘边界校验（拒绝未来、非法、无时区及晚于可用时间）
    eff_candidate_ts = max([max_item_utc, *top_exact_ts.values()])
    if "published_at" in risk_item and risk_item.get("published_at") is not None:
        raw_pub = risk_item.get("published_at")
        if not (isinstance(raw_pub, str) and raw_pub.strip() == ""):
            p_kind, p_ts, p_date, _, p_err = _classify_timestamp_token(
                raw_pub,
                field_name="published_at",
                signal_date=signal_date,
                feature_as_of=feature_as_of,
            )
            if p_kind == "error":
                violations.append(p_err or "mixed 顶层 published_at 时间戳非法")
            elif p_kind == "exact_tz" and p_ts is not None:
                if p_ts > eff_candidate_ts:
                    violations.append(
                        f"mixed 顶层时间因果冲突：published_at={p_ts.isoformat()} 晚于实际可用时间 "
                        f"{eff_candidate_ts.isoformat()}"
                    )
            elif p_kind == "date_only" and p_date is not None:
                avail_max_date = max(_exact_ts_calendar_dates(eff_candidate_ts))
                if p_date > avail_max_date:
                    violations.append(
                        f"mixed 顶层时间因果冲突：published_at={p_date} 晚于实际可用时间 "
                        f"{eff_candidate_ts.isoformat()}"
                    )

    if violations:
        return False, None, violations

    return True, eff_candidate_ts, []


def _check_semantic_conflicts(
    risk_item: Dict[str, Any],
    raw_level: str,
    signal_date: str,
) -> List[str]:
    """P1：检查 is_ai_event / credibility / relation 与有效风险等级的语义冲突。"""
    if raw_level not in _ACTIONABLE_LEVELS:
        return []

    conflicts: List[str] = []

    if "is_ai_event" in risk_item and risk_item.get("is_ai_event") is False:
        conflicts.append(
            f"{signal_date}: 语义冲突（is_ai_event=False 但 risk_level={raw_level!r}），保守降级为 unknown"
        )

    cred = risk_item.get("credibility")
    if isinstance(cred, dict):
        if cred.get("abstained") is True:
            conflicts.append(
                f"{signal_date}: 语义冲突（credibility.abstained=True 但 risk_level={raw_level!r}），保守降级为 unknown"
            )
        if cred.get("evidence_verified") is False:
            conflicts.append(
                f"{signal_date}: 语义冲突（credibility.evidence_verified=False 但 risk_level={raw_level!r}），保守降级为 unknown"
            )

    rel = risk_item.get("relation") if risk_item.get("relation") is not None else risk_item.get("company_relation")
    if isinstance(rel, str) and rel.strip().lower() == "unrelated":
        conflicts.append(
            f"{signal_date}: 语义冲突（relation='unrelated' 但 risk_level={raw_level!r}），保守降级为 unknown"
        )

    return conflicts


def validate_risk_record(
    risk_item: Optional[Dict[str, Any]],
    *,
    expected_symbol: str,
    signal_date: str,
    feature_as_of: pd.Timestamp,
    expected_data_mode: str = "replay",
    trusted_member_a_runtime: bool = False,
    trusted_input_news_pit_ok: bool = False,
) -> Dict[str, Any]:
    """统一风险结果校验器（单日历史决策与历史回测共用）。

    安全边界：
      - 绝不读取或信任风险字典中的 `_runtime_audit` 字段；
      - `trusted_member_a_runtime` 与 `trusted_input_news_pit_ok` 仅由程序内部真实成员 A 调用路径显式传入；
      - 顶层、evidence 与 evidence_sources 的全部时间字段均独立验证并保守取最晚合法可用时间；
      - 同时核对交易层输入审计与成员 A pit_audit 过滤计数，确保无时间违规漏网。
    """
    sym = expected_symbol.upper()
    mode = str(expected_data_mode or "replay").strip().lower()

    if risk_item is None:
        return to_json_safe(
            {
                "category": "uncovered",
                "raw_status": "uncovered",
                "effective_status": "uncovered",
                "raw_risk_level": "unknown",
                "effective_risk_level": "unknown",
                "usable_for_trading": False,
                "pit_passed": True,
                "time_violation": False,
                "formal_source_verified": False,
                "effective_available_at": None,
                "time_proof_limitations": [f"{signal_date}: 缺少该日风险评估记录（未覆盖）"],
                "time_violations": [],
                "violations": [],
                "raw_risk_item": None,
                "adopted_risk_item": {
                    "status": "uncovered",
                    "risk_level": "unknown",
                    "symbol": sym,
                    "analysis_date": signal_date,
                    "data_mode": mode,
                    "assessment": "该交易日无风险评估记录（uncovered），保守保持基础决策。",
                },
            }
        )

    if not isinstance(risk_item, dict):
        msg = f"{signal_date}: 风险分析返回非字典类型 ({type(risk_item).__name__})"
        return to_json_safe(
            {
                "category": "validation_rejected",
                "raw_status": "error",
                "effective_status": "rejected",
                "raw_risk_level": "unknown",
                "effective_risk_level": "unknown",
                "usable_for_trading": False,
                "pit_passed": False,
                "time_violation": False,
                "formal_source_verified": False,
                "effective_available_at": None,
                "time_proof_limitations": [],
                "time_violations": [],
                "violations": [msg],
                "raw_risk_item": str(risk_item),
                "adopted_risk_item": {
                    "status": "rejected",
                    "risk_level": "unknown",
                    "symbol": sym,
                    "analysis_date": signal_date,
                    "data_mode": mode,
                    "assessment": msg,
                },
            }
        )

    raw_status = str(risk_item.get("status") or "ok").strip().lower()
    raw_level = normalize_risk_level(risk_item.get("risk_level", "unknown"))
    violations: List[str] = []
    time_violations: List[str] = []
    time_limitations: List[str] = []
    has_time_violation = False

    # 严格按调用路径认证来源，绝不信任字典中任何 _runtime_audit 键
    is_real_member_a_runtime = bool(trusted_member_a_runtime)
    adapter_news_pit_ok = bool(trusted_member_a_runtime and trusted_input_news_pit_ok)

    # 0a. 检查交易层输入新闻时间审计是否失败
    input_news_audit = risk_item.get("input_news_timing_audit")
    if isinstance(input_news_audit, dict) and input_news_audit.get("all_verified") is False:
        adapter_news_pit_ok = False
        has_time_violation = True
        for r in input_news_audit.get("reasons") or ["输入新闻时间校验未通过"]:
            msg = f"{signal_date}: 输入新闻时间审计失败 - {r}"
            violations.append(msg)
            time_violations.append(msg)

    # 0b. P1：对照成员 A pit_audit 中的接受数、过滤数与过滤原因，防止任何漏网的时间违规
    ma_filter_violations = _check_member_a_pit_filter_violations(risk_item, signal_date)
    if ma_filter_violations:
        adapter_news_pit_ok = False
        has_time_violation = True
        for m in ma_filter_violations:
            if m not in violations:
                violations.append(m)
            if m not in time_violations:
                time_violations.append(m)

    # 1. 元数据一致性校验：symbol / analysis_date / data_mode
    rec_sym = risk_item.get("symbol") or risk_item.get("ticker")
    if rec_sym is not None and str(rec_sym).strip():
        if str(rec_sym).strip().upper() != sym:
            violations.append(
                f"{signal_date}: 风险记录 symbol={rec_sym!r} 与当前标的 {sym} 不一致"
            )

    rec_date = risk_item.get("analysis_date")
    if rec_date is not None and str(rec_date).strip():
        if str(rec_date).strip()[:10] != signal_date:
            violations.append(
                f"{signal_date}: 风险记录 analysis_date={rec_date!r} 与当前分析日期 {signal_date} 不一致"
            )

    rec_mode = risk_item.get("data_mode")
    rec_method = str(risk_item.get("method") or "").strip().lower()
    if mode == "replay":
        if rec_mode is not None and str(rec_mode).strip().lower() != "replay":
            violations.append(
                f"{signal_date}: replay 模式下禁止混入 data_mode={rec_mode!r} 的风险记录"
            )
        if rec_method in _NON_REPLAY_METHODS:
            violations.append(
                f"{signal_date}: replay 模式下禁止混入 method={rec_method!r} 的模拟/错误风险记录"
            )

    # 2. 先独立校验 evidence_sources 与 evidence 内各条目的时间与来源，收集聚合审计统计
    valid_timestamps: List[pd.Timestamp] = []
    verified_exact_source_found = False
    verified_exact_source_dates: set[str] = set()
    verified_source_precisions: set[str] = set()
    verified_source_utcs: List[pd.Timestamp] = []
    verified_source_known_dates: List[str] = []
    verified_sources_by_id: Dict[str, List[Dict[str, Any]]] = {}
    verified_ev_precisions: set[str] = set()
    verified_ev_utcs: List[pd.Timestamp] = []
    verified_ev_known_dates: List[str] = []

    top_tp_norm = (
        str(risk_item.get("time_precision") or "").strip().lower()
        if risk_item.get("time_precision") is not None
        else None
    )

    raw_evidence_sources = risk_item.get("evidence_sources")
    has_nonempty_evidence_sources = isinstance(raw_evidence_sources, list) and len(raw_evidence_sources) > 0
    if raw_evidence_sources is not None:
        if not isinstance(raw_evidence_sources, list):
            msg = f"{signal_date}: evidence_sources 必须为列表类型"
            violations.append(msg)
            time_violations.append(msg)
            has_time_violation = True
        else:
            for idx, src_item in enumerate(raw_evidence_sources):
                if not isinstance(src_item, dict) or len(src_item) == 0:
                    msg = f"{signal_date}: evidence_sources[{idx}] 为空对象或非字典"
                    violations.append(msg)
                    time_violations.append(msg)
                    has_time_violation = True
                    continue
                src_has_id = _has_traceable_source_id(src_item)
                if not src_has_id:
                    msg = (
                        f"{signal_date}: evidence_sources[{idx}] 缺少可追溯来源标识"
                        "（需至少包含 news_id / id / url / source / event_id 之一）"
                    )
                    violations.append(msg)
                    time_violations.append(msg)
                    has_time_violation = True
                src_grp = validate_time_fields_group(
                    src_item,
                    prefix=f"evidence_sources[{idx}].",
                    signal_date=signal_date,
                    feature_as_of=feature_as_of,
                    source_verified_for_exact_same_day=src_has_id,
                )
                if not src_grp["ok"]:
                    has_time_violation = True
                    for m in src_grp["violations"]:
                        full_m = f"{signal_date}: {m}"
                        violations.append(full_m)
                        time_violations.append(full_m)
                elif src_grp["present_count"] == 0 or src_grp["effective_ts"] is None:
                    has_time_violation = True
                    msg = f"{signal_date}: evidence_sources[{idx}] 缺少有效时间证明（known_at / available_at / available_at_utc）"
                    violations.append(msg)
                    time_violations.append(msg)
                elif src_has_id:
                    valid_timestamps.append(src_grp["effective_ts"])
                    verified_source_utcs.append(src_grp["effective_ts"])
                    if src_grp["inferred_precision"]:
                        verified_source_precisions.add(src_grp["inferred_precision"])
                    if src_grp["known_date_summary"]:
                        verified_source_known_dates.append(src_grp["known_date_summary"])
                    src_nid = str(src_item.get("news_id") or src_item.get("id") or "").strip()
                    if src_nid:
                        verified_sources_by_id.setdefault(src_nid, []).append(src_item)
                    if src_grp["has_exact_utc"]:
                        verified_exact_source_found = True
                        verified_exact_source_dates.update(_exact_ts_calendar_dates(src_grp["effective_ts"]))

    require_ev_time_or_unique_source = top_tp_norm == "mixed" or raw_evidence_sources is not None
    raw_evidence = risk_item.get("evidence")
    if isinstance(raw_evidence, list) and len(raw_evidence) > 0:
        for idx, ev in enumerate(raw_evidence):
            if not isinstance(ev, dict):
                continue
            ev_has_id = _has_traceable_source_id(ev)
            ev_grp = validate_time_fields_group(
                ev,
                prefix=f"evidence[{idx}].",
                signal_date=signal_date,
                feature_as_of=feature_as_of,
                source_verified_for_exact_same_day=ev_has_id,
            )
            if not ev_grp["ok"]:
                has_time_violation = True
                for m in ev_grp["violations"]:
                    full_m = f"{signal_date}: {m}"
                    violations.append(full_m)
                    time_violations.append(full_m)
            else:
                ev_has_own_time = ev_grp["present_count"] > 0 and ev_grp["effective_ts"] is not None
                if require_ev_time_or_unique_source and not ev_has_own_time:
                    # 证据缺少独立时间字段时，仅允许通过明确、唯一、一致的 news_id 关联到已验证 evidence_sources
                    ev_nid = str(ev.get("news_id") or ev.get("id") or "").strip()
                    matched_srcs = verified_sources_by_id.get(ev_nid, []) if ev_nid else []
                    if len(matched_srcs) != 1:
                        has_time_violation = True
                        msg = (
                            f"{signal_date}: evidence[{idx}] 缺少独立时间证明且无法通过 news_id={ev_nid!r} "
                            "唯一关联到已验证 evidence_sources（禁止无关证据借用其他来源时间证明）"
                        )
                        violations.append(msg)
                        time_violations.append(msg)
                        continue
                    matched_src = matched_srcs[0]
                    ev_src_name = str(ev.get("source") or "").strip().lower()
                    ms_src_name = str(matched_src.get("source") or "").strip().lower()
                    ev_url = str(ev.get("url") or "").strip()
                    ms_url = str(matched_src.get("url") or "").strip()
                    if (ev_src_name and ms_src_name and ev_src_name != ms_src_name) or (
                        ev_url and ms_url and ev_url != ms_url
                    ):
                        has_time_violation = True
                        msg = (
                            f"{signal_date}: evidence[{idx}] 与关联 evidence_sources(news_id={ev_nid!r}) "
                            "的 source/url 不一致，禁止借用该来源时间证明"
                        )
                        violations.append(msg)
                        time_violations.append(msg)
                        continue

                if ev_grp["effective_ts"] is not None:
                    valid_timestamps.append(ev_grp["effective_ts"])
                    verified_ev_utcs.append(ev_grp["effective_ts"])
                if ev_grp["inferred_precision"]:
                    verified_ev_precisions.add(ev_grp["inferred_precision"])
                if ev_grp["known_date_summary"]:
                    verified_ev_known_dates.append(ev_grp["known_date_summary"])
                if ev_has_id and ev_grp["has_exact_utc"]:
                    verified_exact_source_found = True
                    if ev_grp["effective_ts"] is not None:
                        verified_exact_source_dates.update(_exact_ts_calendar_dates(ev_grp["effective_ts"]))

    # 3. 独立校验顶层全部时间字段（区分 P0-1 合法零新闻 missing、P0-2 合法 mixed 与常规 exact_utc/date_only）

    if top_tp_norm == "missing" and _is_valid_zero_news_missing_abstention(
        risk_item,
        raw_status=raw_status,
        raw_level=raw_level,
        signal_date=signal_date,
        trusted_member_a_runtime=is_real_member_a_runtime,
        trusted_input_news_pit_ok=adapter_news_pit_ok,
        existing_violations=violations,
    ):
        # 严格满足全部 12 项条件的真实无新闻正常弃权：保留原始 missing 精度，不计为时间违规
        pass
    elif top_tp_norm == "mixed":
        # P0-2：基于全部已验证证据/来源的真实聚合语义核验 mixed 顶层时间（严禁直接白名单放行）
        agg_precisions = verified_source_precisions if has_nonempty_evidence_sources else verified_ev_precisions
        agg_utcs = verified_source_utcs if has_nonempty_evidence_sources else verified_ev_utcs
        agg_known_dates = verified_source_known_dates if has_nonempty_evidence_sources else verified_ev_known_dates
        mixed_ok, mixed_eff_ts, mixed_violations = _validate_mixed_top_level_time(
            risk_item,
            signal_date=signal_date,
            feature_as_of=feature_as_of,
            verified_precisions=agg_precisions,
            verified_item_utcs=agg_utcs,
            verified_item_known_dates=agg_known_dates,
            verified_exact_source_dates=verified_exact_source_dates,
            has_evidence_sources=has_nonempty_evidence_sources,
        )
        if not mixed_ok:
            has_time_violation = True
            for m in mixed_violations:
                full_m = f"{signal_date}: {m}"
                violations.append(full_m)
                time_violations.append(full_m)
        elif mixed_eff_ts is not None:
            valid_timestamps.append(mixed_eff_ts)
    else:
        # 常规单精度校验：同日纯日期 known_at 仅当已有经验证的 exact_utc 证据来源支撑时才允许使用精确时间
        top_source_ok = verified_exact_source_found
        top_grp = validate_time_fields_group(
            risk_item,
            prefix="",
            signal_date=signal_date,
            feature_as_of=feature_as_of,
            source_verified_for_exact_same_day=top_source_ok,
        )
        if not top_grp["ok"]:
            has_time_violation = True
            for m in top_grp["violations"]:
                full_m = f"{signal_date}: {m}"
                violations.append(full_m)
                time_violations.append(full_m)
        elif top_grp["effective_ts"] is not None:
            valid_timestamps.append(top_grp["effective_ts"])

    # 保守选取全部合法时间字段（顶层 + evidence + evidence_sources）中的最晚可用时间
    effective_available_at = max(valid_timestamps) if valid_timestamps else None

    # 4. 状态与等级冲突检查
    if raw_status == "abstained":
        if raw_level in _ACTIONABLE_LEVELS:
            violations.append(
                f"{signal_date}: 状态与风险等级冲突（status='abstained' 但 risk_level={raw_level!r}），保守降级为 unknown"
            )
        adopted = {
            **risk_item,
            "status": "abstained",
            "risk_level": "unknown",
            "validation_passed": len(violations) == 0,
            "validation_violations": violations,
        }
        return to_json_safe(
            {
                "category": "validation_rejected" if violations else "abstained",
                "raw_status": raw_status,
                "effective_status": "abstained",
                "raw_risk_level": raw_level,
                "effective_risk_level": "unknown",
                "usable_for_trading": False,
                "pit_passed": len(violations) == 0,
                "time_violation": has_time_violation,
                "formal_source_verified": is_real_member_a_runtime and adapter_news_pit_ok and len(violations) == 0,
                "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
                "time_proof_limitations": time_limitations,
                "time_violations": time_violations,
                "violations": violations,
                "raw_risk_item": risk_item,
                "adopted_risk_item": adopted,
            }
        )

    if raw_status in ("unavailable", "error"):
        if raw_level in _ACTIONABLE_LEVELS:
            violations.append(
                f"{signal_date}: 状态与风险等级冲突（status={raw_status!r} 但 risk_level={raw_level!r}），保守降级为 unknown"
            )
        adopted = {
            **risk_item,
            "status": raw_status,
            "risk_level": "unknown",
            "validation_passed": len(violations) == 0,
            "validation_violations": violations,
        }
        return to_json_safe(
            {
                "category": "validation_rejected" if violations else "unavailable_or_error",
                "raw_status": raw_status,
                "effective_status": raw_status,
                "raw_risk_level": raw_level,
                "effective_risk_level": "unknown",
                "usable_for_trading": False,
                "pit_passed": len(violations) == 0,
                "time_violation": has_time_violation,
                "formal_source_verified": False,
                "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
                "time_proof_limitations": time_limitations,
                "time_violations": time_violations,
                "violations": violations,
                "raw_risk_item": risk_item,
                "adopted_risk_item": adopted,
            }
        )

    if raw_status not in ("ok", "degraded"):
        violations.append(f"{signal_date}: 非法风险状态 status={raw_status!r}")

    # 5. P1：事件状态与可信性语义一致性检查
    semantic_conflicts = _check_semantic_conflicts(risk_item, raw_level, signal_date)
    if semantic_conflicts:
        violations.extend(semantic_conflicts)

    if violations:
        adopted = {
            **risk_item,
            "status": "rejected",
            "risk_level": "unknown",
            "validation_passed": False,
            "validation_violations": violations,
        }
        return to_json_safe(
            {
                "category": "validation_rejected",
                "raw_status": raw_status,
                "effective_status": "rejected",
                "raw_risk_level": raw_level,
                "effective_risk_level": "unknown",
                "usable_for_trading": False,
                "pit_passed": False,
                "time_violation": has_time_violation,
                "formal_source_verified": False,
                "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
                "time_proof_limitations": time_limitations,
                "time_violations": time_violations,
                "violations": violations,
                "raw_risk_item": risk_item,
                "adopted_risk_item": adopted,
            }
        )

    # 6. 合法 unknown 或 none
    if raw_level == "unknown":
        return to_json_safe(
            {
                "category": "unknown",
                "raw_status": raw_status,
                "effective_status": raw_status,
                "raw_risk_level": "unknown",
                "effective_risk_level": "unknown",
                "usable_for_trading": False,
                "pit_passed": True,
                "time_violation": False,
                "formal_source_verified": is_real_member_a_runtime and adapter_news_pit_ok,
                "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
                "time_proof_limitations": time_limitations,
                "time_violations": [],
                "violations": [],
                "raw_risk_item": risk_item,
                "adopted_risk_item": risk_item,
            }
        )

    if raw_level == "none":
        return to_json_safe(
            {
                "category": "valid_none",
                "raw_status": raw_status,
                "effective_status": raw_status,
                "raw_risk_level": "none",
                "effective_risk_level": "none",
                "usable_for_trading": True,
                "pit_passed": True,
                "time_violation": False,
                "formal_source_verified": is_real_member_a_runtime and adapter_news_pit_ok,
                "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
                "time_proof_limitations": time_limitations,
                "time_violations": [],
                "violations": [],
                "raw_risk_item": risk_item,
                "adopted_risk_item": risk_item,
            }
        )

    # 7. Actionable 风险（low/medium/high/critical）：实质性证据 + 时间证明
    ev_ok, ev_violations, ev_time_violations, _ = validate_evidence_items(
        raw_evidence, signal_date=signal_date, feature_as_of=feature_as_of
    )
    if not ev_ok:
        for v in ev_violations:
            full_v = f"{signal_date}: {v}"
            if full_v not in violations:
                violations.append(full_v)
        if ev_time_violations:
            has_time_violation = True
            for v in ev_time_violations:
                full_v = f"{signal_date}: {v}"
                if full_v not in time_violations:
                    time_violations.append(full_v)

    pit_audit_complete, pit_audit_missing = _has_complete_member_a_pit_audit(risk_item, signal_date)

    has_direct_time_proof = effective_available_at is not None
    has_verified_runtime_pit_proof = is_real_member_a_runtime and adapter_news_pit_ok and pit_audit_complete

    if not has_direct_time_proof and not has_verified_runtime_pit_proof:
        has_time_violation = True
        if pit_audit_complete and not is_real_member_a_runtime:
            t_msg = (
                f"{signal_date}: 风险等级={raw_level} 缺少可验证的 known_at/available_at/available_at_utc 时间戳，"
                "且非程序内部真实成员 A 运行时调用路径（不能仅凭 pit_audit 字段认定时间边界有效）"
            )
        else:
            detail = "; ".join(pit_audit_missing) if pit_audit_missing else "缺少合法带时区时间戳"
            t_msg = f"{signal_date}: 风险等级={raw_level} 缺少有效时间证明（{detail}），禁止参与交易调整"
        violations.append(t_msg)
        time_violations.append(t_msg)
    elif has_verified_runtime_pit_proof and not has_direct_time_proof:
        time_limitations.append(
            f"{signal_date}: 成员 A 真实输出依赖输入新闻 PIT 截断与 pit_audit，未在输出顶层显式提供事件级精确时间戳。"
        )

    if violations:
        adopted = {
            **risk_item,
            "status": "rejected",
            "risk_level": "unknown",
            "validation_passed": False,
            "validation_violations": violations,
        }
        return to_json_safe(
            {
                "category": "validation_rejected",
                "raw_status": raw_status,
                "effective_status": "rejected",
                "raw_risk_level": raw_level,
                "effective_risk_level": "unknown",
                "usable_for_trading": False,
                "pit_passed": False,
                "time_violation": has_time_violation,
                "formal_source_verified": False,
                "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
                "time_proof_limitations": time_limitations,
                "time_violations": time_violations,
                "violations": violations,
                "raw_risk_item": risk_item,
                "adopted_risk_item": adopted,
            }
        )

    return to_json_safe(
        {
            "category": "valid_actionable",
            "raw_status": raw_status,
            "effective_status": raw_status,
            "raw_risk_level": raw_level,
            "effective_risk_level": raw_level,
            "usable_for_trading": True,
            "pit_passed": True,
            "time_violation": False,
            "formal_source_verified": is_real_member_a_runtime and adapter_news_pit_ok and pit_audit_complete,
            "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
            "time_proof_limitations": time_limitations,
            "time_violations": [],
            "violations": [],
            "raw_risk_item": risk_item,
            "adopted_risk_item": risk_item,
        }
    )
