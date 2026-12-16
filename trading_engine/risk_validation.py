"""T6.2 统一 AI 安全风险验证与 PIT 审计模块（单日历史决策与历史回测共用）。

职责：
  1. 元数据一致性校验：symbol、analysis_date、data_mode 必须与当前请求一致（replay 严禁混入 mock）。
  2. 状态与等级冲突保守处理：status 为 abstained/unavailable/error 时强制降级为 unknown，绝不影响交易。
  3. 双时间字段保守校验（known_at 与 available_at）：
     - 二者同时存在时均须合法，并采用较晚者（更保守的可用时间）与当日收盘 feature_as_of 比较；
     - 非法字符串（如 "invalid"）或晚于收盘一律拦截为 unknown；
     - 仅日期精度（YYYY-MM-DD）不能默认认为当天收盘前已知，仅当日期严格早于 signal_date 时方视为已知。
  4. 实质性证据校验：actionable 风险（low/medium/high/critical）必须具备非空实质原文片段与可追溯来源，
     空列表 [] 或空字典 [{}] 一律拦截。
  5. 分离「是否可用于交易调整（usable_for_trading）」与「是否具备正式科研来源资格（formal_source_verified）」。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from .schemas import normalize_risk_level, to_json_safe

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ACTIONABLE_LEVELS = ("low", "medium", "high", "critical")
_NON_REPLAY_METHODS = frozenset(("mock", "preset_scenario", "validation_error", "simulated"))


def parse_and_validate_timestamp(
    raw_value: Any,
    *,
    field_name: str,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Tuple[bool, Optional[pd.Timestamp], Optional[str], Optional[str]]:
    """严格校验单个时间字段（known_at 或 available_at）。

    返回:
        (is_valid, utc_timestamp_or_none, violation_code, detail_message)

    纯日期精度规则：
      - YYYY-MM-DD < signal_date : 合法（确定早于分析日收盘）
      - YYYY-MM-DD == signal_date: 拦截（仅日期精度不能默认当天收盘前已知）
      - YYYY-MM-DD > signal_date : 拦截（未来日期）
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
            # 严格早于分析日：以该日 UTC 23:59:59 作为保守可用时间
            ts = parsed.tz_localize("UTC") + pd.Timedelta(hours=23, minutes=59, seconds=59)
            return True, ts, None, None

        # 完整时间戳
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


def validate_evidence_items(
    evidence: Any,
    *,
    signal_date: str,
    feature_as_of: pd.Timestamp,
) -> Tuple[bool, List[str], int]:
    """核验原文证据列表是否具备实质内容、可追溯来源，且证据内时间无未来泄露。

    返回:
        (has_valid_evidence, violation_messages, valid_evidence_count)
    """
    violations: List[str] = []
    if not isinstance(evidence, list) or len(evidence) == 0:
        return False, ["缺少原文证据列表（evidence 为空）"], 0

    valid_count = 0
    for idx, item in enumerate(evidence):
        if not isinstance(item, dict) or len(item) == 0:
            violations.append(f"evidence[{idx}] 为空对象或非字典")
            continue

        # 实质性原文内容
        text_val = ""
        for text_key in ("quote", "snippet", "text", "title", "summary"):
            raw_t = item.get(text_key)
            if isinstance(raw_t, str) and raw_t.strip():
                text_val = raw_t.strip()
                break

        # 可追溯来源标识
        source_val = ""
        for src_key in ("news_id", "id", "url", "source", "event_id"):
            raw_s = item.get(src_key)
            if isinstance(raw_s, str) and raw_s.strip():
                source_val = raw_s.strip()
                break

        # 证据条目若自带时间戳，也必须执行严格 PIT 检查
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
                    violations.append(msg_t or f"evidence[{idx}].{t_key} 时间非法")

        if len(text_val) >= 3 and bool(source_val) and item_time_ok:
            valid_count += 1
        elif item_time_ok:
            violations.append(
                f"evidence[{idx}] 缺少实质性原文内容或可追溯来源标识（需含 quote/snippet 且含 news_id/url/source）"
            )

    return valid_count > 0 and len(violations) == 0, violations, valid_count


def _has_complete_member_a_pit_audit(
    risk_item: Dict[str, Any],
    signal_date: str,
) -> Tuple[bool, List[str]]:
    """校验成员 A 风格的 pit_audit 结构是否完整（绝不因仅 analysis_date 相同就放行）。"""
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


def validate_risk_record(
    risk_item: Optional[Dict[str, Any]],
    *,
    expected_symbol: str,
    signal_date: str,
    feature_as_of: pd.Timestamp,
    expected_data_mode: str = "replay",
) -> Dict[str, Any]:
    """统一风险结果校验器（单日历史决策与历史回测共用）。

    返回完整审计结构：
      - raw_risk_level / effective_risk_level
      - raw_status / effective_status
      - category:
          "uncovered"           — 无任何评估记录（如空/稀疏 schedule 未覆盖日期）
          "valid_actionable"    — 通过全部校验的非 none 风险（low/medium/high/critical）
          "valid_none"          — 通过全部校验且明确评估为无风险（none）
          "abstained"           — 评估器主动弃权（unknown）
          "unavailable_or_error"— 评估器不可用或报错（unknown）
          "unknown"             — 其他合法 unknown
          "validation_rejected" — 因时间/元数据/状态冲突/空证据被拦截降级为 unknown
      - usable_for_trading: bool
      - pit_passed: bool（严格反映本次风险校验是否无时间/一致性违规）
      - time_violation: bool
      - formal_source_verified: bool（仅当具备不可伪造的真实成员 A 运行时审计标记时为 True）
      - time_proof_limitations: List[str]
      - violations: List[str]
      - raw_risk_item / adopted_risk_item（原始风险与实际采用风险分开保留）
    """
    sym = expected_symbol.upper()
    mode = str(expected_data_mode or "replay").strip().lower()

    # 0. 无评估记录（缺失日期）——绝不自动视为 valid_none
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

    # 运行时核验标记（由 integration.adapters 在真实调用成员 A 后写入，外部注入字典不具备）
    runtime_meta = risk_item.get("_runtime_audit")
    is_real_member_a_runtime = (
        isinstance(runtime_meta, dict)
        and runtime_meta.get("provider") == "member_a_ai_safety_engine"
        and runtime_meta.get("verified_runtime_call") is True
    )
    adapter_news_pit_ok = (
        is_real_member_a_runtime
        and runtime_meta.get("input_news_pit_verified") is True
    )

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

    # 2. 双时间字段保守校验（known_at 与 available_at 只要存在就必须合法且 <= 收盘）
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

    # 双时间同时存在时采用较晚的保守可用时间
    effective_available_at = max(valid_timestamps) if valid_timestamps else None

    # 3. 证据条目内自带时间检查（无论风险等级，均禁止携带未来/非法时间戳）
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

    # 4. 状态与等级冲突检查（abstained / unavailable / error 严禁影响交易）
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
                "formal_source_verified": is_real_member_a_runtime and len(violations) == 0,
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

    # 如果前述元数据/时间校验已发现违规，直接拦截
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

    # 5. 合法 unknown 或 none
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
                "formal_source_verified": is_real_member_a_runtime,
                "effective_available_at": effective_available_at.isoformat() if effective_available_at is not None else None,
                "time_proof_limitations": time_limitations,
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
                "violations": [],
                "raw_risk_item": risk_item,
                "adopted_risk_item": risk_item,
            }
        )

    # 6. Actionable 风险（low / medium / high / critical）：必须同时通过实质性证据 + 时间证明
    ev_ok, ev_violations, _ = validate_evidence_items(
        raw_evidence, signal_date=signal_date, feature_as_of=feature_as_of
    )
    if not ev_ok:
        violations.extend([f"{signal_date}: {v}" for v in ev_violations])

    pit_audit_complete, pit_audit_missing = _has_complete_member_a_pit_audit(risk_item, signal_date)

    # 时间证明要求：
    #   途径 A：存在经严格校验的顶层 known_at / available_at（非仅日期同日、非未来、非非法）
    #   途径 B：真实成员 A 运行时调用（我方已核验输入新闻 available_at <= feature_as_of）且完整 pit_audit
    has_direct_time_proof = effective_available_at is not None
    has_verified_runtime_pit_proof = is_real_member_a_runtime and adapter_news_pit_ok and pit_audit_complete

    if not has_direct_time_proof and not has_verified_runtime_pit_proof:
        has_time_violation = True
        if pit_audit_complete and not is_real_member_a_runtime:
            t_msg = (
                f"{signal_date}: 风险等级={raw_level} 缺少可验证的 known_at/available_at 时间戳，"
                "且非真实运行时核验的成员 A 输出（不能仅凭 pit_audit 字段认定时间边界有效）"
            )
            violations.append(t_msg)
            time_violations.append(t_msg)
        else:
            detail = "; ".join(pit_audit_missing) if pit_audit_missing else "缺少合法 known_at/available_at"
            t_msg = f"{signal_date}: 风险等级={raw_level} 缺少有效时间证明（{detail}），禁止参与交易调整"
            violations.append(t_msg)
            time_violations.append(t_msg)
    elif has_verified_runtime_pit_proof and not has_direct_time_proof:
        # 成员 A 真实输出若未在顶层透出具体事件时间戳，明确标记时间证明限制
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

    # 通过全部校验！可用于交易调整；但是否具备正式科研资格仍严格由 formal_source_verified 控制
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
            "violations": [],
            "raw_risk_item": risk_item,
            "adopted_risk_item": risk_item,
        }
    )
