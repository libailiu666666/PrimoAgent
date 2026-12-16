#!/usr/bin/env python
"""Build and persist the Gate 3B-1 structured expert signal layer.

Builds technical/fundamental/news signals over the universe x trading-date grid,
attaches Gate 3A regime metadata by date, and appends the records to an
append-only Parquet store. Then prints coverage diagnostics and writes a
manifest. No Portfolio Manager / Risk Manager LLM is called.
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
from src.experts.builder import build_expert_signals
from src.experts.coverage import by_regime, by_signal, by_symbol, by_year, available_split
from src.experts.signal import SIGNAL_COLUMNS
from src.experts.store import ExpertSignalStore

DEFAULT_OUTPUT = "output/experts"
STORE_NAME = "expert_signals.parquet"


def _print_table(title: str, df: pd.DataFrame) -> None:
    print(f"\n{title}")
    if df.empty:
        print("  (empty)")
        return
    print(df.to_string(index=False))


def main() -> None:
    parser = argparse.ArgumentParser(description="Gate 3B-1 expert signal builder")
    parser.add_argument("--config", required=True, help="experiment YAML config")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="output directory")
    parser.add_argument(
        "--append", action="store_true", help="append to existing store (refuse version conflicts)"
    )
    args = parser.parse_args()

    cfg = ExperimentConfig.load(args.config)
    signals = build_expert_signals(cfg)

    out_dir = Path(ROOT) / args.output
    store_path = out_dir / STORE_NAME
    store = ExpertSignalStore(store_path)

    if args.append:
        summary = store.append(signals)
    else:
        # Fresh build: refuse to clobber an existing store unless it is empty.
        existing = store.load()
        if not existing.empty:
            raise RuntimeError(
                f"{store_path} already has {len(existing)} records; "
                f"re-run with --append to merge safely"
            )
        summary = store.append(signals)

    persisted = store.load()

    # ---- coverage diagnostics ----
    cov = {
        "by_year": by_year(persisted),
        "by_symbol": by_symbol(persisted),
        "by_regime": by_regime(persisted),
        "by_signal": by_signal(persisted),
        "available_split": available_split(persisted),
    }

    manifest = {
        "experiment": "expert_signals_gate3b1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_path": str(cfg.path),
        "store": str(store_path),
        "append_summary": summary,
        "total_records": int(len(persisted)),
        "columns": SIGNAL_COLUMNS,
        "signal_versions": sorted(persisted["signal_version"].unique().tolist())
        if not persisted.empty
        else [],
    }
    with open(out_dir / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, default=str)

    # ---- console summary ----
    print(f"Built {len(signals)} signal records")
    print(f"  append: appended={summary['appended']} skipped={summary['skipped']} "
          f"conflicts={summary['conflicts']}")
    print(f"  persisted total: {len(persisted)}")

    _print_table("By expert x year", cov["by_year"])
    _print_table("By expert x signal (BUY/HOLD/SELL)", cov["by_signal"])
    _print_table("By expert x available", cov["available_split"])
    _print_table("By expert x regime", cov["by_regime"])

    print(f"\nOutputs: {out_dir}")
    print(f"  {STORE_NAME} | manifest.json")


if __name__ == "__main__":
    main()
