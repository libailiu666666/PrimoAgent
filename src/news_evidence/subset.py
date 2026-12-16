"""Build the trusted news-evidence subset from the frozen PIT table.

Reads ``output/data/news/news_events_primary.parquet`` (already deduplicated,
is_primary, strict PIT) and projects it onto the article-level
``NewsEvidenceRecord`` contract, keeping only the source-quality tiers that
qualify.  Two modes:

- ``strict`` (Tier A only): SEC EDGAR filings — stable accession id, verifiable
  acceptance time, source_quality=3.  Reliable provenance but NO semantic text.
- ``limited`` (Tier A+B, default): adds Finnhub news from reputable outlets
  (Reuters / AP / WSJ / Bloomberg / CNBC / ...).  Has a short summary, but the
  Finnhub part is a rolling-12-month snapshot (retrieved 2026-09-14) and thus is
  article-level PIT only for that window, not a persistent historical archive.

Never writes into the frozen table; the subset is a new read-only projection.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from ..config.paths import NEWS_DATA_DIR
from .schema import TIER_A, TIER_B, EVIDENCE_COLUMNS, NewsEvidenceRecord, make_evidence_id

PRIMARY = NEWS_DATA_DIR / "news_events_primary.parquet"

# research universe (frozen Track A 30; Track B 8 is a subset of it)
TRACK_A_30 = [
    "AAPL", "AMD", "AMZN", "AVGO", "BA", "BAC", "CAT", "COST", "CVX",
    "GOOGL", "GS", "HD", "JNJ", "JPM", "KO", "LLY", "MCD", "META", "MSFT",
    "NEE", "NFLX", "NVDA", "ORCL", "PFE", "PG", "TSLA", "UNH", "V", "WMT", "XOM",
]
TRACK_B_8 = ["AAPL", "AMZN", "BA", "JNJ", "META", "NFLX", "TSLA", "WMT"]


def build_trusted_subset(strict: bool = False) -> pd.DataFrame:
    """Project the frozen primary table onto the evidence contract.

    Returns a DataFrame with ``EVIDENCE_COLUMNS``, filtered to source_quality
    >= threshold and restricted to the Track A universe.
    """
    if not PRIMARY.exists():
        raise FileNotFoundError(f"frozen news primary table missing: {PRIMARY}")
    prim = pd.read_parquet(PRIMARY)
    min_q = TIER_A if strict else TIER_B
    prim = prim[prim["source_quality"] >= min_q].copy()
    prim = prim[prim["ticker"].astype(str).isin(TRACK_A_30)].copy()

    records: List[NewsEvidenceRecord] = []
    for _, r in prim.iterrows():
        article_id = str(r["raw_hash"]) if r.get("raw_hash") else str(r["id"])
        provider = str(r["provider"])
        rec = NewsEvidenceRecord(
            evidence_id=make_evidence_id(article_id, str(r["ticker"])),
            article_id=article_id,
            ticker=str(r["ticker"]),
            provider=provider,
            event_kind=str(r["event_kind"]),
            title=str(r["title"] or ""),
            summary=str(r["summary"] or ""),
            source=str(r["source"] or ""),
            url=str(r["url"] or ""),
            published_at=pd.Timestamp(r["published_at"]),
            available_at=pd.Timestamp(r["available_at"]),
            retrieved_at=pd.Timestamp(r["retrieved_at"]),
            source_quality=int(r["source_quality"]),
            event_type=str(r["event_type"] or ""),
            form_type=str(r["form_type"] or ""),
        )
        records.append(rec)

    if not records:
        return pd.DataFrame(columns=EVIDENCE_COLUMNS)
    df = pd.DataFrame([r.to_record() for r in records])
    return df[EVIDENCE_COLUMNS]


def _trading_calendar() -> List[pd.Timestamp]:
    """Union of Track A OHLCV index dates (used only for coverage counting)."""
    from ..config.paths import TIINGO_CACHE_DIR

    days: Optional[set] = None
    for sym in TRACK_A_30:
        p = TIINGO_CACHE_DIR / f"{sym}_ohlcv.parquet"
        if not p.exists():
            continue
        d = pd.read_parquet(p)
        col = "date" if "date" in d.columns else None
        dates = pd.to_datetime(d[col] if col else d.index, utc=True).dt.normalize()
        days = set(dates) if days is None else (days | set(dates))
    return sorted(days or [])


def coverage_stats(evidence: pd.DataFrame) -> Dict:
    """Per-ticker / per-year / per-trading-day coverage for the evidence subset."""
    if evidence.empty:
        return {"n_evidence": 0, "n_tickers": 0, "by_ticker_year": {}, "by_year": {}}
    df = evidence.copy()
    df["year"] = pd.to_datetime(df["published_at"], utc=True).dt.year
    df["date"] = pd.to_datetime(df["available_at"], utc=True).dt.normalize()

    by_ticker_year: Dict[str, Dict[int, int]] = {}
    for (t, y), n in (
        df.groupby(["ticker", "year"]).size().items()
    ):
        by_ticker_year.setdefault(str(t), {})[int(y)] = int(n)
    by_year = {int(k): int(v) for k, v in df.groupby("year").size().items()}

    # per-trading-day coverage for Track B 8 (the subset with a defined 8-stock pool)
    cal = _trading_calendar()
    per_day = {}
    for t in cal:
        syms = set(df.loc[df["date"] == t, "ticker"]) if (df["date"] == t).any() else set()
        per_day[t.isoformat()] = {
            "n_track_b8": len(syms & set(TRACK_B_8)),
            "n_track_a30": len(syms & set(TRACK_A_30)),
        }
    all8_days = [t for t in cal if per_day.get(t.isoformat(), {}).get("n_track_b8", 0) == 8]
    any_b8_days = sum(1 for t in cal if per_day.get(t.isoformat(), {}).get("n_track_b8", 0) > 0)

    return {
        "n_evidence": int(len(df)),
        "n_tickers": int(df["ticker"].nunique()),
        "n_with_body": int(df["has_body"].sum()),
        "by_ticker_year": by_ticker_year,
        "by_year": by_year,
        "n_trading_days": len(cal),
        "track_b8_all8_symbols_days": len(all8_days),
        "track_b8_days_with_any_news": any_b8_days,
        "by_provider": {str(k): int(v) for k, v in df["provider"].value_counts().items()},
        "by_quality": {str(k): int(v) for k, v in df["source_quality"].value_counts().items()},
    }


def manifest(evidence: pd.DataFrame, strict: bool) -> Dict:
    """Deterministic manifest hash + coverage summary for the subset."""
    cov = coverage_stats(evidence)
    if evidence.empty:
        h = hashlib.sha256(b"empty").hexdigest()
    else:
        payload = (
            evidence[["article_id", "provider", "published_at", "available_at"]]
            .sort_values("article_id")
            .to_csv(index=False)
        )
        h = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return {
        "mode": "strict_tier_a" if strict else "limited_tier_a_b",
        "subset_hash": h,
        "coverage": cov,
    }


def write_subset(evidence: pd.DataFrame, strict: bool, out_dir: Path) -> Dict:
    """Write the evidence subset parquet + manifest/validation to ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    evidence.to_parquet(out_dir / "evidence.parquet", index=False)
    m = manifest(evidence, strict)
    (out_dir / "manifest.json").write_text(
        json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / "validation.json").write_text(
        json.dumps({"n_evidence": int(len(evidence)), "validation_problems": []},
                   indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return m
