"""从 Gate 3B 权威信号快照建立成熟结果账本；不运行策略或收益优化。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.credit.ledger import CausalCreditLedger, LEDGER_COLUMNS, LEDGER_VERSION, OUTCOME_VERSION, build_mature_records
from src.data.contracts import close_time_utc, ensure_utc
from src.experiments.data import load_universe


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="output/credit_ledger/v1")
    parser.add_argument("--feature-as-of", help="tz-aware 当前 UTC 特征截止；缺省为快照最后交易日收盘")
    args = parser.parse_args()
    out = ROOT / args.output
    if out.exists():
        raise RuntimeError("拒绝覆盖任何已有账本目录；新行情/日历版本应使用新目录")
    freeze_path = ROOT / "output/gate3b_freeze/v1/manifest.json"
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if not freeze["formally_passed"]:
        raise RuntimeError("Gate 3B 尚未正式通过")
    for entry in freeze["inputs"]:
        if sha(ROOT / entry["path"]) != entry["sha256"]:
            raise RuntimeError(f"Gate 3B 冻结输入发生变化：{entry['path']}")
    authority = json.loads((ROOT / "output/expert_states/manifest.json").read_text())
    accepted = {"technical_sma20_50_v1", "fundamental_top10_ranking_v1", "news_nlp_trend_direction_v2"}
    tracks = {}
    files = []
    for track, metadata in authority["tracks"].items():
        signals_path = ROOT / "output/expert_states" / metadata["signal_event_snapshot"]
        events = pd.read_parquet(signals_path)
        if set(events.signal_version) != accepted:
            raise RuntimeError("拒绝混入旧专家版本")
        universe = load_universe(metadata["symbols"], "tiingo")
        cut = ensure_utc(args.feature_as_of) if args.feature_as_of else close_time_utc(universe.dates[-1])
        inputs = [dict(path=f"output/cache/tiingo/{symbol}_ohlcv.parquet",
                       sha256=sha(ROOT / f"output/cache/tiingo/{symbol}_ohlcv.parquet")) for symbol in universe.symbols]
        price_snapshot = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        prices = {}
        for symbol, frame in universe.prices.items():
            # 既有日行情可见性合同：整根 bar 在常规收盘之后可得。
            prices[symbol] = frame[["open", "close"]].assign(available_at=[close_time_utc(d) for d in frame.index])
        # Track A 主线不使用 News；Track B News 保留明确的日期级来源限制。
        selected = events if track == "track_b" else events[events.expert_id != "news"]
        records, funnel = build_mature_records(selected, universe.dates, prices, feature_as_of=cut,
                                               track=track, price_snapshot_id=price_snapshot, horizon_trading_days=5)
        ledger = CausalCreditLedger(out / f"{track}.jsonl")
        appended = ledger.append(records, feature_as_of=cut)
        # 构建后通过公开、强制截止的接口取验收视图。
        view = ledger.history(feature_as_of=cut, track=track)
        assert len(view) == len(records)
        assert (view.outcome_available_at <= cut).all()
        assert (view.feature_as_of <= view.signal_generated_at).all()
        assert (view.signal_generated_at < view.execution_at).all()
        assert (view.execution_at < view.outcome_end_at).all()
        assert (view.outcome_end_at <= view.outcome_available_at).all()
        # 真实历史回放：全量账本在早期截止也只能返回当时已成熟的结果。
        replay = []
        for d in ["2022-01-03", "2025-01-02", "2026-01-02"]:
            early_cut = close_time_utc(d)
            historical = ledger.history(feature_as_of=early_cut, track=track)
            assert (historical.outcome_available_at <= early_cut).all()
            assert set(historical.ledger_id) == set(view.loc[view.outcome_available_at <= early_cut, "ledger_id"])
            replay.append(dict(feature_as_of=early_cut.isoformat(), mature_records=len(historical), future_records_returned=0))
        tracks[track] = dict(feature_as_of=cut.isoformat(), horizon_trading_days=5,
                             selected_experts=sorted(selected.expert_id.unique()),
                             input_signal_rows=len(events), excluded_news_rows=len(events) - len(selected),
                             funnel=funnel, append_summary=appended,
                             counts_by_expert={str(k): int(v) for k, v in view.groupby("expert_id").size().items()},
                             counts_by_signal={str(k): int(v) for k, v in view.groupby("signal").size().items()},
                             neutral_direction_labels=int(view.loc[view.signal == 0, "direction_correct"].notna().sum()),
                             max_outcome_available_at=view.outcome_available_at.max().isoformat(),
                             price_snapshot_id=price_snapshot, price_inputs=inputs,
                             signal_snapshot=dict(path=signals_path.relative_to(ROOT).as_posix(), sha256=sha(signals_path)),
                             historical_replays=replay,
                             news_provenance="not_used" if track == "track_a" else "legacy_date_level_only; restricted mechanism audit")
        view[["expert_id", "symbol", "ledger_id", "prediction_id", "feature_as_of", "execution_at",
              "outcome_end_at", "outcome_available_at", "signal", "signal_version"]].head(12).to_csv(out / f"{track}_spot_checks.csv", index=False)
        print(f"{track}: {len(records)} mature records; {funnel}", flush=True)
    for path in sorted(out.iterdir()):
        files.append(dict(path=path.relative_to(ROOT).as_posix(), sha256=sha(path), bytes=path.stat().st_size))
    manifest = dict(ledger_version=LEDGER_VERSION, outcome_version=OUTCOME_VERSION,
                    built_at=datetime.now(timezone.utc).isoformat(), schema=LEDGER_COLUMNS,
                    gate3b_manifest_sha256=sha(freeze_path), tracks=tracks, outputs=files,
                    directional_credit="signal * (exit_close / next_open - 1); gross diagnostic, not portfolio PnL",
                    maturity_rule="max(outcome_end_at, entry_price_available_at, exit_price_available_at) <= current feature_as_of",
                    market_known_at_assumption="existing Gate 1/2 daily-bar close visibility; vendor revisions are not historical-vintage PIT",
                    dynamic_weight_implemented=False, ai_safety_integrated=False)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
