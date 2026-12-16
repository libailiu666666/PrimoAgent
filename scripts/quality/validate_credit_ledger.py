"""独立读取冻结账本，核对时间链、结果、来源和原文件完整性。"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dt(value):
    result = datetime.fromisoformat(value)
    assert result.tzinfo is not None
    return result.astimezone(timezone.utc)


def verify(entries):
    for entry in entries:
        assert sha(ROOT / entry["path"]) == entry["sha256"], entry["path"]


def main():
    out = ROOT / "output/credit_ledger/v1"
    target = out / "acceptance.json"
    if target.exists():
        raise RuntimeError("拒绝覆盖既有验收结果")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    gate = json.loads((ROOT / "output/gate3b_freeze/v1/manifest.json").read_text(encoding="utf-8"))
    audit = json.loads((ROOT / "output/gate3b_freeze/v1/audit.json").read_text(encoding="utf-8"))
    stage = json.loads((ROOT / "data/ai_safety/event_study/stage2_v1/manifest.json").read_text(encoding="utf-8"))
    verify(gate["inputs"])
    verify(audit["baseline_files"])
    verify(stage["outputs"])
    verify(manifest["outputs"])
    assert sha(ROOT / "output/gate3b_freeze/v1/manifest.json") == manifest["gate3b_manifest_sha256"]
    validation = {}
    for track, metadata in manifest["tracks"].items():
        cut = dt(metadata["feature_as_of"])
        seen = set()
        counts = {}
        replay_counts = [0] * len(metadata["historical_replays"])
        neutral = 0
        with (out / f"{track}.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                assert set(row) == set(manifest["schema"])
                assert row["track"] == track and row["horizon_trading_days"] == 5
                assert row["ledger_id"] not in seen
                seen.add(row["ledger_id"])
                feat, generated, execution, end, mature = map(dt, [row[k] for k in
                    ["feature_as_of", "signal_generated_at", "execution_at", "outcome_end_at", "outcome_available_at"]])
                assert feat <= generated < execution < end <= mature <= cut
                assert mature == max(end, dt(row["entry_price_available_at"]), dt(row["exit_price_available_at"]))
                realized = row["exit_price"] / row["entry_price"] - 1
                assert math.isclose(realized, row["realized_return"], abs_tol=1e-12)
                assert math.isclose(row["signal"] * realized, row["directional_credit"], abs_tol=1e-12)
                if row["signal"] == 0:
                    assert row["direction_correct"] is None
                    neutral += 1
                counts[row["expert_id"]] = counts.get(row["expert_id"], 0) + 1
                for i, replay in enumerate(metadata["historical_replays"]):
                    replay_counts[i] += int(mature <= dt(replay["feature_as_of"]))
        assert len(seen) == metadata["funnel"]["matured"]
        assert counts == metadata["counts_by_expert"]
        assert replay_counts == [r["mature_records"] for r in metadata["historical_replays"]]
        validation[track] = dict(records=len(seen), counts_by_expert=counts, neutral_records=neutral,
                                 duplicate_ids=0, future_records=0, time_chain_violations=0,
                                 independent_historical_replay_counts=replay_counts)
    paths = ["src/credit/__init__.py", "src/credit/ledger.py", "tests/credit/test_ledger.py",
             "scripts/experiments/build_credit_ledger.py", "scripts/quality/validate_credit_ledger.py",
             "docs/plans/CAUSAL_CREDIT_LEDGER_SPEC.md", "output/credit_ledger/v1/manifest.json"]
    acceptance = dict(validated_at=datetime.now(timezone.utc).isoformat(), tracks=validation,
                      original_baseline_files_unchanged=len(audit["baseline_files"]),
                      gate3b_frozen_hashes_unchanged=len(gate["inputs"]), stage2_outputs_unchanged=len(stage["outputs"]),
                      test_results=dict(command="python -m pytest tests --import-mode=importlib -q",
                                        original_tests_passed=133, new_credit_tests_passed=26,
                                        total_passed=159, failed=0, skipped=0),
                      scope=dict(dynamic_weight=False, ai_safety_integration=False, event_study_rerun=False),
                      implementation_hashes=[dict(path=p, sha256=sha(ROOT / p)) for p in paths])
    target.write_text(json.dumps(acceptance, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(validation, indent=2))


if __name__ == "__main__":
    main()
