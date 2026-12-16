#!/usr/bin/env python
"""P6 unified offline research entry — run validated arms + emit Decision Passports.

This is the single offline surface that ties the six layers (data / expert /
evaluation / fusion / risk / execution) together: it re-runs the *validated*
(base, risk-mode) arms over the frozen walk-forward protocol, issues one
Decision Passport per actual rebalance decision, replays + audits a set of
representative real cases, and writes the whole bundle under
``output/decision_passports/v1/``.

It only READS frozen artifacts (aligned_evaluation, dynamic_weights, expert
states, regime history, Tiingo price cache, P3/P5B decision logs) and never
modifies them. Historical mode is enabled inside ``load_context``, so no
realtime data or external LLM is ever reachable. This entry is deliberately
distinct from the old LangGraph 5-agent app in ``src/workflows``.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research import BASES, PASSPORT_VERSION, VALIDATED_MODES, load_context, run_unified_research
from src.research.replay import replay_decision, select_replay_cases

DEFAULT_OUTPUT = "output/decision_passports/v1"

# Human-readable passport v1 schema (documents the field layout for the bundle).
PASSPORT_SCHEMA = {
    "passport_version": {
        "version": PASSPORT_VERSION,
        "sections": {
            "passport_version": "schema version string",
            "passport_id": "16-hex deterministic hash of (base, mode, fold, anchor, cost, data_version)",
            "generated_at": "UTC timestamp the passport was issued",
            "decision_body": "immutable decision-time record (see below)",
            "execution": "post-hoc execution block appended after the T+1 open fill",
        },
    },
    "decision_body": {
        "base": "portfolio base id (b1/b2/b3/w0/w1/w2/w3)",
        "cost_bps": "commission cost tier in basis points",
        "data_time": {
            "fold_id": "walk-forward fold index",
            "anchor_id": "5-trading-day anchor id",
            "anchor_date": "decision (anchor) date",
            "feature_as_of": "T close (feature cut-off, UTC)",
            "signal_generated_at": "T close (signal generation, UTC)",
            "execution_at": "T+1 open (UTC), null if no next trading date",
            "data_source": "tiingo_adjusted_ohlcv_cache",
            "data_version": "data snapshot hash",
            "config_hash": "experiment config hash",
            "input_evidence_hash": "sha256 over the decision-time inputs",
        },
        "experts": "per-expert layer: signal_id/state_id/versions/available/carried_forward/target/evidence_ids (NA -> null)",
        "fusion": "fusion layer (null for single-expert/equal-weight bases): expert_weights/n_global/n_regime/regime/fallback",
        "risk": "risk layer: method, original/risk-adjusted/final targets, vol estimate, k, turnover, flags",
    },
    "execution": {
        "execution_date": "T+1 fill date (null if no fills)",
        "n_fills": "number of fills",
        "total_commission": "sum of commissions",
        "total_slippage": "sum of slippage",
        "total_notional": "sum of notional",
        "constraint_checks": "causal_order / nonnegative_weights / no_leverage / cash_safe / positions_within_universe",
        "fills": "per-fill records (symbol, direction, qty, fill_price, notional, commission, slippage, timestamps)",
    },
}


def _json_default(obj):
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.isoformat()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return str(obj)


def _slug(label: str) -> str:
    out = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in label)
    return out.strip("_") or "case"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the P6 unified offline research entry")
    parser.add_argument("--bases", default=",".join(BASES))
    parser.add_argument("--modes", default="")
    parser.add_argument("--folds", default="0,1,2,3,4")
    parser.add_argument("--cost-grid", default="10")
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    bases = [b.strip() for b in args.bases.split(",") if b.strip()]
    requested_modes = [m.strip() for m in args.modes.split(",") if m.strip()] or None
    folds = [int(x) for x in args.folds.split(",") if x.strip() != ""]
    cost_grid = tuple(float(x) for x in args.cost_grid.split(",") if x.strip() != "")

    ctx = load_context()

    # Run each base under its *validated* risk modes (the cross-product is
    # rejected by resolve_validated_combos, so we expand from the registry).
    passports: list = []
    results: list = []
    validation_problems: list = []
    combos: list = []
    for base in bases:
        modes = list(VALIDATED_MODES.get(base, ()))
        if requested_modes:
            modes = [m for m in modes if m in requested_modes]
        if not modes:
            continue
        out = run_unified_research(
            ctx=ctx, bases=[base], modes=modes, folds=folds,
            cost_grid=cost_grid, emit_passports=True,
        )
        combos.extend(out["combos"])
        passports.extend(out["passports"])
        results.extend(out["results"])
        validation_problems.extend(out["validation_problems"])

    out_dir = ROOT / args.output
    if (out_dir / "manifest.json").exists():
        raise RuntimeError(f"refusing to overwrite existing artifact: {out_dir}")
    passports_dir = out_dir / "passports"
    replay_dir = out_dir / "replay"
    for d in (out_dir, passports_dir, replay_dir):
        d.mkdir(parents=True, exist_ok=True)

    # --- passports grouped by (base, risk-mode) strategy
    by_strategy: dict[str, list] = {}
    for p in passports:
        body = p["decision_body"]
        key = f"{body['base']}_{body['risk']['risk_method']}"
        by_strategy.setdefault(key, []).append(p)
    for key, ps in sorted(by_strategy.items()):
        with open(passports_dir / f"{key}.json", "w", encoding="utf-8") as fh:
            json.dump(ps, fh, indent=2, default=_json_default, ensure_ascii=False)

    # --- replay + audit of representative real cases
    cases = select_replay_cases(ctx)
    replay_reports: list = []
    for case in cases:
        report = replay_decision(
            ctx, base=case["base"], mode=case["mode"],
            fold_index=case["fold"], anchor_date=case["anchor_date"],
            cost_bps=case["cost_bps"],
        )
        report["label"] = case["label"]
        replay_reports.append(report)
        with open(replay_dir / f"{_slug(case['label'])}.json", "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=_json_default, ensure_ascii=False)

    # --- validation summary
    validation = {
        "n_passports": len(passports),
        "validation_problems": validation_problems,
        "combos": combos,
        "n_results": len(results),
        "data_version": ctx.data_version,
        "config_hash": ctx.config_hash,
        "replay_cases": [
            {
                "label": r["label"],
                "base": r["case"]["base"],
                "mode": r["case"]["mode"],
                "fold": r["case"]["fold"],
                "anchor_date": r["case"]["anchor_date"],
                "reproducible": r["reproducible"],
                "frozen_log_source": r["frozen_log_source"],
                "pit_ok": r["pit_ok"],
                "constraints_ok": r["constraints_ok"],
                "passport_valid": r["passport_valid"],
                "n_mismatches": len(r["mismatches"]),
            }
            for r in replay_reports
        ],
    }
    with open(out_dir / "validation.json", "w", encoding="utf-8") as fh:
        json.dump(validation, fh, indent=2, default=_json_default, ensure_ascii=False)

    # --- schema + manifest
    with open(out_dir / "schema.json", "w", encoding="utf-8") as fh:
        json.dump(PASSPORT_SCHEMA, fh, indent=2, ensure_ascii=False)

    manifest = {
        "experiment": "p6_decision_passports",
        "version": "v1",
        "passport_version": PASSPORT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "data_version": ctx.data_version,
        "config_hash": ctx.config_hash,
        "cost_grid_bps": list(cost_grid),
        "folds": folds,
        "combos": combos,
        "n_passports": len(passports),
        "n_replay_cases": len(replay_reports),
        "validation_problems": validation_problems,
        "outputs": [
            "passports/",
            "replay/",
            "schema.json",
            "manifest.json",
            "validation.json",
        ],
    }
    with open(out_dir / "manifest.json", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, default=_json_default, ensure_ascii=False)

    print(f"Combos: {combos}")
    print(f"Passports: {len(passports)} (grouped into {len(by_strategy)} strategy files)")
    print(f"Replay cases: {len(replay_reports)}")
    for r in replay_reports:
        print(f"  {r['label']:20s} reproducible={r['reproducible']} "
              f"source={r['frozen_log_source']} pit_ok={r['pit_ok']} "
              f"constraints_ok={r['constraints_ok']} passport_valid={r['passport_valid']}")
    print(f"Validation problems: {len(validation_problems)}")
    print(f"Outputs: {out_dir}")


if __name__ == "__main__":
    main()
