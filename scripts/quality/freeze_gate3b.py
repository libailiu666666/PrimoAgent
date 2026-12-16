"""将已通过的 Gate 3B 验收固定为不可覆盖的内容哈希清单。"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    target = ROOT / "output/gate3b_freeze/v1/manifest.json"
    if target.exists():
        raise RuntimeError("拒绝覆盖 Gate 3B 冻结 manifest")
    audit = json.loads((target.parent / "audit.json").read_text(encoding="utf-8"))
    for entry in audit["baseline_files"]:
        assert sha(ROOT / entry["path"]) == entry["sha256"], entry["path"]
    paths = {"output/gate3b_freeze/v1/audit.json", "docs/plans/GATE3B_FINAL_REPORT.md",
             "docs/plans/AI_SAFETY_STAGE2_ACCEPTANCE.md", "scripts/quality/audit_stage2_gate3b.py",
             "scripts/quality/freeze_gate3b.py", "configs/experiments/gate2_baseline.yaml",
             "scripts/experiments/build_expert_signals.py", "scripts/experiments/build_expert_states.py"}
    for directory in ["src/experts", "src/data", "src/news", "src/regime", "src/experiments",
                      "src/config", "tests/experts", "tests/data", "tests/experiments", "tests/regime",
                      "output/expert_states", "output/experts", "output/regime"]:
        paths.update(p.relative_to(ROOT).as_posix() for p in (ROOT / directory).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts)
    symbols = audit["tracks"]["track_a"]["symbols"]
    for symbol in symbols:
        paths.add(f"output/cache/tiingo/{symbol}_ohlcv.parquet")
        for suffix in ("facts", "submissions"):
            p = f"output/data/sec/{symbol}_{suffix}.parquet"
            if (ROOT / p).exists():
                paths.add(p)
    paths.update(p.relative_to(ROOT).as_posix() for p in (ROOT / "output/csv").glob("daily_analysis_*.csv"))
    for symbol in ("SPY", "VIX"):
        paths.add(f"output/data/yahoo/{symbol}_daily.parquet")
    manifest = dict(version="gate3b-final-v1", frozen_at=datetime.now(timezone.utc).isoformat(),
                    formally_passed=True, scope="Structured Expert + daily state mechanics; conservative date-level News only",
                    state_version=audit["state_version"],
                    signal_versions=audit["tracks"]["track_a"]["signal_versions"],
                    existing_test_result=dict(command="python -m pytest tests --import-mode=importlib -q",
                                              passed=133, failed=0, skipped=0, phase="before Ledger tests"),
                    original_baseline_files_verified=len(audit["baseline_files"]),
                    git_commit_or_tag_created=False,
                    inputs=[dict(path=p, sha256=sha(ROOT / p)) for p in sorted(paths)])
    target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Gate 3B frozen: {len(paths)} content hashes")


if __name__ == "__main__":
    main()
