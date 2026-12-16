#!/usr/bin/env python
"""Run the P5B risk-overlay experiment and write all artifacts.

Ten risk arms (b1/w0 x r0/r1/r2/r3/fixed_exposure) over the frozen 5-fold
walk-forward protocol, reusing the P3 cash-safe T close -> T+1 open execution
engine through the P5B adapter. Emits ``results.csv``, ``fold_results.csv``,
``comparison_results.csv``, ``risk_diagnostics.csv``, per-run equity/fills/
decision logs, six figures, and a reproducible manifest + protocol + validation
bundle under ``output/risk_experiments/p5b_v1/``.

This script only READS frozen artifacts (aligned_evaluation, dynamic_weights,
Tiingo price cache) and never modifies them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.experiments.config import ExperimentConfig, apply_legacy_switches_to_global
from src.experiments.data import load_universe
from src.experiments.folds import build_annual_expanding_folds
from src.experiments.manifest import git_commit
from src.fusion.p3_targets import deserialize_lists
from src.risk_optimizer.p5b_runner import BASES, run_risk_experiment
from src.risk_optimizer.constants import MODES, TARGET_VOL, TURNOVER_BUDGET

STRATEGIES = [f"{b}_{m}" for b in BASES for m in MODES]

STRATEGY_LABELS = {
    "b1_r0": "B1 R0 raw",
    "b1_r1": "B1 R1 vol",
    "b1_r2": "B1 R2 turnover",
    "b1_r3": "B1 R3 vol+t/o",
    "b1_fixed_exposure": "B1 Fixed",
    "w0_r0": "W0 R0 raw",
    "w0_r1": "W0 R1 vol",
    "w0_r2": "W0 R2 turnover",
    "w0_r3": "W0 R3 vol+t/o",
    "w0_fixed_exposure": "W0 Fixed",
}

DEFAULT_COST_GRID = [0, 10, 20, 50]
PRIMARY_COST = 10.0

COMPARISON_GROUPS = {
    "vol_value": [("b1_r1", "b1_r0"), ("w0_r1", "w0_r0")],
    "turnover_value": [("b1_r2", "b1_r0"), ("w0_r2", "w0_r0")],
    "joint_effect": [
        ("b1_r3", "b1_r1"), ("b1_r3", "b1_r2"),
        ("w0_r3", "w0_r1"), ("w0_r3", "w0_r2"),
    ],
    "dynamic_vs_fixed": [
        ("b1_r1", "b1_fixed_exposure"), ("w0_r1", "w0_fixed_exposure"),
    ],
    "fusion_value": [
        ("w0_r0", "b1_r0"), ("w0_r1", "b1_r1"), ("w0_r2", "b1_r2"),
        ("w0_r3", "b1_r3"), ("w0_fixed_exposure", "b1_fixed_exposure"),
    ],
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json_default(obj):
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.isoformat()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return str(obj)


def _pooled_return_series(equity: dict, strategy: str, cost: float, folds) -> pd.Series:
    parts = []
    for f in folds:
        key = f"{strategy}_fold{f['fold']}_cost{int(cost)}"
        if key not in equity:
            continue
        r = equity[key].pct_change().dropna()
        if len(r):
            parts.append(r)
    if not parts:
        return pd.Series(dtype=float)
    return pd.concat(parts)


def _pooled_nav(equity: dict, strategy: str, cost: float, folds) -> pd.Series:
    rets = _pooled_return_series(equity, strategy, cost, folds)
    if rets.empty:
        return pd.Series(dtype=float)
    return (1.0 + rets).cumprod()


def _pooled_drawdown(equity: dict, strategy: str, cost: float, folds) -> pd.Series:
    nav = _pooled_nav(equity, strategy, cost, folds)
    if nav.empty:
        return pd.Series(dtype=float)
    return nav / nav.cummax() - 1.0


def _exposure_series(out: dict, strategy: str, cost: float) -> pd.Series:
    recs = [
        d for d in out["risk_diagnostics"]
        if d["strategy"] == strategy and d["cost_bps"] == float(cost)
    ]
    if not recs:
        return pd.Series(dtype=float)
    recs = sorted(recs, key=lambda d: d["anchor_date"])
    idx = pd.to_datetime([d["anchor_date"] for d in recs])
    vals = [d["final_stock_exposure"] for d in recs]
    return pd.Series(vals, index=idx).sort_index()


def build_figures(out: dict, figures_dir: Path, cost_grid, folds) -> None:
    equity = out["equity"]

    # Figure 1: pooled NAV @10bps (10 arms).
    fig, ax = plt.subplots(figsize=(12, 6))
    for s in STRATEGIES:
        nav = _pooled_nav(equity, s, PRIMARY_COST, folds)
        if nav.empty:
            continue
        ax.plot(nav.index, nav.values, label=STRATEGY_LABELS[s], linewidth=1.3)
    ax.set_title("P5B — 10 risk-arm pooled NAV (commission 10 bps, slippage 0)")
    ax.set_ylabel("NAV (initial = 1.0)")
    ax.legend(loc="upper left", fontsize=7, ncol=2)
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(figures_dir / "fig1_nav_10_arms_10bps.png", dpi=110)
    plt.close(fig)

    # Figure 2: pooled drawdown @10bps.
    fig, ax = plt.subplots(figsize=(12, 5))
    for s in STRATEGIES:
        dd = _pooled_drawdown(equity, s, PRIMARY_COST, folds)
        if dd.empty:
            continue
        ax.plot(dd.index, dd.values, label=STRATEGY_LABELS[s], linewidth=1.1)
    ax.set_title("P5B — pooled drawdown (10 bps)")
    ax.set_ylabel("drawdown")
    ax.legend(fontsize=7, ncol=2)
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(figures_dir / "fig2_drawdown_10bps.png", dpi=110)
    plt.close(fig)

    # Figure 3: return-vol scatter @10bps.
    fig, ax = plt.subplots(figsize=(8, 6))
    for s in STRATEGIES:
        p = out["pooled"][s].get(float(PRIMARY_COST))
        if p is None:
            continue
        ax.scatter(p["annualized_volatility"], p["annualized_return"],
                   label=STRATEGY_LABELS[s], s=40)
    ax.set_xlabel("annualized volatility")
    ax.set_ylabel("annualized return")
    ax.set_title("P5B — risk-return scatter (10 bps)")
    ax.legend(fontsize=7)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(figures_dir / "fig3_return_vol_scatter_10bps.png", dpi=110)
    plt.close(fig)

    # Figure 4: turnover & cost @10bps.
    fig, axes = plt.subplots(1, 2, figsize=(14, 5))
    strat_list = [s for s in STRATEGIES if s in out["pooled"] and float(PRIMARY_COST) in out["pooled"][s]]
    labels = [STRATEGY_LABELS[s] for s in strat_list]
    turnover = [out["pooled"][s][PRIMARY_COST]["turnover_rate"] for s in strat_list]
    cost = [out["pooled"][s][PRIMARY_COST]["total_cost"] for s in strat_list]
    axes[0].bar(labels, turnover, color="steelblue")
    axes[0].set_title("Turnover (x initial capital) @10bps")
    axes[0].tick_params(axis="x", rotation=45)
    axes[0].grid(axis="y", alpha=0.3)
    axes[1].bar(labels, cost, color="darkorange")
    axes[1].set_title("Cumulative cost (USD) @10bps")
    axes[1].tick_params(axis="x", rotation=45)
    axes[1].grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(figures_dir / "fig4_turnover_cost_10bps.png", dpi=110)
    plt.close(fig)

    # Figure 5: dynamic exposure vs realized vol (B1 arm, @10bps).
    fig, ax = plt.subplots(figsize=(12, 5))
    for s in ("b1_r0", "b1_r1", "b1_fixed_exposure"):
        ex = _exposure_series(out, s, PRIMARY_COST)
        if ex.empty:
            continue
        ax.plot(ex.index, ex.values, label=STRATEGY_LABELS[s], linewidth=1.2)
    rets = _pooled_return_series(equity, "b1_r1", PRIMARY_COST, folds)
    ax2 = ax.twinx()
    if len(rets):
        realized = rets.rolling(60).std() * np.sqrt(252)
        ax2.plot(rets.index, realized.values, color="gray", alpha=0.5,
                 linewidth=0.9, label="realized vol (60d, B1-R1)")
    ax.set_ylabel("final stock exposure")
    ax2.set_ylabel("annualized vol")
    ax.set_title("P5B — dynamic exposure vs realized volatility (B1, 10 bps)")
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, fontsize=7, loc="upper right")
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(figures_dir / "fig5_exposure_vs_realized_vol.png", dpi=110)
    plt.close(fig)

    # Figure 6: per-fold Sharpe @10bps.
    per_fold = {}
    for r in out["results"]:
        if r["cost_bps"] != PRIMARY_COST:
            continue
        per_fold.setdefault(r["strategy"], []).append((r["fold"], r["metrics"]["sharpe_ratio"]))
    fig, ax = plt.subplots(figsize=(13, 5))
    x = np.arange(len(folds))
    width = 0.08
    for i, s in enumerate(STRATEGIES):
        pts = sorted(per_fold.get(s, []))
        ys = [v for _, v in pts]
        ax.bar(x + (i - len(STRATEGIES) / 2) * width, ys, width, label=STRATEGY_LABELS[s])
    ax.set_xticks(x)
    ax.set_xticklabels([f"fold {f['fold']}" for f in folds])
    ax.set_title("P5B — per-fold Sharpe ratio (10 bps)")
    ax.set_ylabel("Sharpe")
    ax.legend(fontsize=6, ncol=3)
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(figures_dir / "fig6_per_fold_sharpe_10bps.png", dpi=110)
    plt.close(fig)


def build_comparisons(out: dict, cost_grid) -> pd.DataFrame:
    pooled = out["pooled"]
    results = out["results"]
    rows = []
    for group, pairs in COMPARISON_GROUPS.items():
        for a, b in pairs:
            for c in cost_grid:
                pa = pooled.get(a, {}).get(float(c))
                pb = pooled.get(b, {}).get(float(c))
                if pa is None or pb is None:
                    continue
                fa = [r for r in results if r["strategy"] == a and r["cost_bps"] == float(c)]
                fb = [r for r in results if r["strategy"] == b and r["cost_bps"] == float(c)]
                wins_a = sum(
                    1 for ra, rb in zip(
                        sorted(fa, key=lambda x: x["fold"]),
                        sorted(fb, key=lambda x: x["fold"]),
                    )
                    if ra["metrics"]["total_return"] > rb["metrics"]["total_return"]
                )
                rows.append({
                    "group": group,
                    "strategy_a": a,
                    "strategy_b": b,
                    "cost_bps": float(c),
                    "a_total_return": pa["total_return"],
                    "b_total_return": pb["total_return"],
                    "delta_total_return": pa["total_return"] - pb["total_return"],
                    "delta_annualized_return": pa["annualized_return"] - pb["annualized_return"],
                    "delta_sharpe": pa["sharpe_ratio"] - pb["sharpe_ratio"],
                    "delta_max_drawdown": pa["max_drawdown"] - pb["max_drawdown"],
                    "delta_turnover_rate": pa.get("turnover_rate", 0.0) - pb.get("turnover_rate", 0.0),
                    "a_wins_folds": int(wins_a),
                    "n_folds": int(len(fa)),
                })
    return pd.DataFrame(rows)


def _results_rows(out: dict, folds) -> pd.DataFrame:
    rows = []
    fold_map = {f["fold"]: f for f in folds}
    for r in out["results"]:
        f = fold_map.get(r["fold"], {})
        row = {
            "strategy": r["strategy"],
            "fold": r["fold"],
            "cost_bps": r["cost_bps"],
            "slippage_bps": 0.0,
            "test_start": f.get("test_start"),
            "test_end": f.get("test_end"),
            "is_partial_test": f.get("is_partial_test", False),
        }
        row.update(r["metrics"])
        rows.append(row)
    return pd.DataFrame(rows)


def _fold_rows(out: dict, folds) -> pd.DataFrame:
    rows = []
    fold_map = {f["fold"]: f for f in folds}
    for r in out["results"]:
        if r["cost_bps"] != PRIMARY_COST:
            continue
        f = fold_map.get(r["fold"], {})
        m = r["metrics"]
        rows.append({
            "strategy": r["strategy"],
            "fold": r["fold"],
            "cost_bps": r["cost_bps"],
            "test_start": f.get("test_start"),
            "test_end": f.get("test_end"),
            "total_return": m["total_return"],
            "annualized_return": m["annualized_return"],
            "annualized_volatility": m["annualized_volatility"],
            "sharpe_ratio": m["sharpe_ratio"],
            "max_drawdown": m["max_drawdown"],
            "turnover_rate": m["turnover_rate"],
            "n_trades": m["n_trades"],
            "total_cost": m["total_cost"],
            "avg_cash_ratio": m["avg_cash_ratio"],
            "avg_holdings_count": m["avg_holdings_count"],
        })
    return pd.DataFrame(rows)


def _risk_diagnostics_rows(out: dict) -> pd.DataFrame:
    rows = []
    for d in out["risk_diagnostics"]:
        ow = d.get("original_weights", {})
        fw = d.get("final_weights", {})
        fse = d.get("final_stock_exposure") or 0.0
        rows.append({
            "strategy": d["strategy"],
            "fold": d["fold"],
            "cost_bps": d["cost_bps"],
            "anchor_date": d.get("anchor_date"),
            "mode": d.get("mode"),
            "base_stock_exposure": d.get("base_stock_exposure"),
            "final_stock_exposure": fse,
            "n_positions_original": int(sum(1 for w in ow.values() if w > 0)),
            "n_positions_final": int(sum(1 for w in fw.values() if w > 0)),
            "cash_weight_final": float(1.0 - fse),
            "estimated_vol": d.get("estimated_vol"),
            "vol_scale_k": d.get("vol_scale_k"),
            "n_returns": d.get("n_returns"),
            "vol_reason": d.get("vol_reason"),
            "turnover": d.get("turnover"),
            "turnover_eta": d.get("turnover_eta"),
            "turnover_controlled": d.get("turnover_controlled"),
            "first_build": d.get("first_build"),
            "fixed_exposure": d.get("fixed_exposure"),
            "flags": json.dumps(d.get("flags", [])),
            "missing_symbols": json.dumps(d.get("missing_symbols", [])),
        })
    return pd.DataFrame(rows)


def _decision_logs(out: dict) -> Dict[str, list]:
    grouped: Dict[str, list] = {}
    for d in out["risk_diagnostics"]:
        key = f"{d['strategy']}_fold{d['fold']}_cost{int(d['cost_bps'])}"
        grouped.setdefault(key, []).append(d)
    return grouped


def build_validation(out: dict, folds) -> dict:
    n_fills = sum(len(v) for v in out["fills"].values())
    causal_ok = 0
    causal_bad = 0
    for flist in out["fills"].values():
        for f in flist:
            try:
                fas = pd.Timestamp(f["feature_as_of"])
                sga = pd.Timestamp(f["signal_generated_at"])
                ex = pd.Timestamp(f["execution_at"])
                if fas <= sga < ex:
                    causal_ok += 1
                else:
                    causal_bad += 1
            except Exception:
                causal_bad += 1

    neg_weight_bad = 0
    leverage_bad = 0
    for d in out["risk_diagnostics"]:
        if d.get("final_stock_exposure", 0.0) > 1.0 + 1e-9:
            leverage_bad += 1
        if any(w < -1e-9 for w in d.get("final_weights", {}).values()):
            neg_weight_bad += 1

    return {
        "n_fills": int(n_fills),
        "causal_invariant_fills_ok": int(causal_ok),
        "causal_invariant_fills_violations": int(causal_bad),
        "risk_decisions": int(len(out["risk_diagnostics"])),
        "leverage_violations": int(leverage_bad),
        "negative_weight_violations": int(neg_weight_bad),
        "r0_gate": out["r0_gate"],
        "n_folds": int(len(folds)),
        "n_strategies": int(len(STRATEGIES)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the P5B risk-overlay experiment")
    parser.add_argument("--config", default="configs/experiments/gate2_baseline.yaml")
    parser.add_argument("--evaluation", default="output/aligned_evaluation/v1")
    parser.add_argument("--weights", default="output/dynamic_weights/v1")
    parser.add_argument("--output", default="output/risk_experiments/p5b_v1")
    parser.add_argument("--cost-grid", default="0,10,20,50")
    parser.add_argument("--slippage-bps", type=float, default=0.0)
    args = parser.parse_args()

    out_dir = ROOT / args.output
    if out_dir.exists() and (out_dir / "manifest.json").exists():
        raise RuntimeError("refusing to overwrite an existing p5b_v1 artifact")

    cost_grid = [float(x) for x in args.cost_grid.split(",") if x.strip() != ""]

    cfg = ExperimentConfig.load(args.config)
    cfg.assert_legacy_switches_off()
    apply_legacy_switches_to_global(cfg.legacy_switches())

    universe = load_universe(cfg.tickers, cfg.price_source)
    if not universe.dates:
        raise RuntimeError("universe produced no common trading dates")

    folds = build_annual_expanding_folds(
        universe.dates, cfg.start_year, cfg.train_years, cfg.calibration_years, cfg.test_years
    )
    if not folds:
        raise RuntimeError("no folds could be built")

    eval_dir = ROOT / args.evaluation
    weights_dir = ROOT / args.weights
    evaluation = deserialize_lists(pd.read_parquet(eval_dir / "aligned_evaluation.parquet"))
    weights_df = pd.read_parquet(weights_dir / "dynamic_weights.parquet")

    print(f"Running P5B risk experiment: {len(folds)} folds, "
          f"cost grid {cost_grid} bps, slippage {args.slippage_bps} bps")
    out = run_risk_experiment(
        universe=universe,
        folds=folds,
        evaluation=evaluation,
        weights_df=weights_df,
        initial_capital=cfg.initial_capital,
        cost_grid=cost_grid,
        slippage_bps=args.slippage_bps,
    )

    # ------------------------------------------------------------- write outputs
    out_dir.mkdir(parents=True, exist_ok=True)
    eq_dir = out_dir / "equity"
    fl_dir = out_dir / "fills"
    dl_dir = out_dir / "decision_logs"
    fig_dir = out_dir / "figures"
    for d in (eq_dir, fl_dir, dl_dir, fig_dir):
        d.mkdir(parents=True, exist_ok=True)

    _results_rows(out, out["folds"]).to_csv(out_dir / "results.csv", index=False)
    _fold_rows(out, out["folds"]).to_csv(out_dir / "fold_results.csv", index=False)
    build_comparisons(out, cost_grid).to_csv(out_dir / "comparison_results.csv", index=False)
    _risk_diagnostics_rows(out).to_csv(out_dir / "risk_diagnostics.csv", index=False)

    for k, s in out["equity"].items():
        s.to_csv(eq_dir / f"{k}.csv", header=["equity"])
    for k, fl in out["fills"].items():
        with open(fl_dir / f"{k}.json", "w", encoding="utf-8") as fh:
            json.dump(fl, fh, indent=2, default=_json_default)
    for k, decs in _decision_logs(out).items():
        with open(dl_dir / f"{k}.json", "w", encoding="utf-8") as fh:
            json.dump(decs, fh, indent=2, default=_json_default)

    build_figures(out, fig_dir, cost_grid, out["folds"])

    validation = build_validation(out, out["folds"])
    with open(out_dir / "validation.json", "w", encoding="utf-8") as fh:
        json.dump(validation, fh, indent=2, default=_json_default)

    protocol = {
        "name": "P5B risk-overlay core experiment",
        "version": "v1",
        "execution_protocol": cfg.execution_protocol,
        "causal_invariant": "feature_as_of <= signal_generated_at < execution_at",
        "rebalance": "every 5 trading days at the fixed global anchor grid",
        "positions": "long-only, no leverage (cash-safe scale-down)",
        "risk_overlay": {
            "target_vol": TARGET_VOL,
            "turnover_budget": TURNOVER_BUDGET,
            "modes": list(MODES),
            "fixed_exposure": "calibration-mean R1 exposure per fold (frozen)",
        },
        "cost_model": {
            "commission_bps_grid": cost_grid,
            "slippage_bps": args.slippage_bps,
            "initial_capital": cfg.initial_capital,
        },
        "bases": list(BASES),
        "anchor_step_trading_days": 5,
        "primary_cost_bps": PRIMARY_COST,
        "fixed_budgets": out["fixed_budgets"],
    }
    with open(out_dir / "protocol.json", "w", encoding="utf-8") as fh:
        json.dump(protocol, fh, indent=2, default=_json_default)

    manifest = {
        "experiment": "p5b_risk_experiment",
        "version": "v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_path": str(cfg.path),
        "config_hash": cfg.config_hash(),
        "data_snapshot_hash": universe.snapshot_hash(),
        "git": git_commit(),
        "inputs": {
            "aligned_evaluation": str(eval_dir.relative_to(ROOT)),
            "aligned_evaluation_sha256": sha(eval_dir / "aligned_evaluation.parquet"),
            "dynamic_weights": str(weights_dir.relative_to(ROOT)),
            "dynamic_weights_sha256": sha(weights_dir / "dynamic_weights.parquet"),
        },
        "parameters": {
            "cost_grid_bps": cost_grid,
            "slippage_bps": args.slippage_bps,
            "initial_capital": cfg.initial_capital,
            "anchor_step_trading_days": 5,
            "primary_cost_bps": PRIMARY_COST,
            "target_vol": TARGET_VOL,
            "turnover_budget": TURNOVER_BUDGET,
        },
        "folds": out["folds"],
        "r0_gate": out["r0_gate"],
        "validation": validation,
        "outputs": [
            "results.csv",
            "fold_results.csv",
            "comparison_results.csv",
            "risk_diagnostics.csv",
            "equity/",
            "fills/",
            "decision_logs/",
            "figures/",
            "protocol.json",
            "validation.json",
            "manifest.json",
        ],
    }
    with open(out_dir / "manifest.json", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, default=_json_default)

    print(f"Results: {len(out['results'])} rows across {len(folds)} folds")
    for s in STRATEGIES:
        p = out["pooled"][s].get(PRIMARY_COST)
        if p is None:
            continue
        print(f"  {s:20s} ret={p['total_return']:+.4f} sharpe={p['sharpe_ratio']:.3f} "
              f"maxDD={p['max_drawdown']:.4f} turnover={p['turnover_rate']:.1f}x "
              f"trades={p['n_trades']} cost=${p['total_cost']:,.0f}")
    print(f"Fixed budgets: {out['fixed_budgets']}")
    print(f"Outputs: {out_dir}")


if __name__ == "__main__":
    main()
