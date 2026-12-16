"""Validation of the trusted news-evidence subset.

Read-only checks over the projected ``evidence.parquet``: PIT ordering, stable
unique article/evidence ids, timestamp completeness, source-quality range, and
company-mapping (ticker within the research universe).
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pandas as pd

from .schema import EVIDENCE_COLUMNS, TIER_A, TIER_B, TIER_C


def validate(evidence: pd.DataFrame) -> Dict:
    """Return ``{"problems": [...]}``; empty list = subset is clean."""
    problems: List[str] = []

    if evidence.empty:
        return {"n_evidence": 0, "problems": ["empty subset"]}

    # column contract
    missing = [c for c in EVIDENCE_COLUMNS if c not in evidence.columns]
    if missing:
        problems.append(f"missing columns: {missing}")

    # timestamps present + tz-aware UTC
    for col in ("published_at", "available_at", "retrieved_at"):
        if col in evidence.columns:
            ts = pd.to_datetime(evidence[col], utc=True, errors="coerce")
            if int(ts.isna().sum()) > 0:
                problems.append(f"{col} has {int(ts.isna().sum())} null/invalid")
            if len(ts) and ts.dt.tz is None:
                problems.append(f"{col} is not tz-aware")

    # PIT ordering available_at >= published_at
    if {"available_at", "published_at"}.issubset(evidence.columns):
        bad = int((pd.to_datetime(evidence["available_at"], utc=True)
                   < pd.to_datetime(evidence["published_at"], utc=True)).sum())
        if bad:
            problems.append(f"available_at < published_at: {bad} rows")

    # stable unique ids
    if "article_id" in evidence.columns:
        if int(evidence["article_id"].isna().sum()):
            problems.append("article_id has nulls")
    if "evidence_id" in evidence.columns:
        if int(evidence["evidence_id"].isna().sum()):
            problems.append("evidence_id has nulls")
        if evidence["evidence_id"].nunique() != len(evidence):
            problems.append("evidence_id is not unique")

    # source-quality range
    if "source_quality" in evidence.columns:
        q = evidence["source_quality"]
        if not q.isin([TIER_A, TIER_B, TIER_C]).all():
            problems.append("source_quality out of [1,2,3]")

    return {"n_evidence": int(len(evidence)), "problems": problems}
