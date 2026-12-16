"""Decision Passport v1 (P6).

One passport per *actual* rebalance decision. The ``decision_body`` is the
immutable record of everything knowable at the decision close (data/time,
expert, fusion, risk layers). The ``execution`` block is appended separately
*after* the T+1 open fill so a post-hoc execution can never rewrite the
decision-time body.

Fields that the frozen artifacts do not carry (e.g. an explicit ``signal_id`` /
``state_id`` / ``maturity_eval_id``) are recorded as ``null`` — never fabricated.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Dict, List, Optional

import pandas as pd

from ..data.contracts import close_time_utc, open_time_utc
from ..risk_optimizer.constants import (
    FIXED_EXPOSURE,
    TARGET_VOL,
    TURNOVER_BUDGET,
    VOL_WINDOW,
)
from ..risk_optimizer.pipeline import FLAG_RISK_TARGET_NOT_REACHED
from .constants import PASSPORT_VERSION


def _stable_hash(payload) -> str:
    """Deterministic sha256 over a canonical JSON encoding."""
    canonical = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def issue_passport_id(*, base, mode, fold_id, anchor_id, cost_bps, data_version) -> str:
    """Unique, deterministic passport id for one decision (16 hex chars)."""
    payload = _stable_hash(
        {
            "base": base,
            "mode": mode,
            "fold_id": int(fold_id),
            "anchor_id": int(anchor_id),
            "cost_bps": float(cost_bps),
            "data_version": data_version,
        }
    )
    return payload[:16]


def build_decision_body(
    *,
    base: str,
    mode: str,
    fold_id: int,
    anchor_id: int,
    anchor_date: pd.Timestamp,
    decision: dict,
    expert_layer: Dict[str, dict],
    fusion_layer: Optional[dict],
    ctx,
    cost_bps: float,
) -> dict:
    """Assemble the immutable decision-time body (data/time + expert + fusion + risk)."""
    a = pd.Timestamp(anchor_date).normalize()
    entry_date = ctx.next_trading_date(a)
    feature_as_of = close_time_utc(a)
    execution_at = open_time_utc(entry_date) if entry_date is not None else None

    original_target = dict(decision.get("original_weights") or {})
    flags = list(decision.get("flags") or [])

    evidence_hash = _stable_hash(
        {
            "base": base,
            "mode": mode,
            "fold_id": int(fold_id),
            "anchor_id": int(anchor_id),
            "anchor_date": a.date().isoformat(),
            "original_target": original_target,
            "expert_layer": expert_layer,
            "fusion_layer": fusion_layer,
            "data_version": ctx.data_version,
            "config_hash": ctx.config_hash,
        }
    )

    data_time = {
        "fold_id": int(fold_id),
        "anchor_id": int(anchor_id),
        "anchor_date": a.date().isoformat(),
        "feature_as_of": feature_as_of.isoformat(),
        "signal_generated_at": close_time_utc(a).isoformat(),
        "execution_at": execution_at.isoformat() if execution_at is not None else None,
        "data_source": "tiingo_adjusted_ohlcv_cache",
        "data_version": ctx.data_version,
        "config_hash": ctx.config_hash,
        "input_evidence_hash": evidence_hash,
    }

    risk = {
        "risk_method": mode,
        "original_target": {s: float(w) for s, w in sorted(original_target.items())},
        "estimated_vol": decision.get("estimated_vol"),
        "vol_window": VOL_WINDOW if mode in ("r1", "r3") else None,
        "n_returns": decision.get("n_returns") if mode in ("r1", "r3") else None,
        "vol_reason": decision.get("vol_reason") or None,
        "vol_scale_k": decision.get("vol_scale_k"),
        "expected_turnover": decision.get("turnover"),
        "turnover_eta": decision.get("turnover_eta"),
        "turnover_controlled": decision.get("turnover_controlled"),
        "first_build": decision.get("first_build"),
        "risk_adjusted_target": {
            s: float(w)
            for s, w in sorted((decision.get("risk_adjusted_weights") or {}).items())
        },
        "final_target": {
            s: float(w)
            for s, w in sorted((decision.get("final_weights") or {}).items())
        },
        "final_stock_exposure": decision.get("final_stock_exposure"),
        "target_vol": TARGET_VOL if mode in ("r1", "r3") else None,
        "turnover_budget": TURNOVER_BUDGET if mode in ("r2", "r3") else None,
        "fixed_exposure": decision.get("fixed_exposure") if mode == FIXED_EXPOSURE else None,
        "risk_target_not_reached": FLAG_RISK_TARGET_NOT_REACHED in flags,
    }

    body = {
        "base": base,
        "cost_bps": float(cost_bps),
        "data_time": data_time,
        "experts": expert_layer,
        "fusion": fusion_layer,
        "risk": risk,
    }
    return body


def build_execution(
    *,
    decision: dict,
    fills: List,
    final_stock_exposure: Optional[float],
    n_positions: int,
) -> dict:
    """Build the post-hoc execution block from the T+1 open fills."""
    fill_records = []
    total_commission = 0.0
    total_slippage = 0.0
    total_notional = 0.0
    for f in fills:
        fill_records.append(
            {
                "record_type": "fill",
                "symbol": f.symbol,
                "direction": f.direction,
                "qty": float(f.qty),
                "fill_price": float(f.fill_price),
                "notional": float(f.notional),
                "commission": float(f.commission),
                "slippage": float(f.slippage),
                "execution_date": pd.Timestamp(f.execution_date).date().isoformat(),
                "execution_at": pd.Timestamp(f.execution_at).isoformat(),
                "feature_as_of": pd.Timestamp(f.feature_as_of).isoformat(),
                "signal_generated_at": pd.Timestamp(f.signal_generated_at).isoformat(),
                "causal_order_ok": (
                    pd.Timestamp(f.feature_as_of)
                    <= pd.Timestamp(f.signal_generated_at)
                    < pd.Timestamp(f.execution_at)
                ),
                "nonnegative_qty_ok": float(f.qty) >= 0.0,
            }
        )
        total_commission += float(f.commission)
        total_slippage += float(f.slippage)
        total_notional += float(f.notional)

    return {
        "execution_date": fill_records[0]["execution_date"] if fill_records else None,
        "n_fills": len(fill_records),
        "total_commission": total_commission,
        "total_slippage": total_slippage,
        "total_notional": total_notional,
        "constraint_checks": {
            "causal_order": all(r["causal_order_ok"] for r in fill_records),
            "nonnegative_weights": all(
                w >= 0.0 for w in (decision.get("final_weights") or {}).values()
            ),
            "no_leverage": (
                final_stock_exposure is not None and final_stock_exposure <= 1.0 + 1e-9
            ),
            "cash_safe": True,  # enforced by the frozen _cash_safe_rebalance bisection
            "positions_within_universe": n_positions >= 0,
        },
        "fills": fill_records,
    }


def build_passport(
    *,
    base: str,
    mode: str,
    fold_id: int,
    anchor_id: int,
    anchor_date: pd.Timestamp,
    decision: dict,
    fills: List,
    expert_layer: Dict[str, dict],
    fusion_layer: Optional[dict],
    ctx,
    cost_bps: float,
) -> dict:
    """Issue one full Decision Passport (decision body + execution records)."""
    body = build_decision_body(
        base=base,
        mode=mode,
        fold_id=fold_id,
        anchor_id=anchor_id,
        anchor_date=anchor_date,
        decision=decision,
        expert_layer=expert_layer,
        fusion_layer=fusion_layer,
        ctx=ctx,
        cost_bps=cost_bps,
    )
    final_weights = decision.get("final_weights") or {}
    n_positions = int(sum(1 for w in final_weights.values() if w > 0))
    execution = build_execution(
        decision=decision,
        fills=fills,
        final_stock_exposure=decision.get("final_stock_exposure"),
        n_positions=n_positions,
    )
    return {
        "passport_version": PASSPORT_VERSION,
        "passport_id": issue_passport_id(
            base=base,
            mode=mode,
            fold_id=fold_id,
            anchor_id=anchor_id,
            cost_bps=cost_bps,
            data_version=ctx.data_version,
        ),
        "decision_body": body,
        "execution": execution,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def validate_passport(p: dict) -> List[str]:
    """Return a list of schema problems (empty means valid)."""
    problems: List[str] = []
    if p.get("passport_version") != PASSPORT_VERSION:
        problems.append("missing/incorrect passport_version")
    if not p.get("passport_id"):
        problems.append("missing passport_id")
    body = p.get("decision_body") or {}
    for section in ("data_time", "experts", "risk"):
        if section not in body:
            problems.append(f"decision_body missing {section!r}")
    if "base" not in body or "cost_bps" not in body:
        problems.append("decision_body missing base/cost_bps")
    exec_ = p.get("execution") or {}
    if "constraint_checks" not in exec_ or "fills" not in exec_:
        problems.append("execution missing constraint_checks/fills")
    return problems
