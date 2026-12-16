#!/usr/bin/env python
"""Build fold-specific historical regime labels (P1 data preparation).

For each annual-expanding fold, freeze VIX q40/q70 on the TRAIN window, then
label the full history (train + calibration + test) with the fold's frozen
thresholds. Each row is tagged ``labeling_mode`` ("pit" for dates after
train_end, "retrospective" for train dates) so a retrospective classification is
never mistaken for a real-time state.

This produces a NEW artifact ``output/regime_history/v1/`` and does NOT touch the
frozen RegimeDetector, the frozen Ledger ``regime_at_signal`` column, or any
existing output.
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
from src.experiments.folds import build_annual_expanding_folds
from src.regime.data import load_spy_close, load_vix
from src.regime.detector import RegimeDetector
from src.regime.history import (
    REGIMES,
    build_regime_history,
    regime_distribution,
    usable_anchors,
)


def _anchor_coverage(history: pd.DataFrame, dates, folds) -> dict:
    """Per-fold anchor counts and their regime distribution (from history labels)."""
    anchors = usable_anchors(dates, step=5)
    anchor_set = {pd.Timestamp(a).normalize() for a in anchors}
    hist = history.copy()
    hist["date"] = pd.to_datetime(hist["date"]).dt.normalize()
    hist = hist[hist["date"].isin(anchor_set)]

    out = []
    for fold in folds:
        sub = hist[hist["fold_id"] == int(fold.index)]
        per_split = {}
        for split in ("train", "calibration", "test"):
            ss = sub[sub["split"] == split]
            per_split[split] = {
                "anchors": int(len(ss)),
                "distribution": regime_distribution(ss) if len(ss) else None,
            }
        out.append({"fold": int(fold.index), **per_split})
    return out


def _coverage(history: pd.DataFrame, folds) -> dict:
    out = []
    for fold in folds:
        sub = history[history["fold_id"] == int(fold.index)]
        per_split = {}
        for split in ("train", "calibration", "test"):
            ss = sub[sub["split"] == split]
            per_split[split] = regime_distribution(ss) if len(ss) else {"total": 0}
        out.append(
            {
                "fold": int(fold.index),
                "train_start": fold.train_start.date().isoformat(),
                "train_end": fold.train_end.date().isoformat(),
                "test_start": fold.test_start.date().isoformat(),
                "test_end": fold.test_end.date().isoformat(),
                "is_partial_test": fold.is_partial_test,
                **per_split,
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Build fold-specific regime history labels")
    parser.add_argument("--config", required=True, help="experiment YAML config")
    parser.add_argument("--output", default="output/regime_history/v1", help="output directory")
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

    detector = RegimeDetector(enabled=True)
    history = build_regime_history(folds, universe.dates, spy, vix, detector=detector)

    coverage = _coverage(history, folds)
    anchor_coverage = _anchor_coverage(history, universe.dates, folds)

    out_dir = Path(ROOT) / args.output
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "experiment": "regime_history",
        "version": "v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_path": str(cfg.path),
        "parameters": {
            "dd_window": detector.dd_window,
            "sma_fast": detector.sma_fast,
            "sma_slow": detector.sma_slow,
            "persistence": detector.persistence,
            "anchor_step_trading_days": 5,
            "labeling_mode_semantics": {
                "pit": "fold threshold determinable at this date (date > train_end)",
                "retrospective": "fold threshold fit on full train window; not a real-time state",
            },
        },
        "folds": [
            {
                "fold": int(fold.index),
                "train_start": fold.train_start.date().isoformat(),
                "train_end": fold.train_end.date().isoformat(),
                "calibration_start": fold.calibration_start.date().isoformat(),
                "calibration_end": fold.calibration_end.date().isoformat(),
                "test_start": fold.test_start.date().isoformat(),
                "test_end": fold.test_end.date().isoformat(),
                "is_partial_test": fold.is_partial_test,
            }
            for fold in folds
        ],
        "coverage_by_fold_split": coverage,
        "anchor_coverage_by_fold_split": anchor_coverage,
    }

    with open(out_dir / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, default=str)

    if not history.empty:
        history.to_csv(out_dir / "regime_history.csv", index=False)

    # ---- console summary ----
    print(f"Regime history labels: {len(history)} rows across {len(folds)} folds")
    print("\nCoverage (Bull / Neutral / Bear) per fold per split:")
    for c in coverage:
        line = f"  fold {c['fold']} ({c['test_start']}..{c['test_end']}{' partial' if c['is_partial_test'] else ''})"
        for split in ("train", "calibration", "test"):
            d = c[split]
            if d.get("total", 0) == 0:
                line += f" | {split}: empty"
                continue
            parts = [f"{r}={d[r]['days']}" for r in REGIMES]
            line += f" | {split}(n={d['total']}): " + ", ".join(parts)
        print(line)

    print("\nEvaluation anchors (5-trading-day) per fold per split:")
    for a in anchor_coverage:
        line = f"  fold {a['fold']}:"
        for split in ("train", "calibration", "test"):
            s = a[split]
            line += f" {split}={s['anchors']}"
        print(line)

    print(f"\nOutputs: {out_dir}")
    print("  manifest.json | regime_history.csv")


if __name__ == "__main__":
    main()
