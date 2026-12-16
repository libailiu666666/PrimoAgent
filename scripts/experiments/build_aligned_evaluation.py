#!/usr/bin/env python
"""Build the aligned expert evaluation artifact (P2).

Reconstructs each expert's target portfolio from its frozen daily active state
at each 5-trading-day anchor close, then computes the 5-day excess return
(``credit``) against the equal-weight fixed 30-stock universe. This is a new
artifact ``output/aligned_evaluation/v1/`` and never touches the frozen Credit
Ledger, ExpertState snapshots, or any existing output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd

from src.experiments.config import ExperimentConfig
from src.experiments.data import load_universe
from src.fusion.aligned_evaluation import (
    EVALUATION_VERSION,
    EXPERTS,
    build_aligned_evaluation,
    build_pairs,
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _serialize_lists(df: pd.DataFrame) -> pd.DataFrame:
    """JSON-encode list columns so the artifact is portable (parquet-safe)."""
    out = df.copy()
    for col in ("selected_symbols", "benchmark_symbols"):
        if col in out.columns:
            out[col] = out[col].map(lambda v: json.dumps(v) if isinstance(v, list) else v)
    return out


def _funnel(evaluation: pd.DataFrame, pairs: pd.DataFrame) -> dict:
    ev = evaluation
    n_anchors = int(ev["anchor_id"].nunique())
    failure = ev[ev["failure_reason"] != ""]
    reason_counts = {
        str(k): int(v) for k, v in failure.groupby("failure_reason").size().items()
    }
    per_expert = {}
    for e in EXPERTS:
        sub = ev[ev["expert_id"] == e]
        per_expert[e] = {
            "rows": int(len(sub)),
            "available": int(sub["available"].sum()),
            "unavailable": int((~sub["available"]).sum()),
            "cash_target": int(sub["cash_target"].sum()),
            "selected": int(((sub["available"]) & (~sub["cash_target"])).sum()),
        }
    return {
        "anchors": n_anchors,
        "evaluation_rows": int(len(ev)),
        "pair_anchors": int(pairs["anchor_id"].nunique()) if not pairs.empty else 0,
        "failed_anchor_rows": int(len(failure)),
        "failure_reasons": reason_counts,
        "per_expert": per_expert,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the aligned expert evaluation artifact")
    parser.add_argument("--config", default="configs/experiments/gate2_baseline.yaml")
    parser.add_argument("--output", default="output/aligned_evaluation/v1")
    args = parser.parse_args()

    out_dir = ROOT / args.output
    if out_dir.exists() and (out_dir / "manifest.json").exists():
        raise RuntimeError("refusing to overwrite an existing aligned_evaluation artifact")

    cfg = ExperimentConfig.load(args.config)

    # Frozen Track-A active states (technical + fundamental only; news excluded).
    states_manifest = json.loads((ROOT / "output/expert_states/manifest.json").read_text(encoding="utf-8"))
    track_a = states_manifest["tracks"]["track_a"]
    states_path = ROOT / "output/expert_states" / track_a["active_state_snapshot"]
    states = pd.read_parquet(states_path)
    states = states[states["expert_id"].isin(EXPERTS)]

    universe = load_universe(track_a["symbols"], cfg.price_source)
    if not universe.dates:
        raise RuntimeError("universe produced no common trading dates")
    price_snapshot_id = universe.snapshot_hash()

    data_version = f"states={states_manifest.get('state_version')};prices={price_snapshot_id[:16]}"
    evaluation = build_aligned_evaluation(
        universe.dates, universe.prices, states, data_version=data_version
    )
    pairs = build_pairs(evaluation, EXPERTS)

    out_dir.mkdir(parents=True, exist_ok=True)
    _serialize_lists(evaluation).to_parquet(out_dir / "aligned_evaluation.parquet", index=False)
    pairs.to_parquet(out_dir / "aligned_pairs.parquet", index=False)

    manifest = {
        "experiment": "aligned_evaluation",
        "evaluation_version": EVALUATION_VERSION,
        "version": "v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_path": str(cfg.path),
        "parameters": {
            "anchor_step_trading_days": 5,
            "horizon_trading_days": 5,
            "hit_tolerance": 1e-12,
            "experts": list(EXPERTS),
            "benchmark": "equal_weight_fixed_universe",
            "cash_return": 0.0,
        },
        "inputs": {
            "expert_states_snapshot": str(states_path.relative_to(ROOT)),
            "expert_states_sha256": sha(states_path),
            "state_version": states_manifest.get("state_version"),
            "price_snapshot_id": price_snapshot_id,
            "universe_symbols": universe.symbols,
            "universe_start": universe.dates[0].date().isoformat(),
            "universe_end": universe.dates[-1].date().isoformat(),
        },
        "funnel": _funnel(evaluation, pairs),
        "outputs": [
            {"path": "aligned_evaluation.parquet", "rows": int(len(evaluation))},
            {"path": "aligned_pairs.parquet", "rows": int(len(pairs))},
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    f = manifest["funnel"]
    print(f"Aligned evaluation: {f['evaluation_rows']} rows across {f['anchors']} anchors "
          f"({f['pair_anchors']} valid pair anchors)")
    print(f"Failure reasons: {f['failure_reasons']}")
    for e in EXPERTS:
        p = f["per_expert"][e]
        print(f"  {e}: available={p['available']} unavailable={p['unavailable']} "
              f"cash_target={p['cash_target']} selected={p['selected']}")
    print(f"Outputs: {out_dir}")
    print("  aligned_evaluation.parquet | aligned_pairs.parquet | manifest.json")


if __name__ == "__main__":
    main()
