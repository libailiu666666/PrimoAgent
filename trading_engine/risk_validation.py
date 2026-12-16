"""T6.3 统一 AI 安全风险验证、输入新闻时间审计与语义一致性校验模块。

单日历史决策（replay.py）与三组对照回测（backtest.py）共用此模块：
  1. 元数据一致性校验：symbol、analysis_date、data_mode 必须与当前请求一致（replay 严禁混入 mock）。
  2. 严格时间格式与双时间保守校验（known_at 与 available_at）：
     - 仅接受约定格式：YYYY-MM-DD（纯日期必须严格早于分析日）或标准 ISO-8601 时间戳；
       直接拒绝 "2025/05/28" 等非标准格式；
     - known_at 与 available_at 均存在时分别验证并取较晚者作为保守可用时间；
     - 输入新闻时间全部缺失不得标记为已验证，不可产生正式风险干预。
  3. 语义一致性校验（P1）：
     - status="abstained"/"unavailable"/"error" 与有效风险等级冲突 -> 降级 unknown；
     - is_ai_event=False 与有效风险等级冲突 -> 降级 unknown；
     - credibility.abstained=True 或 credibility.evidence_verified=False 或 relation="unrelated"
       与有效风险等级冲突 -> 降级 unknown。
  4. 正式科研来源资格（P0-1）：
     - 仅由调用路径显式传入 trusted_member_a_runtime=True（绝不信任外部字典中的 _runtime_audit）。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from .schemas import normalize_risk_level, to_json_safe

# 仅允许两种约定时间格式：纯 ISO 日期 YYYY-MM-DD，或标准 ISO-8601 日期时间
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$"
)

_ACTIONABLE_LEVELS = ("low", "medium", "high", "critical")
_NON_REPLAY_METHODS = frozenset(("mock", "preset_scenario", "validation_error", "simulated"))


def parse_and_validate_timestamp(
    raw_value: Any,
    *,
    field_name: str,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Tuple[bool, Optional[pd.Timestamp], Optional[str], Optional[str]]:
    """严格按约定格式校验单个时间字段（known_at 或 available_at）。

    约定格式：
      - 纯日期 `YYYY-MM-DD`：必须严格早于 `signal_date`（同日仅日期精度拒绝，未来日期拒绝）
      - 标准 ISO-8601 时间戳：必须可解析且 <= `feature_as_of`
      - 任何非标准格式（如 "2025/05/28"、"2025.05.28"、"invalid"）直接拒绝
    """
    if raw_value is None:
        return False, None, f"missing_{field_name}", f"{field_name} 缺失"

    if isinstance(raw_value, str):
        text = raw_value.strip()
        if not text:
            return False, None, f"missing_{field_name}", f"{field_name} 为空字符串"

        if _DATE_ONLY_RE.match(text):
            try:
                parsed = pd.Timestamp(text)
            except Exception:
                return False, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 非有效日历日期"
            if pd.isna(parsed):
                return False, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 解析为 NaT"
            if text > signal_date:
                return False, None, f"future_{field_name}", f"{field_name}={text} 晚于分析日期 {signal_date}"
            if text == signal_date:
                return (
                    False,
                    None,
                    f"date_only_same_day_{field_name}",
                    f"{field_name}={text} 仅为日期精度且与分析日 {signal_date} 同日，不能默认认为当天收盘前已知",
                )
            ts = parsed.tz_localize("UTC") + pd.Timedelta(hours=23, minutes=59, seconds=59)
            return True, ts, None, None

        if not _ISO_DATETIME_RE.match(text):
            return (
                False,
                None,
                f"nonstandard_format_{field_name}",
                f"{field_name}={raw_value!r} 非约定 ISO 日期/时间戳格式（要求 YYYY-MM-DD 或 ISO-8601 时间戳）",
            )

        try:
            ts = pd.Timestamp(text)
        except Exception:
            return False, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 无法解析为合法时间戳"
        if pd.isna(ts):
            return False, None, f"invalid_{field_name}", f"{field_name}={raw_value!r} 解析为 NaT"
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        else:
            ts = ts.tz_convert("UTC")
        if ts > feature_as_of:
            return (
                False,
                ts,
                f"future_{field_name}",
                f"{field_name}={ts.isoformat()} 晚于分析日收盘 {feature_as_of.isoformat()}",
            )
        return True, ts, None, None

    if isinstance(raw_value, pd.Timestamp):
        if pd.isna(raw_value):
            return False, None, f"invalid_{field_name}", f"{field_name} 为 NaT"
        ts = raw_value.tz_localize("UTC") if raw_value.tzinfo is None else raw_value.tz_convert("UTC")
        if ts > feature_as_of:
            return (
                False,
                ts,
                f"future_{field_name}",
                f"{field_name}={ts.isoformat()} 晚于分析日收盘 {feature_as_of.isoformat()}",
            )
        return True, ts, None, None

    return False, None, f"invalid_{field_name}", f"{field_name} 类型非法 ({type(raw_value).__name__})"


def audit_input_news_timing(
    news_items: Sequence[Dict[str, Any]],
    *,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Dict[str, Any]:
    """严格审计输入给成员 A 的每条新闻的时间字段（P0-2）。

    规则：
      - available_at 与 known_at 均存在时，分别严格校验，并取较晚者作为保守可用时间；
      - 两个时间字段全部缺失时，拒绝该条新闻并不得标记为已验证；
      - 纯日期仅允许严格早于 signal_date；非标准格式（如 2025/05/28）直接拒绝；
      - 任一条未通过验证的新闻均从 verified_news 中剔除，不得产生正式风险干预。
    """
    verified_news: List[Dict[str, Any]] = []
    rejected_reasons: List[str] = []

    for idx, item in enumerate(news_items or []):
        if not isinstance(item, dict):
            rejected_reasons.append(f"news[{idx}]: 非字典对象，无法校验时间")
            continue

        news_id = str(item.get("id") or f"news_{idx + 1:03d}")
        has_avail = "available_at" in item and item.get("available_at") is not None and str(item.get("available_at")).strip() != ""
        has_known = "known_at" in item and item.get("known_at") is not None and str(item.get("known_at")).strip() != ""

        if not has_avail and not has_known:
            rejected_reasons.append(
                f"news[{idx}]({news_id}): available_at 与 known_at 全部缺失，无法验证时间边界"
            )
            continue

        item_ok = True
        valid_ts: List[pd.Timestamp] = []
        for field_name, present in (("available_at", has_avail), ("known_at", has_known)):
            if not present:
                continue
            ok_t, ts_val, _, msg_t = parse_and_validate_timestamp(
                item.get(field_name),
                field_name=field_name,
                signal_date=signal_date,
                feature_as_of=feature_as_of,
            )
            if not ok_t:
                item_ok = False
                rejected_reasons.append(f"news[{idx}]({news_id}): {msg_t}")
            elif ts_val is not None:
                valid_ts.append(ts_val)

        if not item_ok or not valid_ts:
            continue

        # 双时间均存在时取较晚者作为保守实际可用时间
        conservative_ts = max(valid_ts)
        if conservative_ts > feature_as_of:
            rejected_reasons.append(
                f"news[{idx}]({news_id}): 保守可用时间 {conservative_ts.isoformat()} 晚于收盘 {feature_as_of.isoformat()}"
            )
            continue

        clean_item = dict(item)
        clean_item["effective_available_at"] = conservative_ts.isoformat()
        # 同步用保守时间作为传给成员 A 的 known_at，防止较早字段绕过过滤
        clean_item["known_at"] = conservative_ts.isoformat()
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
    """核验原文证据列表是否具备实质内容、可追溯来源，且证据内时间无未来泄露。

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

        source_val = ""
        for src_key in ("news_id", "id", "url", "source", "event_id"):
            raw_s = item.get(src_key)
            if isinstance(raw_s, str) and raw_s.strip():
                source_val = raw_s.strip()
                break

        item_time_ok = True
        for t_key in ("known_at", "available_at"):
            if t_key in item and item.get(t_key) is not None:
                ok_t, _, _, msg_t = parse_and_validate_timestamp(
                    item.get(t_key),
                    field_name=f"evidence[{idx}].{t_key}",
                    signal_date=signal_date,
                    feature_as_of=feature_as_of,
                )
                if not ok_t:
                    item_time_ok = False
                    m = msg_t or f"evidence[{idx}].{t_key} 时间非法"
                    violations.append(m)
                    time_violations.append(m)

        if len(text_val) >= 3 and bool(source_val) and item_time_ok:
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

    # 1. is_ai_event 明确为 False，但风险等级为 low/medium/high/critical
    if "is_ai_event" in risk_item and risk_item.get("is_ai_event") is False:
        conflicts.append(
            f"{signal_date}: 语义冲突（is_ai_event=False 但 risk_level={raw_level!r}），保守降级为 unknown"
        )

    # 2. credibility 审计字段与有效风险等级冲突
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

    # 3. 企业关联明确为 unrelated，却给出有效风险等级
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

    安全边界（P0-1）：
      - 绝不读取或信任风险字典中的 `_runtime_audit` 字段；
      - `trusted_member_a_runtime` 与 `trusted_input_news_pit_ok` 仅由程序内部真实成员 A 调用路径显式传入。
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

    # 0. 检查输入新闻时间审计是否失败（若适配器审计出输入新闻有缺失/非法/未来时间）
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

    # 2. 双时间字段保守校验（known_at 与 available_at 分别校验并取较晚者）
    valid_timestamps: List[pd.Timestamp] = []
    for t_field in ("known_at", "available_at"):
        if t_field in risk_item and risk_item.get(t_field) is not None:
            ok_t, ts_val, _, msg_t = parse_and_validate_timestamp(
                risk_item.get(t_field),
                field_name=t_field,
                signal_date=signal_date,
                feature_as_of=feature_as_of,
            )
            if not ok_t:
                has_time_violation = True
                t_msg = f"{signal_date}: {msg_t}"
                violations.append(t_msg)
                time_violations.append(t_msg)
            elif ts_val is not None:
                valid_timestamps.append(ts_val)

    effective_available_at = max(valid_timestamps) if valid_timestamps else None

    # 3. 证据条目内自带时间检查
    raw_evidence = risk_item.get("evidence")
    if isinstance(raw_evidence, list) and len(raw_evidence) > 0:
        for idx, ev in enumerate(raw_evidence):
            if isinstance(ev, dict):
                for t_key in ("known_at", "available_at"):
                    if t_key in ev and ev.get(t_key) is not None:
                        ok_t, ts_ev, _, msg_t = parse_and_validate_timestamp(
                            ev.get(t_key),
                            field_name=f"evidence[{idx}].{t_key}",
                            signal_date=signal_date,
                            feature_as_of=feature_as_of,
                        )
                        if not ok_t:
                            has_time_violation = True
                            t_msg = f"{signal_date}: {msg_t}"
                            violations.append(t_msg)
                            time_violations.append(t_msg)
                        elif ts_ev is not None:
                            if effective_available_at is None or ts_ev > effective_available_at:
                                effective_available_at = ts_ev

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
        violations.extend([f"{signal_date}: {v}" for v in ev_violations])
        if ev_time_violations:
            has_time_violation = True
            time_violations.extend([f"{signal_date}: {v}" for v in ev_time_violations])

    pit_audit_complete, pit_audit_missing = _has_complete_member_a_pit_audit(risk_item, signal_date)

    has_direct_time_proof = effective_available_at is not None
    has_verified_runtime_pit_proof = is_real_member_a_runtime and adapter_news_pit_ok and pit_audit_complete

    if not has_direct_time_proof and not has_verified_runtime_pit_proof:
        has_time_violation = True
        if pit_audit_complete and not is_real_member_a_runtime:
            t_msg = (
                f"{signal_date}: 风险等级={raw_level} 缺少可验证的 known_at/available_at 时间戳，"
                "且非程序内部真实成员 A 运行时调用路径（不能仅凭 pit_audit 字段认定时间边界有效）"
            )
        else:
            detail = "; ".join(pit_audit_missing) if pit_audit_missing else "缺少合法 known_at/available_at"
            t_msg = f"{signal_date}: 风险等级={raw_level} 缺少有效时间证明（{detail}），禁止参与交易调整"
        violations.append(t_msg)
        time_violations.append(t_msg)
    elif has_verified_runtime_pit_proof and not has_direct_time_proof:
        time_limitations.append(
            f"{signal_date}: 成员 A 真实输出依赖输入新闻 PIT 截断与 pit_audit，未在输出顶层显式提供事件级 known_at/available_at。"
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
