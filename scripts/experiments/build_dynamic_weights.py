#!/usr/bin/env python
"""Build W0-W3 dynamic weights + target-portfolio fusion (P2).

Consumes the aligned evaluation and the fold-specific regime history to emit the
portfolio-level expert weight table, the fused target portfolios (W3 primary,
with its W2/W0 fallbacks already applied), and a weight diagnostic summary. This
round only OUTPUTS target portfolios — no execution and no portfolio-return
backtest.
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
from src.experiments.folds import build_annual_expanding_folds
from src.fusion.aligned_evaluation import CASH_KEY, EXPERTS, expert_targets_at
from src.fusion.portfolio import fused_target_weights
from src.fusion.weights import WEIGHT_COLUMNS, estimate_weights


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _deserialize_lists(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in ("selected_symbols", "benchmark_symbols"):
        if col in out.columns:
            out[col] = out[col].map(lambda v: json.loads(v) if isinstance(v, str) else v)
    return out


def _regime_by_fold(history: pd.DataFrame) -> dict:
    history = history.copy()
    history["date"] = pd.to_datetime(history["date"]).dt.normalize()
    out = {}
    for fold_id, grp in history.groupby("fold_id", sort=True):
        out[int(fold_id)] = {
            pd.Timestamp(r.date).normalize(): r.regime for r in grp.itertuples(index=False)
        }
    return out


def _quantile(series: pd.Series, q: float) -> float:
    if series.empty:
        return float("nan")
    return float(series.quantile(q))


def _weight_diagnostics(weights: pd.DataFrame) -> list[dict]:
    rows = []
    w = weights.sort_values(["fold_id", "method", "regime", "anchor_id"])
    for (fold_id, method, regime), grp in w.groupby(["fold_id", "method", "regime"], sort=True):
        wtech = grp["w_technical"].astype(float)
        delta = wtech.diff().abs()
        fb = grp["fallback_to"].replace("", None)
        rows.append(
            {
                "fold_id": int(fold_id),
                "method": method,
                "regime": regime,
                "rows": int(len(grp)),
                "w_tech_mean": float(wtech.mean()),
                "w_tech_median": float(wtech.median()),
                "w_tech_p10": _quantile(wtech, 0.10),
                "w_tech_p90": _quantile(wtech, 0.90),
                "w_tech_max": float(wtech.max()),
                "w_tech_min": float(wtech.min()),
                "adjacent_change_mean": float(delta.mean()),
                "adjacent_change_max": float(delta.max()),
                "n_global_mean": float(grp["n_global"].astype(float).mean()),
                "n_regime_mean": float(grp["n_regime"].astype(float).mean()),
                "fallback_to_w0": int((fb == "w0").sum()),
                "fallback_to_w2": int((fb == "w2").sum()),
                "fallback_reasons": {
                    str(k): int(v)
                    for k, v in grp[grp["fallback_reason"] != ""]["fallback_reason"].value_counts().items()
                },
            }
        )
    return rows


def _global_diagnostics(weights: pd.DataFrame, evaluation: pd.DataFrame) -> dict:
    sums = weights["w_technical"] + weights["w_fundamental"]
    violations = weights[(abs(sums - 1.0) > 1e-9) | (weights["w_technical"] < -1e-12) | (weights["w_fundamental"] < -1e-12)]
    per_expert = {}
    for e in EXPERTS:
        sub = evaluation[evaluation["expert_id"] == e]
        per_expert[e] = {
            "available": int(sub["available"].sum()),
            "unavailable": int((~sub["available"]).sum()),
            "cash_target": int(sub["cash_target"].sum()),
        }
    return {
        "weight_rows": int(len(weights)),
        "constraint_violation_rows": int(len(violations)),
        "fallback_by_method": {
            str(k): int(v) for k, v in weights.groupby("method")["fallback_to"].value_counts().items()
        },
        "per_expert": per_expert,
    }


def _target_portfolios(weights: pd.DataFrame, evaluation: pd.DataFrame, symbols: list[str]) -> pd.DataFrame:
    w3 = weights[weights["method"] == "w3"].sort_values(["fold_id", "anchor_id"])
    avail = {
        (int(r.anchor_id), r.expert_id): bool(r.available)
        for r in evaluation.itertuples(index=False)
    }
    cols = ["fold_id", "anchor_id", "anchor_date", "split", "regime",
            "w_technical", "w_fundamental", "n_global", "n_regime", "fallback_to",
            *symbols, CASH_KEY, "constraints_ok"]
    rows = []
    for r in w3.itertuples(index=False):
        anchor_id = int(r.anchor_id)
        available = {e for e in EXPERTS if avail.get((anchor_id, e), False)}
        expert_weights = {e: float(getattr(r, f"w_{e}")) for e in available}
        targets = expert_targets_at(evaluation, anchor_id, EXPERTS)
        fused = fused_target_weights(expert_weights, targets)
        record = {
            "fold_id": int(r.fold_id),
            "anchor_id": anchor_id,
            "anchor_date": r.anchor_date,
            "split": r.split,
            "regime": r.regime,
            "w_technical": float(r.w_technical),
            "w_fundamental": float(r.w_fundamental),
            "n_global": int(r.n_global),
            "n_regime": int(r.n_regime),
            "fallback_to": r.fallback_to,
        }
        for s in symbols:
            record[s] = float(fused.get(s, 0.0))
        record[CASH_KEY] = float(fused.get(CASH_KEY, 0.0))
        ok = all(v >= -1e-12 for v in fused.values()) and abs(sum(fused.values()) - 1.0) < 1e-9
        record["constraints_ok"] = bool(ok)
        rows.append(record)
    return pd.DataFrame(rows, columns=cols)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build W0-W3 dynamic weights and fused target portfolios")
    parser.add_argument("--config", default="configs/experiments/gate2_baseline.yaml")
    parser.add_argument("--evaluation", default="output/aligned_evaluation/v1")
    parser.add_argument("--regime-history", default="output/regime_history/v1/regime_history.csv")
    parser.add_argument("--output", default="output/dynamic_weights/v1")
    args = parser.parse_args()

    out_dir = ROOT / args.output
    if out_dir.exists() and (out_dir / "manifest.json").exists():
        raise RuntimeError("refusing to overwrite an existing dynamic_weights artifact")

    eval_dir = ROOT / args.evaluation
    evaluation = _deserialize_lists(pd.read_parquet(eval_dir / "aligned_evaluation.parquet"))
    eval_manifest = json.loads((eval_dir / "manifest.json").read_text(encoding="utf-8"))
    regime_history = pd.read_csv(ROOT / args.regime_history)

    cfg = ExperimentConfig.load(args.config)
    universe = load_universe(cfg.tickers, cfg.price_source)
    if not universe.dates:
        raise RuntimeError("universe produced no common trading dates")

    folds = build_annual_expanding_folds(
        universe.dates, cfg.start_year, cfg.train_years, cfg.calibration_years, cfg.test_years
    )
    regime_by_fold = _regime_by_fold(regime_history)

    weights = estimate_weights(evaluation, universe.dates, folds, regime_by_fold, EXPERTS)
    weight_diag = _weight_diagnostics(weights)
    global_diag = _global_diagnostics(weights, evaluation)
    targets = _target_portfolios(weights, evaluation, universe.symbols)

    out_dir.mkdir(parents=True, exist_ok=True)
    weights.to_parquet(out_dir / "dynamic_weights.parquet", index=False)
    targets.to_csv(out_dir / "target_portfolios.csv", index=False)
    pd.DataFrame(weight_diag).to_csv(out_dir / "weight_diagnostics.csv", index=False)

    manifest = {
        "experiment": "dynamic_weights",
        "version": "v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_path": str(cfg.path),
        "inputs": {
            "aligned_evaluation": str(eval_dir.relative_to(ROOT)),
            "aligned_evaluation_sha256": sha(eval_dir / "aligned_evaluation.parquet"),
            "regime_history": args.regime_history,
            "regime_history_sha256": sha(ROOT / args.regime_history),
        },
        "parameters": {
            "min_global_samples": 12,
            "min_regime_samples": 5,
            "w1_min_train_samples": 12,
            "global_window_days": 120,
            "regime_window_days": 504,
            "lambda": 20,
            "laplace": "(hits+1)/(n+2)",
        },
        "schema": WEIGHT_COLUMNS,
        "global_diagnostics": global_diag,
        "weight_diagnostics_rows": int(len(weight_diag)),
        "target_portfolio_rows": int(len(targets)),
        "target_portfolio_primary_method": "w3",
        "note": "target portfolios are OUTPUT ONLY; no execution and no portfolio-return backtest this round",
        "outputs": [
            {"path": "dynamic_weights.parquet", "rows": int(len(weights))},
            {"path": "target_portfolios.csv", "rows": int(len(targets))},
            {"path": "weight_diagnostics.csv", "rows": int(len(weight_diag))},
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    g = global_diag
    print(f"Dynamic weights: {g['weight_rows']} rows across {len(folds)} folds")
    print(f"Constraint violations: {g['constraint_violation_rows']}")
    print(f"Fallbacks by method: {g['fallback_by_method']}")
    for e in EXPERTS:
        p = g["per_expert"][e]
        print(f"  {e}: available={p['available']} unavailable={p['unavailable']} cash_target={p['cash_target']}")
    print(f"Target portfolios: {len(targets)} anchors (W3 primary)")
    print(f"Outputs: {out_dir}")
    print("  dynamic_weights.parquet | target_portfolios.csv | weight_diagnostics.csv | manifest.json")


if __name__ == "__main__":
    main()
