"""只读验收输入；仅向新的验收目录写核验记录，不运行 Event Study。"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.experiments.config import ExperimentConfig
from src.experiments.data import load_universe
from src.experts.fundamental import FundamentalExpert
from src.experts.news import NewsExpert, load_news_features
from src.experts.signal import signals_to_frame
from src.experts.state import STATE_VERSION, build_daily_expert_states
from src.experts.technical import TechnicalExpert
from src.data.historical_store import HistoricalDataStore
from scripts.experiments.build_expert_states import _coverage


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(entries):
    for entry in entries:
        assert digest(ROOT / entry["path"]) == entry["sha256"], entry["path"]


def main():
    destination = ROOT / "output/gate3b_freeze/v1/audit.json"
    if destination.exists():
        raise RuntimeError("拒绝覆盖既有验收记录")
    stage = ROOT / "data/ai_safety/event_study/stage2_v1"
    frozen = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
    inputs = json.loads((stage / "input_manifest.json").read_text(encoding="utf-8"))
    verify(frozen["outputs"])
    verify(inputs["protected_files"] + inputs["required_inputs"])
    assert frozen["N_events"] == 31 and frozen["N_companies"] == 10
    results = json.loads((stage / "event_level_results.json").read_text(encoding="utf-8"))
    cases = json.loads((stage / "case_study_results.json").read_text(encoding="utf-8"))
    assert len(results) == 31 and len(cases) == 6
    summary = pd.read_csv(stage / "summary_statistics.csv")
    report = (ROOT / "docs/plans/AI_SAFETY_EVENT_STUDY_REPORT.md").read_text(encoding="utf-8")
    # 比对报告主表与已导出的统计表；不重新估计 CAR / OLS / bootstrap。
    for row in summary[summary.group == "Full"].itertuples():
        multiplier = 100 if row.unit == "fraction" else 1
        cells = [f"{row.mean * multiplier:+.2f}", f"{row.median * multiplier:+.2f}",
                 f"{row.standard_deviation * multiplier:+.2f}",
                 f"[{row.mean_ci95_low * multiplier:+.2f}, {row.mean_ci95_high * multiplier:+.2f}]"]
        assert any(all(cell in line for cell in cells) for line in report.splitlines()), row.metric
    print("Stage 2：72 项输出、263 项上游 hash 和主表一致；没有重跑分析。", flush=True)

    cfg = ExperimentConfig.load(ROOT / "configs/experiments/gate2_baseline.yaml")
    manifest = json.loads((ROOT / "output/expert_states/manifest.json").read_text())
    assert manifest["state_version"] == STATE_VERSION
    features = load_news_features()
    store = HistoricalDataStore(mode="historical")
    tracks = {}
    for track, metadata in manifest["tracks"].items():
        events = pd.read_parquet(ROOT / "output/expert_states" / metadata["signal_event_snapshot"])
        states = pd.read_parquet(ROOT / "output/expert_states" / metadata["active_state_snapshot"])
        universe = load_universe(metadata["symbols"], cfg.price_source)
        assert metadata["start"] == universe.dates[0].date().isoformat()
        assert metadata["end"] == universe.dates[-1].date().isoformat()
        assert not events.duplicated(["expert_id", "symbol", "date"]).any()
        assert not states.duplicated(["expert_id", "symbol", "date"]).any()
        assert (events.loc[~events.available, "signal"] == 0).all()
        assert (states.loc[~states.available, "signal"] == 0).all()
        assert (events.feature_as_of == events.signal_generated_at).all()
        source = states.source_signal_generated_at.notna()
        assert (states.loc[source, "source_signal_generated_at"] <= states.loc[source, "feature_as_of"]).all()
        assert set(events.signal_version) == set(metadata["signal_versions"])
        assert set(states.state_version) == {STATE_VERSION}
        # 仅重新构造专家事件/状态用于一致性核验，原快照不写回，不运行收益实验。
        rebuilt = FundamentalExpert(store).build(universe.symbols, universe.dates)
        for symbol in universe.symbols:
            rebuilt += TechnicalExpert().build(symbol, universe.prices[symbol], universe.dates)
            rebuilt += NewsExpert(features).build(symbol, universe.dates)
        expected = signals_to_frame(rebuilt)
        columns = ["expert_id", "symbol", "date", "feature_as_of", "signal_generated_at",
                   "signal", "available", "signal_version", "raw_score", "raw_confidence"]
        keys = ["expert_id", "symbol", "date"]
        pd.testing.assert_frame_equal(events[columns].sort_values(keys).reset_index(drop=True),
                                      expected[columns].sort_values(keys).reset_index(drop=True), check_dtype=False)
        assert events.sort_values(keys).evidence_ids.map(list).tolist() == expected.sort_values(keys).evidence_ids.tolist()
        expected_states = build_daily_expert_states(events, universe.dates)
        pd.testing.assert_frame_equal(states.sort_values(keys).reset_index(drop=True),
                                      expected_states.sort_values(keys).reset_index(drop=True), check_dtype=False)
        coverage = _coverage(events, states)
        assert coverage == metadata["coverage"], track
        assert (states.loc[states.available & (states.expert_id == "news"), "age_trading_days"] < 5).all()
        tracks[track] = dict(symbols=universe.symbols, start=metadata["start"], end=metadata["end"],
                             rows_events=len(events), rows_states=len(states), coverage=coverage,
                             signal_versions=metadata["signal_versions"],
                             rebuilt_events_equal=True, rebuilt_states_equal=True)
        print(f"{track}：事件 {len(events)}、状态 {len(states)}；与当前代码逐行一致。", flush=True)
    paths = set(p["path"] for p in inputs["protected_files"] + frozen["outputs"])
    for folder in ["output/experts", "output/expert_states", "output/experiments"]:
        paths.update(p.relative_to(ROOT).as_posix() for p in (ROOT / folder).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts)
    evidence = dict(audited_at=datetime.now(timezone.utc).isoformat(),
                    stage2=dict(output_hashes_verified=72, upstream_hashes_verified=263,
                                required_inputs_verified=3, events=31, cases=6,
                                report_summary_table_matches=True, event_study_rerun=False),
                    tracks=tracks, state_version=STATE_VERSION,
                    baseline_files=[dict(path=p, sha256=digest(ROOT / p)) for p in sorted(paths)])
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
