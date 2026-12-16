"""PIT validation for the news_events dataset.

Checks (per the news plan, section 31-32):
1. timestamp completeness: published/available/retrieved present
2. ordering: available_at >= published_at; nothing published in the future
3. dedup integrity: every duplicate group has exactly one primary
4. query smoke test: strict PIT query returns only admissible rows
Writes a markdown report + returns metrics dict.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from ..config.paths import NEWS_DATA_DIR
from .schema import query_events


def validate(events: pd.DataFrame, report_path: str | Path | None = None) -> dict:
    if report_path is None:
        report_path = NEWS_DATA_DIR / "pit_report.md"
    now = pd.Timestamp.now(tz="UTC")
    n = len(events)
    metrics: dict = {"total_rows": n}

    # 1 completeness
    for col in ("published_at", "available_at", "retrieved_at"):
        metrics[f"{col}_completeness"] = (events[col].notna().mean() * 100) if n else 100.0

    # 2 ordering
    if n:
        metrics["available_before_published"] = int(
            (events["available_at"] < events["published_at"]).sum())
        metrics["future_published"] = int((events["published_at"] > now).sum())
    else:
        metrics["available_before_published"] = 0
        metrics["future_published"] = 0

    # 3 dedup integrity
    dup = events[events["duplicate_group_id"] != ""]
    if len(dup):
        primaries = dup.groupby("duplicate_group_id")["is_primary"].sum()
        metrics["dup_groups"] = int(len(primaries))
        metrics["dup_groups_bad_primary"] = int((primaries != 1).sum())
        metrics["duplicate_rate"] = (1 - len(dup[dup["is_primary"] == True]) / n) * 100 if n else 0.0
    else:
        metrics.update({"dup_groups": 0, "dup_groups_bad_primary": 0, "duplicate_rate": 0.0})

    # 4 PIT query smoke test on random (ticker, signal_time) samples
    violations = 0
    if n:
        rng = pd.Series(events["available_at"]).dropna()
        for _, row in events.sample(min(20, n), random_state=7).iterrows():
            sig = row["published_at"] + pd.Timedelta(hours=1)
            res = query_events(events, row["ticker"], sig,
                               lookback_start=sig - pd.Timedelta(days=7))
            if len(res) and (res["available_at"] > sig).any():
                violations += len(res[res["available_at"] > sig])
    metrics["pit_query_violations"] = violations

    # coverage by year / provider / event_type
    if n:
        metrics["year_coverage"] = events["published_at"].dt.year.value_counts().sort_index().to_dict()
        metrics["provider_counts"] = events["provider"].value_counts().to_dict()
        metrics["event_type_counts"] = events["event_type"].value_counts().head(12).to_dict()
        metrics["high_quality_coverage"] = (events["source_quality"] >= 2).mean() * 100
        metrics["tier_a_coverage"] = (events["source_quality"] >= 3).mean() * 100

    _write_report(events, metrics, report_path)
    return metrics


def _write_report(events: pd.DataFrame, m: dict, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# News events PIT validation report",
        "",
        f"Generated: {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC",
        f"Total rows: {m['total_rows']:,}",
        "",
        "| 检查项 | 结果 | 达标线 |",
        "|---|---|---|",
        f"| published_at 完整度 | {m['published_at_completeness']:.2f}% | 100% |",
        f"| available_at 完整度 | {m['available_at_completeness']:.2f}% | 100% |",
        f"| available_at < published_at 的行数 | {m['available_before_published']} | 0 |",
        f"| 发布时间在未来 | {m['future_published']} | 0 |",
        f"| 去重组数 | {m['dup_groups']:,} | - |",
        f"| 重复率(非主记录占比) | {m['duplicate_rate']:.1f}% | - |",
        f"| 去重组主记录不唯一 | {m['dup_groups_bad_primary']} | 0 |",
        f"| PIT 查询越界行数(抽样20) | {m['pit_query_violations']} | 0 |",
        f"| Tier A+B 覆盖率 | {m.get('high_quality_coverage', 0):.1f}% | - |",
        f"| Tier A 覆盖率 | {m.get('tier_a_coverage', 0):.1f}% | - |",
        "",
        "## 按年覆盖",
        "",
        "```",
    ]
    for y, c in m.get("year_coverage", {}).items():
        lines.append(f"{y}: {c:>8,}")
    lines += ["```", "", "## 按来源", "", "```"]
    for p, c in m.get("provider_counts", {}).items():
        lines.append(f"{p}: {c:,}")
    lines += ["```", "", "## 按事件类型 (Top 12)", "", "```"]
    for t, c in m.get("event_type_counts", {}).items():
        lines.append(f"{t}: {c:,}")
    lines.append("```")
    path.write_text("\n".join(lines), encoding="utf-8")
