#!/usr/bin/env python
"""Materialize Gate 3B-1.5 daily states without touching prior signal stores."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd

from src.data.historical_store import HistoricalDataStore
from src.experiments.config import ExperimentConfig
from src.experiments.data import load_universe
from src.experts.builder import build_expert_signals
from src.experts.news import load_news_features
from src.experts.state import NEWS_VALID_TRADING_DAYS, STATE_VERSION, build_daily_expert_states


def _coverage(events: pd.DataFrame, states: pd.DataFrame) -> dict:
    total = len(states) // 3
    available_events = events.loc[events.available]
    available_states = states.loc[states.available]
    event_counts = available_events.groupby("expert_id").size().to_dict()
    state_counts = available_states.groupby("expert_id").size().to_dict()
    wide = states.pivot(index=["symbol", "date"], columns="expert_id", values="available").fillna(False)
    active_count = wide.sum(axis=1)
    three = wide.index[active_count == 3]
    two = wide.index[active_count >= 2]
    exactly_two = wide.index[active_count == 2]
    three_dates = sorted(set(three.get_level_values("date")))
    all_symbols = wide.index.get_level_values("symbol").nunique()
    per_date_three = pd.Series(three.get_level_values("date")).value_counts()
    def grouped(df, field):
        if field == "year":
            values = pd.to_datetime(df["date"]).dt.year
        else:
            values = df[field]
        tmp = df.assign(_group=values)
        return {str(key): int(value) for key, value in tmp.groupby(["_group", "expert_id"]).size().items()}
    return {
        "stock_days_per_expert": total,
        "signal_event_available": {k: int(v) for k, v in event_counts.items()},
        "active_state_available": {k: int(v) for k, v in state_counts.items()},
        "two_or_more_active_stock_days": int(len(two)),
        "two_or_more_active_dates": int(two.get_level_values("date").nunique()),
        "exactly_two_active_stock_days": int(len(exactly_two)),
        "exactly_two_active_dates": int(exactly_two.get_level_values("date").nunique()),
        "three_active_stock_days": int(len(three)),
        "three_active_dates": [d.date().isoformat() for d in three_dates],
        "all_symbols_three_active_dates": sorted(d.date().isoformat() for d, n in per_date_three.items() if n == all_symbols),
        "by_year": grouped(available_states, "year"),
        "by_symbol": grouped(available_states, "symbol"),
        "by_regime_at_feature_as_of": grouped(available_states, "regime_at_feature_as_of"),
        "signal_events_by_year": grouped(available_events, "year"),
        "signal_events_by_symbol": grouped(available_events, "symbol"),
        "signal_events_by_regime_at_source": grouped(available_events, "regime_at_signal"),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="configs/experiments/gate2_baseline.yaml")
    parser.add_argument("--output", default="output/expert_states")
    args = parser.parse_args()
    cfg = ExperimentConfig.load(args.config)
    features = load_news_features()
    core = sorted(features["symbol"].dropna().unique().tolist())
    output = ROOT / args.output
    targets = [
        output / "track_a_signal_events.parquet", output / "track_a_states.parquet",
        output / "track_b_signal_events.parquet", output / "track_b_states.parquet",
        output / "manifest.json",
    ]
    if any(path.exists() for path in targets):
        raise RuntimeError("refusing to overwrite existing expert-state artifact")
    store = HistoricalDataStore(mode="historical")
    artifacts = {}
    for label, tickers in (("track_a", cfg.tickers), ("track_b", core)):
        universe = load_universe(tickers, cfg.price_source)
        events = build_expert_signals(cfg, universe=universe, news_features=features, store=store)
        states = build_daily_expert_states(events, universe.dates)
        artifacts[label] = {
            "symbols": universe.symbols,
            "start": universe.dates[0].date().isoformat(),
            "end": universe.dates[-1].date().isoformat(),
            "signal_versions": sorted(events.signal_version.unique().tolist()),
            "signal_event_snapshot": f"{label}_signal_events.parquet",
            "active_state_snapshot": f"{label}_states.parquet",
            "coverage": _coverage(events, states),
        }
        output.mkdir(parents=True, exist_ok=True)
        events.to_parquet(output / f"{label}_signal_events.parquet", index=False)
        states.to_parquet(output / f"{label}_states.parquet", index=False)
    manifest = {
        "state_version": STATE_VERSION,
        "news_valid_trading_days": NEWS_VALID_TRADING_DAYS,
        "config": str(cfg.path),
        "tracks": artifacts,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
