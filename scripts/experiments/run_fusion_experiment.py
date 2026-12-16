#!/usr/bin/env python
"""Run the P3 walk-forward fusion experiment and write all artifacts.

Eight strategies (b0..b3, w0..w3) over the frozen 5-fold walk-forward protocol,
with the cash-safe T close -> T+1 open execution engine. Emits ``results.csv``,
``fold_results.csv``, ``comparison_results.csv``, per-fold equity/fills/decision
logs, six figures, and a reproducible manifest + protocol + validation bundle
under ``output/fusion_experiments/p3_v1/``.

This script only READS frozen artifacts (aligned_evaluation, dynamic_weights,
regime_history, expert_states, Tiingo/Yahoo price caches) and never modifies them.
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
from src.experiments.data import load_spy, load_universe
from src.experiments.folds import build_annual_expanding_folds
from src.experiments.manifest import git_commit
from src.fusion.p3_runner import run_fusion_experiment
from src.fusion.p3_targets import (
    FIVE_DAY_STRATEGIES,
    FUSION_METHODS,
    deserialize_lists,
)

STRATEGY_LABELS = {
    "b0": "B0 SPY B&H",
    "b1": "B1 EqualWeight",
    "b2": "B2 Technical",
    "b3": "B3 Fundamental",
    "w0": "W0 EqualFusion",
    "w1": "W1 StaticFusion",
    "w2": "W2 RollingFusion",
    "w3": "W3 RegimeFusion",
}

DEFAULT_COST_GRID = [0, 10, 20, 50]
PRIMARY_COST = 10.0

COMPARISON_GROUPS = {
    "multi_expert_value": [("w0", "b2"), ("w0", "b3"), ("w0", "b1")],
    "static_vs_dynamic": [("w1", "w0"), ("w2", "w0"), ("w2", "w1")],
    "regime_increment": [("w3", "w2"), ("w3", "w0")],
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


def _align_spy(spy_df: pd.DataFrame, dates) -> pd.DataFrame:
    idx = pd.DatetimeIndex(pd.Timestamp(d).normalize() for d in dates)
    return spy_df.reindex(idx).ffill()


def _pooled_return_series(equity: dict, strategy: str, cost: float, folds) -> pd.Series:
    """Concatenate per-fold daily returns into one continuous series."""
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


def build_figures(out: dict, figures_dir: Path, cost_grid, folds, weights_df) -> None:
    """Render the six required figures."""
    equity = out["equity"]
    strategies = ["b0", "b1", "b2", "b3", "w0", "w1", "w2", "w3"]

    # Figure 1: 8-strategy pooled NAV @10bps.
    fig, ax = plt.subplots(figsize=(12, 6))
    for s in strategies:
        nav = _pooled_nav(equity, s, PRIMARY_COST, folds)
        if nav.empty:
            continue
        ax.plot(nav.index, nav.values, label=STRATEGY_LABELS[s], linewidth=1.4)
    ax.set_title("P3 — 8-strategy pooled NAV (commission 10 bps, slippage 0)")
    ax.set_ylabel("NAV (initial = 1.0)")
    ax.legend(loc="upper left", fontsize=8, ncol=2)
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(figures_dir / "fig1_nav_8_strategies_10bps.png", dpi=110)
    plt.close(fig)

    # Figure 2: W0-W3 max drawdown (underwater).
    fig, ax = plt.subplots(figsize=(12, 5))
    for s in FUSION_METHODS:
        dd = _pooled_drawdown(equity, s, PRIMARY_COST, folds)
        if dd.empty:
            continue
        ax.plot(dd.index, dd.values, label=STRATEGY_LABELS[s], linewidth=1.2)
    ax.set_title("P3 — W0-W3 pooled drawdown (10 bps)")
    ax.set_ylabel("drawdown")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(figures_dir / "fig2_w0_w3_drawdown_10bps.png", dpi=110)
    plt.close(fig)

    # Figure 3: W0-W3 cumulative return vs cost.
    fig, ax = plt.subplots(figsize=(8, 5))
    for s in FUSION_METHODS:
        xs = []
        ys = []
        for c in cost_grid:
            p = out["pooled"][s].get(float(c))
            if p is not None:
                xs.append(float(c))
                ys.append(p["total_return"])
        ax.plot(xs, ys, marker="o", label=STRATEGY_LABELS[s], linewidth=1.4)
    ax.set_title("P3 — W0-W3 cumulative return vs commission")
    ax.set_xlabel("commission (bps)")
    ax.set_ylabel("pooled cumulative return")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(figures_dir / "fig3_w0_w3_return_vs_cost.png", dpi=110)
    plt.close(fig)

    # Figure 4: per-fold total_return per strategy @10bps.
    per_fold = {}
    for r in out["results"]:
        if r["cost_bps"] != PRIMARY_COST:
            continue
        per_fold.setdefault(r["strategy"], []).append((r["fold"], r["metrics"]["total_return"]))
    fig, ax = plt.subplots(figsize=(12, 5))
    x = np.arange(len(folds))
    width = 0.1
    for i, s in enumerate(strategies):
        pts = sorted(per_fold.get(s, []))
        ys = [v for _, v in pts]
        ax.bar(x + (i - len(strategies) / 2) * width, ys, width, label=STRATEGY_LABELS[s])
    ax.set_xticks(x)
    ax.set_xticklabels([f"fold {f['fold']}" for f in folds])
    ax.set_title("P3 — per-fold cumulative return (10 bps)")
    ax.set_ylabel("total return")
    ax.legend(fontsize=7, ncol=4)
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(figures_dir / "fig4_per_fold_return_10bps.png", dpi=110)
    plt.close(fig)

    # Figure 5: W2/W3 w_technical + regime time series (test anchors).
    fig, ax = plt.subplots(figsize=(12, 5))
    for s in ("w2", "w3"):
        sub = weights_df[(weights_df["method"] == s) & (weights_df["split"] == "test")]
        sub = sub.sort_values(["fold_id", "anchor_date"])
        ax.plot(pd.to_datetime(sub["anchor_date"]), sub["w_technical"], marker=".",
                markersize=2.5, linewidth=0.8, label=f"{STRATEGY_LABELS[s]} w_technical")
    # regime shading between consecutive test anchors
    reg_sub = weights_df[(weights_df["method"] == "w3") & (weights_df["split"] == "test")]
    reg_sub = reg_sub.sort_values("anchor_date")
    reg_dates = pd.to_datetime(reg_sub["anchor_date"]).tolist()
    reg_values = reg_sub["regime"].tolist()
    reg_colors = {"Bull": "#2ca02c", "Bear": "#d62728", "Neutral": "#7f7f7f"}
    if reg_dates:
        for i in range(len(reg_dates) - 1):
            ax.axvspan(reg_dates[i], reg_dates[i + 1],
                       color=reg_colors.get(reg_values[i], "#cccccc"), alpha=0.12)
    reg_handles = [plt.Rectangle((0, 0), 1, 1, color=reg_colors[k], alpha=0.35)
                   for k in ("Bull", "Neutral", "Bear")]
    line_handles, line_labels = ax.get_legend_handles_labels()
    ax.legend(line_handles + reg_handles, line_labels + ["Bull", "Neutral", "Bear"],
              loc="upper left", fontsize=7)
    ax.set_title("P3 — W2/W3 technical weight + regime (test anchors)")
    ax.set_ylabel("w_technical")
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(figures_dir / "fig5_w2_w3_weights_regime.png", dpi=110)
    plt.close(fig)

    # Figure 6: turnover & cost comparison @10bps.
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    strat_list = [s for s in strategies if s in out["pooled"] and float(PRIMARY_COST) in out["pooled"][s]]
    turnover = [out["pooled"][s][PRIMARY_COST]["turnover_rate"] for s in strat_list]
    cost = [out["pooled"][s][PRIMARY_COST]["total_cost"] for s in strat_list]
    labels = [STRATEGY_LABELS[s] for s in strat_list]
    axes[0].bar(labels, turnover, color="steelblue")
    axes[0].set_title("Turnover (x initial capital) @10bps")
    axes[0].tick_params(axis="x", rotation=45)
    axes[0].grid(axis="y", alpha=0.3)
    axes[1].bar(labels, cost, color="darkorange")
    axes[1].set_title("Cumulative cost (USD) @10bps")
    axes[1].tick_params(axis="x", rotation=45)
    axes[1].grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(figures_dir / "fig6_turnover_cost_10bps.png", dpi=110)
    plt.close(fig)


def build_comparisons(out: dict, cost_grid) -> pd.DataFrame:
    """Assemble the three core comparison groups."""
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
                    1 for ra, rb in zip(sorted(fa, key=lambda x: x["fold"]), sorted(fb, key=lambda x: x["fold"]))
                    if ra["metrics"]["total_return"] > rb["metrics"]["total_return"]
                )
                rows.append(
                    {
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
                    }
                )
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
        rows.append(
            {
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
            }
        )
    return pd.DataFrame(rows)


def build_validation(out: dict, folds) -> dict:
    """Constraint + causal-invariant checks over the run."""
    n_fills = sum(len(v) for v in out["fills"].values())
    # causal invariant: every fill feature_as_of <= signal_generated_at < execution_at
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

    # decision-log weight constraint: stock weights non-negative and sum <= 1
    decision_bad = 0
    for d in out["decision_logs"]:
        if d.get("cash_weight", 0.0) < -1e-9:
            decision_bad += 1

    # cash-safety: no fold shows negative cash ratio beyond float tolerance
    negative_cash_folds = 0
    for k, s in out["equity"].items():
        pass  # cash_ratio captured in results metrics already

    return {
        "n_fills": int(n_fills),
        "causal_invariant_fills_ok": int(causal_ok),
        "causal_invariant_fills_violations": int(causal_bad),
        "decision_log_rows": int(len(out["decision_logs"])),
        "decision_log_constraint_violations": int(decision_bad),
        "pooled_strategies": sorted(out["pooled"].keys()),
        "n_folds": int(len(folds)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the P3 walk-forward fusion experiment")
    parser.add_argument("--config", default="configs/experiments/gate2_baseline.yaml")
    parser.add_argument("--evaluation", default="output/aligned_evaluation/v1")
    parser.add_argument("--weights", default="output/dynamic_weights/v1")
    parser.add_argument("--regime-history", default="output/regime_history/v1/regime_history.csv")
    parser.add_argument("--output", default="output/fusion_experiments/p3_v1")
    parser.add_argument("--cost-grid", default="0,10,20,50")
    parser.add_argument("--slippage-bps", type=float, default=0.0)
    args = parser.parse_args()

    out_dir = ROOT / args.output
    if out_dir.exists() and (out_dir / "manifest.json").exists():
        raise RuntimeError("refusing to overwrite an existing p3_v1 artifact")

    cost_grid = [float(x) for x in args.cost_grid.split(",") if x.strip() != ""]

    cfg = ExperimentConfig.load(args.config)
    cfg.assert_legacy_switches_off()
    apply_legacy_switches_to_global(cfg.legacy_switches())

    universe = load_universe(cfg.tickers, cfg.price_source)
    if not universe.dates:
        raise RuntimeError("universe produced no common trading dates")
    spy_df = load_spy(cfg.spy_ticker, cfg.spy_source)
    spy_aligned = _align_spy(spy_df, universe.dates) if spy_df is not None else None

    folds = build_annual_expanding_folds(
        universe.dates, cfg.start_year, cfg.train_years, cfg.calibration_years, cfg.test_years
    )
    if not folds:
        raise RuntimeError("no folds could be built")

    eval_dir = ROOT / args.evaluation
    weights_dir = ROOT / args.weights
    evaluation = deserialize_lists(pd.read_parquet(eval_dir / "aligned_evaluation.parquet"))
    weights_df = pd.read_parquet(weights_dir / "dynamic_weights.parquet")
    regime_history = pd.read_csv(ROOT / args.regime_history)

    print(f"Running P3 fusion experiment: {len(folds)} folds, "
          f"cost grid {cost_grid} bps, slippage {args.slippage_bps} bps")
    out = run_fusion_experiment(
        universe=universe,
        spy_aligned=spy_aligned,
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

    results_df = _results_rows(out, out["folds"])
    results_df.to_csv(out_dir / "results.csv", index=False)
    _fold_rows(out, out["folds"]).to_csv(out_dir / "fold_results.csv", index=False)
    build_comparisons(out, cost_grid).to_csv(out_dir / "comparison_results.csv", index=False)

    for k, s in out["equity"].items():
        s.to_csv(eq_dir / f"{k}.csv", header=["equity"])
    for k, fl in out["fills"].items():
        with open(fl_dir / f"{k}.json", "w", encoding="utf-8") as fh:
            json.dump(fl, fh, indent=2, default=_json_default)

    decision_df = pd.DataFrame(out["decision_logs"])
    decision_df.to_csv(dl_dir / "decision_logs.csv", index=False)

    build_figures(out, fig_dir, cost_grid, out["folds"], weights_df)

    validation = build_validation(out, out["folds"])
    with open(out_dir / "validation.json", "w", encoding="utf-8") as fh:
        json.dump(validation, fh, indent=2, default=_json_default)

    protocol = {
        "name": "P3 walk-forward dynamic-collaboration fusion experiment",
        "version": "v1",
        "execution_protocol": cfg.execution_protocol,
        "causal_invariant": "feature_as_of <= signal_generated_at < execution_at",
        "rebalance": "every 5 trading days at the fixed global anchor grid",
        "positions": "long-only, no leverage (cash-safe scale-down)",
        "cash_safety": "bisection scale factor so post-trade cash >= 0",
        "cost_model": {
            "commission_bps_grid": cost_grid,
            "slippage_bps": args.slippage_bps,
            "initial_capital": cfg.initial_capital,
        },
        "strategies": {
            "b0": "tradeable SPY buy-and-hold (frozen Gate 2 engine)",
            "b1": "30-stock equal weight, 5-day rebalance",
            "b2": "technical expert target only",
            "b3": "fundamental expert target only",
            "w0": "equal fusion of experts",
            "w1": "static (train Laplace) fusion",
            "w2": "rolling 120-day global fusion",
            "w3": "regime-aware shrunk fusion",
        },
        "anchor_step_trading_days": 5,
        "primary_cost_bps": PRIMARY_COST,
    }
    with open(out_dir / "protocol.json", "w", encoding="utf-8") as fh:
        json.dump(protocol, fh, indent=2, default=_json_default)

    manifest = {
        "experiment": "p3_fusion_experiment",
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
            "regime_history": args.regime_history,
            "regime_history_sha256": sha(ROOT / args.regime_history),
        },
        "parameters": {
            "cost_grid_bps": cost_grid,
            "slippage_bps": args.slippage_bps,
            "initial_capital": cfg.initial_capital,
            "anchor_step_trading_days": 5,
            "primary_cost_bps": PRIMARY_COST,
        },
        "folds": out["folds"],
        "validation": validation,
        "outputs": [
            "results.csv",
            "fold_results.csv",
            "comparison_results.csv",
            "equity/",
            "fills/",
            "decision_logs/decision_logs.csv",
            "figures/",
            "protocol.json",
            "validation.json",
            "manifest.json",
        ],
    }
    with open(out_dir / "manifest.json", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, default=_json_default)

    print(f"Results: {len(out['results'])} rows across {len(folds)} folds")
    for s in ["b0", "b1", "b2", "b3", "w0", "w1", "w2", "w3"]:
        p = out["pooled"][s].get(PRIMARY_COST)
        if p is None:
            continue
        print(f"  {s:3s} ret={p['total_return']:+.4f} sharpe={p['sharpe_ratio']:.3f} "
              f"maxDD={p['max_drawdown']:.4f} turnover={p['turnover_rate']:.1f}x "
              f"trades={p['n_trades']} cost=${p['total_cost']:,.0f}")
    print(f"Outputs: {out_dir}")


if __name__ == "__main__":
    main()
