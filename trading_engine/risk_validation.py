"""T6.4 统一 AI 安全风险验证、精确 UTC 时间兼容与多字段冲突校验模块。

单日历史决策（replay.py）与三组对照回测（backtest.py）共用此模块：
  1. 元数据一致性校验：symbol、analysis_date、data_mode 必须与当前请求一致（replay 严禁混入 mock）。
  2. 统一严格时间校验（顶层、evidence、evidence_sources、输入新闻均独立校验）：
     - 统一处理 known_at、available_at、available_at_utc、time_precision；
     - 拒绝未来时间（> 收盘截断时刻）、非法格式（如 2025/05/28）、缺失时间、无时区精确时间
       （naive timestamp，必须带 Z 或 ±HH:MM）及互相矛盾的时间证明；
     - 保守选取所有合法时间字段中的最晚可用时间；
     - 严禁放宽同日纯日期限制：仅当日期精度 known_at 是已验证精确 UTC 时间戳的对应日期表示
       （UTC 或美东交易所日历日），且 time_precision 非 date_only、来源与精确时间均经验证时，
       才允许使用该精确 UTC 时间完成当日盘前/收盘边界校验。
  3. 语义一致性校验（P1）：
     - status="abstained"/"unavailable"/"error" 与有效风险等级冲突 -> 降级 unknown；
     - is_ai_event=False / credibility.abstained=True / credibility.evidence_verified=False /
       relation="unrelated" 与有效风险等级冲突 -> 降级 unknown。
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
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:?\d{2})$"
)
_ISO_DATETIME_NAIVE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$"
)

_ACTIONABLE_LEVELS = ("low", "medium", "high", "critical")
_NON_REPLAY_METHODS = frozenset(("mock", "preset_scenario", "validation_error", "simulated"))
_TIME_FIELDS = ("known_at", "available_at", "available_at_utc")
_VALID_TIME_PRECISIONS = frozenset(("exact_utc", "date_only"))


def _exact_ts_calendar_dates(ts_utc: pd.Timestamp) -> set[str]:
    """返回精确 UTC 时间戳对应的 UTC 与美东交易所日历日期集合。"""
    utc_date = ts_utc.date().isoformat()
    try:
        et_date = ts_utc.tz_convert("America/New_York").date().isoformat()
    except Exception:
        et_date = utc_date
    return {utc_date, et_date}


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

    try:
        ts = pd.Timestamp(text)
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
        ts = pd.Timestamp(date_str).tz_localize("UTC") + pd.Timedelta(hours=23, minutes=59, seconds=59)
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
    """统一校验对象上的全部可用时间字段（known_at / available_at / available_at_utc / time_precision）。

    核心原则：
      1. 逐一检查所有已提供的时间字段，绝不短路或忽略任何冲突字段；
      2. 拒绝未来时间、非法格式、无时区精确时间与跨字段矛盾证明；
      3. 同日纯日期 known_at 仅当其为已验证精确 UTC 时间戳的对应日历日期、
         time_precision 非 date_only 且来源已验证时，方允许使用该精确 UTC 时间通过校验；
      4. 保守选取全部合法时间字段中的最晚可用时间。
    """
    violations: List[str] = []
    exact_ts: Dict[str, pd.Timestamp] = {}
    date_only_vals: Dict[str, str] = {}

    raw_tp = obj.get("time_precision")
    tp_norm: Optional[str] = None
    if raw_tp is not None:
        tp_norm = str(raw_tp).strip().lower()
        if not tp_norm or tp_norm not in _VALID_TIME_PRECISIONS:
            violations.append(
                f"{prefix}time_precision={raw_tp!r} 非法或未通过时间核验（仅允许 exact_utc / date_only）"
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

    # 2. 精确时间字段内部冲突检查：available_at 与 available_at_utc 指向同一可用时刻，不得矛盾
    if "available_at" in exact_ts and "available_at_utc" in exact_ts:
        delta_sec = abs((exact_ts["available_at"] - exact_ts["available_at_utc"]).total_seconds())
        if delta_sec > 1.0:
            violations.append(
                f"{prefix}时间证明冲突：available_at={exact_ts['available_at'].isoformat()} "
                f"与 available_at_utc={exact_ts['available_at_utc'].isoformat()} 不一致"
            )

    # 3. 处理纯日期字段（严禁放宽无精确 UTC 支撑的同日纯日期）
    resolved_timestamps: List[pd.Timestamp] = list(exact_ts.values())
    anchor_exact_ts = exact_ts.get("available_at_utc") or exact_ts.get("available_at")

    for field, d_str in date_only_vals.items():
        if field == "known_at":
            if anchor_exact_ts is not None:
                # 无论是否同日，日期精度 known_at 都必须与精确 UTC 时间的日历日对应（UTC 或美东日）
                anchor_dates = _exact_ts_calendar_dates(anchor_exact_ts)
                if d_str not in anchor_dates:
                    violations.append(
                        f"{prefix}时间证明冲突：known_at={d_str} 与精确 UTC 时间 "
                        f"{anchor_exact_ts.isoformat()} 对应日期集合 {sorted(anchor_dates)} 不一致"
                    )
                    continue

                if d_str == signal_date:
                    # 同日日期精度 known_at 仅在非 date_only 且来源与精确时间均验证时才允许使用精确时间
                    if tp_norm == "date_only":
                        violations.append(
                            f"{prefix}known_at={d_str} 标记为 time_precision='date_only' 且与分析日同日，"
                            "禁止按当日盘前可用放行"
                        )
                    elif not source_verified_for_exact_same_day:
                        violations.append(
                            f"{prefix}known_at={d_str} 虽含精确 UTC 时间但缺少已验证证据来源，拒绝同日放行"
                        )
                    # 已通过精确 UTC 与来源核验，不叠加纯日期 23:59:59，以 anchor_exact_ts 为准
                else:
                    # 严格早于分析日的 known_at，与精确 UTC 日期一致，直接使用 anchor_exact_ts
                    pass
            else:
                # 无精确 UTC 支撑的纯日期 known_at
                if d_str == signal_date:
                    violations.append(
                        f"{prefix}known_at={d_str} 仅为日期精度且与分析日 {signal_date} 同日，不能默认认为当天收盘前已知"
                    )
                else:
                    resolved_timestamps.append(
                        pd.Timestamp(d_str).tz_localize("UTC") + pd.Timedelta(hours=23, minutes=59, seconds=59)
                    )
        else:
            # available_at 为纯日期：绝不放宽同日纯日期；若同时有 exact available_at_utc 亦校验日期一致性
            if d_str == signal_date:
                violations.append(
                    f"{prefix}{field}={d_str} 仅为日期精度且与分析日 {signal_date} 同日，不能默认认为当天收盘前已知"
                )
            else:
                if "available_at_utc" in exact_ts:
                    anchor_dates = _exact_ts_calendar_dates(exact_ts["available_at_utc"])
                    if d_str not in anchor_dates:
                        violations.append(
                            f"{prefix}时间证明冲突：{field}={d_str} 与 available_at_utc="
                            f"{exact_ts['available_at_utc'].isoformat()} 对应日期不一致"
                        )
                        continue
                resolved_timestamps.append(
                    pd.Timestamp(d_str).tz_localize("UTC") + pd.Timedelta(hours=23, minutes=59, seconds=59)
                )

    effective_ts = max(resolved_timestamps) if (resolved_timestamps and not violations) else None
    has_exact_utc = bool(exact_ts) and tp_norm != "date_only" and not violations

    return {
        "present_count": present_count,
        "ok": len(violations) == 0,
        "violations": violations,
        "effective_ts": effective_ts,
        "has_exact_utc": has_exact_utc,
        "time_precision": tp_norm,
    }


def audit_input_news_timing(
    news_items: Sequence[Dict[str, Any]],
    *,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Dict[str, Any]:
    """严格审计输入给成员 A 的每条新闻的全部时间字段（known_at / available_at / available_at_utc / time_precision）。

    规则：
      - 三个时间字段全部缺失时，拒绝该条新闻并不得标记为已验证；
      - 多个时间字段同时存在时分别严格校验并检查冲突，保守取最晚合法可用时间；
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

        # 输入新闻本身含可追溯标识（id / source / url）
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
    """核验原文证据列表是否具备实质内容、可追溯来源，且证据内全部时间字段独立验证通过。

    返回:
        (has_valid_evidence, all_violations, time_violations, valid_evidence_count)
    """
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

        # 独立验证证据条目的全部时间字段（known_at / available_at / available_at_utc / time_precision）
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
    elif credibility.get("abstained") is True:
        reasons.append("credibility.abstained=True 表示分析已弃权")

    method = str(risk_item.get("method") or "").strip().lower()
    if not method or method in _NON_REPLAY_METHODS:
        reasons.append(f"method={method!r} 非真实离线/在线分析方法")

    return len(reasons) == 0, reasons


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
      - 顶层、evidence 与 evidence_sources 的全部时间字段均独立验证并保守取最晚合法可用时间。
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

    # 0. 检查输入新闻时间审计是否失败
    input_news_audit = risk_item.get("input_news_timing_audit")
    if isinstance(input_news_audit, dict) and input_news_audit.get("all_verified") is False:
        adapter_news_pit_ok = False
        has_time_violation = True
        for r in input_news_audit.get("reasons") or ["输入新闻时间校验未通过"]:
            msg = f"{signal_date}: 输入新闻时间审计失败 - {r}"
            violations.append(msg)
            time_violations.append(msg)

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

    # 2. 先独立校验 evidence_sources 与 evidence 内各条目的时间与来源，供顶层同日精确时间验证使用
    valid_timestamps: List[pd.Timestamp] = []
    verified_exact_source_found = False

    raw_evidence_sources = risk_item.get("evidence_sources")
    if raw_evidence_sources is not None:
        if not isinstance(raw_evidence_sources, list):
            msg = f"{signal_date}: evidence_sources 必须为列表类型"
            violations.append(msg)
            time_violations.append(msg)
            has_time_violation = True
        else:
            for idx, src_item in enumerate(raw_evidence_sources):
                if not isinstance(src_item, dict):
                    msg = f"{signal_date}: evidence_sources[{idx}] 非字典对象"
                    violations.append(msg)
                    time_violations.append(msg)
                    has_time_violation = True
                    continue
                src_has_id = _has_traceable_source_id(src_item)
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
                else:
                    if src_grp["effective_ts"] is not None:
                        valid_timestamps.append(src_grp["effective_ts"])
                    if src_has_id and src_grp["has_exact_utc"]:
                        verified_exact_source_found = True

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
                if ev_grp["effective_ts"] is not None:
                    valid_timestamps.append(ev_grp["effective_ts"])
                if ev_has_id and ev_grp["has_exact_utc"]:
                    verified_exact_source_found = True

    # 3. 独立校验顶层全部时间字段（known_at / available_at / available_at_utc / time_precision）
    # 同日纯日期 known_at 仅当已有经验证的 exact_utc 证据来源（evidence / evidence_sources）支撑时才允许使用精确时间，
    # 绝不因适配层自动填充的顶层 source 标签（如 injected_override）放行无来源的同日记录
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
