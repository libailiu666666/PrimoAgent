#!/usr/bin/env python
"""Run the Gate 3A regime diagnostics over the Gate 2 walk-forward folds.

For each annual-expanding fold the detector fits VIX q40/q70 on the *train*
window only, then labels the *test* window. Regime never alters any trade;
this script only produces diagnostics and a threshold-version manifest.
"""
from __future__ import annotations

import argparse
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
from src.experiments.folds import build_annual_expanding_folds, select_dates
from src.regime.data import load_spy_close, load_vix
from src.regime.detector import RegimeDetector
from src.regime import diagnostics as diag


def _print_distribution(title: str, dist: dict) -> None:
    total = dist.get("total", 0)
    print(f"  {title} (n={total}):")
    for r in ("Bull", "Neutral", "Bear"):
        d = dist[r]
        print(f"    {r:<8} {d['days']:>5} days  {d['pct']:>6.2f}%")


def main() -> None:
    parser = argparse.ArgumentParser(description="Gate 3A regime diagnostics")
    parser.add_argument("--config", required=True, help="experiment YAML config")
    parser.add_argument("--output", default="output/regime", help="output directory")
    parser.add_argument(
        "--disabled", action="store_true", help="run the detector disabled (all Neutral)"
    )
    args = parser.parse_args()

    cfg = ExperimentConfig.load(args.config)
    universe = load_universe(cfg.tickers, cfg.price_source)
    if not universe.dates:
        raise RuntimeError("universe produced no common trading dates")
    spy = load_spy_close(cfg.spy_ticker)
    vix = load_vix()

    folds = build_annual_expanding_folds(
        universe.dates,
        cfg.start_year,
        cfg.train_years,
        cfg.calibration_years,
        cfg.test_years,
    )

    detector = RegimeDetector(enabled=not args.disabled)

    daily_parts = []
    fold_manifest = []
    fold_diags = []

    for fold in folds:
        train_dates = select_dates(universe.dates, fold.train_start, fold.train_end)
        test_dates = select_dates(universe.dates, fold.test_start, fold.test_end)

        vix_train = vix.reindex(train_dates).dropna()
        version = detector.fit(vix_train, fold.train_start, fold.train_end)

        if test_dates:
            df = detector.detect_series(spy, vix, test_dates)
            df = df.copy()
            df["fold"] = fold.index
            daily_parts.append(df.reset_index())

        t = detector.thresholds
        fold_manifest.append(
            {
                "fold": fold.index,
                "train_start": fold.train_start.date().isoformat(),
                "train_end": fold.train_end.date().isoformat(),
                "calibration_start": fold.calibration_start.date().isoformat(),
                "calibration_end": fold.calibration_end.date().isoformat(),
                "test_start": fold.test_start.date().isoformat(),
                "test_end": fold.test_end.date().isoformat(),
                "is_partial_test": fold.is_partial_test,
                "q40": t["q40"],
                "q70": t["q70"],
                "threshold_version": version,
            }
        )

        if test_dates:
            regimes = df["regime"]
            fold_diags.append(
                {
                    "fold": fold.index,
                    "test_start": fold.test_start.date().isoformat(),
                    "test_end": fold.test_end.date().isoformat(),
                    "distribution": diag.distribution(regimes),
                    "durations": diag.durations(regimes),
                    "transitions": diag.transitions(regimes),
                }
            )

    daily = pd.concat(daily_parts, ignore_index=True) if daily_parts else pd.DataFrame()

    # pooled diagnostics over all test folds
    pooled = None
    notable = []
    if not daily.empty:
        regimes = daily.set_index("date")["regime"]
        pooled = {
            "distribution": diag.distribution(regimes),
            "durations": diag.durations(regimes),
            "transitions": diag.transitions(regimes),
            "posthoc": diag.posthoc_returns(regimes, spy),
        }
        notable = diag.notable_periods(regimes, top_n=5)

    # ---- write outputs ----
    out_dir = Path(ROOT) / args.output
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "experiment": "regime_gate3a",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_path": str(cfg.path),
        "enabled": detector.enabled,
        "parameters": {
            "dd_window": detector.dd_window,
            "sma_fast": detector.sma_fast,
            "sma_slow": detector.sma_slow,
            "persistence": detector.persistence,
        },
        "folds": fold_manifest,
        "diagnostics": {
            "pooled": pooled,
            "per_fold": fold_diags,
            "notable_periods": notable,
        },
    }
    with open(out_dir / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, default=str)

    if not daily.empty:
        daily.to_csv(out_dir / "regime_daily.csv", index=False)

    # ---- console summary ----
    print(f"\nRegime detector enabled = {detector.enabled}")
    print("Fold thresholds (fit on TRAIN only):")
    for fm in fold_manifest:
        q40 = f"{fm['q40']:.2f}" if fm["q40"] is not None else "n/a"
        q70 = f"{fm['q70']:.2f}" if fm["q70"] is not None else "n/a"
        print(
            f"  fold {fm['fold']}: train {fm['train_start']}..{fm['train_end']} | "
            f"q40={q40} q70={q70} | v={fm['threshold_version']}"
        )

    print("\nPer-fold distribution:")
    for fd in fold_diags:
        _print_distribution(
            f"fold {fd['fold']} ({fd['test_start']}..{fd['test_end']})",
            fd["distribution"],
        )

    if pooled:
        print("\nPooled (all test folds):")
        _print_distribution("Pooled", pooled["distribution"])
        print("  transitions:", pooled["transitions"])
        print("  durations (runs / mean / max):")
        for r in ("Bull", "Neutral", "Bear"):
            d = pooled["durations"][r]
            print(f"    {r:<8} runs={d['runs']:>3}  mean={d['mean_duration']:>6.2f}  max={d['max_duration']}")
        print("  post-hoc (sanity only, NOT in classification):")
        for r in ("Bull", "Neutral", "Bear"):
            p = pooled["posthoc"][r]
            print(
                f"    {r:<8} fwd5={p['fwd_5d_return_pct']!s:>8}%  "
                f"fwd20={p['fwd_20d_return_pct']!s:>8}%  vol={p['realized_vol_ann_pct']}%"
            )
        print("  notable periods:")
        for np_ in notable:
            print(f"    {np_['regime']:<8} {np_['start']}..{np_['end']} ({np_['days']}d)")

    print(f"\nOutputs: {out_dir}")
    print(f"  manifest.json | regime_daily.csv")


if __name__ == "__main__":
    main()
